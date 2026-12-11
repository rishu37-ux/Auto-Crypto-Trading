"""Shark Exchange live broker adapter.

Saari API details (base URL, paths, header names, signing tareeka, spot/futures)
dashboard ke "Shark Exchange connection" panel se set hoti hain - code badalne ki
zarurat nahi. Shark ke official API docs (docs.sharkexchange.in) se values milao,
phir "Test connection" dabao.
"""
import hashlib
import hmac
import json
import time

import httpx

from .base import Broker, OrderResult, OrderStatus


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


class SharkBroker(Broker):
    name = "shark"

    def __init__(self, cfg: dict, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        if not cfg.get("api_key") or not cfg.get("api_secret"):
            raise RuntimeError("Shark API key / secret set nahi hai (dashboard > Shark Exchange connection)")
        self.client = httpx.AsyncClient(base_url=cfg["base_url"].rstrip("/"), timeout=10,
                                        transport=transport)
        self.protective = str(cfg.get("broker_sl_tp", "0")) == "1"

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

    async def _private(self, method: str, path: str, payload: dict | None = None) -> dict:
        ts = str(int(time.time() * 1000))
        payload = dict(payload or {})
        payload.setdefault("timestamp", int(ts))
        body = json.dumps(payload, separators=(",", ":"))
        headers = {
            "Content-Type": "application/json",
            self.cfg["key_header"]: self.cfg["api_key"],
            self.cfg["sign_header"]: self._sign(ts, method, path, body),
        }
        if self.cfg.get("ts_header"):
            headers[self.cfg["ts_header"]] = ts
        r = await self.client.request(method, path, content=body, headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"Shark API {r.status_code}: {r.text[:300]}")
        return r.json()

    # ---------- market ----------
    async def get_ltp(self, symbol: str) -> float:
        r = await self.client.get(self.cfg["ticker_path"], params={"symbol": symbol})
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
    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        payload = {
            "symbol": symbol,
            "side": side.lower(),
            "order_type": "market_order",
            "quantity": quantity,
        }
        if self.cfg.get("market") == "futures":
            payload["leverage"] = int(float(self.cfg.get("leverage") or 1))
        data = await self._private("POST", self.cfg["order_path"], payload)
        order = _first(data, "data", "order", "result", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        oid = str(_first(order, "id", "order_id", "orderId", default="?"))
        avg = _first(order, "avg_price", "avgPrice", "price_per_unit", "price")
        avg = float(avg) if avg else await self.get_ltp(symbol)
        return OrderResult(order_id=oid, avg_price=avg, status=str(_first(order, "status", default="PLACED")))

    # ---------- protective SL / TP ----------
    async def _conditional(self, order_type: str, symbol: str, side: str, quantity: float, price: float) -> str:
        payload = {
            "symbol": symbol,
            "side": side.lower(),
            "order_type": order_type,
            "quantity": quantity,
            self.cfg.get("stop_price_field") or "stop_price": price,
        }
        if self.cfg.get("market") == "futures":
            payload["reduce_only"] = True  # sirf position band kare, nayi na khole
        data = await self._private("POST", self.cfg["order_path"], payload)
        order = _first(data, "data", "order", "result", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        oid = _first(order, "id", "order_id", "orderId")
        if oid is None:
            raise RuntimeError(f"Order id nahi mila: {str(data)[:300]}")
        return str(oid)

    async def stop_order(self, symbol, side, quantity, stop_price) -> str:
        return await self._conditional(self.cfg.get("stop_order_type", "stop_market"), symbol, side, quantity, stop_price)

    async def take_profit_order(self, symbol, side, quantity, price) -> str:
        return await self._conditional(self.cfg.get("tp_order_type", "take_profit_market"), symbol, side, quantity, price)

    async def order_status(self, symbol, order_id) -> OrderStatus:
        data = await self._private("POST", self.cfg["order_status_path"], {"id": order_id, "symbol": symbol})
        order = _first(data, "data", "order", "result", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        raw = str(_first(order, "status", "state", default="")).lower()
        avg = _first(order, "avg_price", "avgPrice", "price_per_unit")
        if raw in ("filled", "closed", "executed", "complete", "completed"):
            return OrderStatus("FILLED", float(avg) if avg else None)
        if raw in ("cancelled", "canceled", "rejected", "expired"):
            return OrderStatus("CANCELLED")
        return OrderStatus("OPEN")

    async def cancel_order(self, symbol, order_id) -> None:
        await self._private("POST", self.cfg["cancel_path"], {"id": order_id, "symbol": symbol})

    async def get_candles(self, symbol: str, interval: str = "1d", limit: int = 60) -> list[dict]:
        r = await self.client.get(self.cfg["candles_path"],
                                  params={"symbol": symbol, "interval": interval, "limit": limit})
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
