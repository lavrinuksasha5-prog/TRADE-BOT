import asyncio
from typing import Any, Callable, Dict, List, Optional
import aiohttp

from market_data import build_smc_setup, fetch_book_and_derivatives, fetch_klines
from smc_engine import evaluate_snapshot
from telegram_sender import (
    format_signal_msg1,
    format_signal_msg2,
    send_tg_message,
    send_tg_photo,
)

DEFAULT_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]


async def scan_best_setup(
    *args: Any,
    symbols: Optional[List[str]] = None,
    tf_base: str = "1h",
    tf_htf: str = "4h",
    progress_cb: Optional[Callable[[int, str], None]] = None,
    **kwargs: Any,
) -> Optional[Dict[str, Any]]:
    # Поддержка старых позиционных вызовов (например, из main.py / api_server.py)
    if args:
        if isinstance(args[0], (list, tuple)):
            symbols = list(args[0])
            if len(args) > 1 and isinstance(args[1], str):
                tf_base = args[1]
            if len(args) > 2 and isinstance(args[2], str):
                tf_htf = args[2]
            if len(args) > 3 and callable(args[3]):
                progress_cb = args[3]
        else:
            # На случай передачи (db_path, bot_token, chat_id, send_tg, tf_base, tf_htf)
            if len(args) > 4 and isinstance(args[4], str):
                tf_base = args[4]
            if len(args) > 5 and isinstance(args[5], str):
                tf_htf = args[5]

    tf_base = str(kwargs.get("tf_base") or tf_base)
    tf_htf = str(kwargs.get("tf_htf") or tf_htf)
    if callable(kwargs.get("progress_cb")):
        progress_cb = kwargs["progress_cb"]

    pairs = symbols or DEFAULT_SYMBOLS

    def report(pct: int, msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(pct, msg)
            except Exception:
                pass

    async with aiohttp.ClientSession() as session:
        report(8, "Запрос контекста BTC (1H)...")
        btc_side = "NEUTRAL"
        try:
            btc_1h = await fetch_klines(session, "BTCUSDT", "1h", limit=35)
            if len(btc_1h) >= 10:
                btc_side = "LONG" if btc_1h[-1]["close"] >= btc_1h[-10]["close"] else "SHORT"
            report(15, f"BTC контекст: {btc_side}")
        except Exception as exc:
            report(15, f"BTC контекст недоступен: {exc}")

        best: Optional[Dict[str, Any]] = None
        total = max(1, len(pairs))

        for idx, sym in enumerate(pairs, start=1):
            base_pct = 15 + int((idx - 1) / total * 75)
            report(base_pct, f"[{idx}/{total}] {sym}: загрузка свечей {tf_base}/{tf_htf}...")
            try:
                kl_base = await fetch_klines(session, sym, tf_base, limit=40)
                kl_htf = await fetch_klines(session, sym, tf_htf, limit=30)
                deriv = await fetch_book_and_derivatives(session, sym)

                report(base_pct + 5, f"[{idx}/{total}] {sym}: анализ 20 слоёв...")
                snap, meta = build_smc_setup(sym, tf_base, kl_base, kl_htf, deriv=deriv, btc_side=btc_side)

                macro_veto = (False, "MACRO_OK")
                panic_veto = (False, "PANIC_OK")
                reg_mod = (0, "Базовый фон")
                res = evaluate_snapshot(snap, macro_veto, panic_veto, reg_mod)

                if res.get("ok"):
                    cand = {"snap": snap, "meta": meta, "eval": res}
                    report(base_pct + 10, f"[{idx}/{total}] {sym}: найден сетап ({res['confidence']}%)")
                    if best is None or res["confidence"] > best["eval"]["confidence"]:
                        best = cand
                else:
                    report(
                        base_pct + 10,
                        f"[{idx}/{total}] {sym}: отсеяно — {res.get('reason_code')} ({res.get('confidence')}%)",
                    )
            except Exception as exc:
                print(f"[scan {sym}] {exc}")
                report(base_pct + 10, f"[{idx}/{total}] {sym}: ошибка — {exc}")

            await asyncio.sleep(0.15)

        if best:
            report(98, f"Готово: {best['snap'].symbol} ({best['eval']['confidence']}%)")
        else:
            report(100, "Готово: подходящих сетапов нет")
        return best


async def dispatch_best_signal(
    bot_token: str,
    chat_id: str,
    best: Dict[str, Any],
    chart_png: Optional[bytes] = None,
) -> bool:
    if not best or not bot_token or not chat_id:
        return False

    snap = best["snap"]
    ev = best["eval"]
    msg1 = format_signal_msg1(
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
    explanation = "\n".join(f"• {r}" for r in ev.get("reasons", []))
    msg2 = format_signal_msg2(
        f"Уверенность: <b>{ev['confidence']}%</b> | Net R:R: <b>1:{ev['rr_net']}</b>\n"
        f"Горизонт: {ev.get('horizon', 'Интрадей')}\n"
        f"Вход: {ev.get('entry_desc', '')}\n\n{explanation}"
    )

    async with aiohttp.ClientSession() as session:
        ok1 = await send_tg_message(session, bot_token, chat_id, msg1)
        ok2 = await send_tg_message(session, bot_token, chat_id, msg2)
        if chart_png:
            await send_tg_photo(session, bot_token, chat_id, chart_png, caption=f"{snap.symbol} · {snap.side}")
        return ok1 and ok2
