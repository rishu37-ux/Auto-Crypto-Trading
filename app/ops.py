"""Safety & ops agents - bot ke bahar ki duniya se milan aur bachav.

ReconcileBrain : DB ke open trades vs exchange ki asli positions / SL orders (start par + har N min).
                 Farq mila to alert; apne aap position nahi chhedta (galat auto-fix zyada khatarnak).
BackupAgent    : roz ek baar SQLite memory ka backup (data/backups), purane N din rakhta hai.
                 Shark API secret wali file (broker_config.json) backup me NAHI jaati.
Heartbeat      : har N sec healthchecks.io / Uptime Kuma ko "main zinda hoon" ping. Ping band = bot ya
                 VPS mar gaya -> wo service aapko email / Telegram / call karegi (bot khud nahi kar sakta).
"""
import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from pathlib import Path

import httpx

log = logging.getLogger("ops")
BACKUP_RE = re.compile(r"^brain_memory-\d{4}-\d{2}-\d{2}(-\d{6})?\.db$")


def engine_alive(engine) -> tuple[bool, str]:
    task = getattr(engine, "_task", None)
    if task is None or task.done():
        return False, "engine loop band"
    last = getattr(engine, "last_tick", None)
    limit = max(30.0, engine.poll * 10)
    if last is None:
        return True, "start ho raha hai"
    age = time.time() - last
    if age > limit:
        return False, f"aakhri tick {age:.0f}s pehle (atka hua)"
    return True, f"aakhri tick {age:.1f}s pehle"


class ReconcileBrain:
    def __init__(self, engine, notifier=None):
        self.engine = engine
        self.notifier = notifier

    def expected(self) -> dict[str, float]:
        """DB ke hisaab se har symbol ki net position (+long / -short)."""
        m = self.engine.m
        since = getattr(self.engine.broker, "started_at", 0) if self.engine.broker.name == "paper" else 0
        out: dict[str, float] = {}
        for p in m.active_plans():
            t = m.open_trade_for(p["id"])
            if not t or (t.get("entry_time") or 0) < since:  # paper: restart se pehle ke trade nakli exchange par nahi
                continue
            q = t["qty_open"] if t.get("qty_open") is not None else p["quantity"]
            out[p["symbol"]] = round(out.get(p["symbol"], 0) + (q if p["side"] == "BUY" else -q), 10)
        return {k: v for k, v in out.items() if abs(v) > 1e-12}

    async def run(self, fix_stops: bool = True) -> dict:
        e = self.engine
        res = {"ts": time.time(), "broker": e.broker.name, "status": "ok", "issues": [], "checked": []}
        async with e._lock:
            exp = self.expected()
            res["expected"] = exp
            # 1) positions
            try:
                actual = await e.broker.positions()
                res["actual"] = actual
                for sym in sorted(set(exp) | set(actual)):
                    a, b = exp.get(sym, 0.0), actual.get(sym, 0.0)
                    tol = max(e.prec.rules(sym).qty_step or 0, 1e-9 * max(abs(a), abs(b), 1))
                    res["checked"].append(sym)
                    if abs(a - b) > tol:
                        res["issues"].append({"type": "position", "symbol": sym, "bot": a, "exchange": b,
                                              "text": f"{sym}: bot ke hisaab se {a:+g}, exchange par {b:+g}"})
            except NotImplementedError as ex:
                res["positions"] = f"check nahi hua: {ex}"
            except Exception as ex:
                res["status"] = "error"
                res["positions"] = f"exchange se positions nahi aayi: {str(ex)[:200]}"
            # 2) har open trade ka exchange SL order abhi bhi zinda hai?
            for p in e.m.active_plans():
                t = e.m.open_trade_for(p["id"])
                if not t or not t.get("sl_order_id"):
                    continue
                try:
                    st = await e.broker.order_status(p["symbol"], t["sl_order_id"])
                except Exception as ex:
                    res["issues"].append({"type": "sl_unknown", "plan_id": p["id"],
                                          "text": f"Plan #{p['id']} SL order status nahi mila: {str(ex)[:120]}"})
                    continue
                if st.status == "CANCELLED":
                    issue = {"type": "sl_missing", "plan_id": p["id"],
                             "text": f"Plan #{p['id']}: exchange par SL order {t['sl_order_id']} cancel ho chuka hai"}
                    e.m.update_trade(t["id"], sl_order_id=None)
                    if fix_stops:
                        try:
                            oid = await e._sl_order(p, t["qty_open"], t["current_sl"], t["id"])
                            e.m.update_trade(t["id"], sl_order_id=oid)
                            issue["text"] += f" -> naya SL {oid} @ {t['current_sl']} laga diya"
                        except Exception as ex:
                            issue["text"] += f" -> naya SL nahi laga ({str(ex)[:100]}), bot khud monitor karega"
                    res["issues"].append(issue)
        if res["issues"]:
            res["status"] = "mismatch"
        e.m.kv_set("reconcile_last", json.dumps(res))
        sig = json.dumps([i["text"] for i in res["issues"]])
        if res["issues"] and e.m.kv_get("reconcile_alerted") != sig:  # same farq par baar baar alert nahi
            e.m.kv_set("reconcile_alerted", sig)
            text = "; ".join(i["text"] for i in res["issues"])[:900]
            e.m.remember("ReconcileBrain", "Exchange se milan: FARQ mila", text)
            if self.notifier:
                await self.notifier.send("🧮 Reconcile: bot aur exchange me farq!\n" + text
                                         + "\nExchange app khol kar check karo (bot ne position nahi chhedi).")
        elif not res["issues"]:
            if e.m.kv_get("reconcile_alerted"):
                e.m.remember("ReconcileBrain", "Exchange se milan", "Ab sab mel kha raha hai")
            e.m.kv_set("reconcile_alerted", None)
        return res

    def last(self) -> dict | None:
        raw = self.engine.m.kv_get("reconcile_last")
        return json.loads(raw) if raw else None


