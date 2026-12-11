"""Telegram alerts: entry, stoploss, target, repeat, system close aur errors phone par."""
import logging

import httpx

log = logging.getLogger("notifier")


class Notifier:
    def __init__(self, cfg: dict, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg  # BrokerConfig.values (live dict, save karte hi naya token lag jata hai)
        self._transport = transport
        self.sent: list[str] = []

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("telegram_token") and self.cfg.get("telegram_chat_id"))

    async def send(self, text: str, raise_errors: bool = False) -> bool:
        self.sent.append(text)
        if not self.enabled:
            return False
        try:
            async with httpx.AsyncClient(timeout=10, transport=self._transport) as c:
                r = await c.post(f"https://api.telegram.org/bot{self.cfg['telegram_token']}/sendMessage",
                                 json={"chat_id": self.cfg["telegram_chat_id"], "text": text})
                if r.status_code >= 400:
                    raise RuntimeError(f"Telegram {r.status_code}: {r.text[:200]}")
            return True
        except Exception as e:  # alert fail hone se trading kabhi nahi rukni chahiye
            log.warning("telegram send failed: %s", e)
            if raise_errors:
                raise
            return False
