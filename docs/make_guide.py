import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (CondPageBreak, KeepTogether, PageBreak, Paragraph, Preformatted,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

F = "/usr/share/fonts/truetype/dejavu/"
pdfmetrics.registerFont(TTFont("D", F + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("DB", F + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("M", F + "DejaVuSansMono.ttf"))
pdfmetrics.registerFontFamily("D", normal="D", bold="DB", italic="D", boldItalic="DB")

BLUE = colors.HexColor("#9e1222")  # signature crimson
INK = colors.HexColor("#111827")
GRAY = colors.HexColor("#4b5563")
st = {
    "title": ParagraphStyle("t", fontName="DB", fontSize=22, leading=27, textColor=INK, alignment=TA_CENTER),
    "sub": ParagraphStyle("s", fontName="D", fontSize=11, leading=15, textColor=GRAY, alignment=TA_CENTER),
    "h1": ParagraphStyle("h1", fontName="DB", fontSize=16, leading=20, textColor=BLUE, spaceBefore=10, spaceAfter=6, keepWithNext=1),
    "h2": ParagraphStyle("h2", fontName="DB", fontSize=12, leading=16, textColor=INK, spaceBefore=9, spaceAfter=3, keepWithNext=1),
    "p": ParagraphStyle("p", fontName="D", fontSize=10, leading=14.5, textColor=INK, spaceAfter=4),
    "li": ParagraphStyle("li", fontName="D", fontSize=10, leading=14.5, textColor=INK, leftIndent=14, bulletIndent=4, spaceAfter=2),
    "code": ParagraphStyle("c", fontName="M", fontSize=8.8, leading=12, textColor=INK),
    "cell": ParagraphStyle("cell", fontName="D", fontSize=9.5, leading=13),
    "cellb": ParagraphStyle("cellb", fontName="DB", fontSize=9.5, leading=13, textColor=colors.white),
}
story = []


def H1(t): story.append(Paragraph(t, st["h1"]))
def H2(t): story.append(Paragraph(t, st["h2"]))
def P(t): story.append(Paragraph(t, st["p"]))
def LI(*items):
    for t in items:
        story.append(Paragraph(t, st["li"], bulletText="•"))


def CODE(t):
    tbl = Table([[Preformatted(t, st["code"])]], colWidths=[170 * mm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f3f4f6")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story.append(Spacer(1, 2)); story.append(tbl); story.append(Spacer(1, 5))


def BOX(t, color="#fef3c7", border="#f59e0b"):
    tbl = Table([[Paragraph(t, st["p"])]], colWidths=[170 * mm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(color)),
        ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor(border)),
        ("LEFTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(Spacer(1, 3)); story.append(tbl); story.append(Spacer(1, 6))


def TABLE(rows, widths):
    data = [[Paragraph(c, st["cellb"] if i == 0 else st["cell"]) for c in r] for i, r in enumerate(rows)]
    tbl = Table(data, colWidths=[w * mm for w in widths])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), BLUE),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(KeepTogether([tbl])); story.append(Spacer(1, 6))


REPO = "https://github.com/rishu37-ux/Auto-Crypto-Trading.git"
BRANCH = "claude/youthful-brahmagupta-b3bba8"

# ---------------- cover ----------------
story += [Spacer(1, 30 * mm), Paragraph("Agentic Crypto Dashboard", st["title"]), Spacer(1, 4),
          Paragraph("Shark Exchange auto-repeat bot: setup, VPS deploy aur broker connection guide", st["sub"]),
          Spacer(1, 12 * mm)]
TABLE([["Part", "Kya milega"],
       ["A", "Apne Windows PC par paper mode me test (5 minute)"],
       ["B", "VPS par 24x7 deploy (step by step)"],
       ["C", "Shark Exchange se connect karna (API key, test, LIVE)"],
       ["D", "Saare features ka use: login/2FA, smart exit, risk limit, suggest, Telegram, backtest, mobile app"],
       ["E", "Roz subah ka routine, code update, problems ka hal"],
       ["F", "Live jaane se pehle checklist"]], [20, 150])
story.append(Spacer(1, 6))
H2("Bot kya karta hai")
P("Aap subah daily candle dekh ke sirf <b>SYMBOL, BUY/SELL, ENTRY, STOPLOSS, TARGET, QUANTITY</b> daalte ho. "
  "Bot price par nazar rakhta hai: entry trigger hote hi order, SL ya Target hit hote hi exit, aur SL par order repeat.")
TABLE([["Situation", "Kya hoga"],
       ["Trade #1 TARGET hit", "System band"],
       ["Trade #1 STOPLOSS hit", "Wahi order dobara arm → Trade #2"],
       ["Trade #2 TARGET hit", "System band"],
       ["Trade #1 aur #2 dono SL", "Trade #3 chalega, result kuch bhi ho → system band"],
       ["Maximum trades", "3 (dashboard se 1–3 chun sakte ho)"]], [70, 100])
BOX("<b>Code kahan hai:</b> GitHub repo <font name='M'>rishu37-ux/Auto-Crypto-Trading</font>, branch "
    f"<font name='M'>{BRANCH}</font>. Clone karte waqt ye branch naam dena zaroori hai.", "#dbeafe", "#1d4ed8")
story.append(PageBreak())

# ---------------- Part A ----------------
H1("Part A: Windows PC par test (paper mode)")
P("Pichhli baar error isliye aaya tha kyunki commands <font name='M'>C:\\Users\\ersur</font> me chalayi gayi thi, "
  "jahan code tha hi nahi. Pehle code download (clone) karo, phir us folder ke andar jaao.")
H2("Step A1: Git install karo")
P("https://git-scm.com/download/win se Git download karke install karo (sab default options theek hain). "
  "Install ke baad PowerShell band karke dobara kholo.")
H2("Step A2: Code download karo")
CODE("cd $HOME\\Desktop\n"
     f"git clone -b {BRANCH} `\n  {REPO}\n"
     "cd Auto-Crypto-Trading")
BOX("Repo private hai, to GitHub login maangega. Password ki jagah <b>Personal Access Token</b> daalo: "
    "GitHub → Settings → Developer settings → Personal access tokens → Generate new token (repo access).")
H2("Step A3: Packages install aur settings file")
CODE("pip install -r requirements.txt\ncopy .env.example .env")
H2("Step A4: Dashboard chalao")
CODE("python -m uvicorn app.main:app --port 8000")
LI("Browser me <font name='M'>http://localhost:8000</font> kholo. <b>http://0.0.0.0:8000 mat kholo</b>: 0.0.0.0 server ka "
   "'sab taraf suno' setting hai, browser ka address nahi. Server start hote hi terminal me sahi link chhapta hai.",
   "Login: username <font name='M'>admin</font>, password <font name='M'>change-me</font>. "
   "Login ke baad <b>Settings → Account &amp; security</b> me password badlo aur 2FA on karo.",
   "<b>Paper mode: price simulate</b> box se price badal ke dekho: entry → SL → repeat → Target → band.",
   "Band karna ho to PowerShell me <b>Ctrl+C</b>.")
story.append(PageBreak())

# ---------------- Part B ----------------
H1("Part B: VPS par 24x7 deploy")
P("Laptop band hua to bot bhi band. Isliye bot ek VPS (cloud computer) par chalega jo hamesha on rehta hai.")
H2("Step B1: VPS kharido")
LI("Ubuntu 22.04 ya 24.04, 1 GB RAM kaafi hai (lagbhag Rs 400–800/mahina).",
   "Region <b>India (Mumbai ya Bangalore)</b> lo: Indian exchange ke liye speed achhi, aur kuch exchanges videshi IP block karte hain.",
   "Options: AWS Lightsail (Mumbai), DigitalOcean (Bangalore), Hostinger VPS.",
   "Kharidne ke baad <b>IP address</b> aur <b>root password / SSH key</b> milega.")
H2("Step B2: Windows PowerShell se VPS me login")
CODE("ssh root@YOUR_VPS_IP")
P("<font name='M'>YOUR_VPS_IP</font> ki jagah apna IP daalo. Ab aage ki commands VPS ke andar chalengi.")
H2("Step B3: Zaroori software")
CODE("apt update && apt install -y git python3 python3-venv")
H2("Step B4: Code download")
CODE(f"git clone -b {BRANCH} \\\n  {REPO} \\\n  /opt/Auto-Crypto-Trading")
H2("Step B5: Python environment aur packages")
CODE("cd /opt/Auto-Crypto-Trading\npython3 -m venv .venv\n.venv/bin/pip install -r requirements.txt")
H2("Step B6: Settings file (.env)")
CODE("cp .env.example .env\nnano .env")
LI("<font name='M'>DASHBOARD_PASSWORD=</font> → koi strong password (pehli baar isi se admin user banta hai).",
   "<font name='M'>BROKER=paper</font> hi rehne do. Shark ka connection dashboard se hoga (Part C).",
   "Save: <b>Ctrl+O</b>, <b>Enter</b>, phir <b>Ctrl+X</b>.")
H2("Step B7: 24x7 service chalu (crash / reboot par khud restart)")
CODE("cp deploy/crypto-bot.service /etc/systemd/system/\n"
     "systemctl daemon-reload && systemctl enable --now crypto-bot\n"
     "systemctl status crypto-bot")
P("Green me <b>active (running)</b> dikhna chahiye. Live logs:")
CODE("journalctl -u crypto-bot -f")
H2("Step B8: Firewall (zaroori)")
P("Dashboard se asli order lagte hain, to port 8000 internet par khula mat chhodo. Sirf SSH allow karo:")
CODE("ufw allow OpenSSH && ufw enable")
H2("Step B9: Dashboard kholna (SSH tunnel, safe tareeka)")
P("Apne <b>Windows PowerShell</b> me (VPS me nahi) ye chalao aur window khuli rakho:")
CODE("ssh -L 8000:localhost:8000 root@YOUR_VPS_IP")
P("Ab browser me <font name='M'>http://localhost:8000</font>. Connection encrypted rahega.")
BOX("PowerShell ya laptop band karne se sirf dashboard ka view band hota hai. <b>Bot VPS par chalta rehta hai.</b>",
    "#dcfce7", "#16a34a")
story.append(PageBreak())

# ---------------- Part C ----------------
H1("Part C: Shark Exchange se connect karna")
H2("Step C1: Shark Exchange me API key banao")
LI("Desktop browser me Shark Exchange me login karo (mobile app me API key banane ka option nahi ho sakta).",
   "Profile menu → <b>API Management</b> → Create API key.",
   "Permission: <b>Trade</b> (futures trade karna ho to Trade Futures) ON. <b>Withdrawal hamesha OFF.</b>",
   "IP whitelist ka option ho to sirf apne <b>VPS ka IP</b> daalo.",
   "<b>API Secret sirf ek baar dikhta hai</b>: turant kahin safe copy kar lo.")
H2("Step C2: Dashboard me key daalo")
P("Dashboard ke <b>Shark Exchange connection</b> panel me:")
LI("<b>API KEY</b> aur <b>API SECRET</b> paste karo.",
   "<b>MARKET</b>: Futures ya Spot (jo aap trade karte ho). Futures me <b>LEVERAGE</b> bhi set karo (shuru me 1).",
   "<b>Save</b> dabao. Secret server par ek protected file me save hota hai aur dashboard par kabhi wapas nahi dikhta.")
H2("Step C3: Advanced API settings (ek baar)")
P("Shark Exchange ke official API docs (docs.sharkexchange.in) kholo aur <b>Advanced API settings</b> me ye values milao:")
TABLE([["Setting", "Default", "Docs me kya dekhna hai"],
       ["BASE URL", "https://api.sharkexchange.in", "API ka main address"],
       ["TICKER PATH", "/api/v1/market/ticker", "Symbol ka last price (ticker) endpoint"],
       ["ORDER PATH", "/api/v1/orders", "Naya order (place order) endpoint"],
       ["BALANCE PATH", "/api/v1/wallet/balance", "Wallet / balance endpoint"],
       ["KEY HEADER", "api-key", "API key kis header me jaati hai"],
       ["SIGNATURE HEADER", "signature", "Signature kis header me jaata hai"],
       ["TIMESTAMP HEADER", "timestamp", "Timestamp header (na ho to khaali chhodo)"],
       ["SIGNING", "HMAC-SHA256(secret, body)", "Kis cheez ka HMAC banta hai (3 options diye hain)"],
       ["ORDER TYPE FIELD / SIDE", "orderType / BUY", "Order type ka field naam; side bade ya chhote akshar"],
       ["MARKET / LIMIT", "MARKET / LIMIT", "Order type ki values"],
       ["STOP-MARKET / STOP-LIMIT", "STOP_MARKET / STOP_LIMIT", "Stop order type ki values"],
       ["PRICE / STOP PRICE FIELD", "price / stopPrice", "Limit price aur trigger price ke field"]],
      [36, 58, 76])
BOX("Ye defaults andaaze se hain: docs site is setup ke dauraan khul nahi payi thi. "
    "Docs se milana zaroori hai. Na mile to docs ka link/PDF developer ko bhejo, ek line ka badlaav hoga.")
H2("Step C4: Test connection")
P("<b>Test connection</b> dabao. Isme <b>koi order nahi lagta</b>, sirf do cheezein check hoti hain:")
TABLE([["Result", "Matlab / kya karein"],
       ["Price API: OK, Account API: OK", "Sab sahi. Step C5 par jaao."],
       ["Price API fail", "BASE URL ya TICKER PATH galat. Docs se milao."],
       ["Account API: 401 / 403", "Key/secret galat, permission nahi, IP whitelist me VPS IP nahi, ya SIGNING / header naam galat."],
       ["404 Not Found", "Path galat hai. Docs se exact path daalo."]], [60, 110])
H2("Step C5: Go LIVE")
LI("Pehle saare paper plans close/cancel karo (chalte plan ke beech broker nahi badal sakta).",
   "<b>Go LIVE (Shark)</b> dabao. Bot dobara connection test karta hai; fail hua to LIVE nahi hoga.",
   "Upar <b>broker: shark</b> aur panel me hara <b>LIVE</b> dikhna chahiye.",
   "Wapas test mode ke liye <b>Paper mode</b> button.")
BOX("<b>Pehla live trade bahut chhoti quantity se karo</b> aur Shark app me order dekh ke confirm karo ki "
    "side, quantity aur price sahi aaye.", "#fee2e2", "#dc2626")
story.append(PageBreak())

# ---------------- Part D: features ----------------
H1("Part D: Saare features ka use")
P("Dashboard me 4 tabs hain: <b>Trade</b>, <b>History &amp; Stats</b>, <b>Backtest</b>, <b>Settings</b>. "
  "Neeche har feature kahan hai aur kaise use karna hai.")

H2("D1. Login, password aur 2FA (sabse pehle)")
LI("Pehla login: username <font name='M'>admin</font>, password <font name='M'>change-me</font> "
   "(ya <font name='M'>.env</font> ka <font name='M'>DASHBOARD_PASSWORD</font>). Upar peela banner dikhe to password abhi badlo.",
   "<b>Settings → Account &amp; security</b>: purana + naya password (8+ characters) → <b>Password badlo</b>.",
   "<b>2FA setup</b> dabao → phone me Google Authenticator / Authy → \"+\" → \"Enter setup key\" → dikhayi key daalo "
   "→ app ka 6-digit code daal ke <b>Enable</b>. Ab har login par code lagega.",
   "5 baar galat password par account 5 minute ke liye lock ho jata hai.")
BOX("2FA zaroor on karo: dashboard se asli orders lagte hain. Phone kho jaye to VPS par admin se 2FA off karwana padega.",
    "#fee2e2", "#dc2626")

H2("D2. Users (family / mentor ko sirf dekhne do)")
P("<b>Settings → Users</b>: username, password aur role chuno → <b>User add karo</b>.")
TABLE([["Role", "Kya kar sakta hai"],
       ["admin", "Sab kuch: plan arm/cancel, STOP ALL, settings, users, backtest"],
       ["viewer", "Sirf dekh sakta hai: plans, PnL, brain log, history. Koi order ya setting nahi."]], [30, 140])
P("Har badlaav (login, plan arm, settings) <b>Brain log</b> me <b>AuditLog</b> ke naam se likha jata hai.")

H2("D3. Daily candle se suggestion")
LI("Trade tab → symbol chuno → <b>Daily candle se suggest</b> (bulb wala button) (R:R box me 2 = 1:2).",
   "Kal ki candle (5:30 IST close) ka Open/High/Low/Close, ATR(14) aur trend dikhega.",
   "Do setups: <b>BUY</b> = kal ke HIGH ke upar breakout, <b>SELL</b> = kal ke LOW ke neeche breakdown. "
   "Trend wali side par ★. SL candle ka doosra sira ya 1×ATR (jo paas ho).",
   "<b>Use</b> dabane se form bhar jata hai. Ye sirf sujhav hai: chart dekh ke khud decide karo.")

H2("D4. Risk calculator")
P("<b>RISK PER TRADE (USDT)</b> me likho ek SL par kitna loss manzoor hai (jaise 10). Quantity khud ban jayegi. "
  "Neeche preview me R:R, SL par loss, Target par profit aur 3 SL ka worst case dikhta hai.")

H2("D5. Smart exit: partial booking, breakeven, trailing SL")
P("Trade form me <b>Smart exit (optional)</b> kholo. R = entry se SL ki doori.")
TABLE([["Setting", "Example", "Kya hoga"],
       ["TP1 + TP1 %", "TP1 110, 50%", "110 par aadhi quantity book, baaki Target tak; SL entry par aa jata hai"],
       ["Breakeven at (R)", "1", "Price 1R favour me jate hi SL = entry (loss ka darr khatam)"],
       ["Trailing SL (R)", "1.5", "SL best price se 1.5R peeche chalta hai, sirf aage badhta hai"]], [38, 32, 100])
TABLE([["Result", "Matlab", "Repeat?"],
       ["TARGET", "Poora target hit", "Nahi, system band"],
       ["PARTIAL", "TP1 book hua, baaki SL/breakeven par nikla", "Nahi, system band"],
       ["TRAILING", "Khiska hua SL hit (breakeven/trailing)", "Haan, SL wala rule (max 3)"],
       ["STOPLOSS", "Original SL hit", "Haan (max 3)"]], [30, 95, 45])

H2("D6. Exchange par SL/Target (bot band ho tab bhi safe)")
P("<b>Settings → SL / TARGET EXCHANGE PAR BHI = ON</b> (default). Entry ke turant baad Shark par stop aur target "
  "orders lag jaate hain. Bot ya VPS band ho jaye tab bhi exchange position band karega. Bot backup me price bhi dekhta hai.")
BOX("Shark ke stop order ka naam / format docs se milana zaroori hai (Settings → Advanced: STOP ORDER TYPE, "
    "TARGET ORDER TYPE, ORDER STATUS PATH, CANCEL PATH). Exchange order mana kare to bot khud SL/TP sambhalta hai "
    "aur Telegram par bata deta hai.")

H2("D7. Entry validity aur repeat")
P("<b>VALID FOR</b> = entry kitne ghante tak trigger ho sakti hai (repeat entries bhi isi window me). "
  "Time khatam = plan <b>EXPIRED</b>. Backtest me dekha gaya ki 24 ghante par SL aksar window ke baad lagta hai, "
  "isliye repeat kam hota hai. Repeat chahiye to 48–72 ghante try karo, aur pehle backtest (D10) se check karo.")

H2("D8. Daily loss limit aur STOP ALL")
LI("<b>Settings → Risk limits</b>: DAILY MAX LOSS (USDT) aur MAX PLANS / DAY (0 = off) → Save.",
   "Trading day = subah 5:30 IST se agle din 5:30 tak. Trade tab ke upar aaj ka PnL dikhta hai.",
   "Limit tak loss hote hi: saare plans band, open positions square-off, kal 5:30 tak naya plan block, Telegram alert.",
   "Zaroorat ho to <b>Aaj ka lock hatao</b>. Emergency me Trade tab ka laal <b>STOP ALL</b> button sab turant band karta hai.")

H2("D9. Telegram: alerts aur phone se control")
LI("Telegram me <b>@BotFather</b> → <font name='M'>/newbot</font> → token copy. Apne bot ko ek message bhejo (Start).",
   "<b>@userinfobot</b> se apna chat id lo. Settings → Telegram alerts me token + chat id → Save → <b>Test message</b>.",
   "Alerts: plan armed, entry, TP1, SL khiska, stoploss, target, repeat, system band, expiry, loss limit, errors.")
TABLE([["Command", "Kaam"],
       ["/status", "Active plans, LTP, aaj ka PnL"],
       ["/plans  ·  /pnl", "Last 5 plans  ·  overall stats"],
       ["/suggest BTCUSDT", "Daily candle se setup"],
       ["/arm BTCUSDT BUY 100 95 110 0.01 [max] [valid_h]", "Naya plan (confirm ke baad)"],
       ["/cancel 12  ·  /stopall", "Plan cancel  ·  sab band (confirm ke baad)"],
       ["/lessons  ·  /review", "Bot ne kya seekha  ·  kal ka daily review"],
       ["/confirm 1234", "Upar wala command 2 minute me confirm"]], [85, 85])
P("Sirf aapki chat id se aaye commands chalte hain. Order wale commands bina <font name='M'>/confirm</font> code ke nahi chalte.")

H2("D10. Backtest")
LI("<b>Backtest</b> tab → symbol, days (20–365), side (Auto = trend), R:R, SL ATR x, max trades, risk, fee %, valid hours → <b>Run</b>.",
   "Har din 5:30 par suggestion wala setup + aapka 3-trade rule, 1-hour candles par chalta hai.",
   "Ek candle me SL aur Target dono chhuye to SL maana jata hai (conservative), taki result jhootha achha na dikhe.",
   "Dekho: Total PnL, Plan success, Profit factor (1 se upar = faydemand), Max drawdown, aur "
   "<b>Target trade #1/#2/#3 par</b>: isse pata chalta hai repeat kitna kaam aata hai.",
   "Apna data: <b>Apna data (CSV)</b> me 1-hour candles (time,open,high,low,close).")
BOX("Paper mode ka backtest nakli demo data par chalta hai. Asli faisla sirf Shark (LIVE) data ya asli CSV ke result par lo. "
    "Pichhla result aage ki guarantee nahi hai.")

H2("D11. Real-time price (WebSocket)")
P("Settings → Advanced me <b>WEBSOCKET URL</b>, subscribe message aur keys (Shark docs se) daalo. "
  "LTP ke aage bijli ka nishaan = real-time, warning nishaan = disconnect (bot 2 sec polling par chalta rehta hai). Khaali = sirf polling.")

H2("D12. Phone par app (PWA)")
LI("Phone me SSH tunnel app (jaise Termius) se tunnel banao, ya HTTPS domain lagao.",
   "Chrome/Safari me dashboard kholo → menu → <b>Add to Home Screen</b>. App icon ban jayega.",
   "Trading data kabhi cache nahi hota: app hamesha live data dikhata hai.")

story.append(CondPageBreak(110 * mm))
H2("D13. Order types: kaunsa order kab (ExecutionBrain)")
P("Settings → <b>Order types</b> me default chuno; har plan me Trade tab ke <b>ENTRY ORDER TYPE</b> se alag bhi.")
TABLE([["Entry type", "Kaise kaam karta hai", "Kab"],
       ["Stop-limit (sifarish)", "Entry pehle se exchange par. BUY: stopPrice = entry + TRIGGER pts, limit = entry + LIMIT pts "
                                "(default 10 / 30). SELL ulta. Trigger ke baad price limit tak bhi bhar jata hai",
        "Shark par limit aksar nahi bharta: points buffer se fill milta hai, slippage limit tak hi"],
       ["Auto", "Trigger par limit (entry + buffer). LIMIT KITNE SEC RUKE me na bhare to market, "
                           "sirf agar price MAX SLIPPAGE % ke andar ho", "Zyada tar case: sasta bhi, trade bhi nahi chhootta"],
       ["Market", "Trigger par seedha market", "Tez breakout, liquid coin"],
       ["Limit", "Trigger par limit; na bhare to fallback (market ya intezaar)", "Price pakka chahiye"],
       ["Stop-market", "Entry pehle se exchange par: breakout = stop, pullback = limit. Bot band ho tab bhi trigger",
        "VPS / net bharose ka na ho"],
      ],
      [32, 92, 46])
H2("Points buffer ka example (BTCUSDT)")
TABLE([["Leg", "Order", "Price"],
       ["BUY entry 65000 (breakout)", "STOP_LIMIT", "stopPrice 65010, price (limit) 65030"],
       ["SELL entry 65000 (breakdown)", "STOP_LIMIT", "stopPrice 64990, price (limit) 64970"],
       ["Stoploss", "STOP_MARKET (reduce-only)", "stopPrice = aapka SL: gap me bhi bharta hai"],
       ["Target", "LIMIT (reduce-only)", "price = aapka target"]], [52, 50, 68])
LI("<b>INR pair (BTCINR)</b>: points USDT ke maane jaate hain. Bot live rate = BTCINR ÷ BTCUSDT (jaise 96.65) se INR me "
   "badalta hai: 10 pts = ~967 INR. Live rate na mile to Settings ka <b>USDT-INR</b> backup rate.",
   "<b>Entry gap</b> (default 7 min): trade #1 entry 10:00, SL 10:02 → trade #2 ki entry 10:07 ke baad hi. "
   "Ginti pichhli <b>entry</b> se hoti hai, SL se nahi: SL 10:10 par laga to agli entry turant. Gap ke dauran exchange par "
   "entry order bhi nahi rakha jata. Volatility thandi hone ka samay milta hai.")
LI("<b>Stoploss exit</b>: hamesha <b>stop-market</b> rakho. Stop-limit gap me nahi bharta.",
   "<b>Target exit</b>: <b>limit</b> target par pada rehta hai. Price sirf chhu ke laut jaye aur limit na bhare, "
   "to bot backup market se nikal leta hai. Ya <b>take-profit market</b> chuno.",
   "Price entry se MAX SLIPPAGE % se zyada door ho to bot peechha nahi karta: plan ARMED rehta hai.",
   "<b>Fill report</b>: har type kitni baar bhara, average slippage, kitni der. ExecutionBrain isi data se "
   "batata hai ki <i>aapke</i> exchange par kaunsa type sabse sasta pad raha hai (5+ orders ke baad).")
BOX("Shark ke order type naam docs (orderType = MARKET / LIMIT / STOP_MARKET / STOP_LIMIT, price, stopPrice) se liye hain, "
    "par asli API par test nahi hue. LIVE se pehle chhoti quantity se har type ek baar check karo.")

story.append(CondPageBreak(90 * mm))
H2("D14. Agents tab: 3D / 2D network aur health check")
LI("<b>Agents</b> tab me saare 30 brains / agents aur unke 43 links dikhte hain. <b>3D</b>: drag se ghumao, scroll se zoom, "
   "click se detail. <b>2D</b>: Input → Gatekeepers → Trigger → Orders → Trade sambhal → Seekhna ka flow.",
   "Rang: <b>gold</b> = theek, <b>amber</b> = dhyan do, <b>laal (blink)</b> = toota, <b>grey</b> = band / set nahi (jaise Telegram). "
   "Chalte gold dots = data flow jo end-to-end verified hai.",
   "<b>Live jaanch</b> har 10 sec: engine loop ki dhadkan, broker price (ms me), memory likhna/padhna, price stream, Telegram, learning.",
   "<b>End-to-end check</b>: ek alag nakli paper engine me poora cycle (plan → entry → SL → repeat → breakeven → TP1 → target → journal → "
   "alert) chalta hai. Har agent ka saboot milne par hi link <b>verified</b>. Asli plans / orders ko haath nahi lagta.",
   "Neeche ki tables: har agent ka status, aakhri kaam, 24h actions; aur har peer-to-peer link: kya data jata hai, status, kyon.")

story.append(CondPageBreak(120 * mm))
H2("D15. Seekhne wale brains (Learning tab)")
P("Bot har band trade se seekhta hai: kya kaam kiya, kya galti hui. Paanch naye brains:")
TABLE([["Brain", "Kya karta hai"],
       ["JournalBrain", "Har band trade ka hisaab: trend ke saath/ulta, SL kitne ATR, R:R, samay, slippage, "
                        "kitna profit dikha tha (MFE), result R me"],
       ["LearningBrain", "Journal me pattern dhoondhta hai. Sabak tabhi banta hai jab kam se kam 8 milte-julte trades hon "
                         "aur fark statistically pakka ho (bharosa: low / medium / high)"],
       ["CoachBrain", "Plan arm karne se pehle milte-julte purane trades aur matching sabak dikhata hai (dashboard + Telegram)"],
       ["ReviewBrain", "Roz 5:30 IST: kal kya achha raha, kya galti hui. Telegram par bhi, ya /review"],
       ["TunerBrain", "36 settings test: pehle 2/3 data par chunta hai, aakhri 1/3 naye data par check. "
                      "Wahan bhi behtar ho tabhi recommend"]], [35, 135])
LI("<b>Galti ka sabak</b> (laal): <b>Rule banao</b> dabao to aise naye plans block ho jayenge. <b>Hatao</b> = ignore.",
   "<b>Achha sabak</b> (hara): Coach plan se pehle yaad dilata hai. <b>Process sabak</b>: jaise 'profit dikha phir SL laga' "
   "= Smart exit (breakeven 1R) on karne ki salah.",
   "<b>TunerBrain</b>: Learning tab → Behtar setting dhoondo. Recommend ho to <b>Apply</b> = Suggest button ka default R:R / SL ATR / valid time badlega. "
   "Chal rahe plans par asar nahi.",
   "Settings: Learning ON/OFF, Min trades, Seekho: <b>Sirf LIVE</b> (default; paper ke daam nakli hote hain) ya LIVE + Paper.")
BOX("Kuch bhi apne aap live trading me lagu nahi hota. Aap approve karte ho. Shuru me sabak nahi dikhenge: "
    "jaise-jaise LIVE trades band honge, brains seekhte jayenge. Kam data par bane pattern sirf ishara hain.")

story.append(CondPageBreak(150 * mm))
H2("D16. Safety &amp; ops (Settings → Safety &amp; ops)")
P("Asli paise ke liye zaroori suraksha. Paanch naye agents:")
TABLE([["Agent", "Kya karta hai", "Aapko kya karna hai"],
       ["PrecisionBrain", "Har order se pehle qty step par NEECHE, price tick par round. Plan banate waqt min qty / "
                          "min order value check", "Shark ke symbol rules JSON me likho, ya Markets path bhar ke "
                                                    "'Exchange se rules lao'"],
       ["GuardAgent", "Har order par apna client order id. Timeout / 5xx par order dobara NAHI bhejta: id se exchange "
                      "par dhoondhta hai (mila = wahi apnaya, nahi mila = 'laga hi nahi')", "Client order id field Shark docs "
                                                                                            "se milao (default clientOrderId)"],
       ["Rate limit", "Shark ko max N requests / sec. 429 aaye to Retry-After tak ruk ke dobara; price / status "
                      "calls timeout par retry", "Max requests / sec (default 8)"],
       ["ReconcileBrain", "Start par aur har 5 min: bot ke open trades vs exchange positions; exchange par SL zinda hai? "
                          "Gayab SL dobara lagata hai. Farq = Telegram alert (position khud nahi chhedta)",
        "Futures: Positions path bharo"],
       ["BackupAgent", "Roz database ka backup data/backups me, 14 din rakhta hai. API secret wali file backup me nahi",
        "Kabhi-kabhi Download karke PC par rakho"],
       ["Heartbeat", "Har minute healthchecks.io ko ping. Bot / VPS mara = ping band = wo service aapko alert karegi",
        "healthchecks.io par free check, URL Settings me"]], [33, 80, 57])
H2("Heartbeat setup (5 minute)")
LI("https://healthchecks.io par free account → <b>Add Check</b> → Period 1 minute, Grace 3 minute.",
   "Integrations me Email / Telegram jodo. Ping URL (https://hc-ping.com/...) copy karo.",
   "Dashboard → Settings → Safety &amp; ops → <b>Heartbeat URL</b> me paste → Save → <b>Heartbeat test</b>.",
   "Ya Uptime Kuma / UptimeRobot me <font name='M'>https://aapka-domain/healthz</font> monitor karo (bina login, sirf ok / 503).")
BOX("Shark ke positions / markets path aur client order id ka naam unke API docs se milana zaroori hai: ye code me "
    "andaze se rakhe gaye hain aur asli Shark API par test nahi hue. Khaali chhodne par wo hissa band rehta hai, baaki sab chalta hai.")
story.append(PageBreak())

# ---------------- Part E ----------------
H1("Part E: Roz ka routine aur maintenance")
H2("Subah 5:30 ka routine")
LI("PowerShell me SSH tunnel chalao (Step B9), dashboard kholo aur login karo (2FA code).",
   "<b>Daily candle se suggest</b> (bulb wala button) dekho, chart se milao, aur BUY/SELL, ENTRY, STOPLOSS, TARGET bharo.",
   "Risk per trade daalo (quantity khud banegi). Chaho to Smart exit (TP1 / breakeven / trailing) set karo.",
   "<b>Arm order</b> dabao. Plan ARMED dikhega; ab laptop band kar sakte ho. Telegram par alerts aate rahenge.",
   "<b>Plans</b> table ke gol dots: laal = SL, hara = Target, peela = trailing SL, halka hara = partial.",
   "Rokna ho to <b>Cancel</b> ya Telegram se <font name='M'>/cancel</font>; khuli position market par band ho jaayegi.")
H2("Code update karna")
CODE("cd /opt/Auto-Crypto-Trading && git pull\n"
     ".venv/bin/pip install -r requirements.txt\n"
     "systemctl restart crypto-bot")
P("Docker use karte ho to: <font name='M'>git pull &amp;&amp; docker compose up -d --build</font>")
H2("Common problems")
TABLE([["Problem", "Hal"],
       ["No such file 'requirements.txt'", "Aap galat folder me ho. Pehle cd Auto-Crypto-Trading karo."],
       ["git clone par password fail", "GitHub password nahi, Personal Access Token daalo."],
       ["Dashboard nahi khul raha", "SSH tunnel window khuli hai? VPS par: systemctl status crypto-bot"],
       ["Service fail", "journalctl -u crypto-bot -n 50 se error dekho"],
       ["Go LIVE nahi ho raha", "Test connection ka error padho (Part C4 table)."],
       ["Broker switch nahi ho raha", "Pehle saare ARMED / IN_TRADE plans cancel karo."],
       ["Login lock (5 minute)", "5 galat koshish. 5 minute ruko, phir sahi password daalo."],
       ["2FA code galat", "Phone ka time automatic (network time) par rakho; code 30 sec me badalta hai."],
       ["Naya plan arm nahi ho raha", "Aaj ka loss limit / max plans hit? Trade tab ka upar wala bar dekho."],
       ["Telegram par jawab nahi", "Token + chat id save hai? Bot ko pehle Start kiya? Test message dabao."],
       ["Viewer kuch kar nahi pa raha", "Viewer sirf dekh sakta hai. Admin se kaam karwao."]], [60, 110])

# ---------------- Part E ----------------
story.append(PageBreak())
H1("Part F: Live jaane se pehle checklist")
for t in ["Kuch din VPS par paper mode me chala ke dekha",
          "Advanced API settings Shark docs se milayi",
          "API key me withdrawal OFF, IP whitelist me VPS IP",
          "Test connection: dono OK",
          "Default password badla, 2FA ON, firewall (ufw) ON",
          "Daily max loss set kiya, Telegram alerts ka test message aaya",
          "Exchange par SL/TP order lagte hain: chhoti quantity se Shark app me check kiya",
          "Backtest asli data par chalaya, Valid hours / R:R us hisaab se chune",
          "Entry: Stop-limit, trigger / limit points aur entry gap (7 min) Settings → Order types me set kiye",
          "Symbol rules (qty step / tick / min) set kiye: Settings → Safety &amp; ops",
          "Heartbeat URL (healthchecks.io) set kiya, test ping 'up' dikha",
          "Futures: Positions path bhara, 'Abhi reconcile' me farq nahi",
          "Pehla live trade chhoti quantity se, Shark app me confirm kiya"]:
    story.append(Paragraph(t, st["li"], bulletText="☐"))
H2("Dhyan rakhein")
LI("SL/TP par exit market order se hota hai: tez market me thoda slippage ho sakta hai.",
   "WebSocket na ho to bot har 2 second price check karta hai; exchange wala SL/TP order isse bachata hai.",
   "Ye trading advice nahi hai; risk aapka hai.")


def footer(c, d):
    c.saveState(); c.setFont("D", 8); c.setFillColor(GRAY)
    c.drawString(20 * mm, 10 * mm, "Agentic Crypto Dashboard – Setup Guide")
    c.drawRightString(190 * mm, 10 * mm, f"Page {d.page}"); c.restoreState()


SimpleDocTemplate(sys.argv[1], pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                  topMargin=18 * mm, bottomMargin=18 * mm, title="Agentic Crypto Dashboard – Setup Guide"
                  ).build(story, onFirstPage=footer, onLaterPages=footer)
