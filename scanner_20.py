import asyncio
from typing import Any, Callable, Dict, List, Optional
import aiohttp

from market_data import (
    build_smc_setup,
    fetch_book_and_derivatives,
    fetch_klines,
    fetch_macro_context,
    fetch_top_moving_futures,
)
from smc_engine import evaluate_snapshot
from telegram_sender import (
    format_signal_msg1,
    format_signal_msg2,
    send_tg_message,
    send_tg_photo,
)


async def scan_best_setup(
    *args: Any,
    symbols: Optional[List[str]] = None,
    tf_base: str = "1h",
    tf_htf: str = "4h",
    progress_cb: Optional[Callable[[int, str], None]] = None,
    concurrency: int = 6,
    market_limit: int = 120,
    allow_candidate_fallback: bool = True,
    **kwargs: Any,
) -> Optional[Dict[str, Any]]:
    if args:
        if isinstance(args[0], (list, tuple)):
            symbols = list(args[0])[:120]
            if len(args) > 1 and isinstance(args[1], str):
                tf_base = args[1]
            if len(args) > 2 and isinstance(args[2], str):
                tf_htf = args[2]
            if len(args) > 3 and callable(args[3]):
                progress_cb = args[3]
        else:
            if len(args) > 4 and isinstance(args[4], str):
                tf_base = args[4]
            if len(args) > 5 and isinstance(args[5], str):
                tf_htf = args[5]

    tf_base = str(kwargs.get("tf_base") or tf_base)
    tf_htf = str(kwargs.get("tf_htf") or tf_htf)
    if callable(kwargs.get("progress_cb")):
        progress_cb = kwargs["progress_cb"]

    limit = min(int(kwargs.get("market_limit") or market_limit), 120)

    def report(pct: int, msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(max(0, min(100, pct)), msg)
            except Exception:
                pass

    connector = aiohttp.TCPConnector(limit=18, ttl_dns_cache=300)
    timeout = aiohttp.ClientTimeout(total=25)

    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        report(4, "Макро и новостной фон (Fear & Greed + RSS)...")
        macro = await fetch_macro_context(session)
        macro_veto = (bool(macro.get("panic_veto")), "MACRO_PANIC" if macro.get("panic_veto") else "MACRO_OK")
        panic_veto = (False, "PANIC_OK")
        reg_mod = (1 if macro.get("bias") == "BULLISH" else (-1 if macro.get("bias") == "BEARISH" else 0), macro.get("bias", "NEUTRAL"))

        report(10, f"Отбор до {limit} ликвидных и двигающихся фьючерсов...")
        pairs = (symbols[:limit] if symbols else await fetch_top_moving_futures(session, limit=limit))
        total = max(1, len(pairs))

        report(16, f"Контекст BTC ({tf_htf}) + глубокий анализ {total} пар...")
        btc_side = "NEUTRAL"
        try:
            btc_kl = await fetch_klines(session, "BTCUSDT", tf_base, limit=40)
            if len(btc_kl) >= 10:
                btc_side = "LONG" if btc_kl[-1]["close"] >= btc_kl[-10]["close"] else "SHORT"
        except Exception:
            pass

        sem = asyncio.Semaphore(max(3, min(concurrency, 10)))
        done = 0
        lock = asyncio.Lock()
        results: List[Dict[str, Any]] = []

        async def analyze_one(sym: str) -> None:
            nonlocal done
            async with sem:
                try:
                    kl_base = await fetch_klines(session, sym, tf_base, limit=50)
                    await asyncio.sleep(0.12)
                    kl_htf = await fetch_klines(session, sym, tf_htf, limit=40)
                    deriv = await fetch_book_and_derivatives(session, sym)

                    snap, meta = build_smc_setup(sym, tf_base, kl_base, kl_htf, deriv=deriv, btc_side=btc_side)
                    ev = evaluate_snapshot(snap, macro_veto, panic_veto, reg_mod)

                    results.append({
                        "snap": snap,
                        "meta": meta,
                        "eval": ev,
                        "approved": bool(ev.get("ok")),
                    })
                except Exception as exc:
                    results.append({
                        "symbol": sym,
                        "error": str(exc),
                        "approved": False,
                        "eval": {"confidence": 0, "reason_code": "FETCH_ERROR"},
                    })
                finally:
                    async with lock:
                        done += 1
                        if done % 3 == 0 or done == total:
                            pct = 18 + int(done / total * 78)
                            report(pct, f"Анализ {done}/{total} · {sym} · F&G {macro['fng_value']}")

        await asyncio.gather(*(analyze_one(sym) for sym in pairs))

        valid = [r for r in results if "snap" in r]
        ranked_all = sorted(valid, key=lambda r: float(r["eval"].get("confidence", 0)), reverse=True)
        approved = [r for r in ranked_all if r.get("approved")]

        top_5 = [
            {
                "rank": i + 1,
                "symbol": r["snap"].symbol,
                "side": r["snap"].side,
                "price": r["snap"].price,
                "entry_low": r["snap"].entry_low,
                "entry_high": r["snap"].entry_high,
                "sl": r["snap"].sl,
                "tps": r["snap"].tps,
                "confidence": float(r["eval"].get("confidence", 0)),
                "rr_net": r["eval"].get("rr_net", 0),
                "approved": bool(r.get("approved")),
                "reason_code": r["eval"].get("reason_code", "CANDIDATE"),
            }
            for i, r in enumerate(ranked_all[:5])
        ]

        picked = approved[0] if approved else (ranked_all[0] if (allow_candidate_fallback and ranked_all) else None)
        if not picked:
            report(100, "Готово: рыночных данных не получено")
            return None

        picked["is_candidate"] = not bool(picked.get("approved"))
        picked["scanned_count"] = total
        picked["macro"] = macro
        picked["top_5"] = top_5

        leader = top_5[0]
        report(100, f"Готово: лидер #{1} {leader['symbol']} ({leader['confidence']}%) из {total}")
        return picked


async def dispatch_best_signal(
    bot_token: str,
    chat_id: str,
    best: Dict[str, Any],
    chart_png: Optional[bytes] = None,
) -> bool:
    if not best or not bot_token or not chat_id or "snap" not in best:
        return False

    snap = best["snap"]
    ev = best["eval"]
    macro = best.get("macro") or {}
    top_5 = best.get("top_5") or []
    is_cand = bool(best.get("is_candidate"))

    header = "🟡 <b>ТОП-5 КАНДИДАТОВ (ЛУЧШИЙ ПО %)</b>\n" if is_cand else "🟢 <b>ТОП-5 СИГНАЛОВ (ЛИДЕР ПО %)</b>\n"
    msg1 = header + format_signal_msg1(
        symbol=snap.symbol.replace("USDT", ""),
        side=snap.side,
        margin_mode="Isolated",
        leverage=10,
        entry_type=ev.get("entry_type", "ЛИМИТКА"),
        margin_usd=100.0,
        deposit_pct=5.0,
        tps=snap.tps,
        sl=snap.sl,
    )

    lines = [
        f"#{c['rank']} <b>{c['symbol']}</b> · {c['side']} — <b>{c['confidence']}%</b> "
        f"(R:R 1:{c['rr_net']}) [{'OK' if c['approved'] else c['reason_code']}]"
        for c in top_5
    ]
    macro_line = f"Макро: F&G {macro.get('fng_value', 50)} ({macro.get('fng_label', 'Neutral')}) · фон {macro.get('bias', 'NEUTRAL')}"
    msg2 = format_signal_msg2(
        f"Охвачено пар: <b>{best.get('scanned_count', 0)}</b>\n{macro_line}\n\n"
        + ("<b>Топ-5 вариантов:</b>\n" + "\n".join(lines) if lines else "")
    )

    async with aiohttp.ClientSession() as session:
        ok1 = await send_tg_message(session, bot_token, chat_id, msg1)
        ok2 = await send_tg_message(session, bot_token, chat_id, msg2)
        if chart_png:
            await send_tg_photo(session, bot_token, chat_id, chart_png, caption=f"{snap.symbol} · {snap.side}")
        return ok1 and ok2
