"""Agent network health: har brain / agent ka status aur unke beech ke har link ki jaanch.

Do tarah ki jaanch:
1. LIVE probes (asli system): engine loop chal raha hai?, broker price de raha hai?, memory likh/padh
   rahi hai?, price stream, Telegram, learning on/off, har agent aakhri baar kab active tha.
2. END-TO-END dry run: ek alag nakli (paper, in-memory) engine me poora cycle chalaya jata hai:
   plan -> entry -> exchange SL hit -> repeat -> entry #2 -> breakeven -> TP1 -> target -> journal.
   Har agent ka saboot (log / data) mila tabhi uska link "verified". Asli data / orders ko chhoota nahi.
"""
import asyncio
import json
import os
import tempfile
import time

import httpx

from .backtest import run_backtest
from .brains import ExitBrain, RepeatBrain
from .brokers.paper import PaperBroker
from .memory import BrainMemory

# id, label, layer (2D column), group, short role
NODES = [
    ("Dashboard", "Dashboard / API", 0, "io", "Aapke inputs aur screen"),
    ("TelegramAgent", "Telegram Agent", 0, "io", "Phone se commands"),
    ("InputBrain", "Input Brain", 1, "brain", "Symbol / entry / SL / target ki jaanch"),
    ("RiskBrain", "Risk Brain", 1, "brain", "Daily loss / plans limit"),
    ("CoachBrain", "Coach Brain", 1, "brain", "Purane sabak, rules"),
    ("PriceFeed", "Price Feed", 2, "infra", "LTP: WebSocket ya REST"),
    ("Engine", "Engine Loop", 2, "core", "24x7 dil ki dhadkan"),
    ("EntryBrain", "Entry Brain", 2, "brain", "Entry trigger hua?"),
    ("CooldownBrain", "Cooldown Brain", 2, "brain", "Entry se agli entry me min gap"),
    ("ExecutionBrain", "Execution Brain", 3, "brain", "Order type, fallback, slippage"),
    ("OrderAgent", "Order Agent", 3, "agent", "Broker par order"),
    ("ProtectionAgent", "Protection Agent", 3, "agent", "Exchange par SL / TP"),
    ("PrecisionBrain", "Precision Brain", 3, "brain", "Qty step / price tick / min qty"),
    ("GuardAgent", "Guard Agent", 3, "agent", "Client id: double order se bachav"),
    ("Broker", "Broker", 3, "infra", "Paper ya Shark Exchange (rate limit + retry)"),
    ("ExitBrain", "Exit Brain", 4, "brain", "SL / target hit?"),
    ("TrailBrain", "Trail Brain", 4, "brain", "Breakeven / trailing SL"),
    ("PartialBrain", "Partial Brain", 4, "brain", "TP1 partial booking"),
    ("RepeatBrain", "Repeat Brain", 4, "brain", "Repeat ya band (max 3)"),
    ("Notifier", "Notifier", 4, "infra", "Telegram alerts"),
    ("ReconcileBrain", "Reconcile Brain", 4, "brain", "Bot vs exchange positions milan"),
    ("Heartbeat", "Heartbeat", 4, "infra", "Bahar ki service ko 'zinda hoon' ping"),
    ("JournalBrain", "Journal Brain", 5, "brain", "Har trade ka hisaab"),
    ("LearningBrain", "Learning Brain", 5, "brain", "Galti / achhe pattern"),
    ("ReviewBrain", "Review Brain", 5, "brain", "Roz 5:30 review"),
    ("AnalysisBrain", "Analysis Brain", 5, "brain", "Daily candle suggestion"),
    ("BacktestBrain", "Backtest Brain", 5, "brain", "Purane data par test"),
    ("TunerBrain", "Tuner Brain", 5, "brain", "Walk-forward setting"),
    ("BackupAgent", "Backup Agent", 5, "agent", "Roz database ka backup"),
    ("Memory", "Main Brain Memory", 6, "core", "Sab ki saajha yaad (SQLite)"),
]
EDGES = [
    ("Dashboard", "InputBrain", "naya plan"), ("TelegramAgent", "InputBrain", "/arm"),
    ("InputBrain", "RiskBrain", "jaancha plan"), ("RiskBrain", "CoachBrain", "limit ok"),
    ("CoachBrain", "Engine", "armed plan"), ("PriceFeed", "Engine", "LTP"),
    ("Engine", "EntryBrain", "tick"), ("EntryBrain", "ExecutionBrain", "trigger"),
    ("ExecutionBrain", "OrderAgent", "order type"), ("OrderAgent", "Broker", "order"),
    ("Broker", "PriceFeed", "price"), ("OrderAgent", "ProtectionAgent", "entry fill"),
    ("ProtectionAgent", "Broker", "SL / TP orders"), ("Engine", "ExitBrain", "tick"),
    ("ExitBrain", "OrderAgent", "exit"), ("TrailBrain", "ProtectionAgent", "SL khiskao"),
    ("PartialBrain", "OrderAgent", "TP1"), ("Engine", "TrailBrain", "best price"),
    ("Engine", "PartialBrain", "TP1 check"), ("ExitBrain", "RepeatBrain", "outcome"),
    ("ProtectionAgent", "RepeatBrain", "exchange fill"), ("RepeatBrain", "EntryBrain", "re-arm"),
    ("RepeatBrain", "JournalBrain", "band trade"), ("JournalBrain", "LearningBrain", "journal"),
    ("LearningBrain", "CoachBrain", "sabak / rules"), ("JournalBrain", "ReviewBrain", "kal ke trades"),
    ("BacktestBrain", "TunerBrain", "backtest"), ("TunerBrain", "AnalysisBrain", "R:R / ATR"),
    ("AnalysisBrain", "Dashboard", "suggestion"), ("RepeatBrain", "Notifier", "alert"),
    ("ReviewBrain", "Notifier", "daily review"), ("Notifier", "TelegramAgent", "message"),
    ("Engine", "Memory", "state"), ("JournalBrain", "Memory", "journal"),
    ("OrderAgent", "PrecisionBrain", "qty / price"), ("PrecisionBrain", "GuardAgent", "rounded order"),
    ("GuardAgent", "Broker", "client id order"), ("ReconcileBrain", "Broker", "positions milan"),
    ("ReconcileBrain", "Notifier", "farq alert"), ("Engine", "Heartbeat", "zinda hoon"),
    ("BackupAgent", "Memory", "daily copy"),
    ("RepeatBrain", "CooldownBrain", "re-arm"), ("CooldownBrain", "EntryBrain", "gap khatam"),
]
# brain_log me agent ka naam (live activity ke liye)
LOG_NAME = {"ExecutionBrain": "ExecutionAgent", "Memory": None, "Dashboard": "AuditLog", "PriceFeed": None,
            "Broker": None, "Notifier": None, "Heartbeat": None}
