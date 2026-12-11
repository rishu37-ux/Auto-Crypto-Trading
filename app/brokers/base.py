from abc import ABC, abstractmethod
from dataclasses import dataclass


# Order kinds jo engine use karta hai (broker inhe apne API naam me badalta hai)
ORDER_KINDS = ("MARKET", "LIMIT", "STOP_MARKET", "STOP_LIMIT", "TAKE_PROFIT")


class OrderUnknown(RuntimeError):
    """Order bheja gaya par jawab nahi aaya (timeout / 5xx): exchange par laga ya nahi, pata nahi.
    Engine dobara order NAHI bhejta; client order id se dhoondh kar pakka karta hai."""

    def __init__(self, msg: str, client_id: str | None = None):
        super().__init__(msg)
        self.client_id = client_id


@dataclass
class OrderResult:
    order_id: str
    avg_price: float | None
    status: str = "FILLED"   # FILLED | OPEN | CANCELLED (sirf find_order me)


@dataclass
class OrderStatus:
    status: str              # OPEN | FILLED | CANCELLED
    avg_price: float | None = None
    filled_qty: float | None = None   # partial fill ho to kitna bhara


class Broker(ABC):
    name = "base"
    # True = broker par SL/TP (stop + take-profit) orders rakhe ja sakte hain, taki bot/VPS band
    # ho tab bhi exchange position ko protect kare.
    protective = False

    @abstractmethod
    async def get_ltp(self, symbol: str) -> float:
        """Last traded price."""

    @abstractmethod
    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        """side: BUY | SELL"""

    async def place_order(self, symbol: str, side: str, quantity: float, kind: str, price: float | None = None,
                          stop_price: float | None = None, reduce_only: bool = False,
                          client_id: str | None = None) -> OrderResult:
        """kind: MARKET | LIMIT (price) | STOP_MARKET (stop_price) | STOP_LIMIT (stop_price + price) |
        TAKE_PROFIT (stop_price). reduce_only=True = sirf position band kare.
        client_id = hamara apna order id (duplicate se bachav)."""
        if kind == "MARKET":
            return await self.market_order(symbol, side, quantity)
        raise NotImplementedError(f"{self.name} broker {kind} order nahi rakhta")

    # ---- protective orders (optional) ----
    async def stop_order(self, symbol: str, side: str, quantity: float, stop_price: float) -> str:
        raise NotImplementedError

    async def take_profit_order(self, symbol: str, side: str, quantity: float, price: float) -> str:
        raise NotImplementedError

    async def order_status(self, symbol: str, order_id: str) -> OrderStatus:
        raise NotImplementedError

    async def cancel_order(self, symbol: str, order_id: str) -> None:
        raise NotImplementedError

    async def find_order(self, symbol: str, client_id: str) -> OrderResult | None:
        """Client order id se order dhoondho. None = exchange par hai hi nahi."""
        raise NotImplementedError

    async def positions(self) -> dict[str, float]:
        """Exchange ki open positions {SYMBOL: signed qty (+long / -short)}. Reconcile ke liye."""
        raise NotImplementedError

    async def symbol_rules(self) -> dict[str, dict]:
        """{SYMBOL: {qty_step, price_tick, min_qty, min_notional}} exchange se."""
        raise NotImplementedError

    # ---- candles (optional) ----
    async def get_candles(self, symbol: str, interval: str = "1d", limit: int = 60) -> list[dict]:
        """[{t, o, h, l, c}] purane se naya."""
        raise NotImplementedError
