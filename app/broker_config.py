"""Broker connection settings - dashboard se save hote hain (data/broker_config.json).

.env ki values default hain; dashboard se save ki gayi values unhe override karti hain.
API secret kabhi bhi API response me wapas nahi bheja jata (masked).
"""
import json
import os
from pathlib import Path

FIELDS = {
    # name: (env var, default)
    "mode": ("BROKER", "paper"),                       # paper | shark
    "api_key": ("SHARK_API_KEY", ""),
    "api_secret": ("SHARK_API_SECRET", ""),
    "base_url": ("SHARK_BASE_URL", "https://api.sharkexchange.in"),
    "market": ("SHARK_MARKET", "futures"),             # spot | futures
    "ticker_path": ("SHARK_TICKER_PATH", "/api/v1/market/ticker"),
    "order_path": ("SHARK_ORDER_PATH", "/api/v1/orders"),
    "balance_path": ("SHARK_BALANCE_PATH", "/api/v1/wallet/balance"),
    "key_header": ("SHARK_KEY_HEADER", "api-key"),
    "sign_header": ("SHARK_SIGN_HEADER", "signature"),
    "ts_header": ("SHARK_TS_HEADER", "timestamp"),
    # body       = HMAC(secret, json_body)
    # ts_body    = HMAC(secret, timestamp + json_body)
    # ts_method_path_body = HMAC(secret, timestamp + METHOD + path + body)
    "sign_mode": ("SHARK_SIGN_MODE", "body"),
    "leverage": ("SHARK_LEVERAGE", "1"),
    # Broker-side SL/TP (1 = entry ke turant baad exchange par stop + target orders)
    "broker_sl_tp": ("BROKER_SL_TP", "1"),
    # Order API ke naam (Shark docs: orderType = MARKET / LIMIT / STOP_MARKET / STOP_LIMIT, price, stopPrice)
    "order_type_field": ("SHARK_ORDER_TYPE_FIELD", "orderType"),
    "side_case": ("SHARK_SIDE_CASE", "upper"),           # upper = BUY/SELL, lower = buy/sell
    "price_field": ("SHARK_PRICE_FIELD", "price"),
    "market_order_type": ("SHARK_MARKET_ORDER_TYPE", "MARKET"),
    "limit_order_type": ("SHARK_LIMIT_ORDER_TYPE", "LIMIT"),
    "stop_order_type": ("SHARK_STOP_ORDER_TYPE", "STOP_MARKET"),
    "stop_limit_order_type": ("SHARK_STOP_LIMIT_ORDER_TYPE", "STOP_LIMIT"),
    "tp_order_type": ("SHARK_TP_ORDER_TYPE", "TAKE_PROFIT_MARKET"),
    "stop_price_field": ("SHARK_STOP_PRICE_FIELD", "stopPrice"),
    "order_status_path": ("SHARK_ORDER_STATUS_PATH", "/api/v1/orders/status"),
    "cancel_path": ("SHARK_CANCEL_PATH", "/api/v1/orders/cancel"),
    "candles_path": ("SHARK_CANDLES_PATH", "/api/v1/market/candles"),
    # Duplicate order se bachav: har order par hamara apna id (khaali = exchange support nahi karta)
    "client_id_field": ("SHARK_CLIENT_ID_FIELD", "clientOrderId"),
    # Reconcile (exchange positions) aur symbol rules ke paths - Shark docs se bharo (khaali = off)
    "positions_path": ("SHARK_POSITIONS_PATH", ""),
    "markets_path": ("SHARK_MARKETS_PATH", ""),
    "rate_limit_per_sec": ("SHARK_RATE_LIMIT_PER_SEC", "8"),   # Shark ko max itni requests / sec
    # Real-time price (WebSocket). Khaali = REST polling
    "ws_url": ("SHARK_WS_URL", ""),
    "ws_subscribe": ("SHARK_WS_SUBSCRIBE", '{"type":"subscribe","channel":"ticker","symbol":"{symbol}"}'),
    "ws_symbol_key": ("SHARK_WS_SYMBOL_KEY", "symbol"),
    "ws_price_key": ("SHARK_WS_PRICE_KEY", "last_price"),
    # Risk limits (0 = off). Trading day = subah 5:30 IST (00:00 UTC) se
    "daily_max_loss": ("DAILY_MAX_LOSS", "0"),
    "max_plans_per_day": ("MAX_PLANS_PER_DAY", "0"),
    # Telegram alerts (BotFather se token, chat id @userinfobot se)
    "telegram_token": ("TELEGRAM_BOT_TOKEN", ""),
    "telegram_chat_id": ("TELEGRAM_CHAT_ID", ""),
    # Order execution preferences (ExecutionBrain)
    "entry_order_type": ("ENTRY_ORDER_TYPE", "stop_limit"),  # auto | market | limit | stop_market | stop_limit
    # Entry buffer: pts = USDT points (INR pair par live rate se badalte hain) | pct = purana % buffer
    "entry_offset_unit": ("ENTRY_OFFSET_UNIT", "pts"),
    "stop_trigger_offset": ("STOP_TRIGGER_OFFSET", "10"),  # stopPrice = entry +/- itne points
    "stop_limit_offset": ("STOP_LIMIT_OFFSET", "30"),      # limit price = entry +/- itne points (buffer)
    "usdt_inr_rate": ("USDT_INR_RATE", "0"),               # INR pair: live rate na mile to ye (0 = live hi)
    "reentry_gap_min": ("REENTRY_GAP_MIN", "7"),           # ek entry se agli entry me kam se kam itne minute
    "sl_exit_type": ("SL_EXIT_TYPE", "stop_market"),       # stop_market | stop_limit
    "tp_exit_type": ("TP_EXIT_TYPE", "limit"),             # limit | take_profit
    "limit_buffer_pct": ("LIMIT_BUFFER_PCT", "0.1"),       # limit price entry se kitna % aage tak
    "limit_wait_sec": ("LIMIT_WAIT_SEC", "10"),            # limit itne sec me na bhare to fallback
    "limit_fallback": ("LIMIT_FALLBACK", "market"),        # market | wait
    "max_slippage_pct": ("MAX_SLIPPAGE_PCT", "0.5"),       # fallback market isse zyada door na ho
    # Adaptive learning (seekhne wale brains). Kuch bhi apne aap live par lagu nahi hota
    "learning_mode": ("LEARNING_MODE", "on"),          # on | off
    "learn_min_samples": ("LEARN_MIN_SAMPLES", "8"),   # sabak ke liye kam se kam trades
    "learn_from": ("LEARN_FROM", "live"),              # live | all (paper bhi)
    "suggest_rr": ("SUGGEST_RR", "2"),
    "suggest_atr_mult": ("SUGGEST_ATR_MULT", "1"),
    "default_valid_hours": ("DEFAULT_VALID_HOURS", "24"),
    # Safety & ops
    "symbol_rules": ("SYMBOL_RULES", ""),            # JSON: {"BTCUSDT": {"qty_step":0.0001,"price_tick":0.1,...}}
    "guard_wait_sec": ("GUARD_WAIT_SEC", "30"),      # unknown order ko itne sec dhoondho, phir "nahi laga"
    "reconcile_min": ("RECONCILE_MIN", "5"),         # har itne minute exchange se milan (0 = off)
    "backup_keep": ("BACKUP_KEEP", "14"),            # kitne din ke daily backup rakhne
    "heartbeat_url": ("HEARTBEAT_URL", ""),          # healthchecks.io / Uptime Kuma push URL
    "heartbeat_sec": ("HEARTBEAT_SEC", "60"),
}
SECRET_FIELDS = ("api_key", "api_secret", "telegram_token", "heartbeat_url")
SIGN_MODES = ("body", "ts_body", "ts_method_path_body")