RANK = {"ok": 0, "idle": 1, "warn": 2, "down": 3}


class _Collect:
    def __init__(self):
        self.sent: list[str] = []

    async def send(self, text: str, raise_errors: bool = False) -> bool:
        self.sent.append(text)
        return True


async def end_to_end() -> dict:
    """Nakli paper engine me poora cycle. Return: {node: (ok, detail)}, outcomes, ms."""
    from .engine import Engine  # circular import se bachao
    from .learning import LearningSystem

    t0 = time.perf_counter()
    mem = BrainMemory(":memory:")
    broker = PaperBroker({"E2ETEST": 98.0}, protective=True)
    note = _Collect()
    settings = {"entry_order_type": "auto", "limit_wait_sec": "0", "tp_exit_type": "limit",
                "learn_from": "all", "learn_min_samples": "5",
                "symbol_rules": json.dumps({"E2ETEST": {"qty_step": 0.001, "price_tick": 0.01, "min_qty": 0.001}})}
    eng = Engine(mem, broker, 0, note, settings=settings)
    eng.learner = LearningSystem(mem, settings)
    ev: dict[str, tuple[bool, str]] = {}
    outcomes: list[str] = []
    try:
        plan = await eng.create_plan("E2ETEST", "BUY", 100, 95, 110, 1.0004, max_trades=3,
                                     breakeven_r=0.5, tp1=105, tp1_pct=50)
        ev["CoachBrain"] = (plan.get("coach") is not None, "plan se pehle coach ne raay di")
        ev["RiskBrain"] = ("today_pnl" in eng.risk_status(), "risk status bana")
        for p in (98, 100, 94, 99, 100, 103, 105, 110):
            broker.set_price("E2ETEST", p)
            await eng.tick()
        outcomes = [t["outcome"] for t in mem.trades_for(plan["id"])]
        final = mem.get_plan(plan["id"])["status"]
        final_qty = mem.get_plan(plan["id"])["quantity"]
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "evidence": ev, "outcomes": outcomes,
                "ms": round((time.perf_counter() - t0) * 1000, 1)}
    agents = {r["agent"] for r in mem.recall(limit=500)}
    for name in ("InputBrain", "EntryBrain", "OrderAgent", "ProtectionAgent", "TrailBrain", "PartialBrain",
                 "RepeatBrain", "JournalBrain"):
        ev[name] = (name in agents, "kaam ka log mila" if name in agents else "dry run me active nahi hua")
    ex = eng.execb.stats()
    ev["ExecutionBrain"] = (bool(ex), f"{sum(r['n'] for r in ex)} orders ka hisaab")
    d = ExitBrain(BrainMemory(":memory:")).think({"id": 0, "side": "BUY", "target": 110, "stoploss": 95,
                                                   "trades_done": 1}, 110.5)
    ev["ExitBrain"] = (d.action == "TARGET", f"sample LTP 110.5 -> {d.action}")
    r = RepeatBrain(BrainMemory(":memory:")).think({"id": 0, "trades_done": 1, "max_trades": 3}, "STOPLOSS")
    ev["RepeatBrain"] = (ev["RepeatBrain"][0] and r.action == "REPEAT", ev["RepeatBrain"][1] + f"; rule #1 SL -> {r.action}")
    try:
        eng.learner.learn()
        ev["LearningBrain"] = (True, f"journal {len(eng.learner.journal())} trades padha")
        rv = eng.learner.daily_review(eng.day_start())
        ev["ReviewBrain"] = (rv is not None, "review bana" if rv else "review nahi bana")
    except Exception as e:
        ev["LearningBrain"] = (False, str(e))
    ev["PrecisionBrain"] = (final_qty == 1.0, f"qty 1.0004 -> {final_qty:g} (step 0.001)")
    try:
        ev.update(await _safety_e2e())
    except Exception as e:
        for k in ("GuardAgent", "ReconcileBrain", "BackupAgent", "Heartbeat"):
            ev.setdefault(k, (False, f"{type(e).__name__}: {e}"))
    ev["Notifier"] = (len(note.sent) >= 5, f"{len(note.sent)} alerts bane")
    ev["Broker"] = (len(broker.orders) >= 4, f"{len(broker.orders)} paper orders bhare")
    ev["Engine"] = (final == "CLOSED", f"plan {final}")
    ev["Memory"] = (len(agents) >= 6, f"{len(mem.recall(limit=500))} log entries, {len(agents)} agents")
    expected = outcomes == ["STOPLOSS", "TARGET"] and final == "CLOSED"
    return {"ok": expected and all(v[0] for v in ev.values()), "evidence": ev, "outcomes": outcomes,
            "ms": round((time.perf_counter() - t0) * 1000, 1), "error": None if expected else
            f"Ummeed STOPLOSS -> TARGET, mila {outcomes} ({final})"}


