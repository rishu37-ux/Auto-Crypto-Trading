"""ExecutionBrain: order kis type se lagana hai, aur kaunsa type asal me sabse achha chal raha hai.

Entry order types (Settings > Order types, ya har plan me alag):
    market       trigger par market order. Hamesha bharta hai, slippage ho sakti hai.
    limit        trigger par limit (entry + buffer). Price pakka, par na bhare to `limit_wait_sec`
                 ke baad fallback: market (agar slippage `max_slippage_pct` ke andar) ya intezaar.
    auto         = limit, fallback market. Liquidity ho to sasta, warna bhi trade nahi chhootta.
    stop_market  entry order pehle se exchange par (breakout = stop, pullback = limit).
                 Bot band ho tab bhi trigger hota hai.
    stop_limit   jaise stop_market, par trigger ke baad limit: gap me miss ho sakta hai -> fallback.
                 Points buffer (entry_offset_unit=pts): BUY stopPrice = entry + trigger pts,
                 price (limit) = entry + limit pts; SELL ulta (entry - pts). INR pair par points
                 USDT ke hisaab se maane jaate hain aur live implied rate (BTCINR / BTCUSDT) se badalte hain.
Exit:
    SL  stop_market (sifarish: hamesha bharta hai) | stop_limit (gap me miss ho sakta hai; bot backup)
    TP  limit (target par pada rehta hai) | take_profit (trigger par market)

Har order ka hisaab (bhara ya nahi, kitni der, kitni slippage) `executions` table me jata hai.
`advise()` usi data se batata hai ki aapke exchange par kaunsa type behtar chal raha hai.
"""
import time

ENTRY_TYPES = ("auto", "market", "limit", "stop_market", "stop_limit")
LABELS = {"MARKET": "Market", "LIMIT": "Limit (trigger par)", "R:LIMIT": "Limit (pehle se, pullback)",
          "STOP_MARKET": "Stop-market", "STOP_LIMIT": "Stop-limit", "TAKE_PROFIT": "Take-profit market"}


def limit_price(side: str, ref: float, buffer_pct: float) -> float:
    """BUY limit ref se thoda upar, SELL thoda neeche, taki turant bhar sake."""
    f = buffer_pct / 100
    return ref * (1 + f) if side == "BUY" else ref * (1 - f)


def slippage_pct(side: str, ref: float, fill: float) -> float:
    """Order side ke hisaab se nuksaan wali slippage %, +ve = bura."""
    if not ref:
        return 0.0
    return ((fill - ref) if side == "BUY" else (ref - fill)) / ref * 100


