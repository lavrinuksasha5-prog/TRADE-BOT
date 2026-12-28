from typing import Any, Dict, List, Optional, Tuple
import aiohttp

from smc_engine import MarketSnapshot

Candle = Dict[str, float]

_BYBIT_INTERVAL = {
    "1m": "1",
    "3m": "3",
    "5m": "5",
    "15m": "15",
    "30m": "30",
    "1h": "60",
    "2h": "120",
    "4h": "240",
    "6h": "360",
    "12h": "720",
    "1d": "D",
}

_OKX_BAR = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "2h": "2H",
    "4h": "4H",
    "6h": "6H",
    "12h": "12H",
    "1d": "1D",
}


def _to_candles(rows: List[Any], reverse: bool = False) -> List[Candle]:
    items = list(reversed(rows)) if reverse else list(rows)
    out: List[Candle] = []
    for r in items:
        out.append({
            "ts": float(r[0]),
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
            "volume": float(r[5]),
        })
    return out


async def _fetch_bybit_klines(
    session: aiohttp.ClientSession,
    symbol: str,
    interval: str,
    limit: int,
) -> List[Candle]:
    tf = _BYBIT_INTERVAL.get(interval, "60")
    url = "https://api.bybit.com/v5/market/kline"
    params = {"category": "linear", "symbol": symbol, "interval": tf, "limit": min(limit, 200)}
    async with session.get(url, params=params, timeout=12) as resp:
        resp.raise_for_status()
        data = await resp.json()
    rows = (data.get("result") or {}).get("list") or []
    return _to_candles(rows, reverse=True)


async def _fetch_okx_klines(
    session: aiohttp.ClientSession,
    symbol: str,
    interval: str,
    limit: int,
) -> List[Candle]:
    inst_id = symbol.replace("USDT", "-USDT-SWAP") if symbol.endswith("USDT") else symbol
    bar = _OKX_BAR.get(interval, "1H")
    url = "https://www.okx.com/api/v5/market/candles"
    params = {"instId": inst_id, "bar": bar, "limit": min(limit, 100)}
    async with session.get(url, params=params, timeout=12) as resp:
        resp.raise_for_status()
        data = await resp.json()
    rows = data.get("data") or []
    return _to_candles(rows, reverse=True)


async def fetch_klines(
    session: aiohttp.ClientSession,
    symbol: str,
    interval: str = "1h",
    limit: int = 35,
) -> List[Candle]:
    errors: List[str] = []
    for fetcher in (_fetch_bybit_klines, _fetch_okx_klines):
        try:
            candles = await fetcher(session, symbol, interval, limit)
            if candles:
                return candles
        except Exception as exc:
            errors.append(f"{fetcher.__name__}: {exc}")

    url = "https://fapi.binance.com/fapi/v1/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    try:
        async with session.get(url, params=params, timeout=12) as resp:
            resp.raise_for_status()
            rows = await resp.json()
        return _to_candles(rows, reverse=False)
    except Exception as exc:
        errors.append(f"binance: {exc}")
        raise RuntimeError("Не удалось получить свечи: " + " | ".join(errors))


