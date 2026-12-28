import asyncio
import os
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
from urllib.request import Request, urlopen

FALLBACK_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "AVAXUSDT", "LINKUSDT", "TONUSDT", "NEARUSDT", "SUIUSDT",
    "APTUSDT", "ARBUSDT", "OPUSDT", "INJUSDT", "TIAUSDT", "WIFUSDT",
    "PEPEUSDT", "ENAUSDT",
]


@dataclass
class MarketSnapshot:
    symbol: str
    price: float
    change_24h: float
    volume_24h: float
    funding_rate: float
    open_interest: float
    bid_ask_imbalance: float
    candles_1h: List[Dict[str, float]]
    candles_4h: List[Dict[str, float]]
    macro_score: float = 0.0
    fear_greed: Optional[int] = None
    headlines: List[str] = None

    def __post_init__(self) -> None:
        if self.headlines is None:
            self.headlines = []


def _http_get_json(url: str, timeout: float = 6.0) -> Optional[Any]:
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 TRADE-BOT/1.0"})
        with urlopen(req, timeout=timeout) as resp:
            import json
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _http_get_text(url: str, timeout: float = 5.0) -> Optional[str]:
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 TRADE-BOT/1.0"})
        with urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception:
        return None


def _to_bybit_symbol(symbol: str) -> str:
    s = symbol.upper().replace("-", "").replace("/", "")
    return s if s.endswith("USDT") else f"{s}USDT"


def _to_okx_inst_id(symbol: str) -> str:
    s = symbol.upper().replace("-", "").replace("/", "")
    base = s[:-4] if s.endswith("USDT") else s
    return f"{base}-USDT-SWAP"


async def fetch_top_moving_futures(limit: int = 120) -> List[str]:
    loop = asyncio.get_running_loop()

    def _bybit() -> List[Tuple[str, float]]:
        data = _http_get_json("https://api.bybit.com/v5/market/tickers?category=linear", timeout=7.0)
        items = (((data or {}).get("result") or {}).get("list")) or []
        scored: List[Tuple[str, float]] = []
        for it in items:
            sym = str(it.get("symbol") or "")
            if not sym.endswith("USDT"):
                continue
            vol = float(it.get("turnover24h") or 0.0)
            chg = abs(float(it.get("price24hPcnt") or 0.0))
            if vol >= 1_000_000:
                scored.append((sym, vol * (1.0 + min(chg * 5.0, 3.0))))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:limit]

    def _okx() -> List[str]:
        data = _http_get_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP", timeout=7.0)
        items = (data or {}).get("data") or []
        scored: List[Tuple[str, float]] = []
        for it in items:
            inst = str(it.get("instId") or "")
            if not inst.endswith("-USDT-SWAP"):
                continue
            vol = float(it.get("volCcy24h") or 0.0)
            sym = inst.replace("-USDT-SWAP", "USDT")
            scored.append((sym, vol))
        scored.sort(key=lambda x: x[1], reverse=True)
        return [s for s, _ in scored[:limit]]

    def _binance() -> List[str]:
        data = _http_get_json("https://fapi.binance.com/fapi/v1/ticker/24hr", timeout=7.0)
        if not isinstance(data, list):
            return []
        scored: List[Tuple[str, float]] = []
        for it in data:
            sym = str(it.get("symbol") or "")
            if not sym.endswith("USDT"):
                continue
            vol = float(it.get("quoteVolume") or 0.0)
            scored.append((sym, vol))
        scored.sort(key=lambda x: x[1], reverse=True)
        return [s for s, _ in scored[:limit]]

    bybit_rows = await loop.run_in_executor(None, _bybit)
    if len(bybit_rows) >= 30:
        return [s for s, _ in bybit_rows[:limit]]

    okx_rows = await loop.run_in_executor(None, _okx)
    if len(okx_rows) >= 30:
        return okx_rows[:limit]

    bn_rows = await loop.run_in_executor(None, _binance)
    if bn_rows:
        return bn_rows[:limit]

    return FALLBACK_SYMBOLS[:limit]


