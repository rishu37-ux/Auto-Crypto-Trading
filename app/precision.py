"""PrecisionBrain: har symbol ke exchange niyam - qty step (lot size), price tick, min qty, min notional.

Exchange galat decimals wala order reject kar deta hai (jaise BTC qty 0.123456789 ya price 65000.123).
Isliye har order bhejne se pehle qty step par NEECHE round hoti hai aur price tick par round hota hai,
aur plan banate waqt hi min qty / min notional (qty x price) check ho jata hai.

Niyam kahan se aate hain (baad wala pehle wale ko override karta hai):
1. Exchange se fetch (Settings > "Exchange se rules lao", Shark markets_path) - memory me cache
2. Settings me khud likhe JSON: {"BTCUSDT": {"qty_step": 0.0001, "price_tick": 0.1, "min_qty": 0.0001,
   "min_notional": 5}}
Koi niyam nahi = koi rounding nahi (paper mode me yahi default).
"""
import json
from dataclasses import asdict, dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal

KEYS = ("qty_step", "price_tick", "min_qty", "min_notional")


@dataclass
class SymbolRules:
    qty_step: float = 0.0
    price_tick: float = 0.0
    min_qty: float = 0.0
    min_notional: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


def round_step(value: float, step: float, mode: str = "down") -> float:
    """value ko step ke multiple par. Decimal se, taki 0.1+0.2 jaisi float galti na aaye."""
    if not step or step <= 0:
        return value
    d, s = Decimal(str(value)), Decimal(str(step))
    rounding = {"down": ROUND_DOWN, "up": ROUND_UP, "nearest": ROUND_HALF_UP}[mode]
    n = (d / s).quantize(Decimal(1), rounding=rounding)
    return float(n * s)


def parse_rules(raw) -> dict[str, dict]:
    """Settings ka JSON text -> {SYMBOL: {qty_step...}}. Galat ho to ValueError."""
    if not raw:
        return {}
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError("symbol_rules JSON object hona chahiye: {\"BTCUSDT\": {\"qty_step\": 0.0001, ...}}")
    out = {}
    for sym, r in data.items():
        if not isinstance(r, dict):
            raise ValueError(f"{sym}: rules object hona chahiye")
        bad = set(r) - set(KEYS)
        if bad:
            raise ValueError(f"{sym}: anjaan key {', '.join(sorted(bad))} (sirf {', '.join(KEYS)})")
        vals = {}
        for k, v in r.items():
            v = float(v)
            if v < 0:
                raise ValueError(f"{sym}.{k} negative nahi ho sakta")
            vals[k] = v
        out[str(sym).strip().upper()] = vals
    return out


class PrecisionBrain:
    def __init__(self, memory, settings: dict | None = None):
        self.m = memory
        self.settings = settings if settings is not None else {}

    def fetched(self) -> dict:
        try:
            return json.loads(self.m.kv_get("symbol_rules_fetched") or "{}")
        except ValueError:
            return {}

    def store_fetched(self, rules: dict) -> None:
        self.m.kv_set("symbol_rules_fetched", json.dumps(rules))

    def rules(self, symbol: str) -> SymbolRules:
        symbol = symbol.upper()
        merged = dict(self.fetched().get(symbol, {}))
        try:
            merged.update(parse_rules(self.settings.get("symbol_rules")).get(symbol, {}))
        except ValueError:
            pass  # galat JSON save hi nahi hota; yahan bas suraksha
        return SymbolRules(**{k: float(merged.get(k) or 0) for k in KEYS})

    def all_rules(self) -> dict:
        out = {s: dict(r) for s, r in self.fetched().items()}
        try:
            for s, r in parse_rules(self.settings.get("symbol_rules")).items():
                out.setdefault(s, {}).update(r)
        except ValueError:
            pass
        return out

    # ---- rounding ----
    def qty(self, symbol: str, q: float) -> float:
        """Qty hamesha NEECHE (zyada kabhi nahi bechna / kharidna)."""
        return round_step(q, self.rules(symbol).qty_step, "down")

    def price(self, symbol: str, p: float | None) -> float | None:
        if p is None:
            return None
        return round_step(p, self.rules(symbol).price_tick, "nearest")

    def check_qty(self, symbol: str, q: float, price: float, what: str = "Quantity") -> None:
        r = self.rules(symbol)
        if q <= 0:
            raise ValueError(f"{what} qty step ({r.qty_step:g}) par round hone ke baad 0 ho gayi")
        if r.min_qty and q < r.min_qty:
            raise ValueError(f"{what} {q:g} exchange ki min qty {r.min_qty:g} se kam hai ({symbol})")
        if r.min_notional and q * price < r.min_notional:
            raise ValueError(f"{what} ki value {q * price:.4f} exchange ke min order value {r.min_notional:g} "
                             f"se kam hai ({symbol}): qty badhao")

    def check_plan(self, symbol, side, entry, stoploss, target, quantity, tp1=None, tp1_pct=None) -> dict:
        """Plan ki values exchange ke niyam par. Return rounded values + notes; galat ho to ValueError."""
        r = self.rules(symbol)
        q = self.qty(symbol, quantity)
        self.check_qty(symbol, q, entry)
        out = {"quantity": q, "entry": self.price(symbol, entry), "stoploss": self.price(symbol, stoploss),
               "target": self.price(symbol, target), "tp1": self.price(symbol, tp1) if tp1 else tp1, "notes": []}
        if q != quantity:
            out["notes"].append(f"qty {quantity:g} -> {q:g} (step {r.qty_step:g})")
        for k, v in (("entry", entry), ("stoploss", stoploss), ("target", target), ("tp1", tp1)):
            if v and out[k] != v:
                out["notes"].append(f"{k} {v:g} -> {out[k]:g} (tick {r.price_tick:g})")
        if tp1:
            q1 = self.qty(symbol, q * (tp1_pct or 50) / 100)
            self.check_qty(symbol, q1, tp1, "TP1 wali qty")
            self.check_qty(symbol, round_step(q - q1, r.qty_step or 1e-12, "nearest"), target, "TP1 ke baad bachi qty")
        if out["stoploss"] == out["entry"] or out["target"] == out["entry"]:
            raise ValueError("Tick par round hone ke baad SL / target entry ke barabar ho gaye")
        return out
