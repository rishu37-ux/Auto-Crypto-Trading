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
    status TEXT NOT NULL,              -- ARMED | IN_TRADE | CLOSED | CANCELLED | EXPIRED
    trigger_dir TEXT,                  -- UP (ltp >= entry) | DOWN (ltp <= entry)
    trades_done INTEGER NOT NULL DEFAULT 0,
    close_reason TEXT,
    expires_at REAL,                   -- entry is time tak trigger na ho to plan EXPIRED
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
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT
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


PLAN_EXTRA = {
    "expires_at": "REAL",
    "breakeven_r": "REAL",   # price itne R favour me jaye to SL entry par
    "trail_r": "REAL",       # trailing SL: best price se itne R peeche
    "tp1": "REAL",           # partial booking level
    "tp1_pct": "REAL",       # TP1 par kitna % quantity book
    "context": "TEXT",       # plan ke waqt market ki halat (learning ke liye)
    "order_type": "TEXT",    # is plan ka entry order type (khaali = settings wala)
    "entry_order_id": "TEXT",     # exchange par pada entry order (limit / stop)
    "entry_order_kind": "TEXT",   # T:LIMIT (trigger ke baad) | R:LIMIT | R:STOP_MARKET | R:STOP_LIMIT (pehle se rakha)
    "entry_order_at": "REAL",
    "entry_order_price": "REAL",
    "exec_fallback": "INTEGER",   # 1 = exchange order fail hua, ab bot trigger se
}
TRADE_EXTRA = {
    "qty": "REAL",
    "qty_open": "REAL",
    "current_sl": "REAL",
    "best_price": "REAL",
    "tp1_done": "INTEGER DEFAULT 0",
    "realized_pnl": "REAL DEFAULT 0",
    "sl_order_id": "TEXT",   # broker par rakha protective stop order
    "tp_order_id": "TEXT",   # broker par rakha target order
    "tp1_order_id": "TEXT",
}


class BrainMemory:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.executescript(SCHEMA)
            # purane database ke liye migration (naye columns)
            self._ensure_columns("plans", PLAN_EXTRA)
            self._ensure_columns("trades", TRADE_EXTRA)
            self._db.commit()

    def _ensure_columns(self, table: str, cols: dict) -> None:
        have = {r[1] for r in self._db.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols.items():
            if name not in have:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")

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
    def create_plan(self, symbol, side, entry, stoploss, target, quantity, max_trades,
                    expires_at: Optional[float] = None) -> int:
        now = time.time()
        cur = self._exec(
            """INSERT INTO plans (symbol, side, entry, stoploss, target, quantity, max_trades,
                                  status, expires_at, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?, 'ARMED', ?, ?, ?)""",
            (symbol, side, entry, stoploss, target, quantity, max_trades, expires_at, now, now),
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
    def open_trade(self, plan_id, trade_no, order_id, fill, qty=None, sl=None) -> int:
        cur = self._exec(
            """INSERT INTO trades (plan_id, trade_no, entry_order_id, entry_fill, entry_time, outcome,
                                   qty, qty_open, current_sl, best_price, tp1_done, realized_pnl)
               VALUES (?,?,?,?,?, 'OPEN', ?,?,?,?, 0, 0)""",
            (plan_id, trade_no, order_id, fill, time.time(), qty, qty, sl, fill),
        )
        return cur.lastrowid

    def get_trade(self, trade_id: int) -> Optional[dict]:
        return self._one("SELECT * FROM trades WHERE id=?", (trade_id,))

    def update_trade(self, trade_id: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE trades SET {cols} WHERE id=?", (*fields.values(), trade_id))

    # ---------- key/value (risk locks etc.) ----------
    def kv_get(self, k: str, default=None):
        r = self._one("SELECT v FROM kv WHERE k=?", (k,))
        return json.loads(r["v"]) if r else default

    def kv_set(self, k: str, v) -> None:
        self._exec("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                   (k, json.dumps(v)))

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

    # ---------- analytics ----------
    def stats(self) -> dict:
        rows = self._all("""SELECT t.*, p.symbol, p.side FROM trades t JOIN plans p ON p.id = t.plan_id
                            WHERE t.outcome != 'OPEN' ORDER BY t.exit_time""")
        wins = [r for r in rows if (r["pnl"] or 0) > 0]
        losses = [r for r in rows if (r["pnl"] or 0) < 0]
        total = sum(r["pnl"] or 0 for r in rows)
        daily: dict[str, float] = {}
        by_symbol: dict[str, dict] = {}
        equity, peak, max_dd, curve = 0.0, 0.0, 0.0, []
        for r in rows:
            day = time.strftime("%Y-%m-%d", time.localtime(r["exit_time"] or 0))
            daily[day] = daily.get(day, 0.0) + (r["pnl"] or 0)
            s = by_symbol.setdefault(r["symbol"], {"trades": 0, "wins": 0, "pnl": 0.0})
            s["trades"] += 1
            s["wins"] += (r["pnl"] or 0) > 0
            s["pnl"] += r["pnl"] or 0
            equity += r["pnl"] or 0
            peak = max(peak, equity)
            max_dd = max(max_dd, peak - equity)
            curve.append({"t": r["exit_time"], "equity": equity})
        plans = self._all("SELECT status, COUNT(*) c FROM plans GROUP BY status")
        decided = len(wins) + len(losses)
        return {
            "closed_trades": len(rows),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(100 * len(wins) / decided, 1) if decided else None,
            "total_pnl": total,
            "avg_win": sum(r["pnl"] for r in wins) / len(wins) if wins else None,
            "avg_loss": sum(r["pnl"] for r in losses) / len(losses) if losses else None,
            "max_drawdown": max_dd,
            "daily_pnl": [{"day": d, "pnl": v} for d, v in sorted(daily.items())],
            "by_symbol": [{"symbol": k, **v} for k, v in sorted(by_symbol.items())],
            "equity_curve": curve,
            "plans_by_status": {r["status"]: r["c"] for r in plans},
        }

    def pnl_since(self, ts: float) -> float:
        """Closed trades ka PnL + open trades ka booked (partial) PnL."""
        closed = self._one("SELECT COALESCE(SUM(pnl),0) s FROM trades WHERE outcome != 'OPEN' AND exit_time >= ?", (ts,))
        partial = self._one("SELECT COALESCE(SUM(realized_pnl),0) s FROM trades WHERE outcome = 'OPEN'")
        return closed["s"] + partial["s"]

    def plans_since(self, ts: float) -> int:
        return self._one("SELECT COUNT(*) c FROM plans WHERE created_at >= ?", (ts,))["c"]

    def history(self, limit: int = 200) -> list[dict]:
        return self._all("""SELECT t.*, p.symbol, p.side, p.entry AS plan_entry, p.stoploss, p.target
                            FROM trades t JOIN plans p ON p.id = t.plan_id
                            ORDER BY t.id DESC LIMIT ?""", (limit,))
