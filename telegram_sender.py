import aiohttp


async def send_tg_message(session: aiohttp.ClientSession, bot_token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    async with session.post(url, json=payload, timeout=15) as resp:
        if resp.status != 200:
            body = await resp.text()
            raise RuntimeError(f"Telegram error {resp.status}: {body}")


def format_signal_card(symbol: str, side: str, res: dict, setup: dict, session_name: str) -> str:
    tp_lines = "\n".join([f"• TP{i + 1}: <code>{tp}</code>" for i, tp in enumerate(setup["tps"])])
    reasons = "\n".join([f"• {r}" for r in res["reasons"]])
    return (
        f"<b>{symbol} · {side}</b> ({session_name})\n"
        f"<b>Уверенность:</b> {res['confidence']}%\n"
        f"<b>Горизонт:</b> {res['horizon']}\n"
        f"<b>Вход:</b> <b>{res['entry_type']}</b> — <code>{res['entry_desc']}</code>\n"
        f"<b>Чистый R:R (до TP2):</b> 1:{res['rr_net']}\n\n"
        f"<b>Цели:</b>\n{tp_lines}\n"
        f"<b>Стоп (SL):</b> <code>{setup['sl']}</code>\n\n"
        f"<b>Разбор:</b>\n{reasons}"
    )
