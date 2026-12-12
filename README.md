# Agentic Crypto Dashboard – Shark Exchange auto-repeat bot

Subah 5:30 par daily candle dekh ke aap sirf **SYMBOL, BUY/SELL, ENTRY, STOPLOSS, TARGET** daalo.
Baaki sab agents (brains) 24x7 sambhalte hain: entry trigger par order, SL/TP par exit,
aur **stoploss hit hone par order repeat** (max 3 trades).

## Features
- **Trade tab:** symbol dropdown (27 USDT pairs + custom), LTP, **daily candle se suggestion** (kal ka high/low,
  ATR SL, trend), risk calculator, R:R preview, entry validity, **smart exit** (TP1 partial booking,
  breakeven, trailing SL), STOP ALL, aaj ka PnL / loss-limit bar, brain log.
- **Exchange-side SL/TP:** entry ke turant baad exchange par stop + target orders; bot/VPS band ho tab bhi
  position protected. Bot backup me LTP bhi dekhta hai.
- **Real-time price:** WebSocket (configurable), na chale to 2 sec polling.
- **Risk limits:** daily max loss (sab band + kal tak block), max plans per day.
- **History & Stats:** PnL, win rate, drawdown, equity curve, daily / symbol-wise.
- **Backtest:** poora routine (5:30 setup + 3-trade repeat) 1h candles par; broker data ya CSV.
- **Telegram:** har step ka alert + commands (/status, /arm, /cancel, /stopall ... `/confirm` code ke saath).
- **Login + 2FA + users:** admin / viewer roles, Google Authenticator, audit log, brute-force lock.
- **Mobile app (PWA):** phone browser me "Add to Home Screen".
- **Agents tab (3D + 2D):** saare brains / agents ka network, live health (engine heartbeat, broker latency,
  memory, stream, Telegram) aur ek end-to-end dry-run jo har peer-to-peer link ko verify karta hai.
- **Signature design:** crimson + gold theme, serif headings, mobile friendly.
- **Order types (ExecutionBrain):** entry auto / market / limit / stop-market / stop-limit (settings me default,
  har plan me alag bhi). Limit na bhare to timeout ke baad market fallback (max slippage ke andar);
  stop-market / stop-limit entry pehle se exchange par. SL stop-market, TP limit ya take-profit. Har order ka
  fill % aur slippage report, aur usi data se sifarish ki kaunsa type behtar.
- **Stop-limit entry (points buffer):** BUY stopPrice = entry + 10, limit = entry + 30 (SELL ulta; settings me
  badlo). INR pair par points live BTCINR ÷ BTCUSDT rate se badalte hain. **Entry gap** (default 7 min): pichhli
  entry se agli entry tak kam se kam itna samay (CooldownBrain).
- **Safety & ops (production):** PrecisionBrain (qty step / price tick / min qty / min notional),
  GuardAgent (client order id: timeout par double order nahi), Shark rate limit + 429 retry,
  ReconcileBrain (start + har 5 min exchange positions / SL milan), roz database backup, heartbeat
  (healthchecks.io) + bina login `/healthz`.
- **Adaptive learning (🧠 Learning tab):** JournalBrain har trade ka context likhta hai, LearningBrain
  galtiyan / achhe patterns dhoondhta hai (sirf kaafi trades aur statistically pakka fark ho tab),
  CoachBrain naye plan se pehle sabak dikhata hai, ReviewBrain roz 5:30 IST review, TunerBrain
  walk-forward se behtar R:R / SL / valid-time dhoondhta hai. **Kuch bhi apne aap live par lagu nahi
  hota:** galti ko aap "Rule" banao tabhi wo pattern block hota hai; tuner ki setting aap Apply karo tabhi.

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
     JournalBrain → LearningBrain → CoachBrain   (seekhna, sabak, plan se pehle salah)
     ReviewBrain  (roz 5:30 IST)   TunerBrain (walk-forward setting test)
                                      │
                    Main Brain Memory (SQLite: plans, trades, brain_log, journal, lessons, reviews)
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

Button dabao → "Create codespace" → 1–2 minute me dashboard browser me khul jayega (login `admin` / `change-me`).
Ye **sirf paper mode testing** ke liye hai: Codespace ~30 minute idle hone par band ho jata hai,
to 24x7 live trading ke liye VPS hi chahiye (docs/Setup-Guide.pdf, Part B).

## Chalana
```bash
pip install -r requirements.txt
cp .env.example .env      # BROKER=paper se shuru karo
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Browser: `http://localhost:8000` (**`0.0.0.0` browser me nahi khulta**: wo sirf server ki setting hai;
Codespaces me PORTS tab wala `https://...-8000.app.github.dev` link) → login **admin / change-me** (ya `.env` ka `DASHBOARD_USER` / `DASHBOARD_PASSWORD`).
Login ke baad Settings → Account me password badlo aur 2FA on karo.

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

## Mobile app (PWA)
Phone ke Chrome/Safari me dashboard kholo → menu → **Add to Home Screen**. App icon ban jayega.
(PWA ke liye HTTPS ya `localhost` chahiye: SSH tunnel se `localhost` chalta hai.)
