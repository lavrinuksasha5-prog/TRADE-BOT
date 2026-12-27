from io import BytesIO
from typing import List, Optional
from PIL import Image, ImageDraw, ImageFont


def render_signal_chart(
    symbol: str,
    side: str,
    entry_price: float,
    entry_low: float,
    entry_high: float,
    tps: List[float],
    sl: Optional[float],
    confidence: int,
    entry_type: str,
) -> bytes:
    W, H = 1200, 680
    img = Image.new("RGB", (W, H), "#0B0E14")
    draw = ImageDraw.Draw(img)

    font_big = ImageFont.load_default()
    font_sm = ImageFont.load_default()

    for x in range(80, W - 80, 90):
        draw.line([(x, 70), (x, H - 70)], fill="#171E2C", width=1)
    for y in range(70, H - 70, 70):
        draw.line([(80, y), (W - 80, y)], fill="#171E2C", width=1)

    side_color = "#16C784" if side == "LONG" else "#EA3943"
    draw.text(
        (80, 26),
        f"{symbol} · {side} · {entry_type} · Уверенность {confidence}%",
        fill=side_color,
        font=font_big,
    )

    prices = [entry_low, entry_high, entry_price] + list(tps)
    if sl is not None:
        prices.append(sl)
    p_min, p_max = min(prices), max(prices)
    pad = max((p_max - p_min) * 0.25, entry_price * 0.015)
    lo, hi = p_min - pad, p_max + pad

    def y_of(val: float) -> int:
        ratio = (val - lo) / max(1e-12, (hi - lo))
        return int((H - 95) - ratio * (H - 190))

    y_e_top = y_of(max(entry_low, entry_high))
    y_e_bot = y_of(min(entry_low, entry_high))
    draw.rectangle(
        [(110, y_e_top), (W - 230, max(y_e_top + 12, y_e_bot))],
        fill="#243B6B",
        outline="#4F8CFF",
        width=2,
    )
    draw.text((W - 215, y_e_top - 8), f"ТВХ {entry_low}–{entry_high}", fill="#9BC0FF", font=font_sm)

    y_entry = y_of(entry_price)
    draw.line([(110, y_entry), (W - 230, y_entry)], fill="#4F8CFF", width=2)

    for i, tp in enumerate(tps):
        y_tp = y_of(tp)
        draw.line([(110, y_tp), (W - 230, y_tp)], fill="#16C784", width=2)
        draw.text((W - 215, y_tp - 8), f"TP{i+1}: {tp}", fill="#16C784", font=font_sm)

    if sl is not None:
        y_sl = y_of(sl)
        draw.line([(110, y_sl), (W - 230, y_sl)], fill="#EA3943", width=2)
        draw.text((W - 215, y_sl - 8), f"SL: {sl}", fill="#EA3943", font=font_sm)
    else:
        y_warn = y_of(entry_high + pad * 0.45) if side == "SHORT" else y_of(entry_low - pad * 0.45)
        for x in range(110, W - 230, 24):
            draw.line([(x, y_warn), (x + 12, y_warn)], fill="#F59E0B", width=2)
        draw.text((W - 215, y_warn - 8), "SL: не задан (риск!)", fill="#F59E0B", font=font_sm)

    arrow_x = 340
    target_y = y_of(tps[-1]) if tps else y_entry
    draw.line([(arrow_x, y_entry), (arrow_x, target_y)], fill=side_color, width=5)
    head = 18 if side == "SHORT" else -18
    draw.polygon(
        [(arrow_x, target_y), (arrow_x - 14, target_y - head), (arrow_x + 14, target_y - head)],
        fill=side_color,
    )

    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
