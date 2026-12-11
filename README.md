# Agentic Crypto Dashboard – Shark Exchange auto-repeat bot

Subah 5:30 par daily candle dekh ke aap sirf **SYMBOL, BUY/SELL, ENTRY, STOPLOSS, TARGET** daalo.
Baaki sab agents (brains) 24x7 sambhalte hain: entry trigger par order, SL/TP par exit,
aur **stoploss hit hone par order repeat** (max 3 trades).

## Repeat rules
| Situation | Kya hoga |
|---|---|
| Trade #1 TARGET hit | System band ✅ |
| Trade #1 SL hit | Same order dobara arm → Trade #2 |
| Trade #2 TARGET hit | System band ✅ |
| Trade #1 & #2 dono SL | Trade #3 chalega, uska jo bhi result ho → system band |
| Max trades | 3 (dashboard se 1–3 chun sakte ho) |

## Architecture – har step me brain, sab ek Main Brain Memory se jude
```
Dashboard (browser) ──► FastAPI ──► Engine (24x7 loop, har 2 sec)
                                      │
     InputBrain   (Step 1: inputs validate, risk:reward)
     EntryBrain   (Step 2: entry trigger hua?)
     ExitBrain    (Step 3: SL ya TARGET hit?)
     RepeatBrain  (Step 4: repeat ya band?)
     OrderAgent   (broker par market order)
                                      │
                    Main Brain Memory (SQLite: plans, trades, brain_log)
                                      │
                    Broker: Paper (test) | Shark Exchange (live)
```
Har brain ka "thought → decision" memory me save hota hai aur dashboard ke **Brain log** me dikhta hai.
Server restart ho to bhi memory se wahi state wapas load hoti hai.

**Entry kaise trigger hota hai:** plan arm karte waqt LTP dekha jata hai. Entry LTP se upar hai to
price upar jaake entry cross kare tab order (breakout); neeche hai to price neeche aake touch kare tab (pullback).
SL hit ke baad repeat me bhi yahi logic – price wapas entry par aaye tab next trade.

## Chalana
```bash
pip install -r requirements.txt
cp .env.example .env      # BROKER=paper se shuru karo
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Browser: `http://<server-ip>:8000` (password = `DASHBOARD_PASSWORD`, username kuch bhi).

**Paper mode** me "Paper mode: price simulate" box se price badal ke poora flow test karo.
Tests: `python -m pytest -q`

## Live (Shark Exchange)
1. Shark Exchange me API key + secret banao (sirf trade permission, withdrawal OFF).
2. `.env` me `BROKER=shark`, `SHARK_API_KEY`, `SHARK_API_SECRET` bharo.
3. ⚠️ `app/brokers/shark.py` ke endpoint paths / signature ko Shark Exchange ke official API docs
   se match karo (`.env` me `SHARK_BASE_URL`, `SHARK_TICKER_PATH`, `SHARK_ORDER_PATH`,
   `SHARK_KEY_HEADER`, `SHARK_SIGN_HEADER`). Pehle bahut chhoti quantity se test karo.

## 24x7
Laptop band hua to bot band. Isliye ek chhota VPS (AWS/DigitalOcean etc.) lo aur
`deploy/crypto-bot.service` se systemd service banao – crash/reboot par auto restart.

## Dhyan rakhein
- SL/TP engine LTP dekh ke **market order** se exit karta hai, to fast market me thoda slippage ho sakta hai.
- Engine har `POLL_SECONDS` me price check karta hai; bahut tez wick (2 sec ke andar) miss ho sakti hai.
- Ye trading advice nahi hai; risk aapka hai.
