from typing import Dict, List, Optional
import aiohttp

from chart_card import render_signal_chart
from journal import SignalJournal
from layers_20 import run_20_layers
from market_data import build_smc_setup, fetch_book_and_derivatives, fetch_klines
from risk_layers import RiskEngine
from smc_engine import MarketSnapshot
from telegram_sender import format_signal_msg1, format_signal_msg2, send_tg_message, send_tg_photo


def _human_explanation(symbol: str, side: str, eval_res: dict, deriv: dict) -> str:
    passed = [l.note for l in eval_res["layers"] if l.passed][:4]
    base = ", ".join(passed) if passed else "базовые условия соблюдены"
    return (
        f"По {symbol} ({side}) собралось {eval_res['layers_passed']}/20 слоёв "
        f"({eval_res['confidence']}%): {base}. "
        f"Фандинг {deriv['funding_rate'] * 100:.3f}%, спред {deriv['spread_bps']} bps, "
        f"чистый R:R до TP2 1:{eval_res['rr_net']}."
    )


async def scan_best_setup(
    session: aiohttp.ClientSession,
    symbols: List[str],
    journal: SignalJournal,
    risk: RiskEngine,
    prev_oi: Dict[str, float],
    cooldown_seconds: int = 7200,
    ignore_cooldown: bool = False,
) -> Optional[Dict]:
    session_name, session_mult = risk.session_info()
    macro_veto = risk.check_macro_veto()
    panic_veto = risk.check_panic_news([])

    btc_1h = await fetch_klines(session, "BTCUSDT", "1h", limit=35)
    btc_trend = "LONG" if btc_1h[-1]["close"] >= btc_1h[-10]["close"] else "SHORT"

    candidates = []
    for symbol in symbols:
        try:
            c15 = await fetch_klines(session, symbol, "15m", limit=120)
            c1h = await fetch_klines(session, symbol, "1h", limit=60)
            c4h = await fetch_klines(session, symbol, "4h", limit=40)
            setup = build_smc_setup(symbol, c15, c1h, c4h)
            if not setup:
                continue

            deriv = await fetch_book_and_derivatives(session, symbol)
            oi_now = deriv["open_interest"]
            oi_prev = prev_oi.get(symbol, oi_now)
            prev_oi[symbol] = oi_now
            oi_delta_pct = ((oi_now - oi_prev) / max(1e-9, oi_prev)) * 100.0

            side = setup["side"]
            cd_key = f"{symbol}:{side}:{setup['tf_base']}"
            in_cd = False if ignore_cooldown else journal.in_cooldown(cd_key)
            reg_mod = risk.regional_modifier(symbol, side)

            avg_vol = sum(x["volume"] for x in c15[-25:-1]) / 24.0
            volume_spike = c15[-1]["volume"] > avg_vol * 1.5
            poi_valid = setup["entry_high"] > setup["entry_low"] > 0

            snap = MarketSnapshot(
                symbol=symbol,
                side=side,
                tf_base=setup["tf_base"],
                price=setup["price"],
                entry_low=setup["entry_low"],
                entry_high=setup["entry_high"],
                sl=setup["sl"],
                tps=setup["tps"],
                htf_aligned=setup["htf_aligned"],
                smc_quality=setup["smc_quality"],
                liquidity_sweep=setup["liquidity_sweep"],
                choppiness=setup["choppiness"],
                spread_bps=deriv["spread_bps"],
                book_imbalance=deriv["book_imbalance"],
                delta_confirm=setup["delta_confirm"],
                absorption=setup["absorption"],
                funding_rate=deriv["funding_rate"],
                funding_mins_left=deriv["funding_mins_left"],
                oi_delta_pct=oi_delta_pct,
                ls_ratio=deriv["ls_ratio"],
                btc_aligned=(side == btc_trend),
            )

            ev = run_20_layers(
                snap, macro_veto, panic_veto, reg_mod, session_mult, in_cd, volume_spike, poi_valid
            )
            journal.log_event(
                symbol,
                side,
                "SENT" if ev["ok"] else "REJECTED",
                ev["confidence"],
                ev["veto_code"],
                ev["entry_type"],
                ev["rr_net"],
            )
            if ev["ok"]:
                candidates.append((ev["confidence"], symbol, side, setup, deriv, ev, cd_key, session_name))
        except Exception as exc:
            print(f"[scan {symbol}] {exc}")

    if not candidates:
        return None

    candidates.sort(key=lambda x: (x[0], x[5]["rr_net"]), reverse=True)
    conf, symbol, side, setup, deriv, ev, cd_key, session_name = candidates[0]
    journal.set_cooldown(cd_key, cooldown_seconds)

    explanation = _human_explanation(symbol, side, ev, deriv)
    png = render_signal_chart(
        symbol=symbol,
        side=side,
        entry_price=setup["price"],
        entry_low=setup["entry_low"],
        entry_high=setup["entry_high"],
        tps=setup["tps"],
        sl=setup["sl"],
        confidence=conf,
        entry_type=ev["entry_type"],
    )
    return {
        "symbol": symbol,
        "side": side,
        "confidence": conf,
        "setup": setup,
        "ev": {
            "ok": ev["ok"],
            "veto_code": ev["veto_code"],
            "confidence": ev["confidence"],
            "layers_passed": ev["layers_passed"],
            "layers_total": ev["layers_total"],
            "entry_type": ev["entry_type"],
            "rr_net": ev["rr_net"],
        },
        "explanation": explanation,
        "png": png,
        "session": session_name,
    }


async def dispatch_best_signal(
    session: aiohttp.ClientSession,
    bot_token: str,
    chat_id: str,
    best: Dict,
    margin_mode: str = "Cross",
    leverage: int = 20,
    margin_usd: float = 100.0,
    deposit_pct: float = 5.0,
) -> None:
    setup = best["setup"]
    msg1 = format_signal_msg1(
        symbol=best["symbol"].replace("USDT", ""),
        side=best["side"],
        margin_mode=margin_mode,
        leverage=leverage,
        entry_type=f"Вход {best['ev']['entry_type'].lower()}",
        margin_usd=margin_usd,
        deposit_pct=deposit_pct,
        tps=setup["tps"],
        sl=setup["sl"],
    )
    await send_tg_message(session, bot_token, chat_id, msg1)
    await send_tg_photo(session, bot_token, chat_id, best["png"], format_signal_msg2(best["explanation"]))