class BrokerConfig:
    def __init__(self, path: str):
        self.path = Path(path)
        self.values = {k: os.getenv(env, default) for k, (env, default) in FIELDS.items()}
        if self.path.exists():
            saved = json.loads(self.path.read_text() or "{}")
            self.values.update({k: v for k, v in saved.items() if k in FIELDS})

    def get(self, key: str) -> str:
        return str(self.values.get(key, ""))

    def update(self, data: dict) -> None:
        for k, v in data.items():
            if k not in FIELDS or v is None:
                continue
            v = str(v).strip()
            if k in SECRET_FIELDS and (v == "" or "•" in v):
                continue  # khaali / masked value = purani value rakho
            self.values[k] = v
        if self.values["sign_mode"] not in SIGN_MODES:
            raise ValueError(f"sign_mode {SIGN_MODES} me se hona chahiye")
        for k in ("daily_max_loss", "max_plans_per_day"):
            try:
                if float(self.values[k] or 0) < 0:
                    raise ValueError
            except ValueError:
                raise ValueError(f"{k} 0 ya usse zyada number hona chahiye")
        for k, allowed in (("entry_order_type", ("auto", "market", "limit", "stop_market", "stop_limit")),
                           ("sl_exit_type", ("stop_market", "stop_limit")), ("tp_exit_type", ("limit", "take_profit")),
                           ("limit_fallback", ("market", "wait")), ("side_case", ("upper", "lower"))):
            if self.values[k] not in allowed:
                raise ValueError(f"{k}: {' / '.join(allowed)} me se chuno")
        for k, lo, hi in (("limit_buffer_pct", 0, 2), ("limit_wait_sec", 0, 300), ("max_slippage_pct", 0, 5)):
            try:
                v = float(self.values[k])
            except ValueError:
                raise ValueError(f"{k} number hona chahiye")
            if not lo <= v <= hi:
                raise ValueError(f"{k} {lo}-{hi} ke beech")
        if self.values["entry_offset_unit"] not in ("pts", "pct"):
            raise ValueError("entry_offset_unit pts ya pct")
        for k, lo, hi in (("stop_trigger_offset", 0, 1e9), ("stop_limit_offset", 0, 1e9), ("usdt_inr_rate", 0, 1000),
                          ("reentry_gap_min", 0, 240)):
            try:
                v = float(self.values[k])
            except ValueError:
                raise ValueError(f"{k} number hona chahiye")
            if not lo <= v <= hi:
                raise ValueError(f"{k} {lo:g}-{hi:g} ke beech")
        if float(self.values["stop_limit_offset"]) < float(self.values["stop_trigger_offset"]):
            raise ValueError("Limit buffer (points) trigger points se kam nahi ho sakta: limit trigger ke aage honi chahiye")
        if self.values["learning_mode"] not in ("on", "off"):
            raise ValueError("learning_mode on ya off")
        if self.values["learn_from"] not in ("live", "all"):
            raise ValueError("learn_from live ya all")
        for k, lo, hi in (("learn_min_samples", 5, 500), ("suggest_rr", 0.5, 10),
                          ("suggest_atr_mult", 0.2, 5), ("default_valid_hours", 1, 72)):
            try:
                v = float(self.values[k])
            except ValueError:
                raise ValueError(f"{k} number hona chahiye")
            if not lo <= v <= hi:
                raise ValueError(f"{k} {lo}-{hi} ke beech")
        for k, lo, hi in (("rate_limit_per_sec", 0.2, 100), ("guard_wait_sec", 5, 600), ("reconcile_min", 0, 1440),
                          ("backup_keep", 1, 365), ("heartbeat_sec", 10, 3600)):
            try:
                v = float(self.values[k])
            except ValueError:
                raise ValueError(f"{k} number hona chahiye")
            if not lo <= v <= hi:
                raise ValueError(f"{k} {lo}-{hi} ke beech")
        url = self.values["heartbeat_url"]
        if url and not url.startswith(("https://", "http://")):
            raise ValueError("heartbeat_url http(s):// se shuru hona chahiye")
        from .precision import parse_rules
        try:
            rules = parse_rules(self.values["symbol_rules"])
        except (ValueError, TypeError) as e:
            raise ValueError(f"symbol_rules: {e}")
        self.values["symbol_rules"] = json.dumps(rules) if rules else ""
        if self.values["mode"] not in ("paper", "shark"):
            raise ValueError("mode paper ya shark hona chahiye")
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.values, indent=2))
        try:
            os.chmod(self.path, 0o600)  # sirf owner padh sake
        except OSError:
            pass

    def masked(self) -> dict:
        out = dict(self.values)
        for k in SECRET_FIELDS:
            v = out.get(k, "")
            out[k] = (v[:4] + "•" * 8) if v else ""
        out["has_credentials"] = bool(self.values["api_key"] and self.values["api_secret"])
        out["has_heartbeat"] = bool(self.values["heartbeat_url"])
        out["has_telegram"] = bool(self.values["telegram_token"] and self.values["telegram_chat_id"])
        return out
