"""Dashboard + API server.

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import base64
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .analysis import suggest
from .auth import UserStore
from .backtest import parse_csv, run_backtest
from .broker_config import BrokerConfig
from .brokers.paper import PaperBroker
from .brokers.shark import SharkBroker
from .engine import Engine
from .learning import LearningSystem, tune
from .memory import BrainMemory
from .notifier import Notifier
from .ops import OpsAgent, engine_alive
from .price_stream import PriceStream
from .telegram_bot import TelegramCommander
from .symbols import POPULAR_SYMBOLS


def _load_env(path=".env"):
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_env()
logging.basicConfig(level=logging.INFO)

memory = BrainMemory(os.getenv("DB_PATH", "data/brain_memory.db"))
config = BrokerConfig(os.getenv("BROKER_CONFIG_PATH", "data/broker_config.json"))
paper = PaperBroker(protective=config.get("broker_sl_tp") == "1")


def _initial_broker():
    if config.get("mode") == "shark":
        try:
            return SharkBroker(config.values)
        except Exception as e:
            memory.remember("Engine", "Shark connect failed at startup", f"Paper mode me start: {e}")
    return paper


notifier = Notifier(config.values)
engine = Engine(memory, _initial_broker(), float(os.getenv("POLL_SECONDS", "2")), notifier,
                settings=config.values)
stream = PriceStream(config.values)
engine.attach_stream(stream)
commander = TelegramCommander(config.values, engine)
users = UserStore(memory)
learner = LearningSystem(memory, config.values)
engine.learner = learner
ops = OpsAgent(engine, config.values, notifier)
users.ensure_admin(os.getenv("DASHBOARD_USER", "admin"), os.getenv("DASHBOARD_PASSWORD") or "change-me")
STATIC = Path(__file__).parent / "static"
QUIET_PATHS = ("/api/paper/price", "/api/backtest")  # audit log me noise nahi
WS_FIELDS = ("ws_url", "ws_subscribe", "ws_symbol_key", "ws_price_key")


def open_urls(port: str | None = None) -> list[str]:
    """Browser me kholne wala sahi link. 0.0.0.0 sirf 'sab taraf suno' ka matlab hai, kholne ka address nahi."""
    if not port:
        import sys
        args = sys.argv
        port = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--port"), None)
        port = port or next((a.split("=", 1)[1] for a in args if a.startswith("--port=")), None)
        port = port or os.getenv("PORT", "8000")
    cs, dom = os.getenv("CODESPACE_NAME"), os.getenv("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")
    if cs and dom:
        return [f"https://{cs}-{port}.{dom}/"]
    return [f"http://localhost:{port}/", f"http://127.0.0.1:{port}/"]


def _banner():
    urls = open_urls()
    lines = ["", "=" * 64, "  Dashboard ready. Browser me YE link kholo (0.0.0.0 nahi):"]
    lines += [f"    {u}" for u in urls]
    if os.getenv("CODESPACE_NAME"):
        lines.append("  (Codespaces: PORTS tab > 8000 > globe icon bhi yahi link kholta hai)")
    else:
        lines.append("  VPS par ho to apne PC se: ssh -L 8000:localhost:8000 user@VPS_IP, phir upar wala link")
    lines += ["=" * 64, ""]
    print("\n".join(lines), flush=True)


@asynccontextmanager
async def lifespan(_app):
    engine.start()
    stream.start()
    commander.start()
    ops.start()
    _banner()
    yield
    await ops.stop()
    await commander.stop()
    await stream.stop()
    await engine.stop()


app = FastAPI(title="Agentic Crypto Dashboard", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


def current_user(request: Request) -> dict | None:
    u = users.session_user(request.cookies.get("session", ""))
    if u:
        return u
    h = request.headers.get("authorization", "")
    if h.lower().startswith("basic "):  # scripts / curl ke liye (sirf bina 2FA wale users)
        try:
            name, pw = base64.b64decode(h[6:]).decode().split(":", 1)
            return users.authenticate(name, pw, key=_client(request))
        except LookupError:
            raise HTTPException(401, "Is user par 2FA hai: dashboard se login karo")
        except (PermissionError, ValueError):
            raise HTTPException(401, "Login galat")
    return None


def auth(request: Request) -> dict:
    """Har API ke liye: login zaroori; GET sab roles, baaki (POST) sirf admin."""
    u = current_user(request)
    if not u:
        raise HTTPException(401, "Login karo")
    if request.method != "GET" and u["role"] != "admin":
        raise HTTPException(403, "Viewer account sirf dekh sakta hai")
    request.state.user = u
    if request.method != "GET" and request.url.path not in QUIET_PATHS:
        memory.remember("AuditLog", f"{u['username']}: {request.method} {request.url.path}", "allowed")
    return u


class PlanIn(BaseModel):
    symbol: str = "BTCUSDT"
    side: str
    entry: float
    stoploss: float
    target: float
    quantity: float = Field(gt=0)
    max_trades: int = 3
    valid_hours: float | None = None  # entry itne ghante me trigger na ho to plan EXPIRED
    breakeven_r: float | None = None  # itne R profit par SL = entry
    trail_r: float | None = None      # trailing SL best price se itne R peeche
    tp1: float | None = None          # partial booking level
    tp1_pct: float | None = None      # TP1 par kitna % (default 50)
    order_type: str | None = None     # entry order: auto/market/limit/stop_market/stop_limit (khaali = settings)


class PriceIn(BaseModel):
    symbol: str = "BTCUSDT"
    price: float


@app.get("/")
def index(request: Request):
    if not current_user(request):
        return RedirectResponse("/login", 303)
    return FileResponse(STATIC / "index.html")


@app.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    # root se serve, taki poore app par scope ho
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


class LoginIn(BaseModel):
    username: str
    password: str
    otp: str = ""


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response):
    try:
        u = users.authenticate(body.username, body.password, body.otp, key=_client(request))
    except LookupError as e:
        raise HTTPException(401, {"need_otp": True, "message": str(e)})
    except PermissionError as e:
        memory.remember("AuditLog", f"Login fail: {body.username[:32]} ({_client(request)})", "denied")
        raise HTTPException(401, str(e))
    token = users.new_session(u["id"])
    response.set_cookie("session", token, max_age=7 * 86400, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    memory.remember("AuditLog", f"Login: {u['username']} ({_client(request)})", "ok")
    return users.public(u)


@app.post("/api/logout")
def logout(request: Request, response: Response):
    users.end_session(request.cookies.get("session", ""))
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/me")
def me(u: dict = Depends(auth)):
    return {**users.public(u), "default_password": users._pw_ok(u, "change-me")}


class PasswordIn(BaseModel):
    old: str
    new: str


@app.post("/api/me/password")
def change_password(body: PasswordIn, request: Request):
    u = current_user(request)  # viewer bhi apna password badal sake
    if not u:
        raise HTTPException(401, "Login karo")
    try:
        users.set_password(u["id"], body.new, body.old)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "message": "Password badla. Dobara login karo."}


class OtpIn(BaseModel):
    otp: str = ""


def _self_user(request: Request) -> dict:
    u = current_user(request)
    if not u:
        raise HTTPException(401, "Login karo")
    return u


@app.post("/api/2fa/setup")
def twofa_setup(request: Request):
    u = _self_user(request)
    if u["totp_enabled"]:
        raise HTTPException(400, "2FA pehle se ON hai")
    return users.start_2fa(u["id"])


@app.post("/api/2fa/enable")
def twofa_enable(body: OtpIn, request: Request):
    u = _self_user(request)
    try:
        users.enable_2fa(u["id"], body.otp)
    except ValueError as e:
        raise HTTPException(400, str(e))
    memory.remember("AuditLog", f"{u['username']}: 2FA ON", "ok")
    return {"ok": True}


@app.post("/api/2fa/disable")
def twofa_disable(body: OtpIn, request: Request):
    u = _self_user(request)
    try:
        users.disable_2fa(u["id"], body.otp)
    except ValueError as e:
        raise HTTPException(400, str(e))
    memory.remember("AuditLog", f"{u['username']}: 2FA OFF", "ok")
    return {"ok": True}


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "viewer"


@app.get("/api/users")
def list_users(u: dict = Depends(auth)):
    if u["role"] != "admin":
        raise HTTPException(403, "Sirf admin")
    return users.list()


@app.post("/api/users")
def add_user(body: UserIn, u: dict = Depends(auth)):
    try:
        return users.create(body.username, body.password, body.role)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/users/{uid}/delete")
def delete_user(uid: int, u: dict = Depends(auth)):
    try:
        users.delete(uid, u["id"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


class ConfigIn(BaseModel):
    api_key: str | None = None
    api_secret: str | None = None
    base_url: str | None = None
    market: str | None = None
    ticker_path: str | None = None
    order_path: str | None = None
    balance_path: str | None = None
    key_header: str | None = None
    sign_header: str | None = None
    ts_header: str | None = None
    sign_mode: str | None = None
    leverage: str | None = None
    broker_sl_tp: str | None = None
    stop_order_type: str | None = None
    order_type_field: str | None = None
    side_case: str | None = None
    price_field: str | None = None
    market_order_type: str | None = None
    limit_order_type: str | None = None
    stop_limit_order_type: str | None = None
    entry_order_type: str | None = None
    sl_exit_type: str | None = None
    tp_exit_type: str | None = None
    limit_buffer_pct: str | None = None
    limit_wait_sec: str | None = None
    limit_fallback: str | None = None
    max_slippage_pct: str | None = None
    entry_offset_unit: str | None = None
    stop_trigger_offset: str | None = None
    stop_limit_offset: str | None = None
    usdt_inr_rate: str | None = None
    reentry_gap_min: str | None = None
    tp_order_type: str | None = None
    stop_price_field: str | None = None
    order_status_path: str | None = None
    cancel_path: str | None = None
    candles_path: str | None = None
    daily_max_loss: str | None = None
    ws_url: str | None = None
    ws_subscribe: str | None = None
    ws_symbol_key: str | None = None
    ws_price_key: str | None = None
    max_plans_per_day: str | None = None
    telegram_token: str | None = None
    telegram_chat_id: str | None = None
    learning_mode: str | None = None
    learn_min_samples: str | None = None
    learn_from: str | None = None
    suggest_rr: str | None = None
    suggest_atr_mult: str | None = None
    default_valid_hours: str | None = None
    client_id_field: str | None = None
    positions_path: str | None = None
    markets_path: str | None = None
    rate_limit_per_sec: str | None = None
    symbol_rules: str | None = None
    guard_wait_sec: str | None = None
    reconcile_min: str | None = None
    backup_keep: str | None = None
    heartbeat_url: str | None = None
    heartbeat_sec: str | None = None


class ModeIn(BaseModel):
    mode: str  # paper | shark


@app.get("/api/broker/config", dependencies=[Depends(auth)])
def get_config():
    return {**config.masked(), "active": engine.broker.name}


@app.post("/api/broker/config", dependencies=[Depends(auth)])
async def save_config(c: ConfigIn):
    before = [config.get(k) for k in WS_FIELDS]
    try:
        config.update(c.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    flag = config.get("broker_sl_tp") == "1"
    paper.protective = flag
    if engine.broker is not paper:
        engine.broker.protective = flag
    memory.remember("Engine", "Settings saved", f"Saved (secret masked), broker SL/TP {'ON' if flag else 'OFF'}")
    if before != [config.get(k) for k in WS_FIELDS]:
        await stream.restart()
    return {**config.masked(), "active": engine.broker.name}


@app.post("/api/broker/test", dependencies=[Depends(auth)])
async def test_connection(symbol: str = "BTCUSDT"):
    try:
        b = SharkBroker(config.values)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    try:
        res = await b.test_connection(symbol.upper())
    finally:
        await b.close()
    memory.remember("Engine", "Shark test connection",
                    f"public={'OK' if res['public_ok'] else 'FAIL'}, private={'OK' if res['private_ok'] else 'FAIL'}")
    return res


@app.post("/api/broker/mode", dependencies=[Depends(auth)])
async def set_mode(m: ModeIn):
    if m.mode not in ("paper", "shark"):
        raise HTTPException(400, "mode paper ya shark")
    try:
        new = SharkBroker(config.values) if m.mode == "shark" else paper
        if new is not paper:  # LIVE tabhi jab price + account dono API chal rahe ho
            res = await new.test_connection()
            if not (res["public_ok"] and res["private_ok"]):
                await new.close()
                raise ValueError("Connection test fail, LIVE nahi kiya: "
                                 + (res.get("public_error") or res.get("private_error") or ""))
        if new is not engine.broker:
            await engine.set_broker(new)
        config.update({"mode": m.mode})
        await stream.restart()
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    return {"active": engine.broker.name}


@app.get("/api/state", dependencies=[Depends(auth)])
def state():
    plans = memory.all_plans()
    for p in plans:
        p["trades"] = memory.trades_for(p["id"])
    return {
        "broker": engine.broker.name,
        "ltp": engine.last_ltp,
        "plans": plans,
        "brain_log": memory.recall(limit=100),
        "risk": engine.risk_status(),
        "stream": stream.status(),
    }


@app.post("/api/plans", dependencies=[Depends(auth)])
async def create_plan(p: PlanIn):
    try:
        return await engine.create_plan(p.symbol, p.side, p.entry, p.stoploss, p.target,
                                        p.quantity, p.max_trades, p.valid_hours,
                                        breakeven_r=p.breakeven_r, trail_r=p.trail_r,
                                        tp1=p.tp1, tp1_pct=p.tp1_pct, order_type=p.order_type or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # e.g. symbol ka price broker se nahi mila
        raise HTTPException(400, f"Plan arm nahi hua: {e}")


@app.post("/api/plans/{plan_id}/cancel", dependencies=[Depends(auth)])
async def cancel_plan(plan_id: int):
    try:
        return await engine.cancel_plan(plan_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/paper/price", dependencies=[Depends(auth)])
async def set_paper_price(p: PriceIn):
    if engine.broker is not paper:
        raise HTTPException(400, "Sirf paper mode me")
    paper.set_price(p.symbol, p.price)
    await engine.tick()
    return {"ok": True}


@app.post("/api/stop-all", dependencies=[Depends(auth)])
async def stop_all():
    n = await engine.stop_all()
    return {"cancelled": n}


@app.get("/api/symbols", dependencies=[Depends(auth)])
def symbols():
    return [{"symbol": s, "name": n} for s, n in POPULAR_SYMBOLS]


@app.get("/api/ltp", dependencies=[Depends(auth)])
async def ltp(symbol: str):
    try:
        return {"symbol": symbol.upper(), "ltp": await engine.broker.get_ltp(symbol.upper())}
    except Exception as e:
        raise HTTPException(400, f"Price nahi mila: {e}")


@app.get("/api/stats", dependencies=[Depends(auth)])
def stats():
    return memory.stats()


@app.get("/api/history", dependencies=[Depends(auth)])
def history():
    return memory.history()


@app.post("/api/telegram/test", dependencies=[Depends(auth)])
async def telegram_test():
    if not notifier.enabled:
        raise HTTPException(400, "Telegram token aur chat id pehle save karo")
    try:
        await notifier.send("✅ Agentic Crypto Dashboard: Telegram alerts connected", raise_errors=True)
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/risk/unlock", dependencies=[Depends(auth)])
def risk_unlock():
    engine.unlock_today()
    return engine.risk_status()


@app.get("/api/suggest", dependencies=[Depends(auth)])
async def suggest_setup(symbol: str, rr: float | None = None, atr_mult: float | None = None):
    symbol = symbol.strip().upper()
    rr = rr if rr is not None else float(config.get("suggest_rr") or 2)
    atr_mult = atr_mult if atr_mult is not None else float(config.get("suggest_atr_mult") or 1)
    if not (0.5 <= rr <= 10 and 0.2 <= atr_mult <= 5):
        raise HTTPException(400, "rr 0.5-10 aur atr_mult 0.2-5 ke beech")
    try:
        candles = await engine.broker.get_candles(symbol, "1d", 60)
        s = suggest(candles, rr, atr_mult)
    except NotImplementedError:
        raise HTTPException(400, "Is broker se candles nahi milti")
    except Exception as e:
        raise HTTPException(400, f"Suggestion nahi bana: {e}")
    p = s["prev"]
    memory.remember("AnalysisBrain", f"{symbol} kal: O {p['o']:.6g} H {p['h']:.6g} L {p['l']:.6g} C {p['c']:.6g}, "
                    f"ATR {s['atr']}, trend {s['trend']}",
                    f"BUY {s['buy']['entry']}/{s['buy']['stoploss']}/{s['buy']['target']} | "
                    f"SELL {s['sell']['entry']}/{s['sell']['stoploss']}/{s['sell']['target']} -> {s['recommended']}")
    return {"symbol": symbol, **s}


class BacktestIn(BaseModel):
    symbol: str = "BTCUSDT"
    days: int = Field(90, ge=20, le=365)
    mode: str = "auto"            # auto | BUY | SELL
    rr: float = Field(2.0, ge=0.5, le=10)
    atr_mult: float = Field(1.0, ge=0.2, le=5)
    max_trades: int = Field(3, ge=1, le=3)
    risk: float = Field(10.0, gt=0)          # har trade ka risk (USDT)
    fee_pct: float = Field(0.05, ge=0, le=1)  # har side
    valid_hours: float = Field(24, gt=0, le=72)
    csv: str | None = None                   # optional: 1h candles time,open,high,low,close


@app.post("/api/backtest", dependencies=[Depends(auth)])
async def backtest(b: BacktestIn):
    if b.mode not in ("auto", "BUY", "SELL"):
        raise HTTPException(400, "mode auto / BUY / SELL")
    try:
        if b.csv and b.csv.strip():
            hourly, source = parse_csv(b.csv), "CSV"
        else:
            hourly = await engine.broker.get_candles(b.symbol.strip().upper(), "1h", (b.days + 16) * 24)
            source = f"{engine.broker.name} 1h candles" + (" (paper = nakli demo data)" if engine.broker is paper else "")
        res = run_backtest(hourly, b.mode, b.rr, b.atr_mult, b.max_trades, b.risk, b.fee_pct, b.valid_hours)
    except NotImplementedError:
        raise HTTPException(400, "Is broker se candles nahi milti; CSV daalo")
    except Exception as e:
        raise HTTPException(400, f"Backtest nahi chala: {e}")
    s = res["summary"]
    memory.remember("BacktestBrain", f"{b.symbol} {res['params']['from']}..{res['params']['to']} ({source})",
                    f"{s['days']} din, {s['trades']} trades, PnL {s['total_pnl']:.2f}, "
                    f"plan success {s['plan_success_rate']}%")
    return {**res, "source": source}


# ---------- Adaptive learning (JournalBrain, LearningBrain, CoachBrain, ReviewBrain, TunerBrain) ----------
def _current_tuning() -> dict:
    return {"rr": float(config.get("suggest_rr") or 2), "atr_mult": float(config.get("suggest_atr_mult") or 1),
            "valid_hours": float(config.get("default_valid_hours") or 24)}


@app.get("/api/learning", dependencies=[Depends(auth)])
def learning_state():
    all_rows = learner.journal(include_paper=True)
    used = learner.journal()
    return {"enabled": learner.enabled, "min_samples": learner.min_samples,
            "learn_from": config.get("learn_from"), "journal_total": len(all_rows), "journal_used": len(used),
            "lessons": learner.lessons(include_hidden=True), "reviews": learner.reviews(),
            "tuning": _current_tuning(), "recent": all_rows[-15:][::-1]}


class LessonStatusIn(BaseModel):
    status: str  # active | dismissed | enforced


@app.post("/api/learning/lessons/{key:path}/status", dependencies=[Depends(auth)])
def lesson_status(key: str, s: LessonStatusIn):
    try:
        learner.set_status(key, s.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    word = {"enforced": "RULE bana (aise plan ab blocked)", "dismissed": "hataya", "active": "wapas active"}[s.status]
    memory.remember("LearningBrain", f"Lesson {key}", f"User ne {word}")
    return {"ok": True}


@app.post("/api/learning/relearn", dependencies=[Depends(auth)])
def relearn():
    new = learner.learn()
    memory.remember("LearningBrain", "Dobara seekha", f"{len(new)} naye sabak")
    return {"new": list(new.values()), "lessons": learner.lessons(include_hidden=True)}


class CoachIn(BaseModel):
    symbol: str
    side: str
    entry: float
    stoploss: float
    target: float
    smart_exit: bool = False


@app.post("/api/coach", dependencies=[Depends(auth)])
async def coach_preview(c: CoachIn):
    _, coach = await engine.assess(c.symbol.strip().upper(), c.side.upper(), c.entry, c.stoploss, c.target,
                                   c.smart_exit)
    return coach or {"enabled": False, "messages": [], "blocked": [], "similar": None}


class TuneIn(BaseModel):
    symbol: str = "BTCUSDT"
    days: int = Field(180, ge=60, le=365)
    mode: str = "auto"
    max_trades: int = Field(3, ge=1, le=3)
    fee_pct: float = Field(0.05, ge=0, le=1)
    csv: str | None = None


@app.post("/api/learning/tune", dependencies=[Depends(auth)])
async def tune_params(t: TuneIn):
    if t.mode not in ("auto", "BUY", "SELL"):
        raise HTTPException(400, "mode auto / BUY / SELL")
    try:
        if t.csv and t.csv.strip():
            hourly, source = parse_csv(t.csv), "CSV"
        else:
            hourly = await engine.broker.get_candles(t.symbol.strip().upper(), "1h", (t.days + 16) * 24)
            source = f"{engine.broker.name} 1h candles" + (" (paper = nakli demo data)" if engine.broker is paper else "")
        res = tune(hourly, _current_tuning(), t.mode, t.max_trades, t.fee_pct)
    except NotImplementedError:
        raise HTTPException(400, "Is broker se candles nahi milti; CSV daalo")
    except Exception as e:
        raise HTTPException(400, f"Tuning nahi chali: {e}")
    b = res["best"]
    memory.remember("TunerBrain", f"{t.symbol} walk-forward ({source}), {res['tested']} settings",
                    f"best RR {b['rr']} ATR {b['atr_mult']} valid {b['valid_hours']}h -> "
                    f"{'RECOMMEND' if res['recommend'] else 'no change'}")
    return {**res, "source": source}


class ApplyIn(BaseModel):
    rr: float = Field(ge=0.5, le=10)
    atr_mult: float = Field(ge=0.2, le=5)
    valid_hours: float = Field(ge=1, le=72)


@app.post("/api/learning/apply", dependencies=[Depends(auth)])
def apply_tuning(a: ApplyIn):
    config.update({"suggest_rr": a.rr, "suggest_atr_mult": a.atr_mult, "default_valid_hours": a.valid_hours})
    memory.remember("TunerBrain", "Setting apply ki (user ne)",
                    f"Suggest RR {a.rr}, ATR x{a.atr_mult}, valid {a.valid_hours}h (sirf naye suggestions par)")
    return _current_tuning()


# ---------- ExecutionBrain: order types ka hisaab aur sifarish ----------
@app.get("/api/execution", dependencies=[Depends(auth)])
def execution_state():
    keys = ("entry_order_type", "entry_offset_unit", "stop_trigger_offset", "stop_limit_offset", "reentry_gap_min",
            "sl_exit_type", "tp_exit_type", "limit_buffer_pct", "limit_wait_sec",
            "limit_fallback", "max_slippage_pct")
    return {"prefs": {k: config.get(k) for k in keys}, "stats": engine.execb.stats(),
            "advice": engine.execb.advise(), "recent": engine.execb.recent(15)}


# ---------- Agent network health (3D / 2D dashboard) ----------
_health_cache: dict = {"ts": 0, "data": None}


@app.get("/api/agents", dependencies=[Depends(auth)])
async def agents_health(fresh: bool = False):
    import time as _t
    from .health import check
    if fresh or not _health_cache["data"] or _t.time() - _health_cache["ts"] > 8:
        _health_cache["data"] = await check(engine, learner, stream, commander, notifier, config.values, ops)
        _health_cache["ts"] = _t.time()
    return _health_cache["data"]


# ---------- Safety & ops: precision, duplicate guard, reconcile, backup, heartbeat ----------
@app.get("/healthz")
def healthz():
    """Bina login: uptime monitor ke liye. Sirf ok / nahi, koi data nahi."""
    alive, _ = engine_alive(engine)
    return JSONResponse({"ok": alive}, status_code=200 if alive else 503)


@app.get("/api/ops", dependencies=[Depends(auth)])
def ops_state():
    b = engine.broker
    return {"reconcile": ops.reconciler.last(), "reconcile_every_min": ops.reconcile_every() / 60,
            "backups": ops.backup.list(), "last_backup": ops.backup.last(), "backup_dir": str(ops.backup.dir),
            "heartbeat": ops.heartbeat.status(), "pending_orders": engine.pending_intents(),
            "rules": engine.prec.all_rules(), "broker": b.name, "api_stats": getattr(b, "stats", None),
            "open_urls": open_urls()}


@app.post("/api/reconcile", dependencies=[Depends(auth)])
async def reconcile_now():
    return await ops.reconciler.run()


@app.post("/api/backup/now", dependencies=[Depends(auth)])
async def backup_now():
    import asyncio
    try:
        return await asyncio.to_thread(ops.backup.run, True)
    except RuntimeError as e:
        raise HTTPException(400, str(e))


@app.get("/api/backups/{name}")
def download_backup(name: str, request: Request):
    u = current_user(request)
    if not u or u["role"] != "admin":
        raise HTTPException(403, "Sirf admin backup download kar sakta hai")
    try:
        path = ops.backup.path_for(name)
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, "Backup nahi mila")
    memory.remember("AuditLog", f"{u['username']}: backup download {name}", "allowed")
    return FileResponse(path, filename=name, media_type="application/octet-stream")


@app.post("/api/heartbeat/test", dependencies=[Depends(auth)])
async def heartbeat_test():
    if not ops.heartbeat.url:
        raise HTTPException(400, "Pehle Heartbeat URL save karo")
    ok = await ops.heartbeat.ping()
    return {"ok": ok, **ops.heartbeat.status()}


@app.post("/api/precision/fetch", dependencies=[Depends(auth)])
async def fetch_rules():
    try:
        rules = await engine.broker.symbol_rules()
    except NotImplementedError as e:
        raise HTTPException(400, f"{engine.broker.name}: exchange se rules nahi aate ({e}). "
                                 "Settings me khud JSON likho.")
    except Exception as e:
        raise HTTPException(502, f"Rules fetch fail: {str(e)[:200]}")
    engine.prec.store_fetched(rules)
    memory.remember("PrecisionBrain", "Exchange se symbol rules", f"{len(rules)} symbols ke niyam save")
    return {"count": len(rules), "sample": dict(list(rules.items())[:5])}
