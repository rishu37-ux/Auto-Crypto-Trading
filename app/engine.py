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
from .brokers.base import Broker, OrderResult, OrderUnknown
from .execution import ENTRY_TYPES, ExecutionBrain, limit_price, slippage_pct
from .memory import BrainMemory
from .precision import PrecisionBrain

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
        self.execb = ExecutionBrain(memory, self.settings)
        self.prec = PrecisionBrain(memory, self.settings)
        self.last_ltp: dict[str, float] = {}
        self.stream = None           # optional PriceStream (WebSocket)
        self.learner = None          # optional LearningSystem (adaptive brains)
        self.min_tick_gap = 0.5      # WebSocket ticks par bhi REST calls ki limit
        self._wake: asyncio.Event | None = None
        self._watch: set[str] = set()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self.last_tick: float | None = None

    # ---------- public ----------
    async def _notify(self, text: str):
        if self.notifier:
            await self.notifier.send(text)

    async def create_plan(self, symbol, side, entry, stoploss, target, quantity, max_trades=3,
                          valid_hours: float | None = None, breakeven_r: float | None = None,
                          trail_r: float | None = None, tp1: float | None = None,
                          tp1_pct: float | None = None, order_type: str | None = None) -> dict:
        symbol, side = symbol.strip().upper(), side.strip().upper()
        if order_type and order_type not in ENTRY_TYPES:
            raise ValueError(f"order_type {' / '.join(ENTRY_TYPES)} me se")
        self.risk_brain_check_new_plan()
        d = self.input_brain.think(symbol, side, entry, stoploss, target, quantity, max_trades)
        if d.action != "ACCEPT":
            raise ValueError(d.reason)
        if tp1:
            tp1_pct = tp1_pct or 50
        chk = self.prec.check_plan(symbol, side, entry, stoploss, target, quantity, tp1, tp1_pct)
        entry, stoploss, target, quantity, tp1 = (chk["entry"], chk["stoploss"], chk["target"], chk["quantity"],
                                                  chk["tp1"])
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
                           tp1=tp1 or None, tp1_pct=tp1_pct if tp1 else None, context=json.dumps(context),
                           order_type=order_type or None)
        if chk["notes"]:
            self.m.remember("PrecisionBrain", f"Plan #{plan_id} exchange ke niyam par",
                            "; ".join(chk["notes"]), plan_id)
        if coach and coach.get("messages"):
            self.m.remember("CoachBrain", f"Plan #{plan_id} se pehle purane sabak",
                            " | ".join(m["text"] for m in coach["messages"])[:900], plan_id)
        direction = EntryBrain.direction(entry, ltp)
        self.m.update_plan(plan_id, trigger_dir=direction)
        self.m.remember("Engine", f"Plan #{plan_id} armed, LTP {ltp}",
                        f"Entry trigger jab LTP {'>=' if direction == 'UP' else '<='} {entry}"
                        + (f", valid {valid_hours}h" if valid_hours else "")
                        + f", entry order: {self.execb.entry_type({'order_type': order_type})}", plan_id)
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
            try:
                await self._cancel(p["id"], True, "Daily loss limit hit")
            except ValueError as e:
                self.m.remember("RiskBrain", f"Plan #{p['id']} abhi band nahi hua", str(e), p["id"])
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
                try:
                    await self._cancel(p["id"], True, "STOP ALL (kill switch)")
                except ValueError as e:  # ek plan atka to baaki band karte raho
                    self.m.remember("Engine", f"STOP ALL: plan #{p['id']} abhi band nahi hua", str(e), p["id"])
            return len(plans)

    async def _cancel(self, plan_id: int, square_off: bool, reason: str) -> dict:
        plan = self.m.get_plan(plan_id)
        if not plan or plan["status"] not in ("ARMED", "IN_TRADE"):
            raise ValueError("Plan active nahi hai")
        if plan.get("entry_order_id"):  # exchange par pada entry order hatao (beech me bhar gaya ho to trade)
            qty, px, oid = await self._cancel_entry_order(plan)
            if qty:
                await self._open_entry(plan, px, qty, oid, plan["entry_order_kind"], plan["entry_order_at"])
        trade = self.m.open_trade_for(plan_id)
        if trade:
            await self._cancel_protective(plan, trade)
        if trade and square_off:
            qty = trade["qty_open"] if trade.get("qty_open") is not None else plan["quantity"]
            try:
                res = await self._order(plan, "square", opposite(plan["side"]), qty, "MARKET", reduce_only=True,
                                        trade_id=trade["id"], reason=reason)
            except OrderUnknown:
                raise ValueError("Square-off order ka jawab nahi aaya. GuardAgent exchange se pakka kar raha hai: "
                                 "dobara order NAHI bheja (double se bachav). Thodi der me dekho.")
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
        self.last_tick = time.time()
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
                    if isinstance(e, OrderUnknown):
                        log.warning("plan %s: order unknown, GuardAgent will verify: %s", plan["id"], e)
                    else:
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
        if await self._resolve_intents(plan):
            return  # adhoora order pakka hone tak is plan par naya order nahi
        plan = self.m.get_plan(plan["id"])
        if plan["status"] not in ("ARMED", "IN_TRADE"):
            return
        if plan["status"] == "ARMED":
            if plan.get("entry_order_id"):
                await self._watch_entry_order(plan, ltp)
                return
            if plan.get("expires_at") and time.time() > plan["expires_at"]:
                await self._expire(plan)
                return
            left = self._cooldown_left(plan)
            if left > 0:  # volatility thandi hone do: exchange par bhi abhi entry order nahi
                key = f"cooldown_noted:{plan['id']}:{plan['trades_done']}"
                if not self.m.kv_get(key):
                    self.m.kv_set(key, 1)
                    at = time.strftime("%H:%M", time.gmtime(time.time() + left + 5.5 * 3600))
                    self.m.remember("CooldownBrain", f"Trade #{plan['trades_done'] + 1} ke liye ruko",
                                    f"Pichhli entry se {self._num('reentry_gap_min'):g} min ka gap: agli entry {at} IST "
                                    "ke baad (volatility thandi hone do)", plan["id"])
                    await self._notify(f"⏸️ Plan #{plan['id']}: trade #{plan['trades_done'] + 1} ki entry {at} IST "
                                       f"ke baad (entry-to-entry {self._num('reentry_gap_min'):g} min gap)")
                return
            mode = self.execb.entry_type(plan)
            if mode in ("stop_market", "stop_limit") and not plan.get("exec_fallback"):
                hit = ltp >= plan["entry"] if plan["trigger_dir"] == "UP" else ltp <= plan["entry"]
                if not hit:  # entry abhi door hai: order pehle se exchange par rakh do
                    await self._place_resting_entry(plan, mode)
                    return
                mode = "auto"  # price pehle hi entry paar: stop rakhna bekaar, limit/market se lo
            d = self.entry_brain.think(plan, ltp)
            if d.action == "ENTER":
                await self._enter(plan, ltp, "auto" if mode in ("stop_market", "stop_limit") else mode)
        elif plan["status"] == "IN_TRADE":
            trade = self.m.open_trade_for(plan["id"])
            if trade is None:  # data mismatch se bachao
                self.m.update_plan(plan["id"], status="ARMED")
                return
            await self._manage(plan, trade, ltp)

    # ---------- entry ----------
    async def _expire(self, plan: dict):
        reason = "Valid time khatam, entry trigger nahi hua"
        self.m.update_plan(plan["id"], status="EXPIRED", close_reason=reason)
        self.m.remember("Engine", f"Plan #{plan['id']} expiry check", "EXPIRED - " + reason, plan["id"])
        await self._notify(f"⌛ Plan #{plan['id']} EXPIRED: {reason}")

    async def _enter(self, plan: dict, ltp: float | None = None, mode: str = "market"):
        """Trigger ke baad entry. market = seedha; limit/auto = limit (entry + buffer), na bhare to fallback."""
        if mode in ("limit", "auto"):
            lp = await self._entry_limit(plan)
            try:
                res = await self._order(plan, "entry", plan["side"], plan["quantity"], "LIMIT", price=lp,
                                        entry_kind="T:LIMIT")
            except NotImplementedError:
                res = None  # broker limit nahi rakhta: market
            if res is not None:
                if res.status == "FILLED":
                    return await self._open_entry(plan, res.avg_price or lp, plan["quantity"], res.order_id, "T:LIMIT",
                                                  time.time())
                self.m.update_plan(plan["id"], entry_order_id=res.order_id, entry_order_kind="T:LIMIT",
                                   entry_order_at=time.time(), entry_order_price=lp)
                self.m.remember("ExecutionAgent", f"Trigger hua, LTP {ltp}",
                                f"LIMIT {plan['side']} @ {lp} laga (order {res.order_id}); "
                                f"{self.execb.num('limit_wait_sec'):g}s me na bhare to {self.execb.get('limit_fallback')}",
                                plan["id"])
                return None
        res = await self._order(plan, "entry", plan["side"], plan["quantity"], "MARKET", entry_kind="MARKET")
        return await self._open_entry(plan, res.avg_price, plan["quantity"], res.order_id, "MARKET", time.time())

    # ---------- entry buffer (points / %) ----------
    @staticmethod
    def _beyond(side: str, price: float, off: float) -> float:
        """BUY: price + off (upar), SELL: price - off (neeche)."""
        return round(price + off if side == "BUY" else price - off, 10)

    async def _inr_rate(self, symbol: str) -> float:
        """INR pair ke liye USDT -> INR: live implied rate (BTCINR / BTCUSDT), na mile to settings wala."""
        base = symbol[:-3]
        try:
            inr, usdt = await self._price(symbol), await self._price(base + "USDT")
            if inr > 0 and usdt > 0:
                rate = inr / usdt
                self.m.kv_set("usdt_inr_implied", rate)
                return rate
        except Exception as e:
            log.warning("implied rate failed: %s", e)
        rate = self._num("usdt_inr_rate")
        if rate <= 0:
            raise ValueError(f"{symbol}: {base}USDT ka live price nahi mila, INR rate pata nahi. "
                             "Settings > Order types me 'USDT-INR rate' bharo")
        return rate

    async def _offsets(self, plan: dict) -> tuple[float, float]:
        """(trigger offset, limit offset) symbol ki currency me. pct mode = (0, 0): purana % buffer."""
        if self.execb.get("entry_offset_unit") != "pts":
            return 0.0, 0.0
        trig, lim = self.execb.num("stop_trigger_offset"), self.execb.num("stop_limit_offset")
        if plan["symbol"].endswith("INR") and (trig or lim):
            rate = await self._inr_rate(plan["symbol"])
            trig, lim = trig * rate, lim * rate
            self.m.remember("ExecutionAgent", f"{plan['symbol']} INR pair: points USDT -> INR",
                            f"rate {rate:.2f} (live BTCINR/BTCUSDT): trigger {trig:.0f}, buffer {lim:.0f} INR", plan["id"])
        return trig, lim

    async def _entry_limit(self, plan: dict) -> float:
        _, lim = await self._offsets(plan)
        if lim:
            return self._beyond(plan["side"], plan["entry"], lim)
        return round(limit_price(plan["side"], plan["entry"], self.execb.num("limit_buffer_pct")), 10)

    def _cooldown_left(self, plan: dict) -> float:
        """Pichhli ENTRY se agli entry tak kam se kam reentry_gap_min (SL se nahi, entry se ginti)."""
        gap = self._num("reentry_gap_min") * 60
        if not gap or not plan["trades_done"]:
            return 0.0
        trades = self.m.trades_for(plan["id"])
        last = max((t.get("entry_time") or 0) for t in trades) if trades else 0
        return max(0.0, last + gap - time.time())

    async def _place_resting_entry(self, plan: dict, mode: str):
        """Entry order pehle se exchange par: breakout = stop, pullback = limit."""
        side, entry = plan["side"], plan["entry"]
        breakout = (side == "BUY") == (plan["trigger_dir"] == "UP")
        try:
            if not breakout:
                kind, args = "R:LIMIT", dict(kind="LIMIT", price=entry)
            elif mode == "stop_limit":
                trig, lim = await self._offsets(plan)
                sp = self._beyond(side, entry, trig)
                lp = self._beyond(side, entry, lim) if lim else round(
                    limit_price(side, entry, self.execb.num("limit_buffer_pct")), 10)
                kind, args = "R:STOP_LIMIT", dict(kind="STOP_LIMIT", price=lp, stop_price=sp)
            else:
                trig, _ = await self._offsets(plan)
                kind, args = "R:STOP_MARKET", dict(kind="STOP_MARKET", stop_price=self._beyond(side, entry, trig))
            res = await self._order(plan, "entry", side, plan["quantity"], entry_kind=kind, **args)
        except OrderUnknown:
            raise  # laga ya nahi pata nahi: fallback mat karo, GuardAgent pakka karega
        except Exception as e:
            self.m.update_plan(plan["id"], exec_fallback=1)
            self.m.remember("ExecutionAgent", f"Exchange par entry order nahi laga ({mode})",
                            f"Ab bot khud trigger dekhega (limit/market): {e}", plan["id"])
            await self._notify(f"⚠️ Plan #{plan['id']}: exchange par {mode} entry nahi laga, bot trigger se lega. {str(e)[:150]}")
            return None
        if res.status == "FILLED":
            return await self._open_entry(plan, res.avg_price or entry, plan["quantity"], res.order_id, kind, time.time())
        self.m.update_plan(plan["id"], entry_order_id=res.order_id, entry_order_kind=kind,
                           entry_order_at=time.time(), entry_order_price=args.get("price") or entry)
        self.m.remember("ExecutionAgent", f"Trade #{plan['trades_done'] + 1} entry exchange par",
                        f"{kind[2:]} {side} @ {entry}" + (f" (trigger {args['stop_price']}, limit {args['price']})"
                                                           if kind == "R:STOP_LIMIT" else f" (trigger {args['stop_price']})")
                        + f" order {res.order_id}: bot band ho tab bhi trigger hoga", plan["id"])
        return None

    async def _cancel_entry_order(self, plan: dict):
        """Entry order cancel. Return (bhari qty, price, order_id); beech me bhar gaya ho to wo bhi."""
        oid = plan["entry_order_id"]
        try:
            await self.broker.cancel_order(plan["symbol"], oid)
        except Exception as e:
            self.m.remember("ExecutionAgent", f"Entry order {oid} cancel fail", str(e), plan["id"])
        st = await self.broker.order_status(plan["symbol"], oid)
        self.m.update_plan(plan["id"], entry_order_id=None, entry_order_kind=None, entry_order_at=None,
                           entry_order_price=None)
        qty = plan["quantity"] if st.status == "FILLED" else (st.filled_qty or 0)
        return qty, st.avg_price or plan["entry_order_price"] or plan["entry"], oid

    async def _watch_entry_order(self, plan: dict, ltp: float):
        kind, oid = plan["entry_order_kind"], plan["entry_order_id"]
        st = await self.broker.order_status(plan["symbol"], oid)
        if st.status == "FILLED":
            self.m.update_plan(plan["id"], entry_order_id=None, entry_order_kind=None)
            return await self._open_entry(plan, st.avg_price or plan["entry_order_price"] or plan["entry"],
                                          st.filled_qty or plan["quantity"], oid, kind, plan["entry_order_at"])
        if st.status == "CANCELLED":
            self.m.update_plan(plan["id"], entry_order_id=None, entry_order_kind=None, exec_fallback=1)
            if st.filled_qty:
                return await self._open_entry(plan, st.avg_price or plan["entry"], st.filled_qty, oid, kind,
                                              plan["entry_order_at"])
            self.m.remember("ExecutionAgent", f"Exchange ne entry order {oid} cancel/reject kiya",
                            "Ab bot khud trigger dekhega", plan["id"])
            return None
        if plan.get("expires_at") and time.time() > plan["expires_at"]:
            qty, px, _ = await self._cancel_entry_order(plan)
            if qty:
                return await self._open_entry(plan, px, qty, oid, kind, plan["entry_order_at"])
            return await self._expire(plan)
        waited = time.time() - (plan["entry_order_at"] or time.time())
        side, lp = plan["side"], plan["entry_order_price"] or plan["entry"]
        if kind == "T:LIMIT":
            stuck = waited >= self.execb.num("limit_wait_sec")
        elif kind == "R:STOP_LIMIT":  # trigger hua par price limit ke paar nikal gaya (gap)
            stuck = ltp > lp if side == "BUY" else ltp < lp
        else:
            stuck = False
        if not stuck:
            return None
        qty, px, _ = await self._cancel_entry_order(plan)
        if qty:  # cancel ke beech bhar gaya / partial
            return await self._open_entry(plan, px, qty, oid, kind, plan["entry_order_at"])
        self.execb.record(plan, "entry", kind[2:] if kind.startswith("R:STOP") else "LIMIT", side, plan["entry"],
                          None, False, waited)
        slip = slippage_pct(side, plan["entry"], ltp)
        max_slip = self.execb.num("max_slippage_pct")
        if self.execb.get("limit_fallback") == "market" and slip <= max_slip and not self._beyond_sl(plan, ltp):
            self.m.remember("ExecutionAgent", f"{kind[2:]} {waited:.0f}s me nahi bhara",
                            f"Fallback MARKET (LTP {ltp}, entry se {slip:.2f}% door, limit {max_slip}%)", plan["id"])
            res = await self._order(plan, "entry", side, plan["quantity"], "MARKET", entry_kind="MARKET")
            return await self._open_entry(plan, res.avg_price, plan["quantity"], res.order_id, "MARKET", time.time())
        if kind.startswith("R:"):
            self.m.update_plan(plan["id"], exec_fallback=1)
        self.m.remember("ExecutionAgent", f"{kind[2:]} nahi bhara, LTP {ltp} entry se {slip:.2f}% door",
                        "Price ka peechha nahi kiya: plan ARMED, price entry ke paas aaye to dobara", plan["id"])
        return None

    @staticmethod
    def _beyond_sl(plan: dict, ltp: float) -> bool:
        return ltp <= plan["stoploss"] if plan["side"] == "BUY" else ltp >= plan["stoploss"]

    async def _open_entry(self, plan: dict, fill: float, qty: float, order_id: str, kind: str, placed_at: float | None):
        plan = self.m.get_plan(plan["id"])
        n = plan["trades_done"] + 1
        tid = self.m.open_trade(plan["id"], n, order_id, fill, qty, plan["stoploss"])
        self.m.update_plan(plan["id"], status="IN_TRADE", trades_done=n, entry_order_id=None, entry_order_kind=None,
                           entry_order_at=None, entry_order_price=None)
        label = kind[2:] if kind[:2] in ("T:", "R:") else kind
        rec_kind = "R:LIMIT" if kind == "R:LIMIT" else label
        self.execb.record(plan, "entry", rec_kind, plan["side"], plan["entry"], fill, True,
                          time.time() - (placed_at or time.time()))
        slip = slippage_pct(plan["side"], plan["entry"], fill)
        self.m.remember("OrderAgent", f"{plan['side']} {label} entry",
                        f"Trade #{n} filled @ {fill} qty {qty} (order {order_id}), slippage {slip:+.3f}%", plan["id"])
        prot = ""
        if self.broker.protective:
            prot = await self._place_protective(plan, self.m.open_trade_for(plan["id"]))
        await self._notify(f"🔵 Trade #{n} ENTRY - plan #{plan['id']}\n{plan['side']} {plan['symbol']} "
                           f"@ {fill} ({label})\nSL {plan['stoploss']} | TP {plan['target']}{prot}")
        return tid

    # ---------- exit order types ----------
    async def _sl_order(self, plan: dict, qty: float, sl: float, trade_id: int | None = None) -> str:
        side = opposite(plan["side"])
        if self.execb.get("sl_exit_type") == "stop_limit":
            lp = round(limit_price(side, sl, self.execb.num("limit_buffer_pct") * 2), 10)
            return (await self._order(plan, "sl", side, qty, "STOP_LIMIT", price=lp, stop_price=sl,
                                      reduce_only=True, trade_id=trade_id)).order_id
        return (await self._order(plan, "sl", side, qty, "STOP_MARKET", stop_price=sl, reduce_only=True,
                                  trade_id=trade_id)).order_id

    async def _tp_order(self, plan: dict, qty: float, price: float, trade_id: int | None = None,
                        purpose: str = "tp") -> str:
        side = opposite(plan["side"])
        if self.execb.get("tp_exit_type") == "limit":
            return (await self._order(plan, purpose, side, qty, "LIMIT", price=price, reduce_only=True,
                                      trade_id=trade_id)).order_id
        return (await self._order(plan, purpose, side, qty, "TAKE_PROFIT", stop_price=price, reduce_only=True,
                                  trade_id=trade_id)).order_id

    # ---------- GuardAgent: har order ek hi baar (duplicate se bachav) ----------
    def _intents(self, plan_id: int) -> dict:
        try:
            return json.loads(self.m.kv_get(f"intents:{plan_id}") or "{}")
        except ValueError:
            return {}

    def _intent_set(self, plan_id: int, cid: str, data: dict | None) -> None:
        cur = self._intents(plan_id)
        if data is None:
            cur.pop(cid, None)
        else:
            cur[cid] = data
        self.m.kv_set(f"intents:{plan_id}", json.dumps(cur) if cur else None)

    def pending_intents(self) -> list[dict]:
        out = []
        for p in self.m.active_plans():
            for cid, it in self._intents(p["id"]).items():
                out.append({"plan_id": p["id"], "client_id": cid, **it})
        return out

    async def _order(self, plan: dict, purpose: str, side: str, qty: float, kind: str, price: float | None = None,
                     stop_price: float | None = None, reduce_only: bool = False, **meta) -> OrderResult:
        """Saare orders yahin se: PrecisionBrain rounding + client order id + 'irada' (intent) memory me.
        Jawab na aaye (timeout / 5xx) to OrderUnknown: irada bacha rehta hai aur agle tick GuardAgent
        exchange se client id se pakka karta hai. Dobara order kabhi andha nahi bhejte."""
        sym = plan["symbol"]
        q = self.prec.qty(sym, qty)
        if q <= 0:
            raise ValueError(f"{purpose} qty {qty} exchange ke qty step par 0 ho gayi")
        price, stop_price = self.prec.price(sym, price), self.prec.price(sym, stop_price)
        self._cid_seq = (getattr(self, "_cid_seq", 0) + 1) % 1000
        cid = f"ac{plan['id']}{purpose[:3]}{int(time.time() * 1000) % 10 ** 10}{self._cid_seq:03d}"
        self._intent_set(plan["id"], cid, {"purpose": purpose, "side": side, "qty": q, "kind": kind, "price": price,
                                           "stop_price": stop_price, "at": time.time(), **meta})
        try:
            res = await self.broker.place_order(sym, side, q, kind, price=price, stop_price=stop_price,
                                                reduce_only=reduce_only, client_id=cid)
        except OrderUnknown as e:
            self.m.remember("GuardAgent", f"{purpose} {kind} {side} {q}: jawab nahi aaya",
                            f"{e}. Dobara NAHI bheja; client id {cid} se exchange par dhoondhenge", plan["id"])
            await self._notify(f"⚠️ Plan #{plan['id']}: {purpose} order ka jawab nahi aaya ({str(e)[:120]}). "
                               "Double order se bachne ke liye dobara nahi bheja; exchange se pakka kar raha hoon.")
            raise
        except Exception:
            self._intent_set(plan["id"], cid, None)  # saaf error = order laga hi nahi
            raise
        self._intent_set(plan["id"], cid, None)
        return res

    async def _resolve_intents(self, plan: dict) -> bool:
        """Adhoore orders ka faisla. True = abhi pakka nahi, is plan par naya order mat bhejo."""
        intents = self._intents(plan["id"])
        if not intents:
            return False
        wait = self._num("guard_wait_sec") or 30
        blocked = False
        for cid, it in intents.items():
            try:
                res = await self.broker.find_order(plan["symbol"], cid)
            except NotImplementedError:
                res = "unsupported"
            except Exception as e:
                log.warning("find_order %s failed: %s", cid, e)
                blocked = True
                continue
            age = time.time() - it.get("at", 0)
            if res is None or res == "unsupported" or res.status == "CANCELLED":
                if age < wait and res != "unsupported":
                    blocked = True
                    continue
                self._intent_set(plan["id"], cid, None)
                msg = ("exchange par nahi mila: order laga hi nahi" if res is None else
                       "exchange ne cancel / reject kiya" if res != "unsupported" else
                       "broker client-id se dhoondh nahi sakta: exchange app me khud check karo")
                self.m.remember("GuardAgent", f"{it['purpose']} order {cid}", msg + "; ab normal flow", plan["id"])
                if res == "unsupported":
                    await self._notify(f"⚠️ Plan #{plan['id']}: {it['purpose']} order pakka nahi ho saka. {msg}")
                continue
            if res.status == "OPEN" and it["purpose"] in ("exit", "square", "tp1"):
                blocked = True  # market order abhi bhar raha hai: agle tick dobara dekho
                continue
            self._intent_set(plan["id"], cid, None)
            self.m.remember("GuardAgent", f"{it['purpose']} order {cid} exchange par mila ({res.status})",
                            f"order {res.order_id}: dobara nahi bheja, isi ko apnaya", plan["id"])
            stop = await self._adopt(plan, it, res)
            blocked = blocked or stop
        return blocked

    async def _adopt(self, plan: dict, it: dict, res: OrderResult) -> bool:
        """Mila hua order system me jodo. True = is tick plan ko aage mat chalao."""
        plan = self.m.get_plan(plan["id"])
        purpose, trade = it["purpose"], self.m.open_trade_for(plan["id"])
        px = res.avg_price or it.get("price") or it.get("stop_price") or plan["entry"]
        if purpose == "entry":
            if plan["status"] != "ARMED" or plan.get("entry_order_id"):
                if res.status == "OPEN":
                    await self.broker.cancel_order(plan["symbol"], res.order_id)
                return True
            if res.status == "FILLED":
                await self._open_entry(plan, px, it["qty"], res.order_id, it.get("entry_kind") or "MARKET", it["at"])
            else:
                self.m.update_plan(plan["id"], entry_order_id=res.order_id, entry_order_kind=it.get("entry_kind"),
                                   entry_order_at=it["at"], entry_order_price=it.get("price") or plan["entry"])
            return True
        field = {"sl": "sl_order_id", "tp": "tp_order_id", "tp1o": "tp1_order_id"}.get(purpose)
        if field:  # exchange par pada protective order
            if trade and trade["id"] == it.get("trade_id") and not trade.get(field):
                self.m.update_trade(trade["id"], **{field: res.order_id})
            elif res.status == "OPEN":
                await self.broker.cancel_order(plan["symbol"], res.order_id)  # anaath order hatao
            return False
        if not trade or trade["id"] != it.get("trade_id"):
            return False
        if purpose == "exit":
            self._record_exit(plan, trade, it["outcome"], px, "bot")
            await self._finish(plan, trade, it["outcome"], px, res.order_id, px)
        elif purpose == "square":
            self.m.close_trade(trade["id"], res.order_id, px, "CANCELLED",
                               (trade.get("realized_pnl") or 0) + self._pnl(plan, trade["entry_fill"], px, it["qty"]))
            await self._learn_from(plan["id"], trade["id"])
            self.m.update_plan(plan["id"], status="CANCELLED", close_reason=it.get("reason") or "Square-off")
            await self._notify(f"⛔ Plan #{plan['id']} CANCELLED (square-off @ {px} exchange se pakka hua)")
        elif purpose == "tp1":
            filled = await self._apply_tp1(plan, trade, px, res.order_id, it["qty"])
            if filled:
                await self._finish(plan, trade, *filled, px)
        return True

    # ---------- broker-side protective orders ----------
    async def _place_protective(self, plan: dict, trade: dict) -> str:
        """Exchange par stop + target orders. Fail ho to bot khud monitor karta rahega."""
        exit_side = opposite(plan["side"])
        qty = trade["qty_open"]
        q1 = self._tp1_qty(plan, trade)
        ids = {}
        try:
            ids["sl_order_id"] = await self._sl_order(plan, qty, trade["current_sl"], trade["id"])
            ids["tp_order_id"] = await self._tp_order(plan, round(qty - q1, 10), plan["target"], trade["id"])
            if q1:
                ids["tp1_order_id"] = await self._tp_order(plan, q1, plan["tp1"], trade["id"], "tp1o")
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
                self._record_exit(plan, trade, outcome, price, "exchange")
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
        res = await self._order(plan, "exit", opposite(plan["side"]), trade["qty_open"], "MARKET", reduce_only=True,
                                trade_id=trade["id"], outcome=d.action)
        self._record_exit(plan, trade, d.action, res.avg_price, "bot")
        self.m.remember("OrderAgent", f"Exit {opposite(plan['side'])} market order",
                        f"Trade #{trade['trade_no']} {d.action} @ {res.avg_price}", plan["id"])
        await self._finish(plan, trade, d.action, res.avg_price, res.order_id, ltp)

    def _record_exit(self, plan: dict, trade: dict, outcome: str, price: float, by: str) -> None:
        try:
            if outcome == "STOPLOSS":
                kind = "MARKET" if by == "bot" else ("STOP_LIMIT" if self.execb.get("sl_exit_type") == "stop_limit"
                                                     else "STOP_MARKET")
                self.execb.record(plan, "sl", kind, opposite(plan["side"]), trade["current_sl"] or plan["stoploss"],
                                  price, True)
            elif outcome == "TARGET":
                kind = "MARKET" if by == "bot" else ("LIMIT" if self.execb.get("tp_exit_type") == "limit"
                                                     else "TAKE_PROFIT")
                self.execb.record(plan, "tp", kind, opposite(plan["side"]), plan["target"], price, True)
        except Exception:
            log.exception("exec record failed")

    def _tp1_qty(self, plan: dict, trade: dict) -> float:
        if not plan.get("tp1") or trade.get("tp1_done"):
            return 0
        return self.prec.qty(plan["symbol"], round(trade["qty"] * plan["tp1_pct"] / 100, 10))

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
                res = await self._order(plan, "tp1", opposite(plan["side"]), q1, "MARKET", reduce_only=True,
                                        trade_id=trade["id"])
                fill = (res.avg_price, res.order_id)
        if not fill:
            return None
        return await self._apply_tp1(plan, trade, fill[0], fill[1], q1)

    async def _apply_tp1(self, plan: dict, trade: dict, price: float, oid: str, q1: float):
        buy = plan["side"] == "BUY"
        part = self._pnl(plan, trade["entry_fill"], price, q1)
        left = round(trade["qty_open"] - q1, 10)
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
            oid = await self._sl_order(plan, trade["qty_open"], trade["current_sl"], trade["id"])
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
        best = trade.get("best_price") or trade["entry_fill"]
        best = max(best, price) if plan["side"] == "BUY" else min(best, price)
        if best != trade.get("best_price"):  # exit price tak gaya to wo bhi MFE me (learning)
            self.m.update_trade(trade["id"], best_price=best)
            trade = {**trade, "best_price": best}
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