async def fetch_book_and_derivatives(session: aiohttp.ClientSession, symbol: str) -> Dict[str, Any]:
    ticker: Dict[str, Any] = {}
    imbalance = 0.0
    spread_bps = 3.0

    try:
        async with session.get(
            "https://api.bybit.com/v5/market/tickers",
            params={"category": "linear", "symbol": symbol},
            timeout=10,
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
        items = (data.get("result") or {}).get("list") or []
        if items:
            ticker = items[0]
    except Exception:
        ticker = {}

    try:
        async with session.get(
            "https://api.bybit.com/v5/market/orderbook",
            params={"category": "linear", "symbol": symbol, "limit": 25},
            timeout=10,
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
        res = data.get("result") or {}
        bids = res.get("b") or []
        asks = res.get("a") or []
        bid_vol = sum(float(x[1]) for x in bids)
        ask_vol = sum(float(x[1]) for x in asks)
        total = bid_vol + ask_vol
        if total > 0:
            imbalance = (bid_vol - ask_vol) / total
        if bids and asks:
            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
            mid = (best_bid + best_ask) / 2
            if mid > 0:
                spread_bps = max(0.5, ((best_ask - best_bid) / mid) * 10000)
    except Exception:
        pass

    price = float(ticker.get("lastPrice") or ticker.get("markPrice") or 0.0)
    funding_rate = float(ticker.get("fundingRate") or 0.0)
    oi_delta_pct = float(ticker.get("price24hPcnt") or 0.0) * 100.0

    return {
        "price": price,
        "funding_rate": funding_rate,
        "funding_mins_left": 60,
        "oi_delta_pct": round(oi_delta_pct, 2),
        "ls_ratio": 1.1,
        "book_imbalance": round(imbalance, 3),
        "spread_bps": round(spread_bps, 2),
    }


def _calc_atr(klines: List[Candle], period: int = 14) -> float:
    if len(klines) < 2:
        return 0.0
    trs: List[float] = []
    for i in range(1, len(klines)):
        high = float(klines[i]["high"])
        low = float(klines[i]["low"])
        prev_close = float(klines[i - 1]["close"])
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
    window = trs[-period:] if len(trs) >= period else trs
    return sum(window) / max(1, len(window))


def build_smc_setup(
    symbol: str,
    tf_base: str,
    klines_base: List[Candle],
    klines_htf: List[Candle],
    deriv: Optional[Dict[str, Any]] = None,
    btc_side: str = "NEUTRAL",
) -> Tuple[MarketSnapshot, Dict[str, Any]]:
    deriv = deriv or {}

    closes = [float(c["close"]) for c in klines_base]
    highs = [float(c["high"]) for c in klines_base]
    lows = [float(c["low"]) for c in klines_base]
    volumes = [float(c["volume"]) for c in klines_base]

    price = float(deriv.get("price") or (closes[-1] if closes else 0.0))
    atr = _calc_atr(klines_base, 14)
    if atr <= 0 and price > 0:
        atr = price * 0.01

    htf_closes = [float(c["close"]) for c in klines_htf]
    htf_up = len(htf_closes) >= 2 and htf_closes[-1] >= htf_closes[0]
    side = "LONG" if htf_up else "SHORT"

    recent_high = max(highs[-10:]) if len(highs) >= 10 else price
    recent_low = min(lows[-10:]) if len(lows) >= 10 else price
    prev_high = max(highs[-20:-5]) if len(highs) >= 20 else recent_high
    prev_low = min(lows[-20:-5]) if len(lows) >= 20 else recent_low

    avg_vol = sum(volumes[-20:-1]) / max(1, len(volumes[-20:-1])) if len(volumes) > 1 else 1.0
    last_vol = volumes[-1] if volumes else avg_vol
    delta_confirm = last_vol >= avg_vol * 1.05
    absorption = (
        abs(closes[-1] - float(klines_base[-1]["open"])) <= atr * 0.45
        if klines_base
        else False
    )

    if side == "LONG":
        liquidity_sweep = lows[-1] < prev_low if len(lows) >= 2 else False
        entry_low = round(min(price, recent_low + atr * 0.15), 6)
        entry_high = round(max(price, entry_low + atr * 0.35), 6)
        sl = round(min(recent_low, entry_low) - atr * 1.1, 6)
        tp1 = round(price + atr * 1.2, 6)
        tp2 = round(price + atr * 2.2, 6)
        tp3 = round(price + atr * 3.4, 6)
    else:
        liquidity_sweep = highs[-1] > prev_high if len(highs) >= 2 else False
        entry_high = round(max(price, recent_high - atr * 0.15), 6)
        entry_low = round(min(price, entry_high - atr * 0.35), 6)
        sl = round(max(recent_high, entry_high) + atr * 1.1, 6)
        tp1 = round(price - atr * 1.2, 6)
        tp2 = round(price - atr * 2.2, 6)
        tp3 = round(price - atr * 3.4, 6)

    htf_aligned = (side == "LONG" and htf_up) or (side == "SHORT" and not htf_up)
    btc_aligned = (btc_side == side) or (btc_side == "NEUTRAL")
    smc_quality = 0.8 if liquidity_sweep else 0.55
    choppiness = 45.0 if abs(closes[-1] - closes[0]) / max(1e-9, price) > 0.015 else 58.0

    snap = MarketSnapshot(
        symbol=symbol,
        side=side,
        tf_base=tf_base,
        price=price,
        entry_low=entry_low,
        entry_high=entry_high,
        sl=sl,
        tps=[tp1, tp2, tp3],
        htf_aligned=htf_aligned,
        smc_quality=smc_quality,
        liquidity_sweep=liquidity_sweep,
        choppiness=choppiness,
        spread_bps=float(deriv.get("spread_bps", 3.0)),
        book_imbalance=float(deriv.get("book_imbalance", 0.0)),
        delta_confirm=delta_confirm,
        absorption=absorption,
        funding_rate=float(deriv.get("funding_rate", 0.0)),
        funding_mins_left=int(deriv.get("funding_mins_left", 60)),
        oi_delta_pct=float(deriv.get("oi_delta_pct", 0.0)),
        ls_ratio=float(deriv.get("ls_ratio", 1.1)),
        btc_aligned=btc_aligned,
    )

    meta = {
        "symbol": symbol,
        "side": side,
        "tf_base": tf_base,
        "price": price,
        "atr": round(atr, 6),
        "liquidity_sweep": liquidity_sweep,
    }
    return snap, meta
