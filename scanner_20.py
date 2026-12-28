import asyncio
import os
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote
from urllib.request import Request, urlopen

from market_data import (
    MarketSnapshot,
    fetch_klines,
    fetch_macro_context,
    fetch_orderbook_and_derivatives,
    fetch_top_moving_futures,
)


def _score_snapshot(snap: MarketSnapshot) -> Dict[str, Any]:
    c1 = snap.candles_1h
    c4 = snap.candles_4h
    last_close = c1[-1]["close"] if c1 else snap.price
    prev_close = c1[-20]["close"] if len(c1) >= 20 else (c1[0]["close"] if c1 else last_close)
    htf_close = c4[-1]["close"] if c4 else last_close
    htf_prev = c4[-10]["close"] if len(c4) >= 10 else (c4[0]["close"] if c4 else htf_close)

    mom_1h = ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0
    mom_4h = ((htf_close - htf_prev) / htf_prev * 100.0) if htf_prev else 0.0

    side = "LONG" if (mom_4h + snap.bid_ask_imbalance * 4.0) >= 0 else "SHORT"
    atr_pct = 1.2
    if len(c1) >= 15:
        ranges = [max(0.0, x["high"] - x["low"]) / max(x["close"], 1e-9) * 100.0 for x in c1[-14:]]
        atr_pct = max(0.35, min(6.0, sum(ranges) / len(ranges)))

    entry = last_close or snap.price
    risk_dist = entry * (atr_pct / 100.0)
    if side == "LONG":
        sl = entry - risk_dist
        tp1 = entry + risk_dist * 1.5
        tp2 = entry + risk_dist * 2.8
    else:
        sl = entry + risk_dist
        tp1 = entry - risk_dist * 1.5
        tp2 = entry - risk_dist * 2.8

    rr_net = round(abs(tp2 - entry) / max(abs(entry - sl), 1e-9), 2)

    score = 50.0
    score += max(-15.0, min(15.0, snap.bid_ask_imbalance * 25.0))
    if side == "LONG":
        score += max(-10.0, min(12.0, mom_4h * 1.5))
        if snap.funding_rate < 0:
            score += 5.0
    else:
        score += max(-10.0, min(12.0, -mom_4h * 1.5))
        if snap.funding_rate > 0.0005:
            score += 5.0

    score += snap.macro_score * 12.0
    confidence = round(max(35.0, min(94.0, score)), 1)
    approved = confidence >= 72.0 and rr_net >= 1.8

    return {
        "symbol": snap.symbol,
        "side": side,
        "entry_type": "LIMIT",
        "entry": round(entry, 6),
        "sl": round(sl, 6),
        "tp1": round(tp1, 6),
        "tp2": round(tp2, 6),
        "rr_net": rr_net,
        "confidence": confidence,
        "approved": approved,
        "reason_code": "OK" if approved else "CANDIDATE_FALLBACK",
        "momentum_1h": round(mom_1h, 2),
        "momentum_4h": round(mom_4h, 2),
        "funding_rate": snap.funding_rate,
        "imbalance": snap.bid_ask_imbalance,
    }


