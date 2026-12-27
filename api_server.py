from pathlib import Path
import sqlite3
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DB_PATH = Path("signals.db")
WEB_DIR = Path("webapp")

app = FastAPI(title="TRADE-BOT Mini App API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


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


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")
