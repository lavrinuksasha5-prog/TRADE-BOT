from typing import List, Optional
import aiohttp


def format_signal_msg1(
    symbol: str,
    side: str,
    margin_mode: str,
    leverage: int,
    entry_type: str,
    margin_usd: float,
    deposit_pct: float,
    tps: List[float],
    sl: Optional[float],
) -> str:
    side_emoji = "🟢" if side.upper() == "LONG" else "🔴"
    tp_lines = "\n".join(f"• TP{i+1}: <code>{tp}</code>" for i, tp in enumerate(tps))
    sl_text = f"<code>{sl}</code>" if sl is not None else "⚠️ Не задан"

    return (
        f"{side_emoji} <b>{symbol}/USDT · {side.upper()}</b>\n"
        f"Режим: <b>{margin_mode} {leverage}x</b>\n"
        f"Вход: <b>{entry_type}</b>\n"
        f"Объём: <b>{margin_usd:.0f}$</b> ({deposit_pct:.1f}% депо)\n\n"
        f"<b>Цели:</b>\n{tp_lines}\n\n"
        f"<b>Стоп-лосс:</b> {sl_text}"
    )


def format_signal_msg2(explanation: str) -> str:
    return f"<b>Разбор сетапа (20 слоёв):</b>\n{explanation}"


# Алиас на случай старых вызовов
format_signal_card = format_signal_msg1


async def send_tg_message(
    session: aiohttp.ClientSession,
    bot_token: str,
    chat_id: str,
    text: str,
    parse_mode: str = "HTML",
) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }
    try:
        async with session.post(url, json=payload, timeout=15) as resp:
            if resp.status != 200:
                body = await resp.text()
                print(f"[tg-msg-err] {resp.status}: {body}")
                return False
            return True
    except Exception as exc:
        print(f"[tg-msg-exc] {exc}")
        return False


async def send_tg_photo(
    session: aiohttp.ClientSession,
    bot_token: str,
    chat_id: str,
    png_bytes: bytes,
    caption: str = "",
    parse_mode: str = "HTML",
) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    form = aiohttp.FormData()
    form.add_field("chat_id", str(chat_id))
    form.add_field("caption", caption[:1024])
    form.add_field("parse_mode", parse_mode)
    form.add_field("photo", png_bytes, filename="signal.png", content_type="image/png")
    try:
        async with session.post(url, data=form, timeout=20) as resp:
            if resp.status != 200:
                body = await resp.text()
                print(f"[tg-photo-err] {resp.status}: {body}")
                return False
            return True
    except Exception as exc:
        print(f"[tg-photo-exc] {exc}")
        return False