class ExecutionBrain:
    # Engine ko settings na di jayein to purana tareeka (market entry, take-profit exit)
    DEFAULTS = {"entry_order_type": "market", "sl_exit_type": "stop_market", "tp_exit_type": "take_profit",
                "limit_buffer_pct": "0.1", "limit_wait_sec": "10", "limit_fallback": "market",
                "max_slippage_pct": "0.5", "entry_offset_unit": "pct", "stop_trigger_offset": "0",
                "stop_limit_offset": "0", "usdt_inr_rate": "0"}

    def __init__(self, memory, settings: dict):
        self.m = memory
        self.settings = settings
        with self.m._lock:
            self.m._db.executescript("""
            CREATE TABLE IF NOT EXISTS executions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, plan_id INTEGER, symbol TEXT, purpose TEXT,
                kind TEXT, side TEXT, ref_price REAL, fill_price REAL, filled INTEGER, wait_sec REAL,
                slip_pct REAL);
            """)
            self.m._db.commit()

    def get(self, key: str) -> str:
        v = self.settings.get(key)
        return str(v) if v not in (None, "") else self.DEFAULTS[key]

    def num(self, key: str) -> float:
        try:
            return float(self.get(key))
        except ValueError:
            return float(self.DEFAULTS[key])

    def entry_type(self, plan: dict) -> str:
        t = plan.get("order_type") or self.get("entry_order_type")
        return t if t in ENTRY_TYPES else "market"

    # ---------- record ----------
    def record(self, plan: dict, purpose: str, kind: str, side: str, ref: float, fill: float | None,
               filled: bool, wait_sec: float = 0.0) -> None:
        slip = slippage_pct(side, ref, fill) if filled and fill else None
        self.m._exec("INSERT INTO executions (ts, plan_id, symbol, purpose, kind, side, ref_price, fill_price, "
                     "filled, wait_sec, slip_pct) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (time.time(), plan["id"], plan["symbol"], purpose, kind, side, ref, fill, int(filled),
                      round(wait_sec, 2), None if slip is None else round(slip, 4)))

    def stats(self, days: float = 90) -> list[dict]:
        rows = self.m._all("SELECT purpose, kind, COUNT(*) n, SUM(filled) filled, AVG(slip_pct) avg_slip, "
                           "MAX(slip_pct) max_slip, AVG(CASE WHEN filled=1 THEN wait_sec END) avg_wait "
                           "FROM executions WHERE ts > ? GROUP BY purpose, kind ORDER BY purpose, n DESC",
                           (time.time() - days * 86400,))
        for r in rows:
            r["fill_rate"] = round(100 * (r["filled"] or 0) / r["n"], 1)
            r["label"] = LABELS.get(r["kind"], r["kind"]) if r["purpose"] == "entry" else \
                {"LIMIT": "Limit", "MARKET": "Market (bot backup)"}.get(r["kind"], LABELS.get(r["kind"], r["kind"]))
            for k in ("avg_slip", "max_slip", "avg_wait"):
                r[k] = None if r[k] is None else round(r[k], 3)
        return rows

    def recent(self, limit: int = 20) -> list[dict]:
        return self.m._all("SELECT * FROM executions ORDER BY id DESC LIMIT ?", (limit,))

    # ---------- advice ----------
    def advise(self, min_n: int = 5) -> dict:
        st = {(r["purpose"], r["kind"]): r for r in self.stats()}
        tips = []
        lim, mkt = st.get(("entry", "LIMIT")), st.get(("entry", "MARKET"))
        if lim and lim["n"] >= min_n and lim["fill_rate"] < 70:
            tips.append(f"Limit entry sirf {lim['fill_rate']:.0f}% bhara ({lim['n']} baar): exchange par liquidity kam hai. "
                        "'auto' rakho (limit na bhare to market) ya seedha 'market'.")
        if mkt and mkt["n"] >= min_n and (mkt["avg_slip"] or 0) > 0.15:
            tips.append(f"Market entry par average slippage {mkt['avg_slip']:.2f}%: 'auto' (pehle limit) se bachat ho sakti hai.")
        sl_lim = st.get(("entry", "STOP_LIMIT"))
        if sl_lim and sl_lim["n"] >= min_n and sl_lim["fill_rate"] < 90:
            tips.append(f"Stop-limit entry {100 - sl_lim['fill_rate']:.0f}% baar miss hua: 'stop_market' behtar rahega.")
        exit_sl = [r for (p, k), r in st.items() if p == "sl" and r["n"] >= min_n]
        for r in exit_sl:
            if (r["avg_slip"] or 0) > 0.2:
                tips.append(f"SL exit ({r['label']}) par average slippage {r['avg_slip']:.2f}%: SL stop-market hi rakho, "
                            "WebSocket price on karo, ya SL thoda door aur qty kam.")
        tp_bot = st.get(("tp", "MARKET"))
        tp_lim = st.get(("tp", "LIMIT"))
        if tp_bot and tp_bot["n"] >= min_n and (not tp_lim or tp_bot["n"] > (tp_lim["filled"] or 0)):
            tips.append("Target par limit order kam bhar raha hai, bot backup market se nikal raha hai: "
                        "TP ko 'take_profit' (trigger par market) karke dekho.")
        # entry type ki tulna: slippage + na bharne ka nuksaan
        scored = []
        for (p, k), r in st.items():
            if p == "entry" and r["n"] >= min_n:
                cost = (r["avg_slip"] or 0) + (100 - r["fill_rate"]) / 100 * 0.3
                scored.append((cost, k, r))
        best = None
        if len(scored) >= 2:
            cost, k, r = min(scored, key=lambda x: x[0])
            best = {"kind": k, "label": LABELS.get(k, k), "cost_pct": round(cost, 3)}
            tips.append(f"Aapke data me sabse sasta entry: {best['label']} "
                        f"(slippage + miss ka nuksaan ≈ {cost:.2f}%).")
        if not tips:
            tips.append("Abhi kaafi data nahi. Sifarish: entry 'stop_limit' points buffer ke saath (trigger +10, limit +30: "
                        "exchange par pehle se, trigger ke baad limit tak bharta hai), "
                        "SL 'stop_market' (gap me bhi bharta hai), TP 'limit' (bot backup ke saath).")
        return {"tips": tips, "best_entry": best}