async def scan_best_setup(
    tf_base: str = "1h",
    tf_htf: str = "4h",
    progress_cb: Optional[Callable[[int, str], None]] = None,
    concurrency: int = 6,
    market_limit: int = 120,
    allow_candidate_fallback: bool = True,
    overall_timeout_sec: float = 140.0,
) -> Dict[str, Any]:
    started = time.time()

    def report(pct: int, msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(max(0, min(100, pct)), msg)
            except Exception:
                pass

    report(8, "Получаю список топ-фьючерсов...")
    symbols = await fetch_top_moving_futures(limit=market_limit)
    macro = await fetch_macro_context()

    sem = asyncio.Semaphore(max(1, concurrency))
    candidates: List[Dict[str, Any]] = []
    done = 0
    total = max(1, len(symbols))

    async def _worker(sym: str) -> None:
        nonlocal done
        async with sem:
            if time.time() - started > overall_timeout_sec:
                return
            try:
                c1, c4, deriv = await asyncio.gather(
                    fetch_klines(sym, interval=tf_base, limit=80),
                    fetch_klines(sym, interval=tf_htf, limit=40),
                    fetch_orderbook_and_derivatives(sym),
                )
                price = deriv.get("price") or (c1[-1]["close"] if c1 else 0.0)
                if price <= 0:
                    return
                snap = MarketSnapshot(
                    symbol=sym,
                    price=price,
                    change_24h=deriv.get("change_24h", 0.0),
                    volume_24h=deriv.get("volume_24h", 0.0),
                    funding_rate=deriv.get("funding_rate", 0.0),
                    open_interest=deriv.get("open_interest", 0.0),
                    bid_ask_imbalance=deriv.get("bid_ask_imbalance", 0.0),
                    candles_1h=c1,
                    candles_4h=c4,
                    macro_score=float(macro.get("macro_score") or 0.0),
                    fear_greed=macro.get("fear_greed"),
                    headlines=macro.get("headlines") or [],
                )
                candidates.append(_score_snapshot(snap))
            except Exception:
                return
            finally:
                done += 1
                if done % 10 == 0 or done == total:
                    pct = 15 + int(75 * (done / total))
                    report(pct, f"Проанализировано {done}/{total} пар...")

    try:
        await asyncio.wait_for(
            asyncio.gather(*[_worker(s) for s in symbols]),
            timeout=overall_timeout_sec,
        )
    except asyncio.TimeoutError:
        report(92, f"Таймаут прохода, собрано {len(candidates)} кандидатов...")

    candidates.sort(key=lambda x: (x["approved"], x["confidence"], x["rr_net"]), reverse=True)
    top_5: List[Dict[str, Any]] = []
    for idx, item in enumerate(candidates[:5], start=1):
        row = dict(item)
        row["rank"] = idx
        top_5.append(row)

    best = top_5[0] if top_5 else None
    if best and not best["approved"] and not allow_candidate_fallback:
        best = None

    report(98, "Формирую топ-5 и отчёт...")
    return {
        "best": best,
        "top_5": top_5,
        "scanned_count": done,
        "macro": macro,
        "elapsed_sec": round(time.time() - started, 1),
    }


async def dispatch_best_signal(bot_token: str, chat_id: str, result: Dict[str, Any]) -> bool:
    token = (bot_token or os.getenv("BOT_TOKEN", "")).strip()
    chat = (chat_id or os.getenv("CHAT_ID", "") or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    best = (result or {}).get("best")
    top_5 = (result or {}).get("top_5") or []
    if not token or not chat or not best:
        return False

    lines = [
        f"📡 <b>RADAR · {best['symbol']} ({best['side']})</b>",
        f"Уверенность: <b>{best['confidence']}%</b> · R:R <b>1:{best['rr_net']}</b>",
        f"Вход: <code>{best['entry']}</code> | SL: <code>{best['sl']}</code> | TP1: <code>{best['tp1']}</code> | TP2: <code>{best['tp2']}</code>",
        f"Статус: <b>{'APPROVED' if best['approved'] else best['reason_code']}</b>",
    ]
    if top_5:
        lines.append("")
        lines.append("<b>Топ-5 кандидатов:</b>")
        for c in top_5:
            lines.append(f"#{c['rank']} {c['symbol']} {c['side']} — {c['confidence']}% (RR 1:{c['rr_net']})")

    text = "\n".join(lines)
    loop = asyncio.get_running_loop()

    def _send() -> bool:
        try:
            url = f"https://api.telegram.org/bot{quote(token)}/sendMessage"
            payload = (
                f"chat_id={quote(chat)}&text={quote(text)}&parse_mode=HTML&disable_web_page_preview=true"
            ).encode("utf-8")
            req = Request(url, data=payload, method="POST")
            with urlopen(req, timeout=8.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    return await loop.run_in_executor(None, _send)
