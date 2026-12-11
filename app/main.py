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
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .brokers.paper import PaperBroker
from .engine import Engine
from .memory import BrainMemory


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
if os.getenv("BROKER", "paper").lower() == "shark":
    from .brokers.shark import SharkBroker
    broker = SharkBroker()
else:
    broker = PaperBroker()
engine = Engine(memory, broker, float(os.getenv("POLL_SECONDS", "2")))


@asynccontextmanager
async def lifespan(_app):
    engine.start()
    yield
    await engine.stop()


app = FastAPI(title="Agentic Crypto Dashboard", lifespan=lifespan)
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


class PriceIn(BaseModel):
    symbol: str = "BTCUSDT"
    price: float


@app.get("/", dependencies=[Depends(auth)])
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/state", dependencies=[Depends(auth)])
def state():
    plans = memory.all_plans()
    for p in plans:
        p["trades"] = memory.trades_for(p["id"])
    return {
        "broker": broker.name,
        "ltp": engine.last_ltp,
        "plans": plans,
        "brain_log": memory.recall(limit=100),
    }


@app.post("/api/plans", dependencies=[Depends(auth)])
async def create_plan(p: PlanIn):
    try:
        return await engine.create_plan(p.symbol, p.side, p.entry, p.stoploss, p.target,
                                        p.quantity, p.max_trades)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/plans/{plan_id}/cancel", dependencies=[Depends(auth)])
async def cancel_plan(plan_id: int):
    try:
        return await engine.cancel_plan(plan_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/paper/price", dependencies=[Depends(auth)])
async def set_paper_price(p: PriceIn):
    if not isinstance(broker, PaperBroker):
        raise HTTPException(400, "Sirf paper mode me")
    broker.set_price(p.symbol, p.price)
    await engine.tick()
    return {"ok": True}