class BackupAgent:
    def __init__(self, memory, settings: dict, directory: str | None = None):
        self.m = memory
        self.settings = settings
        base = os.path.dirname(memory.path) if memory.path != ":memory:" else "data"
        self.dir = Path(directory or os.getenv("BACKUP_DIR") or os.path.join(base or ".", "backups"))

    def keep(self) -> int:
        try:
            return max(1, int(float(self.settings.get("backup_keep") or 14)))
        except ValueError:
            return 14

    def list(self) -> list[dict]:
        if not self.dir.exists():
            return []
        out = []
        for f in sorted(self.dir.iterdir(), reverse=True):
            if BACKUP_RE.match(f.name):
                st = f.stat()
                out.append({"name": f.name, "bytes": st.st_size, "ts": st.st_mtime})
        return out

    def path_for(self, name: str) -> Path:
        if not BACKUP_RE.match(name or ""):
            raise ValueError("Galat backup naam")
        p = self.dir / name
        if not p.exists():
            raise FileNotFoundError(name)
        return p

    def run(self, manual: bool = False) -> dict:
        if self.m.path == ":memory:":
            raise RuntimeError("In-memory database ka backup nahi hota")
        self.dir.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 5.5 * 3600))
        name = f"brain_memory-{day}" + (time.strftime("-%H%M%S", time.gmtime(time.time() + 5.5 * 3600))
                                        if manual else "") + ".db"
        dest = self.dir / name
        tmp = dest.with_suffix(".tmp")
        with self.m._lock:  # chalte system me bhi pakka (consistent) copy: SQLite online backup API
            dst = sqlite3.connect(tmp)
            try:
                self.m._db.backup(dst)
            finally:
                dst.close()
        os.replace(tmp, dest)
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
        ok = sqlite3.connect(dest).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        removed = self.prune()
        self.m.kv_set("last_backup", json.dumps({"name": name, "ts": time.time(), "ok": ok}))
        self.m.remember("BackupAgent", "Database backup" + (" (manual)" if manual else ""),
                        f"{name} ({dest.stat().st_size // 1024} KB), integrity {'OK' if ok else 'FAIL'}"
                        + (f", {removed} purane hataye" if removed else ""))
        return {"name": name, "ok": ok, "bytes": dest.stat().st_size, "removed": removed}

    def prune(self) -> int:
        files = self.list()
        removed = 0
        for f in files[self.keep():]:
            try:
                (self.dir / f["name"]).unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def last(self) -> dict | None:
        raw = self.m.kv_get("last_backup")
        return json.loads(raw) if raw else None

    def due(self) -> bool:
        if self.m.path == ":memory:":
            return False
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 5.5 * 3600))
        return not any(f["name"].startswith(f"brain_memory-{day}") for f in self.list())


