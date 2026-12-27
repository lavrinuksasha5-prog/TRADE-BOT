from typing import Dict, List
import time
import aiohttp
import numpy as np

BINANCE_FAPI = "https://fapi.binance.com"


async def fetch_klines(session: aiohttp.ClientSession, symbol: str, interval: str, limit: int = 120) -> List[dict]:
    url = f"{BINANCE_FAPI}/fapi/v1/klines"
    async with session.get(url, params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=15) as resp:
        resp.raise_for_status()
        rows = await resp.json()
    return [
        {
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
            "volume": float(r[5]),
            "taker_buy_vol": float(r[9]),
        }
        for r in rows
    ]


async def fetch_book_and_derivatives(session: aiohttp.ClientSession, symbol: str) -> Dict:
    depth_url = f"{BINANCE_FAPI}/fapi/v1/depth"
    prem_url = f"{BINANCE_FAPI}/fapi/v1/premiumIndex"
    oi_url = f"{BINANCE_FAPI}/fapi/v1/openInterest"
    ls_url = "https://fapi.binance.com/futures/data/globalLongShortAccountRatio"

    async with session.get(depth_url, params={"symbol": symbol, "limit": 20}, timeout=15) as r:
        r.raise_for_status()
        depth = await r.json()

    async with session.get(prem_url, params={"symbol": symbol}, timeout=15) as r:
        r.raise_for_status()
        prem = await r.json()

    async with session.get(oi_url, params={"symbol": symbol}, timeout=15) as r:
        r.raise_for_status()
        oi = await r.json()

    ls_ratio = 1.0
    try:
        async with session.get(ls_url, params={"symbol": symbol, "period": "15m", "limit": 1}, timeout=15) as r:
            if r.status == 200:
                arr = await r.json()
                if arr:
                    ls_ratio = float(arr[-1].get("longShortRatio", 1.0))
    except Exception:
        pass

    bids = depth.get("bids", [])
    asks = depth.get("asks", [])
    best_bid = float(bids[0][0]) if bids else float(prem["markPrice"])
    best_ask = float(asks[0][0]) if asks else float(prem["markPrice"])
    mid = (best_bid + best_ask) / 2 if (best_bid + best_ask) else 1.0
    spread_bps = ((best_ask - best_bid) / mid) * 10000.0

    bid_vol = sum(float(x[1]) for x in bids[:10])
    ask_vol = sum(float(x[1]) for x in asks[:10])
    imbalance = (bid_vol - ask_vol) / max(1e-9, (bid_vol + ask_vol))

    next_funding_ms = int(prem.get("nextFundingTime", 0))
    mins_left = max(0, int((next_funding_ms / 1000 - time.time()) // 60))

    return {
        "mark_price": float(prem["markPrice"]),
        "funding_rate": float(prem.get("lastFundingRate", 0.0)),
        "funding_mins_left": mins_left,
        "open_interest": float(oi.get("openInterest", 0.0)),
        "ls_ratio": ls_ratio,
        "spread_bps": round(spread_bps, 2),
        "book_imbalance": round(imbalance, 3),
    }


def calc_choppiness(candles: List[dict], period: int = 14) -> float:
    if len(candles) < period + 2:
        return 50.0
    sub = candles[-(period + 1):]
    highs = np.array([c["high"] for c in sub[1:]])
    lows = np.array([c["low"] for c in sub[1:]])
    prev_close = np.array([c["close"] for c in sub[:-1]])
    tr = np.maximum(highs - lows, np.maximum(np.abs(highs - prev_close), np.abs(lows - prev_close)))
    atr_sum = float(np.sum(tr))
    max_hi = float(np.max(highs))
    min_lo = float(np.min(lows))
    denom = max(1e-9, max_hi - min_lo)
    chop = 100.0 * np.log10(max(1e-9, atr_sum / denom)) / np.log10(period)
    return float(np.clip(chop, 0.0, 100.0))


def build_smc_setup(symbol: str, candles_15m: List[dict], candles_1h: List[dict], candles_4h: List[dict]) -> dict | None:
    if len(candles_15m) < 40 or len(candles_1h) < 30 or len(candles_4h) < 20:
        return None

    last = candles_15m[-1]
    price = last["close"]

    ema_1h_fast = np.mean([c["close"] for c in candles_1h[-10:]])
    ema_1h_slow = np.mean([c["close"] for c in candles_1h[-30:]])
    ema_4h_fast = np.mean([c["close"] for c in candles_4h[-8:]])
    ema_4h_slow = np.mean([c["close"] for c in candles_4h[-20:]])

    htf_bias = "LONG" if ema_4h_fast >= ema_4h_slow else "SHORT"
    side = "LONG" if ema_1h_fast >= ema_1h_slow else "SHORT"
    htf_aligned = (side == htf_bias)

    prev_window = candles_15m[-21:-1]
    prev_low = min(c["low"] for c in prev_window)
    prev_high = max(c["high"] for c in prev_window)
    liquidity_sweep = (side == "LONG" and last["low"] < prev_low and price > prev_low) or (
        side == "SHORT" and last["high"] > prev_high and price < prev_high
    )

    deltas = [(2 * c["taker_buy_vol"] - c["volume"]) for c in candles_15m[-6:]]
    delta_confirm = (side == "LONG" and sum(deltas[-2:]) > 0) or (side == "SHORT" and sum(deltas[-2:]) < 0)
    avg_vol = np.mean([c["volume"] for c in candles_15m[-25:-1]])
    absorption = last["volume"] > avg_vol * 1.35 and abs(last["close"] - last["open"]) < (last["high"] - last["low"]) * 0.55

    atr_15m = float(np.mean([c["high"] - c["low"] for c in candles_15m[-14:]]))
    if atr_15m <= 0:
        return None

    if side == "LONG":
        entry_low = round(price - atr_15m * 0.6, 6)
        entry_high = round(price + atr_15m * 0.15, 6)
        sl = round(min(prev_low, price - atr_15m * 1.4), 6)
        tps = [
            round(price + atr_15m * 1.2, 6),
            round(price + atr_15m * 2.4, 6),
            round(price + atr_15m * 3.8, 6),
            round(price + atr_15m * 5.5, 6),
        ]
    else:
        entry_low = round(price - atr_15m * 0.15, 6)
        entry_high = round(price + atr_15m * 0.6, 6)
        sl = round(max(prev_high, price + atr_15m * 1.4), 6)
        tps = [
            round(price - atr_15m * 1.2, 6),
            round(price - atr_15m * 2.4, 6),
            round(price - atr_15m * 3.8, 6),
            round(price - atr_15m * 5.5, 6),
        ]

    smc_quality = 0.55 + (0.25 if htf_aligned else 0.0) + (0.20 if liquidity_sweep else 0.0)
    chop = calc_choppiness(candles_15m, 14)

    return {
        "symbol": symbol,
        "side": side,
        "tf_base": "1h",
        "price": price,
        "entry_low": entry_low,
        "entry_high": entry_high,
        "sl": sl,
        "tps": tps,
        "htf_aligned": htf_aligned,
        "smc_quality": min(1.0, smc_quality),
        "liquidity_sweep": liquidity_sweep,
        "choppiness": chop,
        "delta_confirm": delta_confirm,
        "absorption": absorption,
    }
