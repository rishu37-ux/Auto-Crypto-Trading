"""Main Brain Memory.

Ek central SQLite memory jisse har agent (brain) padhta aur likhta hai.
Plans, trades aur har step ka "thought/decision" yahin save hota hai,
isliye server restart ke baad bhi system wahi se continue karta hai.
"""
import json
import os
import sqlite3
import threading
import time
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    entry REAL NOT NULL,
    stoploss REAL NOT NULL,
    target REAL NOT NULL,
    quantity REAL NOT NULL,
    max_trades INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL,              -- ARMED | IN_TRADE | CLOSED | CANCELLED
    trigger_dir TEXT,                  -- UP (ltp >= entry) | DOWN (ltp <= entry)
    trades_done INTEGER NOT NULL DEFAULT 0,
    close_reason TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    trade_no INTEGER NOT NULL,
    entry_order_id TEXT,
    entry_fill REAL,
    entry_time REAL,
    exit_order_id TEXT,
    exit_fill REAL,
    exit_time REAL,
    outcome TEXT,                      -- OPEN | TARGET | STOPLOSS | CANCELLED
    pnl REAL
);
CREATE TABLE IF NOT EXISTS brain_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    plan_id INTEGER,
    agent TEXT NOT NULL,
    thought TEXT NOT NULL,
    decision TEXT NOT NULL,
    data TEXT
);
"""


class BrainMemory:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    # ---------- low level ----------
    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, params)
            self._db.commit()
            return cur

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> Optional[dict]:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    # ---------- brain log ----------
    def remember(self, agent: str, thought: str, decision: str,
                 plan_id: Optional[int] = None, data: Any = None) -> None:
        self._exec(
            "INSERT INTO brain_log (ts, plan_id, agent, thought, decision, data) VALUES (?,?,?,?,?,?)",
            (time.time(), plan_id, agent, thought, decision,
             json.dumps(data) if data is not None else None),
        )

    def recall(self, plan_id: Optional[int] = None, limit: int = 200) -> list[dict]:
        if plan_id is None:
            return self._all("SELECT * FROM brain_log ORDER BY id DESC LIMIT ?", (limit,))
        return self._all("SELECT * FROM brain_log WHERE plan_id=? ORDER BY id DESC LIMIT ?",
                         (plan_id, limit))

    # ---------- plans ----------
    def create_plan(self, symbol, side, entry, stoploss, target, quantity, max_trades) -> int:
        now = time.time()
        cur = self._exec(
            """INSERT INTO plans (symbol, side, entry, stoploss, target, quantity, max_trades,
                                  status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?, 'ARMED', ?, ?)""",
            (symbol, side, entry, stoploss, target, quantity, max_trades, now, now),
        )
        return cur.lastrowid

    def update_plan(self, plan_id: int, **fields) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE plans SET {cols} WHERE id=?", (*fields.values(), plan_id))

    def get_plan(self, plan_id: int) -> Optional[dict]:
        return self._one("SELECT * FROM plans WHERE id=?", (plan_id,))

    def active_plans(self) -> list[dict]:
        return self._all("SELECT * FROM plans WHERE status IN ('ARMED','IN_TRADE') ORDER BY id")

    def all_plans(self, limit: int = 50) -> list[dict]:
        return self._all("SELECT * FROM plans ORDER BY id DESC LIMIT ?", (limit,))

    # ---------- trades ----------
    def open_trade(self, plan_id, trade_no, order_id, fill) -> int:
        cur = self._exec(
            """INSERT INTO trades (plan_id, trade_no, entry_order_id, entry_fill, entry_time, outcome)
               VALUES (?,?,?,?,?, 'OPEN')""",
            (plan_id, trade_no, order_id, fill, time.time()),
        )
        return cur.lastrowid

    def close_trade(self, trade_id, order_id, fill, outcome, pnl) -> None:
        self._exec(
            "UPDATE trades SET exit_order_id=?, exit_fill=?, exit_time=?, outcome=?, pnl=? WHERE id=?",
            (order_id, fill, time.time(), outcome, pnl, trade_id),
        )

    def open_trade_for(self, plan_id: int) -> Optional[dict]:
        return self._one("SELECT * FROM trades WHERE plan_id=? AND outcome='OPEN'", (plan_id,))

    def trades_for(self, plan_id: int) -> list[dict]:
        return self._all("SELECT * FROM trades WHERE plan_id=? ORDER BY trade_no", (plan_id,))

    def stoploss_count(self, plan_id: int) -> int:
        r = self._one("SELECT COUNT(*) AS c FROM trades WHERE plan_id=? AND outcome='STOPLOSS'",
                      (plan_id,))
        return r["c"] if r else 0
