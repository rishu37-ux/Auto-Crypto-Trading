"""Adaptive brains: har trade se seekhna, galtiyan na dohrana, achhi cheezein aage badhana.

    JournalBrain   har closed trade ka poora context likhta hai (trend, ATR, R:R, time, slippage,
                   kitna profit dikha tha (MFE), outcome, R-multiple)
    LearningBrain  journal me pattern dhoondhta hai -> "lessons" (galti / positive / process)
                   sirf tab jab sample kaafi ho aur fark statistically maayne rakhta ho
    CoachBrain     naya plan arm hone se pehle: milte-julte purane trades + matching lessons batata hai.
                   Jis lesson ko AAP "Rule" bana do, uss pattern ke plans ko block karta hai.
    ReviewBrain    har din (5:30 IST) pichhle din ki samiksha: kya sahi, kya galat, kaunse lessons lage
    TunerBrain     backtest se R:R / SL-ATR / valid-hours ki behtar setting dhoondhta hai, lekin sirf tab
                   recommend karta hai jab wo naye (out-of-sample) data par bhi behtar ho

Seekha hua kuch bhi live trading me apne aap lagu nahi hota: aap approve karte ho.
"""
import json
import math
import time

from .analysis import suggest
from .backtest import run_backtest

IST = 5.5 * 3600
DIMENSIONS = {
    # key: (label, bucket-fn)
    "trend_aligned": ("Trend ke saath / ulta", lambda f: None if f.get("trend_aligned") is None
                      else ("trend ke saath" if f["trend_aligned"] else "trend ke ulta")),
    "side": ("Side", lambda f: f.get("side")),
    "symbol": ("Symbol", lambda f: f.get("symbol")),
    "trade_no": ("Repeat number", lambda f: f"trade #{f['trade_no']}" if f.get("trade_no") else None),
    "sl_atr": ("SL ki doori (ATR me)", lambda f: _bucket(f.get("sl_atr"), [(0.75, "SL tight (<0.75 ATR)"),
                                                                       (1.25, "SL normal (0.75-1.25 ATR)")],
                                                           "SL wide (>1.25 ATR)")),
    "rr": ("Risk:Reward", lambda f: _bucket(f.get("rr"), [(1.5, "R:R 1.5 se kam"), (2.5, "R:R 1.5-2.5")], "R:R 2.5+")),
    "entry_session": ("Entry ka samay (IST)", lambda f: _session(f.get("entry_hour_ist"))),
    "weekend": ("Din", lambda f: None if f.get("weekday") is None else ("weekend" if f["weekday"] >= 5 else "weekday")),
    "inside_bar": ("Inside bar setup", lambda f: None if f.get("inside_bar") is None
                   else ("inside bar ke baad" if f["inside_bar"] else "normal candle ke baad")),
    "range_atr": ("Kal ki candle ka size", lambda f: _bucket(f.get("range_atr"), [(0.6, "chhoti candle (<0.6 ATR)"),
                                                                           (1.5, "normal candle")],
                                                            "badi candle (>1.5 ATR)")),
    "smart_exit": ("Smart exit", lambda f: None if f.get("smart_exit") is None
                   else ("smart exit ON" if f["smart_exit"] else "smart exit OFF")),
}


def _bucket(v, edges, last):
    if v is None:
        return None
    for edge, label in edges:
        if v < edge:
            return label
    return last


def _session(h):
    if h is None:
        return None
    if 5.5 <= h < 11:
        return "subah (5:30-11)"
    if 11 <= h < 17:
        return "din (11-17)"
    if 17 <= h < 23:
        return "shaam (17-23)"
    return "raat (23-5:30)"


def _mean_sd(xs):
    n = len(xs)
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
    return m, sd


def confidence(t: float) -> str | None:
    t = abs(t)
    return "high" if t >= 3 else "medium" if t >= 2 else "low" if t >= 1.5 else None


