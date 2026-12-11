# Agentic Crypto Dashboard – Shark Exchange auto-repeat bot

Subah 5:30 par daily candle dekh ke aap sirf **SYMBOL, BUY/SELL, ENTRY, STOPLOSS, TARGET** daalo.
Baaki sab agents (brains) 24x7 sambhalte hain: entry trigger par order, SL/TP par exit,
aur **stoploss hit hone par order repeat** (max 3 trades).

## Features
- **Trade tab:** symbol dropdown (27 popular USDT pairs + koi bhi custom symbol), LTP button, BUY/SELL,
  Entry/SL/Target, **risk calculator** (risk USDT daalo → quantity khud), live R:R aur worst-case loss,
  **entry validity** (4/8/12/24h, warna plan EXPIRED), **STOP ALL kill switch**, brain log.
- **History & Stats tab:** total PnL, win rate, avg win/loss, max drawdown, equity curve, daily PnL,
  symbol-wise performance, saare trades ki list.
- **Settings tab:** Shark Exchange connection (test + Go LIVE) aur **Telegram alerts**
  (armed, entry, SL, target, repeat, band, expiry, cancel, errors).
- Ek saath kai symbols ke plans chal sakte hain (jaise BTC aur ETH dono).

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

## Sirf GitHub link se chalana (test ke liye, kuch install nahi)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/rishu37-ux/Auto-Crypto-Trading?ref=claude/youthful-brahmagupta-b3bba8)

Button dabao → "Create codespace" → 1–2 minute me dashboard browser me khul jayega (password `change-me`).
Ye **sirf paper mode testing** ke liye hai: Codespace ~30 minute idle hone par band ho jata hai,
to 24x7 live trading ke liye VPS hi chahiye (docs/Setup-Guide.pdf, Part B).

## Chalana
```bash
pip install -r requirements.txt
cp .env.example .env      # BROKER=paper se shuru karo
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Browser: `http://<server-ip>:8000` (password = `DASHBOARD_PASSWORD`, username kuch bhi).

**Paper mode** me "Paper mode: price simulate" box se price badal ke poora flow test karo.
Tests: `python -m pytest -q`

## Live (Shark Exchange) – dashboard se connect
Poori step-by-step guide (Windows test, VPS deploy, Shark connect): **[docs/Setup-Guide.pdf](docs/Setup-Guide.pdf)**

1. Shark Exchange > Profile > **API Management** me key banao (Trade ON, **withdrawal OFF**, IP whitelist me VPS IP).
2. Dashboard ke **Shark Exchange connection** panel me API key/secret daalo, Market (Futures/Spot) chuno, **Save**.
3. **Advanced API settings** (base URL, paths, header names, signing) Shark ke official API docs se milao.
4. **Test connection**: price API + account API check (koi order nahi lagta).
5. **Go LIVE**: tabhi hota hai jab test pass ho aur koi plan active na ho. Wapas jaane ke liye **Paper mode**.

Settings `data/broker_config.json` me save hoti hain (sirf owner padh sakta hai); secret dashboard par kabhi wapas nahi dikhta.
Pehle bahut chhoti quantity se test karo.

## Docker se deploy (VPS par ek command)
```bash
cp .env.example .env && docker compose up -d --build
```
Data `./data` folder me safe rehta hai; dashboard sirf `127.0.0.1:8000` par (SSH tunnel se kholo).

## 24x7
Laptop band hua to bot band. Isliye ek chhota VPS (AWS/DigitalOcean etc.) lo aur
`deploy/crypto-bot.service` se systemd service banao – crash/reboot par auto restart.

## Dhyan rakhein
- SL/TP engine LTP dekh ke **market order** se exit karta hai, to fast market me thoda slippage ho sakta hai.
- Engine har `POLL_SECONDS` me price check karta hai; bahut tez wick (2 sec ke andar) miss ho sakti hai.
- Ye trading advice nahi hai; risk aapka hai.

## Aage kya jod sakte hain (roadmap)
- Broker-side SL/TP (bracket order) taki bot band ho tab bhi exchange par protection rahe
- Partial booking (50% TP1 par, baaki TP2) aur trailing stoploss / breakeven
- Daily max-loss limit, ek din me max plans
- Candle data se auto suggestion (pichhle din ka high/low, ATR based SL) - final decision aapka
- Price ke liye WebSocket (2 sec polling ki jagah real-time)
- Login (username+password, 2FA), multi-user
- Mobile app / PWA, Telegram commands se plan arm/cancel
- Backtest: pichhle data par is strategy ka result
