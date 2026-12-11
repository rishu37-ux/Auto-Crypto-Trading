"""Telegram se bot control: dashboard khole bina plan arm / cancel / status.

Sirf Settings me saved CHAT ID se aaye message maane jaate hain.
Paise wale commands (/arm, /cancel, /stopall) seedhe nahi chalte: bot ek 4-digit
code bhejta hai, aur `/confirm CODE` (2 minute ke andar) bhejne par hi chalte hain.
"""
import asyncio
import logging
import random
import time

import httpx

from .analysis import suggest

log = logging.getLogger("telegram")

HELP = """🤖 Commands
/status - active plans, LTP, aaj ka PnL
/plans - last 5 plans
/pnl - overall stats
/suggest BTCUSDT - daily candle se setup
/arm BTCUSDT BUY 100 95 110 0.01 [max_trades] [valid_hours]
/cancel 12 - plan #12 cancel (position square-off)
/stopall - sab band (kill switch)
/lessons - bot ne trades se kya seekha
/review - kal ka daily review
/confirm 1234 - upar wale command ko confirm karo"""


class TelegramCommander:
    def __init__(self, cfg: dict, engine, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self.engine = engine
        self._transport = transport
        self._offset = 0
        self.pending: dict[str, dict] = {}
        self._task: asyncio.Task | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("telegram_token") and self.cfg.get("telegram_chat_id"))

    # ---------- command handling ----------
    async def handle(self, chat_id, text: str) -> str | None:
        if str(chat_id) != str(self.cfg.get("telegram_chat_id")):
            return None  # anjaan chat: chup
        parts = (text or "").strip().split()
        if not parts or not parts[0].startswith("/"):
            return "Command samajh nahi aaya. /help"
        cmd, args = parts[0].split("@")[0].lower(), parts[1:]
        m = self.engine.m
        try:
            if cmd in ("/start", "/help"):
                return HELP
            if cmd == "/status":
                return self._status()
            if cmd == "/plans":
                rows = m.all_plans(5)
                return "\n".join(self._plan_line(p) for p in rows) or "Koi plan nahi"
            if cmd == "/pnl":
                s = m.stats()
                r = self.engine.risk_status()
                wr = f"{s['win_rate']}%" if s["win_rate"] is not None else "–"
                return (f"📊 Total PnL {s['total_pnl']:.4f} ({s['closed_trades']} trades)\n"
                        f"Win rate {wr} · Max DD {s['max_drawdown']:.4f}\nAaj: {r['today_pnl']:.4f}")
            if cmd == "/suggest":
                if not args:
                    return "Use: /suggest BTCUSDT"
                sym = args[0].upper()
                s = suggest(await self.engine.broker.get_candles(sym, "1d", 60))
                b, se = s["buy"], s["sell"]
                return (f"💡 {sym} trend {s['trend']} (ATR {s['atr']})\n"
                        f"BUY  {b['entry']} / SL {b['stoploss']} / TP {b['target']}{' ★' if s['recommended'] == 'BUY' else ''}\n"
                        f"SELL {se['entry']} / SL {se['stoploss']} / TP {se['target']}{' ★' if s['recommended'] == 'SELL' else ''}\n"
                        + "\n".join("• " + n for n in s["notes"]))
            if cmd == "/arm":
                if len(args) < 6:
                    return "Use: /arm BTCUSDT BUY 100 95 110 0.01 [max_trades] [valid_hours]"
                sym, side = args[0].upper(), args[1].upper()
                entry, sl, tp, qty = (float(x) for x in args[2:6])
                mt = int(args[6]) if len(args) > 6 else 3
                vh = float(args[7]) if len(args) > 7 else None
                d = self.engine.input_brain.think(sym, side, entry, sl, tp, qty, mt)
                if d.action != "ACCEPT":
                    return "❌ " + d.reason
                summary = f"{side} {sym} @ {entry} SL {sl} TP {tp} qty {qty}, max {mt}"
                _, coach = await self.engine.assess(sym, side, entry, sl, tp)
                if coach and coach.get("blocked"):
                    return "⛔ Aapka rule ye plan rok raha hai: " + "; ".join(coach["blocked"])
                if coach and coach.get("messages"):
                    summary += "\n🧠 Coach:\n" + "\n".join(x["text"] for x in coach["messages"][:4])
                return self._ask("arm", dict(symbol=sym, side=side, entry=entry, stoploss=sl, target=tp,
                                            quantity=qty, max_trades=mt, valid_hours=vh), summary)
            if cmd == "/cancel":
                if not args or not args[0].lstrip("#").isdigit():
                    return "Use: /cancel 12"
                pid = int(args[0].lstrip("#"))
                if not m.get_plan(pid):
                    return f"Plan #{pid} nahi mila"
                return self._ask("cancel", {"plan_id": pid}, f"Plan #{pid} cancel + square-off")
            if cmd == "/stopall":
                return self._ask("stopall", {}, f"STOP ALL: {len(m.active_plans())} active plan band")
            if cmd == "/lessons":
                L = getattr(self.engine, "learner", None)
                if L is None:
                    return "Learning band hai"
                rows = L.lessons()[:8]
                if not rows:
                    return (f"🧠 Abhi koi pakka sabak nahi. Journal me {len(L.journal())} trades; "
                            f"kam se kam {L.min_samples} milte-julte trades chahiye.")
                icon = {"mistake": "⚠️", "positive": "✅"}
                return "🧠 Sabak:\n" + "\n".join(
                    f"{'⛔ RULE ' if r['status'] == 'enforced' else ''}{icon.get(r['kind'], '•')} {r['title']} "
                    f"({r['n']} trades, {r['avg_r']:+.2f}R, {r['conf']})" for r in rows)
            if cmd == "/review":
                L = getattr(self.engine, "learner", None)
                rows = L.reviews(1) if L else []
                return rows[0]["text"] if rows else "Abhi koi daily review nahi bana (roz 5:30 IST ke baad banta hai)"
            if cmd == "/confirm":
                return await self._confirm(args[0] if args else "")
            return "Anjaan command. /help"
        except ValueError as e:
            return f"❌ {e}"
        except Exception as e:
            log.exception("telegram command failed")
            return f"⚠️ Error: {str(e)[:200]}"

    def _plan_line(self, p: dict) -> str:
        return (f"#{p['id']} {p['side']} {p['symbol']} {p['entry']}/{p['stoploss']}/{p['target']} "
                f"· {p['status']} · trades {p['trades_done']}/{p['max_trades']}")

    def _status(self) -> str:
        e = self.engine
        r = e.risk_status()
        lines = [f"Broker: {e.broker.name} · Aaj PnL {r['today_pnl']:.4f}" + (" · 🛑 LOCKED" if r["locked"] else "")]
        plans = e.m.active_plans()
        for p in plans:
            ltp = e.last_ltp.get(p["symbol"])
            lines.append(self._plan_line(p) + (f" · LTP {ltp}" if ltp else ""))
        if not plans:
            lines.append("Koi active plan nahi")
        return "\n".join(lines)

    def _ask(self, action: str, params: dict, summary: str) -> str:
        now = time.time()
        self.pending = {k: v for k, v in self.pending.items() if v["exp"] > now}
        code = f"{random.SystemRandom().randint(1000, 9999)}"
        self.pending[code] = {"action": action, "params": params, "exp": now + 120}
        return f"⚠️ {summary}\nConfirm karne ke liye 2 min me bhejo: /confirm {code}"

    async def _confirm(self, code: str) -> str:
        p = self.pending.pop(code, None)
        if not p or p["exp"] < time.time():
            return "❌ Code galat ya expire. Command dobara bhejo."
        e = self.engine
        if p["action"] == "arm":
            plan = await e.create_plan(**p["params"])
            e.m.remember("TelegramAgent", "Telegram se /arm confirm", f"Plan #{plan['id']} armed", plan["id"])
            return f"✅ Plan #{plan['id']} ARMED"
        if p["action"] == "cancel":
            await e.cancel_plan(p["params"]["plan_id"])
            return f"✅ Plan #{p['params']['plan_id']} cancelled"
        if p["action"] == "stopall":
            n = await e.stop_all()
            e.m.remember("TelegramAgent", "Telegram se /stopall confirm", f"{n} plans band")
            return f"✅ {n} plan band"
        return "?"

    # ---------- long polling ----------
    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        async with httpx.AsyncClient(timeout=40, transport=self._transport) as c:
            while True:
                if not self.enabled:
                    await asyncio.sleep(15)
                    continue
                base = f"https://api.telegram.org/bot{self.cfg['telegram_token']}"
                try:
                    r = await c.get(f"{base}/getUpdates", params={"offset": self._offset, "timeout": 25})
                    updates = r.json().get("result", [])
                    if not updates:
                        await asyncio.sleep(0.5)  # server turant khaali jawab de to busy-loop na ho
                    for u in updates:
                        self._offset = u["update_id"] + 1
                        msg = u.get("message") or {}
                        reply = await self.handle((msg.get("chat") or {}).get("id"), msg.get("text", ""))
                        if reply:
                            await c.post(f"{base}/sendMessage", json={"chat_id": msg["chat"]["id"], "text": reply})
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.warning("telegram poll failed: %s", e)
                    await asyncio.sleep(10)