# ======================================================================
class LearningSystem:
    def __init__(self, memory, settings: dict | None = None):
        self.m = memory
        self.settings = settings if settings is not None else {}
        with self.m._lock:
            self.m._db.executescript("""
            CREATE TABLE IF NOT EXISTS journal (
                trade_id INTEGER PRIMARY KEY, plan_id INTEGER, mode TEXT, closed_at REAL,
                outcome TEXT, r REAL, features TEXT);
            CREATE TABLE IF NOT EXISTS lessons (
                key TEXT PRIMARY KEY, kind TEXT, title TEXT, detail TEXT, n INTEGER, avg_r REAL,
                win_rate REAL, conf TEXT, status TEXT DEFAULT 'active', evidence TEXT,
                created_at REAL, updated_at REAL);
            CREATE TABLE IF NOT EXISTS reviews (
                day TEXT PRIMARY KEY, created_at REAL, text TEXT, data TEXT);
            """)
            self.m._db.commit()

    # ---------- settings ----------
    @property
    def enabled(self) -> bool:
        return str(self.settings.get("learning_mode", "on")) != "off"

    @property
    def min_samples(self) -> int:
        try:
            return max(5, int(float(self.settings.get("learn_min_samples") or 8)))
        except ValueError:
            return 8

    @property
    def learn_from_paper(self) -> bool:
        return str(self.settings.get("learn_from", "live")) == "all"

    # ======================= JournalBrain =======================
    @staticmethod
    def market_context(daily_candles: list[dict], side: str, entry: float, stoploss: float, target: float) -> dict:
        """Plan banate waqt market ki halat (seekhne ke liye)."""
        ctx = {"rr": round(abs(target - entry) / abs(entry - stoploss), 3) if entry != stoploss else None}
        try:
            s = suggest(daily_candles)
        except Exception:
            return ctx
        p, atr = s["prev"], s["atr"] or None
        days = [c for c in daily_candles if c["t"] <= p["t"]]
        ctx.update({
            "trend": s["trend"],
            "trend_aligned": side == s["recommended"],
            "atr": atr,
            "sl_atr": round(abs(entry - stoploss) / atr, 3) if atr else None,
            "range_atr": round((p["h"] - p["l"]) / atr, 3) if atr else None,
            "inside_bar": len(days) >= 2 and p["h"] <= days[-2]["h"] and p["l"] >= days[-2]["l"],
        })
        return ctx

    def record(self, plan: dict, trade: dict, mode: str) -> dict:
        """Trade band hote hi journal entry."""
        ctx = json.loads(plan.get("context") or "{}")
        risk_unit = abs(plan["entry"] - plan["stoploss"]) or 1e-12
        qty = trade.get("qty") or plan["quantity"]
        r = (trade.get("pnl") or 0) / (risk_unit * qty)
        buy = plan["side"] == "BUY"
        best = trade.get("best_price") or trade["entry_fill"]
        mfe_r = ((best - trade["entry_fill"]) if buy else (trade["entry_fill"] - best)) / risk_unit
        entry_slip = ((trade["entry_fill"] - plan["entry"]) if buy else (plan["entry"] - trade["entry_fill"])) / risk_unit
        exit_slip = None
        if trade.get("outcome") in ("STOPLOSS", "TRAILING") and trade.get("exit_fill") is not None:
            sl = trade.get("current_sl") or plan["stoploss"]
            exit_slip = ((sl - trade["exit_fill"]) if buy else (trade["exit_fill"] - sl)) / risk_unit
        et = trade.get("entry_time") or time.time()
        lt = time.gmtime(et + IST)
        f = {
            **ctx,
            "symbol": plan["symbol"], "side": plan["side"], "trade_no": trade["trade_no"],
            "max_trades": plan["max_trades"], "valid_hours": None if not plan.get("expires_at")
            else round((plan["expires_at"] - plan["created_at"]) / 3600, 1),
            "smart_exit": bool(plan.get("tp1") or plan.get("breakeven_r") or plan.get("trail_r")),
            "entry_hour_ist": lt.tm_hour + lt.tm_min / 60, "weekday": lt.tm_wday,
            "mfe_r": round(mfe_r, 3), "entry_slip_r": round(entry_slip, 3),
            "exit_slip_r": None if exit_slip is None else round(exit_slip, 3),
            "minutes_in_trade": round(((trade.get("exit_time") or time.time()) - et) / 60, 1),
            "outcome": trade.get("outcome"), "r": round(r, 3),
        }
        self.m._exec("INSERT OR REPLACE INTO journal (trade_id, plan_id, mode, closed_at, outcome, r, features) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (trade["id"], plan["id"], mode, trade.get("exit_time") or time.time(), f["outcome"], f["r"],
                      json.dumps(f)))
        return f

    def journal(self, include_paper: bool | None = None) -> list[dict]:
        paper = self.learn_from_paper if include_paper is None else include_paper
        rows = self.m._all("SELECT * FROM journal WHERE outcome != 'CANCELLED'"
                           + ("" if paper else " AND mode != 'paper'") + " ORDER BY closed_at")
        return [{**json.loads(r["features"]), "trade_id": r["trade_id"], "closed_at": r["closed_at"],
                 "mode": r["mode"]} for r in rows]

    # ======================= LearningBrain =======================
    def learn(self) -> dict:
        """Journal se lessons dobara banao. Return: naye lessons."""
        rows = self.journal()
        now = time.time()
        found: dict[str, dict] = {}
        if len(rows) >= self.min_samples:
            base_r, _ = _mean_sd([x["r"] for x in rows])
            for dim, (label, fn) in DIMENSIONS.items():
                groups: dict[str, list] = {}
                for x in rows:
                    b = fn(x)
                    if b is not None:
                        groups.setdefault(b, []).append(x)
                if len(groups) < 2:
                    continue
                for b, xs in groups.items():
                    if len(xs) < self.min_samples:
                        continue
                    rs = [x["r"] for x in xs]
                    others = [x["r"] for x in rows if fn(x) != b and fn(x) is not None]
                    if len(others) < 3:
                        continue
                    m, sd = _mean_sd(rs)
                    mo, sdo = _mean_sd(others)
                    se = math.sqrt((sd ** 2) / len(rs) + (sdo ** 2) / len(others)) or 1e-9
                    t = (m - mo) / se
                    conf = confidence(t)
                    if not conf or abs(m - mo) < 0.25:
                        continue
                    wins = sum(1 for r in rs if r > 0) / len(rs) * 100
                    kind = "mistake" if m < 0 and m < mo else "positive" if m > 0 and m > mo else None
                    if not kind:
                        continue
                    key = f"{dim}:{b}"
                    if kind == "mistake":
                        title = f"Galti ka pattern: {b} ({label})"
                        detail = (f"{len(rs)} trades me avg {m:+.2f}R, baaki trades {mo:+.2f}R. "
                                  f"Win rate {wins:.0f}%. Is pattern par plan lene se pehle sochiye "
                                  f"ya quantity kam rakhiye.")
                    else:
                        title = f"Achha pattern: {b} ({label})"
                        detail = (f"{len(rs)} trades me avg {m:+.2f}R, baaki trades {mo:+.2f}R. "
                                  f"Win rate {wins:.0f}%. Is tarah ke setups par focus rakhiye.")
                    found[key] = dict(kind=kind, title=title, detail=detail, n=len(rs), avg_r=m, win_rate=wins,
                                      conf=conf, evidence={"dimension": dim, "bucket": b, "baseline_r": mo,
                                                           "overall_r": base_r, "t": round(t, 2),
                                                           "trade_ids": [x["trade_id"] for x in xs][-20:]})
            found.update(self._process_lessons(rows))
        # upsert, user ka status (dismissed / enforced) bachao
        old = {r["key"]: r for r in self.m._all("SELECT * FROM lessons")}
        new_keys = []
        for key, L in found.items():
            prev = old.get(key)
            status = prev["status"] if prev and prev["status"] in ("dismissed", "enforced") else "active"
            if not prev or prev["status"] == "faded":
                new_keys.append(key)
            self.m._exec("""INSERT OR REPLACE INTO lessons (key, kind, title, detail, n, avg_r, win_rate, conf,
                            status, evidence, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (key, L["kind"], L["title"], L["detail"], L["n"], L["avg_r"], L["win_rate"], L["conf"],
                          status, json.dumps(L["evidence"]), prev["created_at"] if prev else now, now))
        for key, prev in old.items():  # jo pattern ab nahi dikhta
            if key not in found and prev["status"] == "active":
                self.m._exec("UPDATE lessons SET status='faded', updated_at=? WHERE key=?", (now, key))
        return {k: found[k] for k in new_keys}

    def _process_lessons(self, rows: list[dict]) -> dict:
        """Kaam karne ke tareeke ki galtiyan (pattern nahi, process)."""
        out = {}
        n_min = self.min_samples
        losers = [x for x in rows if x["r"] < -0.5]
        # 1) profit dikha, phir poora SL: breakeven / partial se bachta
        gave_back = [x for x in losers if (x.get("mfe_r") or 0) >= 1.0]
        if len(losers) >= n_min and len(gave_back) / len(losers) >= 0.3:
            saved = sum(-x["r"] for x in gave_back)
            out["process:gave_back"] = dict(
                kind="mistake", title="Profit dikha, phir poora stoploss laga",
                detail=(f"{len(gave_back)} / {len(losers)} haare hue trades pehle 1R+ profit me the. "
                        f"Breakeven 1R ya TP1 partial booking se lagbhag {saved:.1f}R bach sakta tha. "
                        "Smart exit (breakeven 1R) on karne ka sochiye."),
                n=len(gave_back), avg_r=_mean_sd([x["r"] for x in gave_back])[0],
                win_rate=0.0, conf="medium" if len(gave_back) >= n_min else "low",
                evidence={"dimension": "process", "bucket": "gave_back", "saved_r": saved,
                          "trade_ids": [x["trade_id"] for x in gave_back][-20:]})
        # 2) SL bahut jaldi (pehle 60 min) aur tight
        quick = [x for x in losers if (x.get("minutes_in_trade") or 1e9) <= 60]
        if len(losers) >= n_min and len(quick) / len(losers) >= 0.4:
            tight = [x for x in quick if x.get("sl_atr") is not None and x["sl_atr"] < 0.75]
            out["process:quick_sl"] = dict(
                kind="mistake", title="Stoploss entry ke 1 ghante ke andar lag jata hai",
                detail=(f"{len(quick)} / {len(losers)} SL pehle ghante me. "
                        + (f"Inme {len(tight)} ka SL 0.75 ATR se tight tha: SL thoda wide (1 ATR) aur quantity kam rakhiye."
                           if tight else "Entry ke turant baad ulti chaal: entry thodi door / confirmation ke baad rakhiye.")),
                n=len(quick), avg_r=_mean_sd([x["r"] for x in quick])[0], win_rate=0.0, conf="medium",
                evidence={"dimension": "process", "bucket": "quick_sl", "trade_ids": [x["trade_id"] for x in quick][-20:]})
        # 3) slippage
        slips = [x["exit_slip_r"] for x in rows if x.get("exit_slip_r") is not None]
        if len(slips) >= n_min:
            m, _ = _mean_sd(slips)
            if m >= 0.1:
                out["process:slippage"] = dict(
                    kind="mistake", title="Stoploss par slippage zyada",
                    detail=(f"SL exits me average {m:.2f}R extra nuksaan (SL price se aage fill). "
                            "Settings me 'SL exchange par bhi' ON aur WebSocket price on karne se kam hota hai."),
                    n=len(slips), avg_r=-m, win_rate=0.0, conf="medium" if m >= 0.2 else "low",
                    evidence={"dimension": "process", "bucket": "slippage", "avg_slip_r": m})
        # 4) repeat kaam aa raha hai? (positive / mistake)
        rep = [x for x in rows if (x.get("trade_no") or 1) > 1]
        if len(rep) >= n_min:
            m, _ = _mean_sd([x["r"] for x in rep])
            kind = "positive" if m > 0.1 else "mistake" if m < -0.3 else None
            if kind:
                out["process:repeat"] = dict(
                    kind=kind,
                    title="Repeat trades (#2, #3) faydemand" if kind == "positive" else "Repeat trades (#2, #3) nuksaan me",
                    detail=(f"{len(rep)} repeat trades ka avg {m:+.2f}R. "
                            + ("Repeat rule sahi kaam kar raha hai." if kind == "positive" else
                               "Max trades 2 karne ya repeat se pehle setup dobara check karne ka sochiye.")),
                    n=len(rep), avg_r=m, win_rate=sum(1 for x in rep if x["r"] > 0) / len(rep) * 100,
                    conf="medium", evidence={"dimension": "process", "bucket": "repeat"})
        return out

    def lessons(self, include_hidden: bool = False) -> list[dict]:
        q = "SELECT * FROM lessons" + ("" if include_hidden else " WHERE status IN ('active','enforced')")
        rows = self.m._all(q + " ORDER BY CASE status WHEN 'enforced' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, "
                               "CASE kind WHEN 'mistake' THEN 0 ELSE 1 END, n DESC")
        for r in rows:
            r["evidence"] = json.loads(r["evidence"] or "{}")
        return rows

    def set_status(self, key: str, status: str) -> None:
        if status not in ("active", "dismissed", "enforced"):
            raise ValueError("status active / dismissed / enforced")
        L = self.m._one("SELECT * FROM lessons WHERE key=?", (key,))
        if not L:
            raise ValueError("Lesson nahi mila")
        if status == "enforced" and (L["kind"] != "mistake" or L["key"].startswith("process:")):
            raise ValueError("Sirf pattern wali galti ko rule bana sakte hain")
        self.m._exec("UPDATE lessons SET status=?, updated_at=? WHERE key=?", (status, time.time(), key))

    # ======================= CoachBrain =======================
    def coach(self, features: dict) -> dict:
        """Naye plan ke liye: matching lessons + milte-julte purane trades. blocked=True agar rule tootta hai."""
        matches, blocked = [], []
        if not self.enabled:
            return {"enabled": False, "messages": [], "blocked": [], "similar": None}
        buckets = {dim: fn(features) for dim, (label, fn) in DIMENSIONS.items()}
        for L in self.lessons():
            ev = L["evidence"]
            dim = ev.get("dimension")
            if dim in buckets and buckets[dim] is not None and buckets[dim] == ev.get("bucket"):
                matches.append(L)
                if L["status"] == "enforced":
                    blocked.append(L)
            elif dim == "process" and L["kind"] == "mistake":
                if ev.get("bucket") == "gave_back" and not features.get("smart_exit"):
                    matches.append(L)
                if ev.get("bucket") == "quick_sl" and (features.get("sl_atr") or 9) < 0.75:
                    matches.append(L)
        rows = self.journal()
        sim = [x for x in rows if x.get("symbol") == features.get("symbol") and x.get("side") == features.get("side")
               and (features.get("trend_aligned") is None or x.get("trend_aligned") == features.get("trend_aligned"))]
        similar = None
        if sim:
            rs = [x["r"] for x in sim]
            similar = {"n": len(sim), "avg_r": sum(rs) / len(rs), "win_rate": 100 * sum(1 for r in rs if r > 0) / len(rs),
                       "note": "kam data, sirf ishara" if len(sim) < self.min_samples else "kaafi data"}
        msgs = []
        for L in matches:
            icon = "⛔" if L["status"] == "enforced" else ("⚠️" if L["kind"] == "mistake" else "✅")
            msgs.append({"kind": L["kind"], "status": L["status"], "key": L["key"],
                         "text": f"{icon} {L['title']}: {L['detail']}"})
        return {"enabled": True, "messages": msgs, "blocked": [L["title"] for L in blocked], "similar": similar,
                "journal_size": len(rows)}

    # ======================= ReviewBrain =======================
    def daily_review(self, day_start: float) -> dict | None:
        """day_start = us trading day ka 00:00 UTC (5:30 IST)."""
        day = time.strftime("%Y-%m-%d", time.gmtime(day_start))
        if self.m._one("SELECT day FROM reviews WHERE day=?", (day,)):
            return None
        rows = [x for x in self.journal(include_paper=True) if day_start <= x["closed_at"] < day_start + 86400]
        good, bad = [], []
        for x in rows:
            tag = f"{x['symbol']} {x['side']} trade #{x['trade_no']} {x['outcome']} ({x['r']:+.2f}R)"
            if x["outcome"] in ("TARGET", "PARTIAL") or x["r"] > 0:
                why = []
                if x.get("trend_aligned"):
                    why.append("trend ke saath")
                if x.get("smart_exit") and x["outcome"] in ("PARTIAL", "TRAILING"):
                    why.append("smart exit ne profit bachaya")
                good.append(tag + (": " + ", ".join(why) if why else ""))
            else:
                why = []
                if x.get("trend_aligned") is False:
                    why.append("trend ke ulta trade")
                if (x.get("mfe_r") or 0) >= 1:
                    why.append(f"pehle {x['mfe_r']:.1f}R profit tha, wapas de diya")
                if (x.get("minutes_in_trade") or 1e9) <= 60:
                    why.append("1 ghante me SL")
                if (x.get("exit_slip_r") or 0) >= 0.1:
                    why.append(f"slippage {x['exit_slip_r']:.2f}R")
                bad.append(tag + (": " + ", ".join(why) if why else ""))
        total_r = sum(x["r"] for x in rows)
        lines = [f"📒 Daily review {day} (5:30 IST se)",
                 f"{len(rows)} trades · total {total_r:+.2f}R" if rows else "Is din koi trade close nahi hua"]
        if good:
            lines += ["✅ Achha raha:"] + [f"  • {g}" for g in good]
        if bad:
            lines += ["❌ Galtiyan / nuksaan:"] + [f"  • {b}" for b in bad]
        active = [L for L in self.lessons() if L["kind"] == "mistake"][:3]
        if active:
            lines += ["🧠 Yaad rakhein:"] + [f"  • {L['title']}" for L in active]
        text = "\n".join(lines)
        data = {"trades": len(rows), "total_r": total_r, "good": good, "bad": bad}
        self.m._exec("INSERT OR REPLACE INTO reviews (day, created_at, text, data) VALUES (?,?,?,?)",
                     (day, time.time(), text, json.dumps(data)))
        return {"day": day, "text": text, **data}

    def reviews(self, limit: int = 30) -> list[dict]:
        rows = self.m._all("SELECT * FROM reviews ORDER BY day DESC LIMIT ?", (limit,))
        for r in rows:
            r["data"] = json.loads(r["data"] or "{}")
        return rows


# ======================= TunerBrain =======================
GRID_RR = (1.5, 2.0, 2.5, 3.0)
GRID_ATR = (0.75, 1.0, 1.5)
GRID_VALID = (24, 48, 72)


def _score(plans: list[dict], risk: float) -> dict:
    trig = [p for p in plans if p["trades"]]
    r = sum(p["pnl"] for p in plans) / risk
    return {"plans": len(plans), "triggered": len(trig), "total_r": round(r, 2),
            "r_per_plan": round(r / len(trig), 3) if trig else 0.0}


def tune(hourly: list[dict], current: dict, mode: str = "auto", max_trades: int = 3,
         fee_pct: float = 0.05, min_test_plans: int = 15) -> dict:
    """Walk-forward: pehle 2/3 din par best setting chuno (train), aakhri 1/3 par check (test)."""
    risk = 10.0
    results = []
    split_day = None
    for rr in GRID_RR:
        for am in GRID_ATR:
            for vh in GRID_VALID:
                res = run_backtest(hourly, mode, rr, am, max_trades, risk, fee_pct, vh)
                plans = res["plans"]
                if not plans:
                    continue
                if split_day is None:
                    split_day = plans[int(len(plans) * 2 / 3)]["day"]
                train = [p for p in plans if p["day"] < split_day]
                test = [p for p in plans if p["day"] >= split_day]
                results.append({"rr": rr, "atr_mult": am, "valid_hours": vh,
                                "train": _score(train, risk), "test": _score(test, risk)})
    if not results:
        raise ValueError("Tuning ke liye data kam hai")
    best = max(results, key=lambda x: x["train"]["r_per_plan"])
    cur = next((x for x in results if x["rr"] == current.get("rr") and x["atr_mult"] == current.get("atr_mult")
                and x["valid_hours"] == current.get("valid_hours")), None)
    if cur is None:
        res = run_backtest(hourly, mode, current["rr"], current["atr_mult"], max_trades, risk, fee_pct,
                           current["valid_hours"])
        cur = {**current, "train": _score([p for p in res["plans"] if p["day"] < split_day], risk),
               "test": _score([p for p in res["plans"] if p["day"] >= split_day], risk)}
    improve = best["test"]["r_per_plan"] - cur["test"]["r_per_plan"]
    enough = best["test"]["triggered"] >= min_test_plans
    same = (best["rr"], best["atr_mult"], best["valid_hours"]) == (cur["rr"], cur["atr_mult"], cur["valid_hours"])
    if same:
        verdict = "Abhi wali setting hi sabse achhi nikli. Kuch badalne ki zarurat nahi."
        recommend = False
    elif not enough:
        verdict = f"Test period me sirf {best['test']['triggered']} trades: bharosa karne layak data nahi. Setting mat badlo."
        recommend = False
    elif improve > 0.05 and best["test"]["r_per_plan"] > 0:
        verdict = (f"Nayi setting naye (test) data par bhi behtar: {best['test']['r_per_plan']:+.2f}R/plan vs "
                   f"abhi {cur['test']['r_per_plan']:+.2f}R/plan. Apply karne ka sochiye.")
        recommend = True
    else:
        verdict = ("Purane data par achhi dikhne wali setting naye data par behtar nahi nikli (overfitting). "
                   "Abhi wali setting rakho.")
        recommend = False
    top = sorted(results, key=lambda x: x["test"]["r_per_plan"], reverse=True)[:5]
    return {"best": best, "current": cur, "recommend": recommend, "verdict": verdict, "split_day": split_day,
            "tested": len(results), "top_by_test": top}
