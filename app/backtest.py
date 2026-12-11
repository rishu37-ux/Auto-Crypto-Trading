"""Backtest: pichhle data par poori strategy (daily setup + 3-trade repeat) ka result.

Har din 5:30 IST (00:00 UTC) par:
  1. Pichhli daily candle se setup (analysis.suggest) - BUY breakout / SELL breakdown.
  2. Plan arm: entry `valid_hours` tak trigger ho sakti hai.
  3. 1-hour candles par simulate: SL -> repeat (max_trades tak), TARGET -> band.
Conservative rules: ek hi candle me SL aur TARGET dono chhu jaye to SL maana jata hai;
gap par fill candle ke open par. Har side par fee lagti hai.
"""
import csv
import io
from datetime import datetime, timezone

from .analysis import suggest

DAY = 86400
HOUR = 3600


def parse_csv(text: str) -> list[dict]:
    """CSV: time,open,high,low,close (time = epoch sec/ms ya ISO date)."""
    rows = list(csv.reader(io.StringIO(text.strip())))
    if rows and not _is_num(rows[0][1] if len(rows[0]) > 1 else ""):
        rows = rows[1:]  # header
    out = []
    for r in rows:
        if len(r) < 5:
            continue
        t = r[0].strip()
        if _is_num(t):
            ts = float(t)
            ts = ts / 1000 if ts > 1e11 else ts
        else:
            dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
            ts = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
        o, h, l, c = (float(x) for x in r[1:5])
        out.append({"t": ts, "o": o, "h": h, "l": l, "c": c})
    out.sort(key=lambda x: x["t"])
    if not out:
        raise ValueError("CSV me koi candle nahi mili (format: time,open,high,low,close)")
    return out


def _is_num(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def aggregate_daily(hourly: list[dict]) -> list[dict]:
    days: dict[float, dict] = {}
    for c in hourly:
        d = c["t"] - c["t"] % DAY
        x = days.get(d)
        if x is None:
            days[d] = {"t": d, "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"]}
        else:
            x["h"], x["l"], x["c"] = max(x["h"], c["h"]), min(x["l"], c["l"]), c["c"]
    return [days[k] for k in sorted(days)]


def simulate_plan(side: str, entry: float, sl: float, tp: float, candles: list[dict], qty: float,
                  max_trades: int = 3, valid_hours: float = 24, fee_pct: float = 0.0) -> dict:
    """Ek plan ko candles par chalao (engine wale hi rules)."""
    buy = side == "BUY"
    trades, state, fill, armed_at = [], "ARMED", None, candles[0]["t"] if candles else 0
    direction = "UP" if entry >= candles[0]["o"] else "DOWN"
    expire = armed_at + valid_hours * HOUR
    fee = lambda price: price * qty * fee_pct / 100  # noqa: E731

    def exit_check(c, entered_now):
        """Return (outcome, price) ya None. SL pehle (conservative)."""
        hit_sl = c["l"] <= sl if buy else c["h"] >= sl
        hit_tp = c["h"] >= tp if buy else c["l"] <= tp
        if hit_sl:
            gap = (c["o"] < sl if buy else c["o"] > sl) and not entered_now
            return "STOPLOSS", c["o"] if gap else sl
        if hit_tp:
            gap = (c["o"] > tp if buy else c["o"] < tp) and not entered_now
            return "TARGET", c["o"] if gap else tp
        return None

    def close(outcome, price, t):
        gross = (price - fill) * qty if buy else (fill - price) * qty
        trades.append({"outcome": outcome, "entry": fill, "exit": price, "exit_t": t,
                       "pnl": gross - fee(fill) - fee(price)})

    for c in candles:
        if state == "ARMED":
            if c["t"] >= expire:
                break
            hit = c["h"] >= entry if direction == "UP" else c["l"] <= entry
            if not hit:
                continue
            gapped = c["o"] > entry if direction == "UP" else c["o"] < entry
            fill = c["o"] if gapped else entry
            # gap seedha SL ke paar: engine bhi entry skip karta hai
            if (buy and fill <= sl) or (not buy and fill >= sl):
                continue
            state = "IN"
            r = exit_check(c, True)
        else:
            r = exit_check(c, False)
        if state == "IN" and r:
            close(r[0], r[1], c["t"])
            if r[0] == "TARGET" or len(trades) >= max_trades:
                state = "DONE"
                break
            state = "ARMED"
            direction = "UP" if entry >= r[1] else "DOWN"
    if state == "IN":  # data khatam, position khuli: last close par mark
        close("OPEN_END", candles[-1]["c"], candles[-1]["t"])
    return {"trades": trades, "pnl": sum(t["pnl"] for t in trades)}


