"""Real-time price feed (WebSocket).

Polling (har 2 sec) ki jagah exchange ka WebSocket har trade/tick par price bhejta hai,
aur engine turant check karta hai. Tez wick miss hone ka khatra kam hota hai.

Shark ke WebSocket ka format settings se set hota hai:
    ws_url        e.g. wss://stream.sharkexchange.in/ws
    ws_subscribe  subscribe message, {symbol} ki jagah symbol aata hai
    ws_symbol_key / ws_price_key   message me symbol aur price kis key me hai
WebSocket band / disconnect ho to engine apne aap REST polling par chalta rehta hai.
"""
import asyncio
import json
import logging
import time

log = logging.getLogger("price_stream")

SYMBOL_KEYS = ("symbol", "s", "pair", "market", "instrument")
PRICE_KEYS = ("last_price", "lastPrice", "ltp", "price", "p", "c", "last", "mark_price")


def extract_prices(msg, symbol_key: str = "", price_key: str = "") -> list[tuple[str, float]]:
    """JSON message me kahin bhi {symbol, price} jaisa object ho to nikaal lo (nested bhi)."""
    sk = ((symbol_key,) if symbol_key else ()) + SYMBOL_KEYS
    pk = ((price_key,) if price_key else ()) + PRICE_KEYS
    out = []

    def walk(o, parent_symbol=None):
        if isinstance(o, dict):
            sym = next((o[k] for k in sk if isinstance(o.get(k), str)), parent_symbol)
            price = next((o[k] for k in pk if o.get(k) not in (None, "") and not isinstance(o[k], (dict, list))), None)
            if sym and price is not None:
                try:
                    out.append((sym.upper(), float(price)))
                except (TypeError, ValueError):
                    pass
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v, sym)
        elif isinstance(o, list):
            for v in o:
                walk(v, parent_symbol)

    walk(msg)
    return out


class PriceStream:
    def __init__(self, cfg: dict, on_price=None, max_age: float = 10.0):
        self.cfg = cfg
        self.on_price = on_price
        self.max_age = max_age
        self.prices: dict[str, tuple[float, float]] = {}
        self.symbols: set[str] = set()
        self.connected = False
        self.last_error = ""
        self.last_msg = 0.0
        self._ws = None
        self._task: asyncio.Task | None = None
        self._subscribed: set[str] = set()

    @property
    def enabled(self) -> bool:
        # paper mode me simulated price hi chalega
        return bool(self.cfg.get("ws_url")) and self.cfg.get("mode", "shark") != "paper"

    def status(self) -> dict:
        return {"enabled": self.enabled, "connected": self.connected, "last_msg": self.last_msg,
                "error": self.last_error, "symbols": sorted(self._subscribed)}

    def get(self, symbol: str) -> float | None:
        v = self.prices.get(symbol.upper())
        if v and time.time() - v[1] <= self.max_age:
            return v[0]
        return None

    async def want(self, symbols: set[str]) -> None:
        """Engine batata hai kin symbols ka price chahiye; naye symbols subscribe karo."""
        self.symbols = {s.upper() for s in symbols}
        if self._ws is not None and self.connected:
            for s in self.symbols - self._subscribed:
                await self._subscribe(s)

    async def _subscribe(self, symbol: str) -> None:
        tpl = self.cfg.get("ws_subscribe") or ""
        if tpl:
            await self._ws.send(tpl.replace("{symbol}", symbol))
        self._subscribed.add(symbol)

    def start(self) -> None:
        if self.enabled and not self._task:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        self.connected = False

    async def restart(self) -> None:
        await self.stop()
        self.prices.clear()
        self.start()

    async def _run(self) -> None:
        import websockets

        backoff = 1
        while True:
            try:
                async with websockets.connect(self.cfg["ws_url"], ping_interval=20, open_timeout=10) as ws:
                    self._ws, self.connected, self.last_error = ws, True, ""
                    self._subscribed = set()
                    backoff = 1
                    for s in self.symbols:
                        await self._subscribe(s)
                    async for raw in ws:
                        self.last_msg = time.time()
                        try:
                            msg = json.loads(raw)
                        except (TypeError, ValueError):
                            continue
                        for sym, price in extract_prices(msg, self.cfg.get("ws_symbol_key", ""),
                                                         self.cfg.get("ws_price_key", "")):
                            self.prices[sym] = (price, time.time())
                            if self.on_price:
                                self.on_price(sym, price)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.last_error = str(e)[:200]
                log.warning("price stream error: %s", e)
            self.connected, self._ws = False, None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
