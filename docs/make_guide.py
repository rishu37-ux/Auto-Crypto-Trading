import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Preformatted,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

F = "/usr/share/fonts/truetype/dejavu/"
pdfmetrics.registerFont(TTFont("D", F + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("DB", F + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("M", F + "DejaVuSansMono.ttf"))
pdfmetrics.registerFontFamily("D", normal="D", bold="DB", italic="D", boldItalic="DB")

BLUE = colors.HexColor("#1d4ed8")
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
       ["D", "Roz subah ka routine, code update, problems ka hal"],
       ["E", "Live jaane se pehle checklist"]], [20, 150])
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
LI("Browser me <font name='M'>http://localhost:8000</font> kholo.",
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
       ["SIGNING", "HMAC-SHA256(secret, body)", "Kis cheez ka HMAC banta hai (3 options diye hain)"]],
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

# ---------------- Part D ----------------
H1("Part D: Roz ka routine aur maintenance")
H2("Subah 5:30 ka routine")
LI("PowerShell me SSH tunnel chalao (Step B9) aur dashboard kholo.",
   "Daily candle analysis ke baad BUY/SELL, ENTRY, STOPLOSS, TARGET, QUANTITY bharo.",
   "<b>Arm order</b> dabao. Plan ARMED dikhega; ab laptop band kar sakte ho.",
   "Baad me <b>Plans</b> table (gol dots: laal = SL, hara = Target) aur <b>Brain log</b> me har decision dekho.",
   "Kisi plan ko rokna ho to <b>Cancel</b>; khuli position market par band ho jaayegi.")
H2("Code update karna")
CODE("cd /opt/Auto-Crypto-Trading && git pull && systemctl restart crypto-bot")
H2("Common problems")
TABLE([["Problem", "Hal"],
       ["No such file 'requirements.txt'", "Aap galat folder me ho. Pehle cd Auto-Crypto-Trading karo."],
       ["git clone par password fail", "GitHub password nahi, Personal Access Token daalo."],
       ["Dashboard nahi khul raha", "SSH tunnel window khuli hai? VPS par: systemctl status crypto-bot"],
       ["Service fail", "journalctl -u crypto-bot -n 50 se error dekho"],
       ["Go LIVE nahi ho raha", "Test connection ka error padho (Part C4 table)."],
       ["Broker switch nahi ho raha", "Pehle saare ARMED / IN_TRADE plans cancel karo."]], [60, 110])

# ---------------- Part E ----------------
H1("Part E: Live jaane se pehle checklist")
for t in ["Kuch din VPS par paper mode me chala ke dekha",
          "Advanced API settings Shark docs se milayi",
          "API key me withdrawal OFF, IP whitelist me VPS IP",
          "Test connection: dono OK",
          "DASHBOARD_PASSWORD badla, firewall (ufw) ON",
          "Pehla live trade chhoti quantity se, Shark app me confirm kiya"]:
    story.append(Paragraph(t, st["li"], bulletText="☐"))
H2("Dhyan rakhein")
LI("SL/TP par exit market order se hota hai: tez market me thoda slippage ho sakta hai.",
   "Bot har 2 second price check karta hai; isse tez wick miss ho sakti hai.",
   "Ye trading advice nahi hai; risk aapka hai.")


def footer(c, d):
    c.saveState(); c.setFont("D", 8); c.setFillColor(GRAY)
    c.drawString(20 * mm, 10 * mm, "Agentic Crypto Dashboard – Setup Guide")
    c.drawRightString(190 * mm, 10 * mm, f"Page {d.page}"); c.restoreState()


SimpleDocTemplate(sys.argv[1], pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                  topMargin=18 * mm, bottomMargin=18 * mm, title="Agentic Crypto Dashboard – Setup Guide"
                  ).build(story, onFirstPage=footer, onLaterPages=footer)
