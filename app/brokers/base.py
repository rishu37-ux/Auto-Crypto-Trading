from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class OrderResult:
    order_id: str
    avg_price: float
    status: str = "FILLED"


class Broker(ABC):
    name = "base"

    @abstractmethod
    async def get_ltp(self, symbol: str) -> float:
        """Last traded price."""

    @abstractmethod
    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        """side: BUY | SELL"""