async def fetch_klines(symbol: str, interval: str = "1h", limit: int = 120) -> List[Dict[str, float]]:
    loop = asyncio.get_running_loop()
    tf_map = {"1h": "60", "4h": "240", "15m": "15"}
    bybit_tf = tf_map.get(interval, "60")
    sym = _to_bybit_symbol(symbol)

    def _load() -> List[Dict[str, float]]:
        url = (
            f"https://api.bybit.com/v5/market/kline"
            f"?category=linear&symbol={quote(sym)}&interval={bybit_tf}&limit={limit}"
        )
        data = _http_get_json(url, timeout=6.0)
        rows = (((data or {}).get("result") or {}).get("list")) or []
        out: List[Dict[str, float]] = []
        for r in reversed(rows):
            if len(r) < 6:
                continue
            out.append({
                "ts": float(r[0]),
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": float(r[5]),
            })
        return out

    return await loop.run_in_executor(None, _load)


async def fetch_orderbook_and_derivatives(symbol: str) -> Dict[str, float]:
    loop = asyncio.get_running_loop()
    sym = _to_bybit_symbol(symbol)

    def _load() -> Dict[str, float]:
        book = _http_get_json(
            f"https://api.bybit.com/v5/market/orderbook?category=linear&symbol={quote(sym)}&limit=25",
            timeout=5.0,
        )
        res = (book or {}).get("result") or {}
        bids = sum(float(x[1]) for x in (res.get("b") or []) if len(x) >= 2)
        asks = sum(float(x[1]) for x in (res.get("a") or []) if len(x) >= 2)
        denom = bids + asks
        imbalance = ((bids - asks) / denom) if denom > 0 else 0.0

        ticker = _http_get_json(
            f"https://api.bybit.com/v5/market/tickers?category=linear&symbol={quote(sym)}",
            timeout=5.0,
        )
        t_list = (((ticker or {}).get("result") or {}).get("list")) or []
        t0 = t_list[0] if t_list else {}

        return {
            "price": float(t0.get("lastPrice") or 0.0),
            "change_24h": float(t0.get("price24hPcnt") or 0.0) * 100.0,
            "volume_24h": float(t0.get("turnover24h") or 0.0),
            "funding_rate": float(t0.get("fundingRate") or 0.0),
            "open_interest": float(t0.get("openInterestValue") or 0.0),
            "bid_ask_imbalance": round(imbalance, 4),
        }

    return await loop.run_in_executor(None, _load)


async def fetch_macro_context() -> Dict[str, Any]:
    loop = asyncio.get_running_loop()

    def _load() -> Dict[str, Any]:
        fng_val: Optional[int] = None
        fng_data = _http_get_json("https://api.alternative.me/fng/?limit=1", timeout=4.0)
        rows = (fng_data or {}).get("data") or []
        if rows:
            try:
                fng_val = int(rows[0].get("value"))
            except Exception:
                fng_val = None

        headlines: List[str] = []
        feeds = [
            "https://cointelegraph.com/rss",
            "https://www.coindesk.com/arc/outboundfeeds/rss/",
        ]
        for url in feeds:
            xml_text = _http_get_text(url, timeout=4.0)
            if not xml_text:
                continue
            try:
                root = ET.fromstring(xml_text)
                for item in root.findall(".//item")[:5]:
                    title = (item.findtext("title") or "").strip()
                    if title:
                        headlines.append(title)
            except Exception:
                continue

        macro_score = 0.0
        if fng_val is not None:
            if fng_val <= 25:
                macro_score += 0.35
            elif fng_val >= 75:
                macro_score -= 0.35

        return {
            "fear_greed": fng_val,
            "headlines": headlines[:8],
            "macro_score": macro_score,
            "fetched_at": time.time(),
        }

    return await loop.run_in_executor(None, _load)
