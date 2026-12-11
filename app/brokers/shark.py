"""Shark Exchange live broker adapter.

Saari API details (base URL, paths, header names, signing tareeka, spot/futures)
dashboard ke "Shark Exchange connection" panel se set hoti hain - code badalne ki
zarurat nahi. Shark ke official API docs (docs.sharkexchange.in) se values milao,
phir "Test connection" dabao.
"""
import asyncio
import hashlib
import hmac
import json
import time

import httpx

from .base import Broker, OrderResult, OrderStatus, OrderUnknown

FILLED = ("filled", "closed", "executed", "complete", "completed")
DEAD = ("cancelled", "canceled", "rejected", "expired")


def _first(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


def parse_candles(rows) -> list[dict]:
    """[[t,o,h,l,c,...]] ya [{time/open/high/low/close}] dono format samajhta hai."""
    out = []
    for r in rows or []:
        if isinstance(r, (list, tuple)):
            t, o, h, l, c = r[:5]
        else:
            t = _first(r, "t", "time", "timestamp", "open_time", "openTime")
            o, h = _first(r, "o", "open"), _first(r, "h", "high")
            l, c = _first(r, "l", "low"), _first(r, "c", "close")
        t = float(t)
        out.append({"t": t / 1000 if t > 1e11 else t, "o": float(o), "h": float(h), "l": float(l), "c": float(c)})
    out.sort(key=lambda x: x["t"])
    return out


def _step_from_precision(p):
    try:
        p = int(p)
    except (TypeError, ValueError):
        return None
    return 10 ** -p if 0 <= p <= 18 else None


def parse_rules_response(data) -> dict[str, dict]:
    """Markets / exchangeInfo response se har symbol ke niyam. Alag-alag field naam samajhta hai
    (Binance jaisa filters list bhi). Jo na mile wo 0 (= koi niyam nahi)."""
    rows = data
    if isinstance(data, dict):
        rows = _first(data, "data", "symbols", "markets", "result", default=data)
    if isinstance(rows, dict):  # {"BTCUSDT": {...}}
        rows = [{**v, "symbol": k} for k, v in rows.items() if isinstance(v, dict)]
    out = {}
    for m in rows or []:
        if not isinstance(m, dict):
            continue
        sym = str(_first(m, "symbol", "pair", "market", "name", default="")).upper()
        if not sym:
            continue
        r = {"qty_step": _first(m, "qty_step", "stepSize", "step_size", "lot_size", "lotSize", "quantity_increment"),
             "price_tick": _first(m, "price_tick", "tickSize", "tick_size", "price_increment"),
             "min_qty": _first(m, "min_qty", "minQty", "min_quantity", "minQuantity"),
             "min_notional": _first(m, "min_notional", "minNotional", "min_order_value", "min_amount", "notional")}
        for f in m.get("filters") or []:
            t = str(f.get("filterType", "")).upper()
            if t == "LOT_SIZE":
                r["qty_step"] = r["qty_step"] or f.get("stepSize")
                r["min_qty"] = r["min_qty"] or f.get("minQty")
            elif t == "PRICE_FILTER":
                r["price_tick"] = r["price_tick"] or f.get("tickSize")
            elif t in ("MIN_NOTIONAL", "NOTIONAL"):
                r["min_notional"] = r["min_notional"] or f.get("minNotional") or f.get("notional")
        if r["qty_step"] is None:
            r["qty_step"] = _step_from_precision(_first(m, "quantity_precision", "quantityPrecision", "qty_precision"))
        if r["price_tick"] is None:
            r["price_tick"] = _step_from_precision(_first(m, "price_precision", "pricePrecision"))
        clean = {}
        for k, v in r.items():
            try:
                if v is not None and float(v) > 0:
                    clean[k] = float(v)
            except (TypeError, ValueError):
                pass
        if clean:
            out[sym] = clean
    return out


class SharkBroker(Broker):
    name = "shark"

    def __init__(self, cfg: dict, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        if not cfg.get("api_key") or not cfg.get("api_secret"):
            raise RuntimeError("Shark API key / secret set nahi hai (dashboard > Shark Exchange connection)")
        self.client = httpx.AsyncClient(base_url=cfg["base_url"].rstrip("/"), timeout=10,
                                        transport=transport)
        self.protective = str(cfg.get("broker_sl_tp", "0")) == "1"
        try:
            rate = float(cfg.get("rate_limit_per_sec") or 8)
        except ValueError:
            rate = 8.0
        self.min_gap = 1.0 / rate if rate > 0 else 0.0
        self._rl_lock = asyncio.Lock()
        self._next_at = 0.0
        self.retries = 3            # 429 / 5xx par kitni baar
        self.max_wait = 5.0         # ek retry ka max intezaar (sec)
        self.stats = {"requests": 0, "rate_limited": 0, "retries": 0, "unknown_orders": 0}

    # ---------- rate limit + retry ----------
    async def _slot(self):
        """Requests ke beech kam se kam min_gap: Shark ki rate limit (429) tak pahunchne hi na do."""
        async with self._rl_lock:
            now = time.monotonic()
            wait = self._next_at - now
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_at = max(now, self._next_at) + self.min_gap

    def _retry_after(self, r: httpx.Response | None, attempt: int) -> float:
        if r is not None:
            ra = r.headers.get("retry-after")
            try:
                if ra:
                    return min(float(ra), self.max_wait)
            except ValueError:
                pass
        return min(0.5 * 2 ** attempt, self.max_wait)

    async def _send(self, make, idempotent: bool = True, client_id: str | None = None) -> httpx.Response:
        """make() -> naya request (har baar naya timestamp / signature).
        idempotent (GET, status, cancel): 429 / 5xx / timeout par retry.
        Order POST (idempotent=False): sirf 429 par retry (429 = exchange ne liya hi nahi);
        timeout / 5xx = OrderUnknown (laga ya nahi pata nahi, dobara bhejna = double order ka khatra)."""
        attempt = 0
        while True:
            await self._slot()
            self.stats["requests"] += 1
            try:
                r = await make()
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                if not idempotent or attempt >= self.retries:  # connect hi nahi hua: order gaya hi nahi
                    raise RuntimeError(f"Shark se connect nahi hua: {e}") from e
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if not idempotent:
                    self.stats["unknown_orders"] += 1
                    raise OrderUnknown(f"Order bheja par jawab nahi aaya ({type(e).__name__})", client_id) from e
                if attempt >= self.retries:
                    raise RuntimeError(f"Shark timeout: {type(e).__name__}") from e
            else:
                if r.status_code == 429:
                    self.stats["rate_limited"] += 1
                    if attempt >= self.retries:
                        raise RuntimeError(f"Shark rate limit (429), {self.retries} retry ke baad bhi: {r.text[:200]}")
                elif r.status_code >= 500 and not idempotent:
                    self.stats["unknown_orders"] += 1
                    raise OrderUnknown(f"Order par Shark {r.status_code}: {r.text[:200]}", client_id)
                elif r.status_code >= 500 and attempt < self.retries:
                    pass
                else:
                    return r
                await asyncio.sleep(self._retry_after(r, attempt))
                attempt += 1
                self.stats["retries"] += 1
                continue
            await asyncio.sleep(self._retry_after(None, attempt))
            attempt += 1
            self.stats["retries"] += 1

    async def _public(self, path: str, params: dict) -> httpx.Response:
        return await self._send(lambda: self.client.get(path, params=params))

    # ---------- auth ----------
    def _sign(self, ts: str, method: str, path: str, body: str) -> str:
        mode = self.cfg.get("sign_mode", "body")
        if mode == "ts_body":
            msg = ts + body
        elif mode == "ts_method_path_body":
            msg = ts + method.upper() + path + body
        else:
            msg = body
        return hmac.new(self.cfg["api_secret"].encode(), msg.encode(), hashlib.sha256).hexdigest()

    async def _private(self, method: str, path: str, payload: dict | None = None, idempotent: bool = True,
                       client_id: str | None = None) -> dict:
        def make():
            ts = str(int(time.time() * 1000))
            body_d = dict(payload or {})
            body_d["timestamp"] = int(ts)
            body = json.dumps(body_d, separators=(",", ":"))
            headers = {
                "Content-Type": "application/json",
                self.cfg["key_header"]: self.cfg["api_key"],
                self.cfg["sign_header"]: self._sign(ts, method, path, body),
            }
            if self.cfg.get("ts_header"):
                headers[self.cfg["ts_header"]] = ts
            return self.client.request(method, path, content=body, headers=headers)

        r = await self._send(make, idempotent, client_id)
        if r.status_code >= 400:
            raise RuntimeError(f"Shark API {r.status_code}: {r.text[:300]}")
        return r.json()

    # ---------- market ----------
    async def get_ltp(self, symbol: str) -> float:
        r = await self._public(self.cfg["ticker_path"], {"symbol": symbol})
        if r.status_code >= 400:
            raise RuntimeError(f"Ticker {r.status_code}: {r.text[:300]}")
        data = r.json()
        data = _first(data, "data", "result", default=data) if isinstance(data, dict) else data
        if isinstance(data, list):  # kuch APIs saare tickers bhejti hain
            data = next((t for t in data
                         if str(_first(t, "symbol", "market", "pair", default="")).upper() == symbol), {})
        price = _first(data, "last_price", "lastPrice", "ltp", "price", "last", "mark_price")
        if price is None:
            raise RuntimeError(f"Ticker response me price nahi mila: {str(data)[:300]}")
        return float(price)

    # ---------- orders ----------
    TYPE_KEYS = {"MARKET": ("market_order_type", "MARKET"), "LIMIT": ("limit_order_type", "LIMIT"),
                 "STOP_MARKET": ("stop_order_type", "STOP_MARKET"),
                 "STOP_LIMIT": ("stop_limit_order_type", "STOP_LIMIT"),
                 "TAKE_PROFIT": ("tp_order_type", "TAKE_PROFIT_MARKET")}

    def order_payload(self, symbol, side, quantity, kind, price=None, stop_price=None, reduce_only=False,
                      client_id=None) -> dict:
        key, default = self.TYPE_KEYS[kind]
        side = side.upper() if self.cfg.get("side_case", "upper") == "upper" else side.lower()
        payload = {"symbol": symbol, "side": side,
                   self.cfg.get("order_type_field") or "orderType": self.cfg.get(key) or default,
                   "quantity": quantity}
        if price is not None:
            payload[self.cfg.get("price_field") or "price"] = price
        if stop_price is not None:
            payload[self.cfg.get("stop_price_field") or "stopPrice"] = stop_price
        if client_id and self.cfg.get("client_id_field", "clientOrderId"):
            payload[self.cfg.get("client_id_field", "clientOrderId")] = client_id
        if self.cfg.get("market") == "futures":
            if reduce_only:
                payload["reduce_only"] = True  # sirf position band kare, nayi na khole
            else:
                payload["leverage"] = int(float(self.cfg.get("leverage") or 1))
        return payload

    async def place_order(self, symbol, side, quantity, kind, price=None, stop_price=None, reduce_only=False,
                          client_id=None):
        data = await self._private("POST", self.cfg["order_path"],
                                   self.order_payload(symbol, side, quantity, kind, price, stop_price, reduce_only,
                                                      client_id), idempotent=False, client_id=client_id)
        order = _first(data, "data", "order", "result", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        oid = _first(order, "id", "order_id", "orderId")
        if oid is None:
            raise RuntimeError(f"Order id nahi mila: {str(data)[:300]}")
        raw = str(_first(order, "status", "state", default="")).lower()
        avg = _first(order, "avg_price", "avgPrice", "price_per_unit")
        if kind == "MARKET":
            avg = avg or _first(order, "price")
            return OrderResult(str(oid), float(avg) if avg else await self.get_ltp(symbol), "FILLED")
        filled = raw in FILLED
        return OrderResult(str(oid), float(avg) if avg else None, "FILLED" if filled else "OPEN")

    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        return await self.place_order(symbol, side, quantity, "MARKET")

    # ---------- protective SL / TP ----------
    async def stop_order(self, symbol, side, quantity, stop_price) -> str:
        return (await self.place_order(symbol, side, quantity, "STOP_MARKET", stop_price=stop_price,
                                       reduce_only=True)).order_id

    async def take_profit_order(self, symbol, side, quantity, price) -> str:
        return (await self.place_order(symbol, side, quantity, "TAKE_PROFIT", stop_price=price,
                                       reduce_only=True)).order_id

    async def order_status(self, symbol, order_id) -> OrderStatus:
        data = await self._private("POST", self.cfg["order_status_path"], {"id": order_id, "symbol": symbol})
        order = _first(data, "data", "order", "result", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        raw = str(_first(order, "status", "state", default="")).lower()
        avg = _first(order, "avg_price", "avgPrice", "price_per_unit")
        avg = float(avg) if avg else None
        fq = _first(order, "filled_quantity", "filledQty", "executedQty", "filled_qty", "executed_quantity")
        fq = float(fq) if fq is not None else None
        if raw in FILLED:
            return OrderStatus("FILLED", avg, fq)
        if raw in DEAD:
            return OrderStatus("CANCELLED", avg, fq)
        return OrderStatus("OPEN", avg, fq)

    async def cancel_order(self, symbol, order_id) -> None:
        await self._private("POST", self.cfg["cancel_path"], {"id": order_id, "symbol": symbol})

    async def find_order(self, symbol, client_id) -> OrderResult | None:
        """Client order id se order status. Exchange 4xx ('nahi mila') de to None."""
        field = self.cfg.get("client_id_field", "clientOrderId")
        if not field:
            raise NotImplementedError("client_id_field khaali hai: client order id se dhoondh nahi sakte")
        try:
            data = await self._private("POST", self.cfg["order_status_path"], {field: client_id, "symbol": symbol})
        except RuntimeError as e:
            if "Shark API 4" in str(e):
                return None
            raise
        order = _first(data, "data", "order", "result", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        oid = _first(order, "id", "order_id", "orderId")
        if oid is None:
            return None
        raw = str(_first(order, "status", "state", default="")).lower()
        avg = _first(order, "avg_price", "avgPrice", "price_per_unit")
        st = "FILLED" if raw in FILLED else "CANCELLED" if raw in DEAD else "OPEN"
        return OrderResult(str(oid), float(avg) if avg else None, st)

    async def positions(self) -> dict[str, float]:
        path = self.cfg.get("positions_path")
        if not path:
            raise NotImplementedError("positions_path set nahi (Settings > Shark connection)")
        data = await self._private("POST", path)
        rows = _first(data, "data", "positions", "result", default=data) if isinstance(data, dict) else data
        out: dict[str, float] = {}
        for p in rows or []:
            sym = str(_first(p, "symbol", "pair", "market", default="")).upper()
            q = _first(p, "positionAmt", "position_amt", "quantity", "qty", "size", "active_pos")
            if not sym or q is None:
                continue
            q = float(q)
            side = str(_first(p, "side", "positionSide", default="")).upper()
            if side in ("SELL", "SHORT") and q > 0:
                q = -q
            if abs(q) > 1e-12:
                out[sym] = out.get(sym, 0) + q
        return out

    async def symbol_rules(self) -> dict[str, dict]:
        path = self.cfg.get("markets_path")
        if not path:
            raise NotImplementedError("markets_path set nahi (Settings > Shark connection)")
        r = await self._public(path, {})
        if r.status_code >= 400:
            raise RuntimeError(f"Markets {r.status_code}: {r.text[:300]}")
        return parse_rules_response(r.json())

    async def get_candles(self, symbol: str, interval: str = "1d", limit: int = 60) -> list[dict]:
        r = await self._public(self.cfg["candles_path"], {"symbol": symbol, "interval": interval, "limit": limit})
        if r.status_code >= 400:
            raise RuntimeError(f"Candles {r.status_code}: {r.text[:300]}")
        data = r.json()
        rows = _first(data, "data", "result", "candles", default=data) if isinstance(data, dict) else data
        return parse_candles(rows)

    async def balance(self) -> object:
        return await self._private("POST", self.cfg["balance_path"])

    async def test_connection(self, symbol: str = "BTCUSDT") -> dict:
        """Public (price) + private (balance) dono check karta hai. Koi order nahi lagta."""
        result = {"public_ok": False, "private_ok": False}
        try:
            result["ltp"] = await self.get_ltp(symbol)
            result["public_ok"] = True
        except Exception as e:
            result["public_error"] = str(e)
        try:
            bal = await self.balance()
            result["private_ok"] = True
            result["balance_sample"] = json.dumps(bal)[:400]
        except Exception as e:
            result["private_error"] = str(e)
        return result

    async def close(self):
        await self.client.aclose()
