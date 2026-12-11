"""24x7 engine - har few seconds me sab active plans ko process karta hai.

Plan lifecycle:
    ARMED --(entry trigger)--> IN_TRADE --(TARGET)--> CLOSED
                                   |
                                   +--(STOPLOSS)--> trades < 3 ? ARMED (repeat) : CLOSED
"""
import asyncio
import logging
import time

from .brains import EntryBrain, ExitBrain, InputBrain, RepeatBrain
from .brokers.base import Broker
from .memory import BrainMemory

log = logging.getLogger("engine")


def opposite(side: str) -> str:
    return "SELL" if side == "BUY" else "BUY"


class Engine:
    def __init__(self, memory: BrainMemory, broker: Broker, poll_seconds: float = 2.0, notifier=None):
        self.m = memory
        self.notifier = notifier
        self._last_error: dict[int, str] = {}
        self.broker = broker
        self.poll = poll_seconds
        self.input_brain = InputBrain(memory)
        self.entry_brain = EntryBrain(memory)
        self.exit_brain = ExitBrain(memory)
        self.repeat_brain = RepeatBrain(memory)
        self.last_ltp: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    # ---------- public ----------
    async def _notify(self, text: str):
        if self.notifier:
            await self.notifier.send(text)

    async def create_plan(self, symbol, side, entry, stoploss, target, quantity, max_trades=3,
                          valid_hours: float | None = None) -> dict:
        symbol, side = symbol.strip().upper(), side.strip().upper()
        d = self.input_brain.think(symbol, side, entry, stoploss, target, quantity, max_trades)
        if d.action != "ACCEPT":
            raise ValueError(d.reason)
        ltp = await self.broker.get_ltp(symbol)
        if valid_hours is not None and valid_hours <= 0:
            raise ValueError("valid_hours 0 se zyada hona chahiye")
        expires_at = time.time() + valid_hours * 3600 if valid_hours else None
        plan_id = self.m.create_plan(symbol, side, entry, stoploss, target, quantity, max_trades, expires_at)
        direction = EntryBrain.direction(entry, ltp)
        self.m.update_plan(plan_id, trigger_dir=direction)
        self.m.remember("Engine", f"Plan #{plan_id} armed, LTP {ltp}",
                        f"Entry trigger jab LTP {'>=' if direction == 'UP' else '<='} {entry}"
                        + (f", valid {valid_hours}h" if valid_hours else ""), plan_id)
        await self._notify(f"🟡 Plan #{plan_id} ARMED\n{side} {symbol} qty {quantity}\n"
                           f"Entry {entry} | SL {stoploss} | TP {target}\nLTP abhi {ltp}")
        return self.m.get_plan(plan_id)

    async def cancel_plan(self, plan_id: int, square_off: bool = True) -> dict:
        async with self._lock:
            return await self._cancel(plan_id, square_off, "User ne cancel kiya")

    async def stop_all(self) -> int:
        """Kill switch: sab active plans cancel + open positions square-off."""
        async with self._lock:
            plans = self.m.active_plans()
            for p in plans:
                await self._cancel(p["id"], True, "STOP ALL (kill switch)")
            return len(plans)

    async def _cancel(self, plan_id: int, square_off: bool, reason: str) -> dict:
        plan = self.m.get_plan(plan_id)
        if not plan or plan["status"] not in ("ARMED", "IN_TRADE"):
            raise ValueError("Plan active nahi hai")
        trade = self.m.open_trade_for(plan_id)
        if trade and square_off:
            res = await self.broker.market_order(plan["symbol"], opposite(plan["side"]), plan["quantity"])
            self.m.close_trade(trade["id"], res.order_id, res.avg_price, "CANCELLED",
                               self._pnl(plan, trade["entry_fill"], res.avg_price))
        self.m.update_plan(plan_id, status="CANCELLED", close_reason=reason)
        self.m.remember("Engine", reason, "Plan CANCELLED"
                        + (" + position square-off" if trade and square_off else ""), plan_id)
        await self._notify(f"⛔ Plan #{plan_id} CANCELLED: {reason}"
                           + (f" (position square-off @ {res.avg_price})" if trade and square_off else ""))
        return self.m.get_plan(plan_id)

    async def set_broker(self, broker: Broker) -> None:
        """Paper <-> Shark switch. Chalte plan ke beech broker badalna khatarnak hai, isliye mana."""
        async with self._lock:
            if self.m.active_plans():
                raise ValueError("Pehle sab active plans close/cancel karo, phir broker badlo")
            old = self.broker
            self.broker = broker
            self.last_ltp.clear()
            self.m.remember("Engine", f"Broker switch {old.name} -> {broker.name}", "Connected")
            if hasattr(old, "close"):
                await old.close()

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None

    # ---------- loop ----------
    async def _run(self):
        self.m.remember("Engine", "Engine start", f"Broker={self.broker.name}, poll={self.poll}s")
        while True:
            try:
                await self.tick()
            except Exception as e:  # loop kabhi band nahi hona chahiye
                log.exception("tick failed")
                self.m.remember("Engine", "Tick error", str(e))
            await asyncio.sleep(self.poll)

    async def tick(self):
        async with self._lock:
            for plan in self.m.active_plans():
                try:
                    ltp = await self.broker.get_ltp(plan["symbol"])
                    self.last_ltp[plan["symbol"]] = ltp
                    await self._process(plan, ltp)
                    self._last_error.pop(plan["id"], None)
                except Exception as e:
                    log.exception("plan %s failed", plan["id"])
                    msg = str(e)
                    if self._last_error.get(plan["id"]) != msg:  # same error baar baar log/alert nahi
                        self._last_error[plan["id"]] = msg
                        self.m.remember("Engine", f"Error on plan #{plan['id']}", f"Retry next tick: {msg}", plan["id"])
                        await self._notify(f"⚠️ Plan #{plan['id']} error (bot retry kar raha hai): {msg[:300]}")

    async def _process(self, plan: dict, ltp: float):
        if plan["status"] == "ARMED":
            if plan.get("expires_at") and time.time() > plan["expires_at"]:
                reason = "Valid time khatam, entry trigger nahi hua"
                self.m.update_plan(plan["id"], status="EXPIRED", close_reason=reason)
                self.m.remember("Engine", f"Plan #{plan['id']} expiry check", "EXPIRED - " + reason, plan["id"])
                await self._notify(f"⌛ Plan #{plan['id']} EXPIRED: {reason}")
                return
            d = self.entry_brain.think(plan, ltp)
            if d.action == "ENTER":
                res = await self.broker.market_order(plan["symbol"], plan["side"], plan["quantity"])
                n = plan["trades_done"] + 1
                self.m.open_trade(plan["id"], n, res.order_id, res.avg_price)
                self.m.update_plan(plan["id"], status="IN_TRADE", trades_done=n)
                self.m.remember("OrderAgent", f"{plan['side']} market order sent",
                                f"Trade #{n} filled @ {res.avg_price} (order {res.order_id})", plan["id"])
                await self._notify(f"🔵 Trade #{n} ENTRY - plan #{plan['id']}\n{plan['side']} {plan['symbol']} "
                                   f"@ {res.avg_price}\nSL {plan['stoploss']} | TP {plan['target']}")

        elif plan["status"] == "IN_TRADE":
            d = self.exit_brain.think(plan, ltp)
            if d.action == "HOLD":
                return
            trade = self.m.open_trade_for(plan["id"])
            res = await self.broker.market_order(plan["symbol"], opposite(plan["side"]), plan["quantity"])
            pnl = self._pnl(plan, trade["entry_fill"], res.avg_price)
            self.m.close_trade(trade["id"], res.order_id, res.avg_price, d.action, pnl)
            self.m.remember("OrderAgent", f"Exit {opposite(plan['side'])} market order",
                            f"Trade #{trade['trade_no']} {d.action} @ {res.avg_price}, PnL {pnl:.4f}", plan["id"])
            plan = self.m.get_plan(plan["id"])
            r = self.repeat_brain.think(plan, d.action)
            icon = "🎯" if d.action == "TARGET" else "🔴"
            await self._notify(f"{icon} Trade #{trade['trade_no']} {d.action} - plan #{plan['id']}\n"
                               f"{plan['symbol']} exit @ {res.avg_price}, PnL {pnl:.4f}\n"
                               + ("🔁 Order repeat: agla trade arm" if r.action == "REPEAT" else "✅ System band"))
            if r.action == "REPEAT":
                self.m.update_plan(plan["id"], status="ARMED",
                                   trigger_dir=EntryBrain.direction(plan["entry"], ltp))
            else:
                self.m.update_plan(plan["id"], status="CLOSED", close_reason=r.reason)

    @staticmethod
    def _pnl(plan, entry_fill, exit_fill) -> float:
        diff = exit_fill - entry_fill if plan["side"] == "BUY" else entry_fill - exit_fill
        return diff * plan["quantity"]
