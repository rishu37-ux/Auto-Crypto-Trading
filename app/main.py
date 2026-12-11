"""Dashboard + API server.

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .analysis import suggest
from .backtest import parse_csv, run_backtest
from .broker_config import BrokerConfig
from .brokers.paper import PaperBroker
from .brokers.shark import SharkBroker
from .engine import Engine
from .memory import BrainMemory
from .notifier import Notifier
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
WS_FIELDS = ("ws_url", "ws_subscribe", "ws_symbol_key", "ws_price_key")


@asynccontextmanager
async def lifespan(_app):
    engine.start()
    stream.start()
    commander.start()
    yield
    await commander.stop()
    await stream.stop()
    await engine.stop()


app = FastAPI(title="Agentic Crypto Dashboard", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
security = HTTPBasic()


def auth(creds: HTTPBasicCredentials = Depends(security)):
    pw = os.getenv("DASHBOARD_PASSWORD", "")
    if pw and not secrets.compare_digest(creds.password.encode(), pw.encode()):
        raise HTTPException(401, "Wrong password", headers={"WWW-Authenticate": "Basic"})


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


class PriceIn(BaseModel):
    symbol: str = "BTCUSDT"
    price: float


@app.get("/", dependencies=[Depends(auth)])
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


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
                                        tp1=p.tp1, tp1_pct=p.tp1_pct)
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
async def suggest_setup(symbol: str, rr: float = 2.0, atr_mult: float = 1.0):
    symbol = symbol.strip().upper()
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
