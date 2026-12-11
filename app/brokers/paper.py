"""Paper (simulated) broker - real paise lagaye bina poora system test karne ke liye.

Price dashboard se manually set kar sakte ho ("Simulate price" box) taki
entry / stoploss / target hit karwa ke repeat logic check ho sake.
protective=True par ye exchange ki tarah stop / take-profit orders bhi rakhta hai
aur price cross hote hi unhe khud fill kar deta hai (bot chale ya na chale).
"""
import itertools
import random
import time

from .base import Broker, OrderResult, OrderStatus, OrderUnknown


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, start_prices: dict | None = None, protective: bool = False):
        self.prices: dict[str, float] = dict(start_prices or {"BTCUSDT": 100000.0})
        self._ids = itertools.count(1)
        self.orders: list[dict] = []          # filled orders (market + triggered)
        self.pending: dict[str, dict] = {}    # open stop / take-profit orders
        self.status: dict[str, OrderStatus] = {}
        self.protective = protective
        self.started_at = time.time()          # paper exchange restart par khaali hota hai
        self.cids: dict[str, str] = {}        # client order id -> order id
        # test / health ke liye: "lost" = order lag jaata hai par jawab kho jaata hai (timeout jaisa),
        # "drop" = order exchange tak pahuncha hi nahi aur jawab bhi nahi aaya
        self.fail_next: str | None = None

    def set_price(self, symbol: str, price: float) -> None:
        symbol = symbol.upper()
        self.prices[symbol] = float(price)
        self._match(symbol, float(price))

    def _match(self, symbol: str, price: float) -> None:
        """Exchange matching engine ki tarah: trigger hue orders fill karo."""
        for oid, o in list(self.pending.items()):
            if o["symbol"] != symbol:
                continue
            exit_buy = o["side"] == "BUY"  # BUY order: stop upar trigger, limit neeche bharti
            if o["kind"] == "STOP_LIMIT":
                if not (price >= o["price"] if exit_buy else price <= o["price"]):
                    continue
                o.update(kind="LIMIT", price=o["limit"])  # trigger hua: ab limit order hai
            if o["kind"] == "STOP":
                hit = price >= o["price"] if exit_buy else price <= o["price"]
                fill = price  # stop-market: jo price mila
            else:  # TP / LIMIT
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

    def _rest(self, kind, symbol, side, qty, price, limit=None) -> str:
        oid = f"PAPER-{kind}-{next(self._ids)}"
        self.pending[oid] = {"kind": kind, "symbol": symbol.upper(), "side": side, "qty": qty, "price": price,
                             "limit": limit}
        self.status[oid] = OrderStatus("OPEN")
        return oid

    async def place_order(self, symbol, side, quantity, kind, price=None, stop_price=None, reduce_only=False,
                          client_id=None):
        if client_id and client_id in self.cids:  # exchange jaisa: same client id dobara = reject
            raise RuntimeError(f"Duplicate clientOrderId {client_id}")
        fail, self.fail_next = self.fail_next, None
        if fail == "drop":
            raise OrderUnknown("Paper: timeout (order nahi pahuncha)", client_id)
        res = await self._place(symbol, side, quantity, kind, price, stop_price)
        if client_id:
            self.cids[client_id] = res.order_id
        if fail == "lost":
            raise OrderUnknown("Paper: timeout (order laga par jawab kho gaya)", client_id)
        return res

    async def find_order(self, symbol, client_id):
        oid = self.cids.get(client_id)
        if not oid:
            return None
        st = self.status.get(oid, OrderStatus("CANCELLED"))
        return OrderResult(oid, st.avg_price, st.status)

    async def positions(self) -> dict[str, float]:
        """Bhare hue orders se net position (exchange ki tarah)."""
        pos: dict[str, float] = {}
        for o in self.orders:
            q = o["qty"] if o["side"] == "BUY" else -o["qty"]
            pos[o["symbol"].upper()] = round(pos.get(o["symbol"].upper(), 0) + q, 10)
        return {k: v for k, v in pos.items() if abs(v) > 1e-12}

    async def _place(self, symbol, side, quantity, kind, price=None, stop_price=None):
        symbol = symbol.upper()
        if kind == "MARKET":
            return await self.market_order(symbol, side, quantity)
        ltp = await self.get_ltp(symbol)
        if kind == "LIMIT":
            if (ltp <= price) if side == "BUY" else (ltp >= price):  # marketable: abhi ke price par bhar jayega
                oid = f"PAPER-LIMIT-{next(self._ids)}"
                self.orders.append({"id": oid, "symbol": symbol, "side": side, "qty": quantity, "price": ltp,
                                    "kind": "LIMIT"})
                self.status[oid] = OrderStatus("FILLED", ltp)
                return OrderResult(oid, ltp, "FILLED")
            oid = self._rest("LIMIT", symbol, side, quantity, price)
        elif kind == "STOP_MARKET":
            oid = self._rest("STOP", symbol, side, quantity, stop_price)
        elif kind == "STOP_LIMIT":
            oid = self._rest("STOP_LIMIT", symbol, side, quantity, stop_price, limit=price)
        elif kind == "TAKE_PROFIT":
            oid = self._rest("TP", symbol, side, quantity, stop_price)
        else:
            raise ValueError(f"Anjaan order kind {kind}")
        self._match(symbol, ltp)  # pehle se trigger level paar ho to turant
        st = self.status[oid]
        return OrderResult(oid, st.avg_price, st.status)

    async def stop_order(self, symbol, side, quantity, stop_price) -> str:
        return self._rest("STOP", symbol, side, quantity, stop_price)

    async def take_profit_order(self, symbol, side, quantity, price) -> str:
        return self._rest("TP", symbol, side, quantity, price)

    async def order_status(self, symbol, order_id) -> OrderStatus:
        return self.status.get(order_id, OrderStatus("CANCELLED"))

    async def cancel_order(self, symbol, order_id) -> None:
        if self.pending.pop(order_id, None) is not None:
            self.status[order_id] = OrderStatus("CANCELLED")

    async def get_candles(self, symbol: str, interval: str = "1d", limit: int = 60) -> list[dict]:
        """Demo ke liye nakli (par har baar same) candles, jo abhi ke price par khatam hoti hain."""
        sec = {"1h": 3600, "4h": 14400, "1d": 86400}.get(interval, 86400)
        rnd = random.Random(f"{symbol.upper()}-{interval}")
        last = await self.get_ltp(symbol)
        vol = 0.025 if sec == 86400 else 0.006
        closes = [last]
        for _ in range(limit - 1):
            closes.append(closes[-1] / (1 + rnd.gauss(0, vol)))  # drift nahi: fake trend se backtest jhootha achha na dikhe
        closes.reverse()
        now = time.time()
        start = now - now % sec - (limit - 1) * sec
        out, prev = [], closes[0] * (1 - rnd.gauss(0, vol))
        for i, c in enumerate(closes):
            o = prev
            h = max(o, c) * (1 + abs(rnd.gauss(0, vol / 2)))
            l = min(o, c) * (1 - abs(rnd.gauss(0, vol / 2)))
            out.append({"t": start + i * sec, "o": o, "h": h, "l": l, "c": c})
            prev = c
        return out
