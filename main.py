import asyncio
import os
from typing import Dict
import aiohttp

from journal import SignalJournal
from risk_layers import RiskEngine
from scanner_20 import dispatch_best_signal, scan_best_setup
from telegram_sender import send_tg_message

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
POLL_SECONDS = 300
COOLDOWN_SECONDS = 7200


async def _handle_updates(
    session: aiohttp.ClientSession,
    bot_token: str,
    chat_id: str,
    offset: int,
    journal: SignalJournal,
    risk: RiskEngine,
    prev_oi: Dict[str, float],
) -> int:
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    async with session.get(url, params={"offset": offset, "timeout": 5}, timeout=15) as resp:
        if resp.status != 200:
            return offset
        data = await resp.json()

    for upd in data.get("result", []):
        offset = upd["update_id"] + 1
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip().lower()
        target_chat = str(msg.get("chat", {}).get("id", chat_id))

        if text.startswith("/scan"):
            await send_tg_message(session, bot_token, target_chat, "Сканирую рынок по 20 слоям...")
            best = await scan_best_setup(session, SYMBOLS, journal, risk, prev_oi, COOLDOWN_SECONDS)
            if not best:
                await send_tg_message(session, bot_token, target_chat, "Подходящего сетапа сейчас нет (все отсеяны вето/порогом).")
            else:
                await dispatch_best_signal(session, bot_token, target_chat, best)

        elif text.startswith("/status"):
            cur = journal.conn.cursor()
            sent = cur.execute("SELECT COUNT(*) FROM events WHERE status='SENT'").fetchone()[0]
            rej = cur.execute("SELECT COUNT(*) FROM events WHERE status='REJECTED'").fetchone()[0]
            await send_tg_message(
                session,
                bot_token,
                target_chat,
                f"<b>Статус воркера</b>\n• SENT: <b>{sent}</b>\n• REJECTED: <b>{rej}</b>\n• Пар в скане: <b>{len(SYMBOLS)}</b>",
            )
    return offset


async def run_worker() -> None:
    bot_token = os.environ["BOT_TOKEN"]
    chat_id = os.environ["CHAT_ID"]
    db_path = os.getenv("DB_PATH", "signals.db")

    journal = SignalJournal(db_path)
    risk = RiskEngine()
    prev_oi: Dict[str, float] = {}
    offset = 0
    last_auto_scan = 0.0

    async with aiohttp.ClientSession() as session:
        while True:
            try:
                offset = await _handle_updates(session, bot_token, chat_id, offset, journal, risk, prev_oi)
            except Exception as exc:
                print(f"[tg-poll] {exc}")

            now = asyncio.get_running_loop().time()
            if now - last_auto_scan >= POLL_SECONDS:
                last_auto_scan = now
                try:
                    best = await scan_best_setup(session, SYMBOLS, journal, risk, prev_oi, COOLDOWN_SECONDS)
                    if best:
                        await dispatch_best_signal(session, bot_token, chat_id, best)
                except Exception as exc:
                    print(f"[auto-scan] {exc}")

            await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(run_worker())