async def _safety_e2e() -> dict:
    """Duplicate guard, reconcile, backup, heartbeat - alag nakli setup me."""
    from .engine import Engine
    from .ops import BackupAgent, Heartbeat, ReconcileBrain

    ev = {}
    mem = BrainMemory(":memory:")
    b = PaperBroker({"E2EG": 98.0})
    eng = Engine(mem, b, 0, _Collect(), settings={"entry_order_type": "market", "guard_wait_sec": "30",
                                                  "reentry_gap_min": "7"})
    plan = await eng.create_plan("E2EG", "BUY", 100, 95, 110, 1)
    b.set_price("E2EG", 100)
    b.fail_next = "lost"                     # order laga par jawab kho gaya (timeout)
    await eng.tick()                         # OrderUnknown: dobara nahi bheja
    await eng.tick()                         # GuardAgent ne client id se dhoondh liya
    n = sum(1 for o in b.orders if o["symbol"] == "E2EG")
    st = mem.get_plan(plan["id"])["status"]
    ev["GuardAgent"] = (n == 1 and st == "IN_TRADE", f"timeout ke baad {n} order (1 chahiye), plan {st}")
    b.set_price("E2EG", 94); await eng.tick()        # trade #1 SL
    b.set_price("E2EG", 100); await eng.tick()       # turant dobara trigger: par 7 min gap
    tn = len(mem.trades_for(plan["id"]))
    ev["CooldownBrain"] = (tn == 1 and eng._cooldown_left(mem.get_plan(plan["id"])) > 0,
                           f"SL ke turant baad trigger: {tn} trade (1 chahiye), entry-to-entry 7 min gap")
    rec = ReconcileBrain(eng)
    r1 = await rec.run()
    b.orders.append({"id": "X", "symbol": "E2EG", "side": "BUY", "qty": 2, "price": 100})  # bahar ka trade
    r2 = await rec.run()
    ev["ReconcileBrain"] = (r1["status"] == "ok" and r2["status"] == "mismatch",
                            f"milan {r1['status']}, bahar ka trade -> {r2['status']}")
    with tempfile.TemporaryDirectory() as d:
        dm = BrainMemory(os.path.join(d, "brain_memory.db"))
        dm.remember("E2E", "backup test", "ok")
        res = BackupAgent(dm, {"backup_keep": "2"}, os.path.join(d, "bk")).run()
        dm._db.close()
        ev["BackupAgent"] = (res["ok"], f"backup {res['bytes'] // 1024} KB, integrity {'OK' if res['ok'] else 'FAIL'}")
    seen = []
    tr = httpx.MockTransport(lambda req: seen.append(req.url.path) or httpx.Response(200))
    hb = Heartbeat(eng, {"heartbeat_url": "https://hc.example/ping/x"}, transport=tr)
    await hb.ping()                           # yeh engine loop me nahi chal raha = "mara hua"
    ev["Heartbeat"] = (bool(seen) and seen[-1].endswith("/fail"),
                       "band engine pakda, /fail signal gaya" if seen else "ping nahi gaya")
    return ev