def run_backtest(hourly: list[dict], mode: str = "auto", rr: float = 2.0, atr_mult: float = 1.0,
                 max_trades: int = 3, risk: float = 10.0, fee_pct: float = 0.05, valid_hours: float = 24,
                 horizon_days: int = 10) -> dict:
    if len(hourly) < 24 * 16:
        raise ValueError("Kam se kam ~16 din ki 1-hour candles chahiye")
    daily = aggregate_daily(hourly)
    plans = []
    for i in range(15, len(daily)):
        day_t = daily[i]["t"]
        try:
            s = suggest(daily[:i], rr, atr_mult, now=day_t)
        except ValueError:
            continue
        side = s["recommended"] if mode == "auto" else mode
        lv = s[side.lower()]
        r_dist = abs(lv["entry"] - lv["stoploss"])
        if r_dist <= 0:
            continue
        qty = risk / r_dist
        window = [c for c in hourly if day_t <= c["t"] < day_t + horizon_days * DAY]
        if not window:
            continue
        res = simulate_plan(side, lv["entry"], lv["stoploss"], lv["target"], window, qty,
                            max_trades, valid_hours, fee_pct)
        plans.append({"day": datetime.fromtimestamp(day_t, timezone.utc).strftime("%Y-%m-%d"), "side": side,
                      **{k: lv[k] for k in ("entry", "stoploss", "target")}, "qty": qty, **res})
    return {"plans": plans, "summary": summarize(plans, max_trades), "params": {
        "mode": mode, "rr": rr, "atr_mult": atr_mult, "max_trades": max_trades, "risk": risk,
        "fee_pct": fee_pct, "valid_hours": valid_hours,
        "from": plans[0]["day"] if plans else None, "to": plans[-1]["day"] if plans else None}}


def summarize(plans: list[dict], max_trades: int) -> dict:
    trades = [t for p in plans for t in p["trades"]]
    events = sorted(((t["exit_t"], t["pnl"]) for t in trades))
    eq, peak, dd, curve = 0.0, 0.0, 0.0, []
    for t, pnl in events:
        eq += pnl
        peak, dd = max(peak, eq), max(dd, peak - eq)
        curve.append({"t": t, "equity": eq})
    triggered = [p for p in plans if p["trades"]]
    tp_on = {n: 0 for n in range(1, max_trades + 1)}
    all_sl = 0
    for p in triggered:
        outs = [t["outcome"] for t in p["trades"]]
        if "TARGET" in outs:
            tp_on[outs.index("TARGET") + 1] += 1
        elif outs.count("STOPLOSS") == max_trades:
            all_sl += 1
    wins = [t for t in trades if t["pnl"] > 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
    return {
        "days": len(plans),
        "plans_triggered": len(triggered),
        "trades": len(trades),
        "trade_win_rate": round(100 * len(wins) / len(trades), 1) if trades else None,
        "plan_success_rate": round(100 * sum(tp_on.values()) / len(triggered), 1) if triggered else None,
        "target_on_trade": tp_on,
        "all_stoploss_plans": all_sl,
        "total_pnl": eq,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "max_drawdown": dd,
        "equity_curve": curve,
    }
