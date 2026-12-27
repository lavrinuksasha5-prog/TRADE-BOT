import os
from pathlib import Path
import sqlite3
from typing import Dict
import aiohttp
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from journal import SignalJournal
from risk_layers import RiskEngine
from scanner_20 import dispatch_best_signal, scan_best_setup

DB_PATH = Path(os.getenv("DB_PATH", "signals.db"))
WEB_DIR = Path("webapp")
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]

app = FastAPI(title="TRADE-BOT Mini App API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

journal = SignalJournal(str(DB_PATH))
risk = RiskEngine()
prev_oi: Dict[str, float] = {}


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.get("/api/health")
def health():
    return {"ok": True, "db_path": str(DB_PATH), "db_exists": DB_PATH.exists()}


@app.get("/api/summary")
def summary():
    if not DB_PATH.exists():
        return {"sent": 0, "rejected": 0, "avg_confidence": 0, "avg_rr": 0, "veto_breakdown": []}
    with _conn() as conn:
        sent = conn.execute("SELECT COUNT(*) FROM events WHERE status='SENT'").fetchone()[0]
        rejected = conn.execute("SELECT COUNT(*) FROM events WHERE status='REJECTED'").fetchone()[0]
        avg_conf = conn.execute(
            "SELECT COALESCE(AVG(confidence), 0) FROM events WHERE status='SENT'"
        ).fetchone()[0]
        avg_rr = conn.execute(
            "SELECT COALESCE(AVG(rr_net), 0) FROM events WHERE status='SENT'"
        ).fetchone()[0]
        vetos = conn.execute(
            """
            SELECT reason_code, COUNT(*) as cnt
            FROM events
            WHERE status='REJECTED'
            GROUP BY reason_code
            ORDER BY cnt DESC
            LIMIT 6
            """
        ).fetchall()
    return {
        "sent": sent,
        "rejected": rejected,
        "avg_confidence": round(float(avg_conf), 1),
        "avg_rr": round(float(avg_rr), 2),
        "veto_breakdown": [{"reason": r["reason_code"], "count": r["cnt"]} for r in vetos],
    }


@app.get("/api/events")
def events(status: str = Query("ALL"), limit: int = Query(30, ge=1, le=100)):
    if not DB_PATH.exists():
        return []
    sql = "SELECT id, ts, symbol, side, status, confidence, reason_code, entry_type, rr_net FROM events"
    params = []
    if status in ("SENT", "REJECTED"):
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with _conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/scan")
async def api_scan(send_tg: bool = True, ignore_cooldown: bool = False):
    async with aiohttp.ClientSession() as session:
        best = await scan_best_setup(
            session=session,
            symbols=SYMBOLS,
            journal=journal,
            risk=risk,
            prev_oi=prev_oi,
            ignore_cooldown=ignore_cooldown,
        )
        if not best:
            return {"found": False, "message": "Подходящего сетапа нет (отсеяно вето/порогом)"}

        sent_to_tg = False
        bot_token = os.getenv("BOT_TOKEN")
        chat_id = os.getenv("CHAT_ID")
        if send_tg and bot_token and chat_id:
            await dispatch_best_signal(session, bot_token, chat_id, best)
            sent_to_tg = True

        return {
            "found": True,
            "sent_to_tg": sent_to_tg,
            "symbol": best["symbol"],
            "side": best["side"],
            "confidence": best["confidence"],
            "session": best["session"],
            "entry_type": best["ev"]["entry_type"],
            "layers_passed": best["ev"]["layers_passed"],
            "layers_total": best["ev"]["layers_total"],
            "rr_net": best["ev"]["rr_net"],
            "sl": best["setup"]["sl"],
            "tps": best["setup"]["tps"],
            "explanation": best["explanation"],
        }


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")
