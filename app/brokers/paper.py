"""Paper (simulated) broker - real paise lagaye bina poora system test karne ke liye.

Price dashboard se manually set kar sakte ho ("Simulate price" box) taki
entry / stoploss / target hit karwa ke repeat logic check ho sake.
protective=True par ye exchange ki tarah stop / take-profit orders bhi rakhta hai
aur price cross hote hi unhe khud fill kar deta hai (bot chale ya na chale).
"""
import itertools

from .base import Broker, OrderResult, OrderStatus


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, start_prices: dict | None = None, protective: bool = False):
        self.prices: dict[str, float] = dict(start_prices or {"BTCUSDT": 100000.0})
        self._ids = itertools.count(1)
        self.orders: list[dict] = []          # filled orders (market + triggered)
        self.pending: dict[str, dict] = {}    # open stop / take-profit orders
        self.status: dict[str, OrderStatus] = {}
        self.protective = protective

    def set_price(self, symbol: str, price: float) -> None:
        symbol = symbol.upper()
        self.prices[symbol] = float(price)
        self._match(symbol, float(price))

    def _match(self, symbol: str, price: float) -> None:
        """Exchange matching engine ki tarah: trigger hue orders fill karo."""
        for oid, o in list(self.pending.items()):
            if o["symbol"] != symbol:
                continue
            exit_buy = o["side"] == "BUY"  # BUY exit = SELL position ka exit
            if o["kind"] == "STOP":
                hit = price >= o["price"] if exit_buy else price <= o["price"]
                fill = price  # stop-market: jo price mila
            else:
                hit = price <= o["price"] if exit_buy else price >= o["price"]
                fill = o["price"]  # limit: apne price par
            if hit:
                del self.pending[oid]
                self.orders.append({"id": oid, "symbol": symbol, "side": o["side"], "qty": o["qty"],
                                    "price": fill, "kind": o["kind"]})
                self.status[oid] = OrderStatus("FILLED", fill)

    async def get_ltp(self, symbol: str) -> float:
        return self.prices.setdefault(symbol.upper(), 100000.0)

    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        price = await self.get_ltp(symbol)
        oid = f"PAPER-{next(self._ids)}"
        self.orders.append({"id": oid, "symbol": symbol, "side": side, "qty": quantity, "price": price})
        self.status[oid] = OrderStatus("FILLED", price)
        return OrderResult(order_id=oid, avg_price=price)

    def _rest(self, kind, symbol, side, qty, price) -> str:
        oid = f"PAPER-{kind}-{next(self._ids)}"
        self.pending[oid] = {"kind": kind, "symbol": symbol.upper(), "side": side, "qty": qty, "price": price}
        self.status[oid] = OrderStatus("OPEN")
        return oid

    async def stop_order(self, symbol, side, quantity, stop_price) -> str:
        return self._rest("STOP", symbol, side, quantity, stop_price)

    async def take_profit_order(self, symbol, side, quantity, price) -> str:
        return self._rest("TP", symbol, side, quantity, price)

    async def order_status(self, symbol, order_id) -> OrderStatus:
        return self.status.get(order_id, OrderStatus("CANCELLED"))

    async def cancel_order(self, symbol, order_id) -> None:
        if self.pending.pop(order_id, None) is not None:
            self.status[order_id] = OrderStatus("CANCELLED")
