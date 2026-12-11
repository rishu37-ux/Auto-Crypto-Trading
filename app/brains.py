"""Agents - har step ka apna "brain".

Har agent Main Brain Memory se padhta hai (recall), sochta hai (thought),
decision leta hai aur wapas memory me likhta hai (remember).

    InputBrain    -> Step 1: inputs validate karta hai
    EntryBrain    -> Step 2: entry trigger kab hit hua
    ExitBrain     -> Step 3: stoploss / target kab hit hua
    RepeatBrain   -> Step 4: order repeat karna hai ya system band
"""
from dataclasses import dataclass

from .memory import BrainMemory

SIDES = ("BUY", "SELL")


@dataclass
class Decision:
    action: str
    reason: str


class InputBrain:
    name = "InputBrain"

    def __init__(self, memory: BrainMemory):
        self.m = memory

    def think(self, symbol, side, entry, stoploss, target, quantity, max_trades) -> Decision:
        side = side.upper()
        errors = []
        if not symbol:
            errors.append("symbol khaali hai")
        if side not in SIDES:
            errors.append("side BUY ya SELL hona chahiye")
        if min(entry, stoploss, target, quantity) <= 0:
            errors.append("entry/stoploss/target/quantity > 0 hone chahiye")
        if side == "BUY" and not (stoploss < entry < target):
            errors.append("BUY me STOPLOSS < ENTRY < TARGET hona chahiye")
        if side == "SELL" and not (target < entry < stoploss):
            errors.append("SELL me TARGET < ENTRY < STOPLOSS hona chahiye")
        if not 1 <= max_trades <= 3:
            errors.append("max trades 1 se 3 ke beech")
        if errors:
            d = Decision("REJECT", "; ".join(errors))
        else:
            risk = abs(entry - stoploss)
            reward = abs(target - entry)
            d = Decision("ACCEPT", f"Inputs sahi hain. Risk:Reward = 1:{reward / risk:.2f}, "
                                   f"max loss (sab {max_trades} SL) ≈ {risk * quantity * max_trades:.2f}")
        self.m.remember(self.name, f"{side} {symbol} @ {entry} SL {stoploss} TP {target} qty {quantity}",
                        d.action + " - " + d.reason)
        return d


class EntryBrain:
    """Entry ek trigger price hai. Plan arm hote waqt LTP dekh ke direction set hoti hai:
    entry LTP se upar hai -> price upar jaake entry cross kare tab (breakout);
    entry LTP se neeche hai -> price neeche aake entry touch kare tab (pullback)."""
    name = "EntryBrain"

    def __init__(self, memory: BrainMemory):
        self.m = memory

    @staticmethod
    def direction(entry: float, ltp: float) -> str:
        return "UP" if entry >= ltp else "DOWN"

    def think(self, plan: dict, ltp: float) -> Decision:
        hit = ltp >= plan["entry"] if plan["trigger_dir"] == "UP" else ltp <= plan["entry"]
        if not hit:
            return Decision("WAIT", "")
        # Agar price entry ke saath hi SL ke paar chala gaya (gap), to entry mat lo
        if (plan["side"] == "BUY" and ltp <= plan["stoploss"]) or \
           (plan["side"] == "SELL" and ltp >= plan["stoploss"]):
            d = Decision("WAIT", f"LTP {ltp} already stoploss ke paar hai, entry skip")
            self.m.remember(self.name, f"Trigger hit but LTP {ltp} beyond SL", d.reason, plan["id"])
            return d
        n = plan["trades_done"] + 1
        d = Decision("ENTER", f"LTP {ltp} ne entry {plan['entry']} trigger kiya -> trade #{n} {plan['side']}")
        self.m.remember(self.name, f"Watching {plan['symbol']} dir={plan['trigger_dir']}", d.reason, plan["id"])
        return d


class ExitBrain:
    name = "ExitBrain"

    def __init__(self, memory: BrainMemory):
        self.m = memory

    def think(self, plan: dict, ltp: float, trade: dict | None = None) -> Decision:
        buy = plan["side"] == "BUY"
        sl = trade["current_sl"] if trade and trade.get("current_sl") is not None else plan["stoploss"]
        if (buy and ltp >= plan["target"]) or (not buy and ltp <= plan["target"]):
            d = Decision("TARGET", f"LTP {ltp} ne TARGET {plan['target']} hit kiya")
        elif (buy and ltp <= sl) or (not buy and ltp >= sl):
            d = Decision("STOPLOSS", f"LTP {ltp} ne STOPLOSS {sl} hit kiya")
        else:
            return Decision("HOLD", "")
        self.m.remember(self.name, f"Trade #{plan['trades_done']} monitor", d.reason, plan["id"])
        return d


class RepeatBrain:
    """Rules:
    - Kisi bhi trade me TARGET hit -> system CLOSE
    - STOPLOSS / TRAILING SL hit aur trades < max (3) -> order REPEAT (same entry/SL/TP)
    - 3rd trade ka outcome kuch bhi ho -> system CLOSE
    """
    name = "RepeatBrain"

    def __init__(self, memory: BrainMemory):
        self.m = memory

    def think(self, plan: dict, outcome: str) -> Decision:
        sl_count = self.m.stoploss_count(plan["id"])  # memory se recall
        done = plan["trades_done"]
        if outcome in ("TARGET", "PARTIAL"):
            d = Decision("CLOSE", f"Trade #{done} {outcome} hit 🎯 - system band")
        elif done >= plan["max_trades"]:
            d = Decision("CLOSE", f"Max {plan['max_trades']} trades pure ({sl_count} SL) - system band")
        else:
            d = Decision("REPEAT", f"Trade #{done} {outcome} hit ({sl_count} SL ab tak) -> "
                                   f"trade #{done + 1} ke liye order dobara arm")
        self.m.remember(self.name, f"Outcome trade #{done}: {outcome}", d.action + " - " + d.reason, plan["id"])
        return d


class TrailBrain:
    """Breakeven + trailing stoploss.

    R = entry fill se original SL ki doori.
    - breakeven_r: price itne R favour me jaye to SL = entry (loss ka darr khatam)
    - trail_r:     SL hamesha best price se itne R peeche chalta hai (sirf aage badhta hai)
    """

    def think(self, plan: dict, trade: dict, ltp: float):
        buy = plan["side"] == "BUY"
        entry = trade["entry_fill"]
        r = abs(entry - plan["stoploss"]) or 1e-12
        best = trade["best_price"] if trade.get("best_price") is not None else entry
        best = max(best, ltp) if buy else min(best, ltp)
        moved = (best - entry) / r if buy else (entry - best) / r
        cur = trade["current_sl"] if trade.get("current_sl") is not None else plan["stoploss"]
        better = (lambda a, b: a > b) if buy else (lambda a, b: a < b)
        cand, note = cur, ""
        if plan.get("breakeven_r") and moved >= plan["breakeven_r"] and better(entry, cand):
            cand, note = entry, f"{plan['breakeven_r']}R profit: breakeven"
        if plan.get("trail_r"):
            t = best - plan["trail_r"] * r if buy else best + plan["trail_r"] * r
            if better(t, cand):
                cand, note = t, f"trailing {plan['trail_r']}R peeche"
        if not better(cand, cur):
            return None, best, ""
        return round(cand, 8), best, note
