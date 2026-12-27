from typing import Any, Dict, List
import aiohttp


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


async def _fetch_bybit_klines(
    session: aiohttp.ClientSession,
    symbol: str,
    interval: str,
    limit: int,
) -> List[List[Any]]:
    tf = _BYBIT_INTERVAL.get(interval, "60")
    url = "https://api.bybit.com/v5/market/kline"
    params = {"category": "linear", "symbol": symbol, "interval": tf, "limit": min(limit, 200)}
    async with session.get(url, params=params, timeout=12) as resp:
        resp.raise_for_status()
        data = await resp.json()
    rows = (data.get("result") or {}).get("list") or []
    # Bybit отдаёт от новых к старым -> разворачиваем
    rows = list(reversed(rows))
    out: List[List[Any]] = []
    for r in rows:
        # [startTime, open, high, low, close, volume, turnover]
        out.append([
            int(r[0]),
            float(r[1]),
            float(r[2]),
            float(r[3]),
            float(r[4]),
            float(r[5]),
        ])
    return out


async def _fetch_okx_klines(
    session: aiohttp.ClientSession,
    symbol: str,
    interval: str,
    limit: int,
) -> List[List[Any]]:
    inst_id = symbol.replace("USDT", "-USDT-SWAP") if symbol.endswith("USDT") else symbol
    bar = _OKX_BAR.get(interval, "1H")
    url = "https://www.okx.com/api/v5/market/candles"
    params = {"instId": inst_id, "bar": bar, "limit": min(limit, 100)}
    async with session.get(url, params=params, timeout=12) as resp:
        resp.raise_for_status()
        data = await resp.json()
    rows = data.get("data") or []
    rows = list(reversed(rows))
    out: List[List[Any]] = []
    for r in rows:
        # [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
        out.append([
            int(r[0]),
            float(r[1]),
            float(r[2]),
            float(r[3]),
            float(r[4]),
            float(r[5]),
        ])
    return out


async def fetch_klines(
    session: aiohttp.ClientSession,
    symbol: str,
    interval: str = "1h",
    limit: int = 35,
) -> List[List[Any]]:
    errors: List[str] = []
    for fetcher in (_fetch_bybit_klines, _fetch_okx_klines):
        try:
            candles = await fetcher(session, symbol, interval, limit)
            if candles:
                return candles
        except Exception as exc:
            errors.append(f"{fetcher.__name__}: {exc}")

    # Последний резерв — Binance fapi (на случай если в другом окружении доступно)
    url = "https://fapi.binance.com/fapi/v1/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    try:
        async with session.get(url, params=params, timeout=12) as resp:
            resp.raise_for_status()
            rows = await resp.json()
        return [
            [int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])]
            for r in rows
        ]
    except Exception as exc:
        errors.append(f"binance: {exc}")
        raise RuntimeError("Не удалось получить свечи ни с одной биржи: " + " | ".join(errors))


async def fetch_mark_and_funding(session: aiohttp.ClientSession, symbol: str) -> Dict[str, Any]:
    url = "https://api.bybit.com/v5/market/tickers"
    params = {"category": "linear", "symbol": symbol}
    try:
        async with session.get(url, params=params, timeout=10) as resp:
            resp.raise_for_status()
            data = await resp.json()
        items = (data.get("result") or {}).get("list") or []
        if items:
            row = items[0]
            return {
                "markPrice": float(row.get("markPrice") or row.get("lastPrice") or 0.0),
                "fundingRate": float(row.get("fundingRate") or 0.0),
                "nextFundingTime": int(row.get("nextFundingTime") or 0),
            }
    except Exception:
        pass
    return {"markPrice": 0.0, "fundingRate": 0.0, "nextFundingTime": 0}
