import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List

from fastapi import BackgroundTasks, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from scanner_20 import dispatch_best_signal, scan_best_setup

BASE_DIR = Path(__file__).resolve().parent
WEBAPP_DIR = BASE_DIR / "webapp"
DB_PATH = Path(os.getenv("DB_PATH", "/app/signals.db"))
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHAT_ID = os.getenv("CHAT_ID", "") or os.getenv("TELEGRAM_CHAT_ID", "")

app = FastAPI(title="TRADE-BOT Radar API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if WEBAPP_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEBAPP_DIR)), name="static")

SCAN_STATE: Dict[str, Any] = {
    "running": False,
    "pct": 0,
    "message": "Ожидание запуска",
    "top_5": [],
    "updated_at": 0,
}

_EVENT_COLUMNS = {
    "ts": "REAL NOT NULL DEFAULT 0",
    "status": "TEXT NOT NULL DEFAULT ''",
    "symbol": "TEXT NOT NULL DEFAULT ''",
    "side": "TEXT NOT NULL DEFAULT ''",
    "confidence": "REAL NOT NULL DEFAULT 0",
    "rr": "REAL NOT NULL DEFAULT 0",
    "reason_code": "TEXT NOT NULL DEFAULT ''",
}


def _ensure_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT '',
                symbol TEXT NOT NULL DEFAULT '',
                side TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0,
                rr REAL NOT NULL DEFAULT 0,
                reason_code TEXT NOT NULL DEFAULT ''
            )
            """
        )
        existing = {row[1] for row in conn.execute("PRAGMA table_info(events)").fetchall()}
        for col, ddl in _EVENT_COLUMNS.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE events ADD COLUMN {col} {ddl}")
        conn.commit()


def _log_top_5(top_5: List[Dict[str, Any]]) -> None:
    _ensure_db()
    now = time.time()
    with sqlite3.connect(DB_PATH) as conn:
        for item in top_5:
            approved = bool(item.get("approved"))
            conn.execute(
                """
                INSERT INTO events (ts, status, symbol, side, confidence, rr, reason_code)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    "SENT" if approved else "REJECTED",
                    str(item.get("symbol") or ""),
                    str(item.get("side") or ""),
                    float(item.get("confidence") or 0),
                    float(item.get("rr_net") or 0),
                    str(item.get("reason_code") or ""),
                ),
            )
        conn.commit()


async def _run_scan_job(send_tg: bool = True) -> None:
    SCAN_STATE.update({
        "running": True,
        "pct": 5,
        "message": "Старт сканирования (до 120 пар)...",
        "updated_at": time.time(),
    })

    def on_progress(pct: int, msg: str) -> None:
        SCAN_STATE.update({"pct": pct, "message": msg, "updated_at": time.time()})

    try:
        best = await scan_best_setup(
            tf_base="1h",
            tf_htf="4h",
            progress_cb=on_progress,
            concurrency=8,
            market_limit=120,
            allow_candidate_fallback=True,
        )
        top_5 = (best or {}).get("top_5") or []
        if top_5:
            _log_top_5(top_5)

        if send_tg and best and BOT_TOKEN and CHAT_ID:
            await dispatch_best_signal(BOT_TOKEN, CHAT_ID, best)

        SCAN_STATE.update({
            "running": False,
            "pct": 100,
            "top_5": top_5,
            "message": (
                f"Лидер: {top_5[0]['symbol']} ({top_5[0]['confidence']}%)"
                if top_5
                else "Сетапов нет"
            ),
            "updated_at": time.time(),
        })
    except Exception as exc:
        SCAN_STATE.update({
            "running": False,
            "pct": 100,
            "message": f"Ошибка: {exc}",
            "updated_at": time.time(),
        })


@app.get("/")
async def index():
    html_path = WEBAPP_DIR / "index.html"
    if html_path.exists():
        return FileResponse(str(html_path))
    return JSONResponse({"ok": True, "service": "radar"})


@app.get("/api/health")
async def health():
    return {"ok": True, "running": SCAN_STATE["running"]}


@app.get("/api/summary")
async def summary():
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        sent = conn.execute("SELECT COUNT(*) FROM events WHERE status='SENT'").fetchone()[0]
        rejected = conn.execute("SELECT COUNT(*) FROM events WHERE status='REJECTED'").fetchone()[0]
        avg_conf = conn.execute("SELECT COALESCE(AVG(confidence), 0) FROM events").fetchone()[0]
        avg_rr = conn.execute("SELECT COALESCE(AVG(rr), 0) FROM events").fetchone()[0]
    return {
        "sent": sent,
        "rejected": rejected,
        "avg_confidence": round(float(avg_conf), 1),
        "avg_rr": round(float(avg_rr), 2),
    }


@app.get("/api/events")
async def events(status: str = Query("ALL"), limit: int = Query(30)):
    _ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        if status == "ALL":
            rows = conn.execute(
                "SELECT id, ts, status, symbol, side, confidence, rr, reason_code FROM events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, ts, status, symbol, side, confidence, rr, reason_code FROM events WHERE status=? ORDER BY id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
    return [
        {
            "id": r[0],
            "ts": r[1],
            "status": r[2],
            "symbol": r[3],
            "side": r[4],
            "confidence": r[5],
            "rr": r[6],
            "reason_code": r[7],
        }
        for r in rows
    ]


@app.post("/api/scan", status_code=202)
async def api_scan(background_tasks: BackgroundTasks, send_tg: bool = True):
    if SCAN_STATE["running"]:
        return {"started": False, "running": True, **SCAN_STATE}
    background_tasks.add_task(_run_scan_job, send_tg)
    return {"started": True, "running": True, **SCAN_STATE}


@app.get("/api/scan/status")
async def api_scan_status():
    return SCAN_STATE
