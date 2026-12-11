from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class OrderResult:
    order_id: str
    avg_price: float
    status: str = "FILLED"


@dataclass
class OrderStatus:
    status: str              # OPEN | FILLED | CANCELLED
    avg_price: float | None = None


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
