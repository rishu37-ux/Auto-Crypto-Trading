"""Paper (simulated) broker - real paise lagaye bina poora system test karne ke liye.

Price dashboard se manually set kar sakte ho ("Simulate price" box) taki
entry / stoploss / target hit karwa ke repeat logic check ho sake.
"""
import itertools

from .base import Broker, OrderResult


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, start_prices: dict | None = None):
        self.prices: dict[str, float] = dict(start_prices or {"BTCUSDT": 100000.0})
        self._ids = itertools.count(1)
        self.orders: list[dict] = []

    def set_price(self, symbol: str, price: float) -> None:
        self.prices[symbol.upper()] = float(price)

    async def get_ltp(self, symbol: str) -> float:
        return self.prices.setdefault(symbol.upper(), 100000.0)

    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        price = await self.get_ltp(symbol)
        oid = f"PAPER-{next(self._ids)}"
        self.orders.append({"id": oid, "symbol": symbol, "side": side, "qty": quantity, "price": price})
        return OrderResult(order_id=oid, avg_price=price)
