"""AnalysisBrain: daily candle se BUY/SELL setup ka sujhav (final decision aapka).

Rule (simple, explainable):
- Pichhle complete daily candle (5:30 IST close) ka HIGH = BUY breakout entry,
  LOW = SELL breakdown entry.
- SL = candle ka doosra sira ya entry se 1 x ATR(14), jo bhi paas ho (tight).
- TARGET = entry se RR x risk (default 1:2).
- Trend = close vs 20-day SMA; trend wali side "recommended".
"""
import math
import time


def atr(candles: list[dict], n: int = 14) -> float | None:
    if len(candles) < 2:
        return None
    trs = []
    for prev, c in zip(candles, candles[1:]):
        trs.append(max(c["h"] - c["l"], abs(c["h"] - prev["c"]), abs(c["l"] - prev["c"])))
    trs = trs[-n:]
    return sum(trs) / len(trs)


def sma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def price_round(x: float, ref: float) -> float:
    """Price ke size ke hisaab se decimals (BTC 2, chhote coins zyada)."""
    if ref <= 0:
        return x
    decimals = max(2, min(8, 6 - int(math.floor(math.log10(ref)))))
    return round(x, decimals)


def completed(candles: list[dict], interval_sec: int = 86400, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    return [c for c in candles if c["t"] + interval_sec <= now]


def suggest(candles: list[dict], rr: float = 2.0, atr_mult: float = 1.0, now: float | None = None) -> dict:
    days = completed(candles, now=now)
    if len(days) < 15:
        raise ValueError(f"Kam se kam 15 complete daily candles chahiye (mile {len(days)})")
    prev = days[-1]
    a = atr(days, 14)
    closes = [c["c"] for c in days]
    ma20 = sma(closes, 20) or sma(closes, len(closes))
    trend = "UP" if prev["c"] >= ma20 else "DOWN"
    ref = prev["c"]

    b_entry = prev["h"]
    b_sl = max(prev["l"], b_entry - atr_mult * a)
    b_tp = b_entry + rr * (b_entry - b_sl)
    s_entry = prev["l"]
    s_sl = min(prev["h"], s_entry + atr_mult * a)
    s_tp = s_entry - rr * (s_sl - s_entry)

    notes = []
    rng = prev["h"] - prev["l"]
    if len(days) >= 2 and prev["h"] <= days[-2]["h"] and prev["l"] >= days[-2]["l"]:
        notes.append("Inside bar: range contraction, breakout ka intezaar")
    if rng > 1.5 * a:
        notes.append(f"Kal ki range ({rng:.2f}) ATR se kaafi badi: SL wide, quantity kam rakho")
    elif rng < 0.6 * a:
        notes.append("Kal ki range chhoti: tight setup, false breakout ka dhyan")
    notes.append(f"Close {'20-day average se upar' if trend == 'UP' else '20-day average se neeche'}: trend {trend}")
    if s_tp <= 0:
        notes.append("SELL target 0 se neeche: RR kam karo")

    def pack(e, sl, tp):
        return {"entry": price_round(e, ref), "stoploss": price_round(sl, ref), "target": price_round(tp, ref),
                "risk": price_round(abs(e - sl), ref)}

    return {
        "prev": prev,
        "atr": price_round(a, ref),
        "sma20": price_round(ma20, ref),
        "trend": trend,
        "recommended": "BUY" if trend == "UP" else "SELL",
        "rr": rr,
        "buy": pack(b_entry, b_sl, b_tp),
        "sell": pack(s_entry, s_sl, s_tp),
        "notes": notes,
    }
