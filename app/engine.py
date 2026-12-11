"""24x7 engine - har few seconds me sab active plans ko process karta hai.

Plan lifecycle:
    ARMED --(entry trigger)--> IN_TRADE --(TARGET)--> CLOSED
                                   |
                                   +--(STOPLOSS)--> trades < 3 ? ARMED (repeat) : CLOSED

Entry ke turant baad (broker.protective=True) exchange par SL + Target orders rakhe jaate hain.
Bot / VPS band ho jaye tab bhi exchange position band karega. Bot har tick me pehle check karta
hai ki exchange ne fill kiya ya nahi; LTP se SL/TP dikhe to backup ke taur par khud exit karta hai.
"""
import asyncio
import json
import logging
import time

from .brains import EntryBrain, ExitBrain, InputBrain, RepeatBrain, TrailBrain
from .brokers.base import Broker
from .memory import BrainMemory

log = logging.getLogger("engine")


def opposite(side: str) -> str:
    return "SELL" if side == "BUY" else "BUY"


class Engine:
    def __init__(self, memory: BrainMemory, broker: Broker, poll_seconds: float = 2.0, notifier=None,
                 settings: dict | None = None):
        self.m = memory
        self.settings = settings if settings is not None else {}  # live config (risk limits)
        self.notifier = notifier
        self._last_error: dict[int, str] = {}
        self.broker = broker
        self.poll = poll_seconds
        self.input_brain = InputBrain(memory)
        self.entry_brain = EntryBrain(memory)
        self.exit_brain = ExitBrain(memory)
        self.repeat_brain = RepeatBrain(memory)
        self.trail_brain = TrailBrain()
        self.last_ltp: dict[str, float] = {}
        self.stream = None           # optional PriceStream (WebSocket)
        self.learner = None          # optional LearningSystem (adaptive brains)
        self.min_tick_gap = 0.5      # WebSocket ticks par bhi REST calls ki limit
        self._wake: asyncio.Event | None = None
        self._watch: set[str] = set()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    # ---------- public ----------
    async def _notify(self, text: str):
        if self.notifier:
            await self.notifier.send(text)

    async def create_plan(self, symbol, side, entry, stoploss, target, quantity, max_trades=3,
                          valid_hours: float | None = None, breakeven_r: float | None = None,
                          trail_r: float | None = None, tp1: float | None = None,
                          tp1_pct: float | None = None) -> dict:
        symbol, side = symbol.strip().upper(), side.strip().upper()
        self.risk_brain_check_new_plan()
        d = self.input_brain.think(symbol, side, entry, stoploss, target, quantity, max_trades)
        if d.action != "ACCEPT":
            raise ValueError(d.reason)
        ltp = await self._price(symbol)
        if valid_hours is not None and valid_hours <= 0:
            raise ValueError("valid_hours 0 se zyada hona chahiye")
        expires_at = time.time() + valid_hours * 3600 if valid_hours else None
        for name, v in (("breakeven_r", breakeven_r), ("trail_r", trail_r)):
            if v is not None and v <= 0:
                raise ValueError(f"{name} 0 se zyada hona chahiye (ya khaali chhodo)")
        if tp1:
            tp1_pct = tp1_pct or 50
            if not (entry < tp1 < target if side == "BUY" else target < tp1 < entry):
                raise ValueError("TP1 entry aur TARGET ke beech hona chahiye")
            if not 0 < tp1_pct < 100:
                raise ValueError("TP1 % 1 se 99 ke beech")
        smart = bool(tp1 or breakeven_r or trail_r)
        context, coach = await self.assess(symbol, side, entry, stoploss, target, smart)
        if coach and coach.get("blocked"):
            reason = "🧠 Aapka banaya rule ye plan rok raha hai: " + "; ".join(coach["blocked"])
            self.m.remember("CoachBrain", f"{side} {symbol} @ {entry}", "BLOCK - " + reason)
            raise ValueError(reason + ". (Learning tab me rule hata sakte ho.)")
        plan_id = self.m.create_plan(symbol, side, entry, stoploss, target, quantity, max_trades, expires_at)
        self.m.update_plan(plan_id, breakeven_r=breakeven_r or None, trail_r=trail_r or None,
                           tp1=tp1 or None, tp1_pct=tp1_pct if tp1 else None, context=json.dumps(context))
        if coach and coach.get("messages"):
            self.m.remember("CoachBrain", f"Plan #{plan_id} se pehle purane sabak",
                            " | ".join(m["text"] for m in coach["messages"])[:900], plan_id)
        direction = EntryBrain.direction(entry, ltp)
        self.m.update_plan(plan_id, trigger_dir=direction)
        self.m.remember("Engine", f"Plan #{plan_id} armed, LTP {ltp}",
                        f"Entry trigger jab LTP {'>=' if direction == 'UP' else '<='} {entry}"
                        + (f", valid {valid_hours}h" if valid_hours else ""), plan_id)
        await self._notify(f"🟡 Plan #{plan_id} ARMED\n{side} {symbol} qty {quantity}\n"
                           f"Entry {entry} | SL {stoploss} | TP {target}\nLTP abhi {ltp}")
        plan = self.m.get_plan(plan_id)
        plan["coach"] = coach
        return plan

    # ---------- adaptive learning ----------
    async def assess(self, symbol, side, entry, stoploss, target, smart_exit=False):
        """Market context + CoachBrain ki raay (plan banane se pehle)."""
        if self.learner is None:
            return {}, None
        try:
            daily = await self.broker.get_candles(symbol, "1d", 60)
        except Exception:
            daily = []
        ctx = self.learner.market_context(daily, side, entry, stoploss, target)
        lt = time.gmtime(time.time() + 5.5 * 3600)
        features = {**ctx, "symbol": symbol, "side": side, "trade_no": 1, "smart_exit": smart_exit,
                    "entry_hour_ist": lt.tm_hour + lt.tm_min / 60, "weekday": lt.tm_wday}
        return ctx, self.learner.coach(features)

    async def _learn_from(self, plan_id: int, trade_id: int) -> None:
        if self.learner is None:
            return
        try:
            plan, trade = self.m.get_plan(plan_id), self.m.get_trade(trade_id)
            f = self.learner.record(plan, trade, self.broker.name)
            ta = f.get("trend_aligned")
            self.m.remember("JournalBrain", f"Trade #{trade['trade_no']} journal",
                            f"{f['outcome']} {f['r']:+.2f}R, MFE {f['mfe_r']:.2f}R, "
                            + ("trend ke saath" if ta else "trend ke ulta" if ta is False else "trend ?"), plan_id)
            if not self.learner.enabled:
                return
            for key, L in self.learner.learn().items():
                self.m.remember("LearningBrain", f"Naya sabak ({L['n']} trades, {L['conf']} bharosa)", L["title"])
                await self._notify(f"🧠 Naya sabak: {L['title']}\n{L['detail']}")
        except Exception as e:
            log.exception("learning failed")
            self.m.remember("LearningBrain", "Learning error", str(e))

    async def _daily_review(self) -> None:
        if self.learner is None:
            return
        prev = self.day_start() - 86400
        day = time.strftime("%Y-%m-%d", time.gmtime(prev))
        if self.m.kv_get("last_review_day") == day:
            return
        self.m.kv_set("last_review_day", day)
        rv = self.learner.daily_review(prev)
        if rv and rv["trades"]:
            self.m.remember("ReviewBrain", f"Daily review {day}", f"{rv['trades']} trades, {rv['total_r']:+.2f}R")
            await self._notify(rv["text"])

    # ---------- risk limits ----------
    @staticmethod
    def day_start(now: float | None = None) -> float:
        """Trading day subah 5:30 IST = 00:00 UTC se shuru."""
        now = time.time() if now is None else now
        return now - (now % 86400)

    def _num(self, key: str) -> float:
        try:
            return float(self.settings.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    def risk_status(self) -> dict:
        start = self.day_start()
        day = time.strftime("%Y-%m-%d", time.gmtime(start))
        return {
            "day": day,
            "day_starts_at": start,
            "today_pnl": self.m.pnl_since(start),
            "daily_max_loss": self._num("daily_max_loss"),
            "plans_today": self.m.plans_since(start),
            "max_plans_per_day": int(self._num("max_plans_per_day")),
            "locked": self.m.kv_get("loss_lock_day") == day,
        }

    def risk_brain_check_new_plan(self) -> None:
        r = self.risk_status()
        if r["locked"]:
            raise ValueError("Aaj ka daily loss limit hit ho chuka hai. Naya plan kal subah 5:30 (IST) ke baad.")
        if r["max_plans_per_day"] and r["plans_today"] >= r["max_plans_per_day"]:
            raise ValueError(f"Aaj ke max {r['max_plans_per_day']} plans ho chuke hain.")

    async def _check_daily_loss(self) -> None:
        r = self.risk_status()
        if r["locked"] or not r["daily_max_loss"] or r["today_pnl"] > -r["daily_max_loss"]:
            return
        self.m.kv_set("loss_lock_day", r["day"])
        plans = self.m.active_plans()
        for p in plans:
            await self._cancel(p["id"], True, "Daily loss limit hit")
        self.m.remember("RiskBrain", f"Aaj ka PnL {r['today_pnl']:.4f}, limit -{r['daily_max_loss']}",
                        f"LOCK: {len(plans)} plan band, aaj naye plans block")
        await self._notify(f"🛑 Daily loss limit hit: aaj PnL {r['today_pnl']:.4f} (limit -{r['daily_max_loss']})\n"
                           f"{len(plans)} plan band kiye. Kal subah 5:30 IST tak naya plan nahi.")

    def unlock_today(self) -> None:
        self.m.kv_set("loss_lock_day", None)
        self.m.remember("RiskBrain", "Manual unlock", "Aaj ka loss lock hataya gaya")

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
        if trade:
            await self._cancel_protective(plan, trade)
        if trade and square_off:
            qty = trade["qty_open"] if trade.get("qty_open") is not None else plan["quantity"]
            res = await self.broker.market_order(plan["symbol"], opposite(plan["side"]), qty)
            self.m.close_trade(trade["id"], res.order_id, res.avg_price, "CANCELLED",
                               (trade.get("realized_pnl") or 0) + self._pnl(plan, trade["entry_fill"], res.avg_price, qty))
            await self._learn_from(plan_id, trade["id"])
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

    # ---------- real-time price ----------
    def attach_stream(self, stream) -> None:
        self.stream = stream
        stream.on_price = self._on_price

    def _on_price(self, symbol: str, price: float) -> None:
        if symbol in self._watch and self._wake is not None:
            self._wake.set()  # loop ko turant jagao

    async def _price(self, symbol: str) -> float:
        if self.stream is not None and self.stream.enabled:
            p = self.stream.get(symbol)
            if p is not None:
                return p
        return await self.broker.get_ltp(symbol)

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None

    # ---------- loop ----------
    async def _run(self):
        self.m.remember("Engine", "Engine start", f"Broker={self.broker.name}, poll={self.poll}s"
                        + (", WebSocket ON" if self.stream is not None and self.stream.enabled else ""))
        self._wake = asyncio.Event()
        while True:
            started = time.monotonic()
            try:
                await self.tick()
            except Exception as e:  # loop kabhi band nahi hona chahiye
                log.exception("tick failed")
                self.m.remember("Engine", "Tick error", str(e))
            # agla tick: naya WebSocket price aate hi, warna poll interval par
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), self.poll)
            except asyncio.TimeoutError:
                pass
            gap = self.min_tick_gap - (time.monotonic() - started)
            if gap > 0:
                await asyncio.sleep(gap)

    async def tick(self):
        async with self._lock:
            plans = self.m.active_plans()
            self._watch = {p["symbol"] for p in plans}
            if self.stream is not None and self.stream.enabled:
                try:
                    await self.stream.want(self._watch)
                except Exception as e:
                    log.warning("stream subscribe failed: %s", e)
            for plan in plans:
                try:
                    ltp = await self._price(plan["symbol"])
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
            try:
                await self._daily_review()
            except Exception:
                log.exception("review failed")
            try:
                await self._check_daily_loss()
            except Exception as e:
                log.exception("risk check failed")
                self.m.remember("RiskBrain", "Risk check error", str(e))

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
                await self._enter(plan)
        elif plan["status"] == "IN_TRADE":
            trade = self.m.open_trade_for(plan["id"])
            if trade is None:  # data mismatch se bachao
                self.m.update_plan(plan["id"], status="ARMED")
                return
            await self._manage(plan, trade, ltp)

    # ---------- entry ----------
    async def _enter(self, plan: dict):
        res = await self.broker.market_order(plan["symbol"], plan["side"], plan["quantity"])
        n = plan["trades_done"] + 1
        tid = self.m.open_trade(plan["id"], n, res.order_id, res.avg_price, plan["quantity"], plan["stoploss"])
        self.m.update_plan(plan["id"], status="IN_TRADE", trades_done=n)
        self.m.remember("OrderAgent", f"{plan['side']} market order sent",
                        f"Trade #{n} filled @ {res.avg_price} (order {res.order_id})", plan["id"])
        prot = ""
        if self.broker.protective:
            prot = await self._place_protective(plan, self.m.open_trade_for(plan["id"]))
        await self._notify(f"🔵 Trade #{n} ENTRY - plan #{plan['id']}\n{plan['side']} {plan['symbol']} "
                           f"@ {res.avg_price}\nSL {plan['stoploss']} | TP {plan['target']}{prot}")
        return tid

    # ---------- broker-side protective orders ----------
    async def _place_protective(self, plan: dict, trade: dict) -> str:
        """Exchange par stop + target orders. Fail ho to bot khud monitor karta rahega."""
        exit_side = opposite(plan["side"])
        qty = trade["qty_open"]
        q1 = self._tp1_qty(plan, trade)
        ids = {}
        try:
            ids["sl_order_id"] = await self.broker.stop_order(plan["symbol"], exit_side, qty, trade["current_sl"])
            ids["tp_order_id"] = await self.broker.take_profit_order(plan["symbol"], exit_side, qty - q1, plan["target"])
            if q1:
                ids["tp1_order_id"] = await self.broker.take_profit_order(plan["symbol"], exit_side, q1, plan["tp1"])
            self.m.update_trade(trade["id"], **ids)
            self.m.remember("ProtectionAgent", f"Trade #{trade['trade_no']} broker par SL/TP",
                            f"SL order {ids['sl_order_id']} @ {trade['current_sl']}, "
                            f"TP order {ids['tp_order_id']} @ {plan['target']}"
                            + (f", TP1 order {ids['tp1_order_id']} @ {plan['tp1']} ({q1})" if q1 else ""), plan["id"])
            return "\n🛡️ SL/TP exchange par bhi laga diya"
        except Exception as e:
            if ids:
                self.m.update_trade(trade["id"], **ids)
                await self._cancel_protective(plan, {**trade, **ids})
            self.m.remember("ProtectionAgent", "Broker SL/TP place fail",
                            f"Bot khud SL/TP monitor karega: {e}", plan["id"])
            return f"\n⚠️ Exchange par SL/TP nahi laga ({str(e)[:120]}); bot khud monitor kar raha hai"

    async def _protective_fill(self, plan: dict, trade: dict):
        """Agar exchange ne SL ya TP order fill kar diya ho to (outcome, price, order_id)."""
        for key, outcome in (("tp_order_id", "TARGET"), ("sl_order_id", "STOPLOSS")):
            oid = trade.get(key)
            if not oid:
                continue
            st = await self.broker.order_status(plan["symbol"], oid)
            if st.status == "FILLED":
                price = st.avg_price or await self.broker.get_ltp(plan["symbol"])
                return outcome, price, oid
        return None

    async def _cancel_protective(self, plan: dict, trade: dict) -> None:
        for key in ("sl_order_id", "tp_order_id", "tp1_order_id"):
            oid = trade.get(key)
            if not oid:
                continue
            try:
                await self.broker.cancel_order(plan["symbol"], oid)
            except Exception as e:
                self.m.remember("ProtectionAgent", f"Cancel {oid} fail", str(e), plan["id"])
        self.m.update_trade(trade["id"], sl_order_id=None, tp_order_id=None, tp1_order_id=None)

    # ---------- open trade management ----------
    async def _manage(self, plan: dict, trade: dict, ltp: float):
        # 1) Partial booking (TP1) - sabse pehle, taki baaki qty sahi rahe
        filled = await self._tp1(plan, trade, ltp)
        if filled:
            await self._finish(plan, trade, *filled, ltp)
            return
        trade = self.m.open_trade_for(plan["id"])
        # 2) Exchange ne pehle hi SL/TP fill kar diya?
        if trade.get("sl_order_id") or trade.get("tp_order_id"):
            filled = await self._protective_fill(plan, trade)
            if filled:
                outcome, price, oid = filled
                await self._cancel_protective(plan, trade)  # dusra order hatao
                self.m.remember("ProtectionAgent", f"Exchange ne {outcome} order fill kiya",
                                f"Trade #{trade['trade_no']} exit @ {price} (order {oid})", plan["id"])
                await self._finish(plan, trade, outcome, price, oid, ltp)
                return
        # 3) Trailing SL / breakeven: SL ko profit ki taraf khiskao
        filled = await self._trail(plan, trade, ltp)
        if filled:
            await self._finish(plan, trade, *filled, ltp)
            return
        trade = self.m.open_trade_for(plan["id"])
        # 4) Bot ka backup check (LTP se)
        d = self.exit_brain.think(plan, ltp, trade)
        if d.action == "HOLD":
            return
        if trade.get("sl_order_id") or trade.get("tp_order_id"):
            await self._cancel_protective(plan, trade)
            # cancel ke beech exchange ne fill kar diya ho to double exit mat karo
            filled = await self._protective_fill(plan, trade)
            if filled:
                await self._finish(plan, trade, filled[0], filled[1], filled[2], ltp)
                return
        res = await self.broker.market_order(plan["symbol"], opposite(plan["side"]), trade["qty_open"])
        self.m.remember("OrderAgent", f"Exit {opposite(plan['side'])} market order",
                        f"Trade #{trade['trade_no']} {d.action} @ {res.avg_price}", plan["id"])
        await self._finish(plan, trade, d.action, res.avg_price, res.order_id, ltp)

    @staticmethod
    def _tp1_qty(plan: dict, trade: dict) -> float:
        if not plan.get("tp1") or trade.get("tp1_done"):
            return 0
        return round(trade["qty"] * plan["tp1_pct"] / 100, 8)

    async def _tp1(self, plan: dict, trade: dict, ltp: float):
        """TP1 par partial booking. Return: remaining position ka exit (agar SL saath me fill hua)."""
        q1 = self._tp1_qty(plan, trade)
        if not q1:
            return None
        buy = plan["side"] == "BUY"
        fill = None
        oid = trade.get("tp1_order_id")
        if oid:
            st = await self.broker.order_status(plan["symbol"], oid)
            if st.status == "FILLED":
                fill = (st.avg_price or plan["tp1"], oid)
        crossed = ltp >= plan["tp1"] if buy else ltp <= plan["tp1"]
        if not fill and crossed:
            if oid:
                try:
                    await self.broker.cancel_order(plan["symbol"], oid)
                except Exception as e:
                    self.m.remember("ProtectionAgent", f"TP1 order {oid} cancel fail", str(e), plan["id"])
                st = await self.broker.order_status(plan["symbol"], oid)
                if st.status == "FILLED":
                    fill = (st.avg_price or plan["tp1"], oid)
            if not fill:
                res = await self.broker.market_order(plan["symbol"], opposite(plan["side"]), q1)
                fill = (res.avg_price, res.order_id)
        if not fill:
            return None
        price, oid = fill
        part = self._pnl(plan, trade["entry_fill"], price, q1)
        left = round(trade["qty_open"] - q1, 8)
        be = trade["entry_fill"]
        better = be > trade["current_sl"] if buy else be < trade["current_sl"]
        new_sl = be if better else trade["current_sl"]
        self.m.update_trade(trade["id"], tp1_done=1, tp1_order_id=None, qty_open=left,
                            realized_pnl=(trade.get("realized_pnl") or 0) + part, current_sl=new_sl)
        self.m.remember("PartialBrain", f"TP1 {plan['tp1']} hit, {q1} book @ {price}",
                        f"PnL {part:.4f} book; baaki {left} target tak, SL -> {new_sl} (breakeven)", plan["id"])
        await self._notify(f"💰 Plan #{plan['id']} trade #{trade['trade_no']}: TP1 par {q1} book @ {price} "
                           f"(PnL {part:.4f})\nBaaki {left} target {plan['target']} tak, SL → {new_sl}")
        trade = self.m.get_trade(trade["id"])
        if trade.get("sl_order_id"):
            return await self._replace_stop(plan, trade)  # nayi qty + breakeven price
        return None

    async def _trail(self, plan: dict, trade: dict, ltp: float):
        if not (plan.get("breakeven_r") or plan.get("trail_r")):
            # trailing off ho tab bhi best price (MFE) yaad rakho: learning ke kaam aata hai
            best = trade.get("best_price") or trade["entry_fill"]
            best = max(best, ltp) if plan["side"] == "BUY" else min(best, ltp)
            if best != trade.get("best_price"):
                self.m.update_trade(trade["id"], best_price=best)
            return None
        new_sl, best, note = self.trail_brain.think(plan, trade, ltp)
        if best != trade["best_price"]:
            self.m.update_trade(trade["id"], best_price=best)
        if new_sl is None:
            return None
        old_sl = trade["current_sl"]
        self.m.update_trade(trade["id"], current_sl=new_sl)
        self.m.remember("TrailBrain", f"Best price {best}, SL {old_sl}", f"SL -> {new_sl} ({note})", plan["id"])
        await self._notify(f"🟢 Plan #{plan['id']} trade #{trade['trade_no']}: SL {old_sl} → {new_sl} ({note})")
        if trade.get("sl_order_id"):
            return await self._replace_stop(plan, {**trade, "current_sl": new_sl})
        return None

    async def _replace_stop(self, plan: dict, trade: dict):
        """Exchange ka SL order naye price par badlo. Purana fill ho chuka ho to wahi exit return karo."""
        old = trade["sl_order_id"]
        try:
            await self.broker.cancel_order(plan["symbol"], old)
        except Exception as e:
            self.m.remember("ProtectionAgent", f"Old SL {old} cancel fail", str(e), plan["id"])
        st = await self.broker.order_status(plan["symbol"], old)
        if st.status == "FILLED":
            price = st.avg_price or await self.broker.get_ltp(plan["symbol"])
            await self._cancel_protective(plan, trade)
            return "STOPLOSS", price, old
        try:
            oid = await self.broker.stop_order(plan["symbol"], opposite(plan["side"]), trade["qty_open"],
                                               trade["current_sl"])
            self.m.update_trade(trade["id"], sl_order_id=oid)
        except Exception as e:
            self.m.update_trade(trade["id"], sl_order_id=None)
            self.m.remember("ProtectionAgent", "Naya SL order fail", f"Bot khud SL monitor karega: {e}", plan["id"])
            await self._notify(f"⚠️ Plan #{plan['id']}: exchange par naya SL nahi laga, bot monitor kar raha hai")
        return None

    async def _finish(self, plan: dict, trade: dict, outcome: str, price: float, order_id: str, ltp: float):
        trade = self.m.get_trade(trade["id"]) or trade
        if outcome == "STOPLOSS" and trade.get("current_sl") not in (None, plan["stoploss"]):
            outcome = "TRAILING"  # SL khisak chuka tha (breakeven / trailing)
        if trade.get("tp1_done") and outcome != "TARGET":
            outcome = "PARTIAL"   # TP1 book ho chuka tha, baaki SL/breakeven par nikla
        pnl = (trade.get("realized_pnl") or 0) + self._pnl(plan, trade["entry_fill"], price, trade["qty_open"])
        self.m.close_trade(trade["id"], order_id, price, outcome, pnl)
        self.m.update_trade(trade["id"], qty_open=0)
        await self._learn_from(plan["id"], trade["id"])
        plan = self.m.get_plan(plan["id"])
        r = self.repeat_brain.think(plan, outcome)
        icon = {"TARGET": "🎯", "PARTIAL": "🎯", "TRAILING": "🟢" if pnl >= 0 else "🔴"}.get(outcome, "🔴")
        await self._notify(f"{icon} Trade #{trade['trade_no']} {outcome} - plan #{plan['id']}\n"
                           f"{plan['symbol']} exit @ {price}, PnL {pnl:.4f}\n"
                           + ("🔁 Order repeat: agla trade arm" if r.action == "REPEAT" else "✅ System band"))
        if r.action == "REPEAT":
            self.m.update_plan(plan["id"], status="ARMED",
                               trigger_dir=EntryBrain.direction(plan["entry"], ltp))
        else:
            self.m.update_plan(plan["id"], status="CLOSED", close_reason=r.reason)

    @staticmethod
    def _pnl(plan, entry_fill, exit_fill, qty=None) -> float:
        diff = exit_fill - entry_fill if plan["side"] == "BUY" else entry_fill - exit_fill
        return diff * (plan["quantity"] if qty is None else qty)
