from pathlib import Path
import sqlite3
import time


class SignalJournal:

    def __init__(self, db_path: str = "signals.db"):
        path = Path(db_path)
        if path.parent and str(path.parent) not in ("", "."):
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = str(path)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._init_db()

    def _init_db(self):
        cur = self.conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                status TEXT NOT NULL,
                confidence INTEGER NOT NULL,
                reason_code TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                rr_net REAL NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS cooldowns (
                key TEXT PRIMARY KEY,
                expires_at REAL NOT NULL
            )
        """)
        self.conn.commit()

    def in_cooldown(self, key: str) -> bool:
        now = time.time()
        cur = self.conn.cursor()
        row = cur.execute("SELECT expires_at FROM cooldowns WHERE key = ?", (key,)).fetchone()
        if not row:
            return False
        if now >= row[0]:
            cur.execute("DELETE FROM cooldowns WHERE key = ?", (key,))
            self.conn.commit()
            return False
        return True

    def set_cooldown(self, key: str, ttl_seconds: int):
        expires_at = time.time() + ttl_seconds
        self.conn.cursor().execute(
            """
            INSERT INTO cooldowns(key, expires_at) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET expires_at = excluded.expires_at
            """,
            (key, expires_at),
        )
        self.conn.commit()

    def log_event(
        self,
        symbol: str,
        side: str,
        status: str,
        confidence: int,
        reason_code: str,
        entry_type: str,
        rr_net: float,
    ):
        self.conn.cursor().execute(
            """
            INSERT INTO events(ts, symbol, side, status, confidence, reason_code, entry_type, rr_net)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (time.time(), symbol, side, status, confidence, reason_code, entry_type, rr_net),
        )
        self.conn.commit()
