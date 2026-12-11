from abc import ABC, abstractmethod
from dataclasses import dataclass


# Order kinds jo engine use karta hai (broker inhe apne API naam me badalta hai)
ORDER_KINDS = ("MARKET", "LIMIT", "STOP_MARKET", "STOP_LIMIT", "TAKE_PROFIT")


@dataclass
class OrderResult:
    order_id: str
    avg_price: float | None
    status: str = "FILLED"   # FILLED | OPEN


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
                          stop_price: float | None = None, reduce_only: bool = False) -> OrderResult:
        """kind: MARKET | LIMIT (price) | STOP_MARKET (stop_price) | STOP_LIMIT (stop_price + price) |
        TAKE_PROFIT (stop_price). reduce_only=True = sirf position band kare."""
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

    # ---- candles (optional) ----
    async def get_candles(self, symbol: str, interval: str = "1d", limit: int = 60) -> list[dict]:
        """[{t, o, h, l, c}] purane se naya."""
        raise NotImplementedError