async def _timed(coro, timeout=6.0):
    t0 = time.perf_counter()
    try:
        res = await asyncio.wait_for(coro, timeout)
        return True, res, round((time.perf_counter() - t0) * 1000, 1)
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:150]}", round((time.perf_counter() - t0) * 1000, 1)


async def check(engine, learner=None, stream=None, commander=None, notifier=None, config: dict | None = None,
                ops=None) -> dict:
    now = time.time()
    cfg = config or {}
    live: dict[str, tuple[str, str, float | None]] = {}   # node -> (status, detail, ms)

    # Memory: likh ke padho
    t0 = time.perf_counter()
    try:
        engine.m.kv_set("health_probe", str(now))
        ok = engine.m.kv_get("health_probe") == str(now)
        live["Memory"] = ("ok" if ok else "down", "likhna / padhna sahi" if ok else "padha hua mel nahi khaya",
                          round((time.perf_counter() - t0) * 1000, 1))
    except Exception as e:
        live["Memory"] = ("down", str(e), None)

    # Engine loop
    task = getattr(engine, "_task", None)
    last = getattr(engine, "last_tick", None)
    age = now - last if last else None
    if task is None or task.done():
        live["Engine"] = ("down", "Engine loop chal nahi raha", None)
    elif age is not None and age > max(15, engine.poll * 6):
        live["Engine"] = ("warn", f"Aakhri tick {age:.0f}s pehle (atka hua?)", None)
    else:
        live["Engine"] = ("ok", f"Chal raha hai, aakhri tick {age:.1f}s pehle" if age is not None else "Chal raha hai", None)

    # Broker + price
    symbols = sorted({p["symbol"] for p in engine.m.active_plans()}) or ["BTCUSDT"]
    ok, res, ms = await _timed(engine.broker.get_ltp(symbols[0]))
    bname = engine.broker.name
    live["Broker"] = ("ok" if ok else "down",
                      (f"{bname}: {symbols[0]} LTP {res}" if ok else f"{bname}: {res}"), ms)
    if bname == "paper":
        live["Broker"] = (live["Broker"][0], live["Broker"][1] + " (paper / nakli)", ms)
    if stream is not None and stream.enabled:
        st = stream.status()
        live["PriceFeed"] = ("ok" if st.get("connected") else "warn",
                             "WebSocket live" if st.get("connected") else f"WebSocket band, REST par: {st.get('last_error') or ''}", None)
    else:
        live["PriceFeed"] = ("ok" if ok else "down", f"REST polling har {engine.poll:g}s", ms)
    prot = bool(getattr(engine.broker, "protective", False))
    live["ProtectionAgent"] = ("ok" if prot else "warn",
                               "Exchange par SL/TP ON" if prot else "Exchange SL/TP OFF: sirf bot dekh raha hai", None)
    live["OrderAgent"] = ("ok" if ok else "down", "Broker tak rasta khula" if ok else "Broker nahi mil raha", None)

    # Telegram
    tg_on = bool(cfg.get("telegram_token") and cfg.get("telegram_chat_id"))
    ctask = getattr(commander, "_task", None)
    if not tg_on:
        live["Notifier"] = ("idle", "Telegram set nahi (Settings)", None)
        live["TelegramAgent"] = ("idle", "Telegram set nahi", None)
    else:
        live["Notifier"] = ("ok", "Token + chat id set", None)
        live["TelegramAgent"] = ("ok" if ctask and not ctask.done() else "warn",
                                 "Commands sun raha hai" if ctask and not ctask.done() else "Command listener band", None)

    # Learning
    if learner is not None:
        on = learner.enabled
        n = len(learner.journal(include_paper=True))
        for k in ("LearningBrain", "CoachBrain"):
            live[k] = ("ok" if on else "idle", (f"ON, journal {n} trades" if on else "Learning OFF"), None)
        live["JournalBrain"] = ("ok", f"{n} trades likhe", None)
        live["ReviewBrain"] = ("ok", f"{len(learner.reviews(400))} reviews", None)
    rs = engine.risk_status()
    live["RiskBrain"] = ("warn" if rs.get("locked") else "ok",
                         "Aaj ka loss limit hit: naye plan band" if rs.get("locked") else f"Aaj {rs.get('today_pnl', 0):+.4f}", None)
    live["Dashboard"] = ("ok", "API jawab de rahi hai", None)

    # Analysis / backtest quick functional probe
    try:
        candles = await PaperBroker({"X": 100.0}).get_candles("X", "1h", 30 * 24)
        bt = run_backtest(candles, "auto", 2, 1, 3, 10, 0.05, 24)
        live["BacktestBrain"] = ("ok", f"{bt['summary']['days']} din ka sample test chala", None)
        live["TunerBrain"] = ("ok", "Grid tayyar (Learning tab se chalao)", None)
        from .analysis import suggest
        s = suggest(await PaperBroker({"X": 100.0}).get_candles("X", "1d", 60))
        live["AnalysisBrain"] = ("ok", f"sample suggestion bana ({s['recommended']})", None)
    except Exception as e:
        for k in ("BacktestBrain", "TunerBrain", "AnalysisBrain"):
            live[k] = ("down", str(e)[:150], None)

    # Safety & ops
    prec = getattr(engine, "prec", None)
    if prec is not None:
        n = len(prec.all_rules())
        if n:
            live["PrecisionBrain"] = ("ok", f"{n} symbols ke niyam (step / tick / min)", None)
        elif bname == "paper":
            live["PrecisionBrain"] = ("ok", "Paper: koi rounding zaroori nahi", None)
        else:
            live["PrecisionBrain"] = ("warn", "Shark ke symbol rules set nahi: Settings > Safety me lao / likho", None)
    pend = engine.pending_intents() if hasattr(engine, "pending_intents") else []
    live["GuardAgent"] = (("warn", f"{len(pend)} order exchange se pakka ho rahe", None) if pend
                          else ("ok", "Koi adhoora order nahi", None))
    if ops is not None:
        last = ops.reconciler.last()
        if not ops.reconcile_every():
            live["ReconcileBrain"] = ("idle", "Reconcile OFF (reconcile_min = 0)", None)
        elif not last:
            live["ReconcileBrain"] = ("idle", "Abhi chala nahi", None)
        else:
            ago = f"{(now - last['ts']) / 60:.0f} min pehle"
            st = {"ok": "ok", "mismatch": "warn", "error": "warn"}[last["status"]]
            txt = ("; ".join(i["text"] for i in last["issues"])[:160] if last["issues"]
                   else last.get("positions") or "Bot aur exchange mel kha rahe hain")
            live["ReconcileBrain"] = (st, f"{txt} ({ago})", None)
        bl = ops.backup.last()
        if engine.m.path == ":memory:":
            live["BackupAgent"] = ("idle", "In-memory database", None)
        elif not bl:
            live["BackupAgent"] = ("warn", "Abhi tak koi backup nahi", None)
        else:
            age_h = (now - bl["ts"]) / 3600
            live["BackupAgent"] = ("ok" if bl["ok"] and age_h < 26 else "warn",
                                   f"{bl['name']} ({age_h:.0f}h pehle)", None)
        hs = ops.heartbeat.status()
        if not hs["enabled"]:
            live["Heartbeat"] = ("idle", "Heartbeat URL set nahi: VPS mare to koi nahi batayega", None)
        elif hs["last_error"]:
            live["Heartbeat"] = ("warn", hs["last_error"], None)
        else:
            live["Heartbeat"] = ("ok", f"{hs['sent']} ping, har {hs['interval']:g}s", None)

    e2e = await end_to_end()

    # last activity har agent ki (asli log se)
    acts = {}
    for row in engine.m._all("SELECT agent, MAX(ts) last, SUM(CASE WHEN ts > ? THEN 1 ELSE 0 END) n24 "
                             "FROM brain_log GROUP BY agent", (now - 86400,)):
        acts[row["agent"]] = (row["last"], row["n24"])

    nodes = []
    for nid, label, layer, group, role in NODES:
        st, detail, ms = live.get(nid, ("ok", "", None))
        ev_ok, ev_txt = e2e["evidence"].get(nid, (None, ""))
        if ev_ok is False and st != "down":
            st = "down" if group in ("brain", "agent", "core") else "warn"
        if ev_ok and st == "ok" and not detail:
            detail = "End-to-end test pass"
        log_name = LOG_NAME.get(nid, nid)
        last, n24 = acts.get(log_name, (None, 0)) if log_name else (None, 0)
        nodes.append({"id": nid, "label": label, "layer": layer, "group": group, "role": role, "status": st,
                      "detail": detail, "ms": ms, "e2e": ev_ok, "e2e_detail": ev_txt,
                      "last_active": last, "actions_24h": n24 or 0})
    by = {n["id"]: n for n in nodes}
    edges = []
    for a, b, label in EDGES:
        sa, sb = by[a]["status"], by[b]["status"]
        st = sa if RANK[sa] >= RANK[sb] else sb
        verified = (by[a]["e2e"] is not False and by[b]["e2e"] is not False and e2e["ok"]
                    and st in ("ok", "warn"))
        why = {"ok": "Dono taraf theek" + (", end-to-end verified" if verified else ""),
               "idle": "Ek taraf band / set nahi (galti nahi)", "warn": "Ek taraf dhyan chahiye",
               "down": "Toota hua: " + " aur ".join(by[x]["label"] for x in (a, b) if by[x]["status"] == "down")
                       + " jawab nahi de raha"}[st]
        edges.append({"from": a, "to": b, "label": label, "status": st, "verified": verified, "why": why})
    count = lambda xs, s: sum(1 for x in xs if x["status"] == s)
    return {"ts": now, "nodes": nodes, "edges": edges, "e2e": {k: e2e[k] for k in ("ok", "outcomes", "ms", "error")},
            "summary": {"nodes": len(nodes), "ok": count(nodes, "ok"), "warn": count(nodes, "warn"),
                        "down": count(nodes, "down"), "idle": count(nodes, "idle"),
                        "links": len(edges), "links_ok": count(edges, "ok"), "links_bad": count(edges, "down"),
                        "verified": sum(1 for e in edges if e["verified"])}}