class Heartbeat:
    def __init__(self, engine, settings: dict, transport: httpx.AsyncBaseTransport | None = None):
        self.engine = engine
        self.settings = settings
        self.transport = transport
        self.last_ok: float | None = None
        self.last_error: str | None = None
        self.last_try: float | None = None
        self.sent = 0

    @property
    def url(self) -> str:
        return (self.settings.get("heartbeat_url") or "").strip()

    def interval(self) -> float:
        try:
            return max(10.0, float(self.settings.get("heartbeat_sec") or 60))
        except ValueError:
            return 60.0

    async def ping(self) -> bool:
        """Engine theek ho tabhi ping. Engine atka = ping nahi = bahar ki service alert karegi."""
        if not self.url:
            return False
        self.last_try = time.time()
        alive, why = engine_alive(self.engine)
        url = self.url if alive else self.url.rstrip("/") + "/fail"  # healthchecks.io: /fail = turant alert
        try:
            async with httpx.AsyncClient(timeout=10, transport=self.transport) as c:
                r = await c.get(url, params=None if alive else {"msg": why[:80]})
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}")
            if alive:
                self.last_ok, self.last_error = time.time(), None
                self.sent += 1
            else:
                self.last_error = f"Engine theek nahi ({why}): fail signal bheja"
            return alive
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {str(e)[:150]}"
            return False

    def status(self) -> dict:
        return {"enabled": bool(self.url), "interval": self.interval(), "last_ok": self.last_ok,
                "last_try": self.last_try, "last_error": self.last_error, "sent": self.sent}


class OpsAgent:
    """Ek chhota background loop: heartbeat, reconcile, daily backup."""

    def __init__(self, engine, settings: dict, notifier=None, backup_dir: str | None = None):
        self.engine = engine
        self.settings = settings
        self.reconciler = ReconcileBrain(engine, notifier)
        self.backup = BackupAgent(engine.m, settings, backup_dir)
        self.heartbeat = Heartbeat(engine, settings)
        self._task: asyncio.Task | None = None
        self._next_hb = 0.0
        self._next_rec = 0.0
        self.step = 5.0

    def reconcile_every(self) -> float:
        try:
            return float(self.settings.get("reconcile_min") or 0) * 60
        except ValueError:
            return 300.0

    async def once(self) -> None:
        now = time.time()
        if self.heartbeat.url and now >= self._next_hb:
            self._next_hb = now + self.heartbeat.interval()
            await self.heartbeat.ping()
        every = self.reconcile_every()
        if every and now >= self._next_rec:
            self._next_rec = now + every
            try:
                await self.reconciler.run()
            except Exception as e:
                log.exception("reconcile failed")
                self.engine.m.remember("ReconcileBrain", "Reconcile error", str(e)[:300])
        try:
            if self.backup.due():
                await asyncio.to_thread(self.backup.run)
        except Exception as e:
            log.exception("backup failed")
            self.engine.m.remember("BackupAgent", "Backup error", str(e)[:300])

    async def _run(self):
        await asyncio.sleep(1)  # engine pehle start ho jaye
        while True:
            try:
                await self.once()
            except Exception:
                log.exception("ops loop")
            await asyncio.sleep(self.step)

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None
