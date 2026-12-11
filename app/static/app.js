// ---------- helpers ----------
const $ = id => document.getElementById(id);
const fmt = n => n == null ? "–" : (+n).toLocaleString("en-IN", { maximumFractionDigits: 6 });
const fmtPnl = n => n == null ? "–" : (n > 0 ? "+" : "") + (+n).toLocaleString("en-IN", { maximumFractionDigits: 4 });
const cls = n => n > 0 ? "pos" : n < 0 ? "neg" : "";
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const time = ts => ts ? new Date(ts * 1000).toLocaleString("en-IN", { dateStyle: "short", timeStyle: "short" }) : "–";

async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  if (r.status === 401 && !path.startsWith("/api/me/password")) { location.href = "/login"; throw new Error("Login karo"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail || j));
  return j;
}
function show(id, text) { $(id).hidden = false; $(id).textContent = text; }

// ---------- tabs ----------
let tab = "trade";
document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  tab = b.dataset.tab;
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x === b));
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("on", t.id === "tab-" + tab));
  if (tab === "history") loadHistory();
  if (tab === "settings") loadCfg();
});

// ---------- trade form ----------
let side = "BUY";
document.querySelectorAll(".sides button").forEach(b => b.onclick = () => {
  side = b.dataset.side;
  document.querySelectorAll(".sides button").forEach(x => x.classList.toggle("on", x === b));
  preview();
});

api("/api/symbols").then(list => {
  $("symbolList").innerHTML = list.map(s => `<option value="${esc(s.symbol)}">${esc(s.name)}</option>`).join("");
}).catch(() => {});

$("ltpBtn").onclick = async () => {
  try { const r = await api("/api/ltp?symbol=" + encodeURIComponent($("symbol").value)); $("ltpHint").textContent = `${r.symbol} LTP: ${fmt(r.ltp)}`; }
  catch (e) { $("ltpHint").textContent = "❌ " + e.message; }
};

let lastSuggest = null;
$("suggestBtn").onclick = async () => {
  const box = $("suggestBox");
  box.hidden = false; box.innerHTML = "Candles dekh raha hoon…";
  try {
    const s = await api(`/api/suggest?symbol=${encodeURIComponent($("symbol").value.trim().toUpperCase())}&rr=${+$("rr").value || 2}`);
    lastSuggest = s;
    const p = s.prev, row = (k, o) => `<tr class="${s.recommended === k ? "rec" : ""}"><td class="${k === "BUY" ? "pos" : "neg"}">${k}${s.recommended === k ? " ★" : ""}</td>
      <td class="num">${fmt(o.entry)}</td><td class="num">${fmt(o.stoploss)}</td><td class="num">${fmt(o.target)}</td>
      <td><button class="btn" onclick="useSuggest('${k}')">Use</button></td></tr>`;
    box.innerHTML = `<div class="muted">${esc(s.symbol)} kal (5:30 close): O ${fmt(p.o)} · H ${fmt(p.h)} · L ${fmt(p.l)} · C ${fmt(p.c)}<br>
      ATR(14) ${fmt(s.atr)} · SMA20 ${fmt(s.sma20)} · trend <b class="${s.trend === "UP" ? "pos" : "neg"}">${s.trend}</b></div>
      <table><thead><tr><th></th><th>Entry</th><th>SL</th><th>Target</th><th></th></tr></thead><tbody>${row("BUY", s.buy)}${row("SELL", s.sell)}</tbody></table>
      <ul>${s.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>
      <div class="muted">Sirf sujhav hai: chart dekh ke khud decide karo.</div>`;
  } catch (e) { box.innerHTML = `<span class="neg">❌ ${esc(e.message)}</span>`; }
};
function useSuggest(k) {
  const o = lastSuggest[k.toLowerCase()];
  document.querySelector(`.sides button[data-side=${k}]`).click();
  $("entry").value = o.entry; $("stoploss").value = o.stoploss; $("target").value = o.target;
  preview();
}

function vals() {
  return { entry: +$("entry").value, sl: +$("stoploss").value, tp: +$("target").value, risk: +$("risk").value, qty: +$("quantity").value };
}
function preview() {
  const { entry, sl, tp, risk, qty } = vals();
  if (!entry || !sl || !tp) { $("preview").textContent = "Entry / SL / Target bharo…"; return; }
  const okOrder = side === "BUY" ? sl < entry && entry < tp : tp < entry && entry < sl;
  if (!okOrder) { $("preview").innerHTML = `<span class="neg">${side === "BUY" ? "BUY: SL < Entry < Target" : "SELL: Target < Entry < SL"} hona chahiye</span>`; return; }
  const r = Math.abs(entry - sl), w = Math.abs(tp - entry);
  if (risk > 0) $("quantity").value = +(risk / r).toPrecision(6);
  const q = +$("quantity").value || qty, mt = +$("max_trades").value;
  $("preview").innerHTML = `R:R = 1 : ${(w / r).toFixed(2)} &nbsp;·&nbsp; SL par loss ≈ <span class="neg">${fmt((r * q).toFixed(4))}</span>`
    + ` &nbsp;·&nbsp; TP par profit ≈ <span class="pos">${fmt((w * q).toFixed(4))}</span><br>Worst case (${mt} SL) ≈ <span class="neg">${fmt((r * q * mt).toFixed(4))}</span>`;
}
["entry", "stoploss", "target", "risk", "quantity", "max_trades"].forEach(id => $(id).addEventListener("input", preview));

$("go").onclick = async () => {
  $("err").textContent = "";
  const body = { symbol: $("symbol").value.trim().toUpperCase(), side,
    entry: +$("entry").value, stoploss: +$("stoploss").value, target: +$("target").value,
    quantity: +$("quantity").value, max_trades: +$("max_trades").value,
    valid_hours: $("valid_hours").value ? +$("valid_hours").value : null,
    breakeven_r: $("breakeven_r").value ? +$("breakeven_r").value : null,
    trail_r: $("trail_r").value ? +$("trail_r").value : null,
    tp1: $("tp1").value ? +$("tp1").value : null,
    tp1_pct: $("tp1").value ? +$("tp1_pct").value : null };
  if (!confirm(`${side} ${body.symbol}\nEntry ${body.entry}  SL ${body.stoploss}  TP ${body.target}\nQty ${body.quantity}, max ${body.max_trades} trades, valid ${body.valid_hours ? body.valid_hours + "h" : "no limit"}\n${body.breakeven_r ? "Breakeven " + body.breakeven_r + "R  " : ""}${body.trail_r ? "Trailing " + body.trail_r + "R" : ""}${body.tp1 ? "  TP1 " + body.tp1 + " (" + body.tp1_pct + "%)" : ""}\n\nArm karein?`)) return;
  try { await api("/api/plans", body); refresh(); } catch (e) { $("err").textContent = e.message; }
};

$("simBtn").onclick = async () => {
  try { await api("/api/paper/price", { symbol: $("symbol").value.trim().toUpperCase(), price: +$("simPrice").value }); refresh(); }
  catch (e) { alert(e.message); }
};

$("stopAll").onclick = async () => {
  if (!confirm("STOP ALL: saare active plans cancel honge aur open positions market par band hongi. Pakka?")) return;
  try { const r = await api("/api/stop-all", {}); alert(`${r.cancelled} plan(s) band kiye`); refresh(); } catch (e) { alert(e.message); }
};

async function cancelPlan(id) {
  if (!confirm(`Plan #${id} cancel karein? Open position ho to market pe square-off hogi.`)) return;
  try { await api(`/api/plans/${id}/cancel`, {}); refresh(); } catch (e) { alert(e.message); }
}

// ---------- live state ----------
async function refresh() {
  let s;
  try { s = await api("/api/state"); } catch (e) { return; }
  $("broker").textContent = "broker: " + s.broker;
  $("paperCard").hidden = s.broker !== "paper";
  $("connState").innerHTML = s.broker === "shark" ? '<span class="dot ok"></span>LIVE' : '<span class="dot"></span>Paper mode';
  const l = Object.entries(s.ltp);
  $("ltpPill").textContent = l.length ? l.map(([k, v]) => `${k}: ${fmt(v)}`).join("  ") : "LTP: –";
  const st = s.stream;
  $("ltpPill").title = st.enabled ? (st.connected ? "Real-time (WebSocket)" : "WebSocket disconnected, polling: " + st.error) : "2 sec polling";
  $("ltpPill").textContent = (st.enabled ? (st.connected ? "⚡ " : "⚠️ ") : "") + $("ltpPill").textContent;

  const r = s.risk;
  $("riskbar").innerHTML = (r.locked ? `<div class="lock">🛑 Aaj ka daily loss limit hit: naye plans kal subah 5:30 IST tak block</div>` : "")
    + `<span>Aaj (5:30 se): <b class="${cls(r.today_pnl)}">${fmtPnl(r.today_pnl)}</b>${r.daily_max_loss ? ` / limit <b class="neg">-${fmt(r.daily_max_loss)}</b>` : " <span class='muted'>(loss limit off)</span>"}</span>`
    + `<span>Plans aaj: <b>${r.plans_today}</b>${r.max_plans_per_day ? " / " + r.max_plans_per_day : ""}</span>`;

  $("plans").innerHTML = s.plans.length ? s.plans.map(p => {
    const pnl = p.trades.reduce((a, t) => a + (t.pnl || 0), 0);
    const dots = Array.from({ length: p.max_trades }, (_, i) => `<span class="${p.trades[i]?.outcome || ""}" title="${p.trades[i]?.outcome || "pending"}"></span>`).join("");
    const active = p.status === "ARMED" || p.status === "IN_TRADE";
    const exp = p.expires_at && p.status === "ARMED" ? ` <span class="muted" title="Entry valid till">⌛${time(p.expires_at)}</span>` : "";
    return `<tr title="${esc(p.close_reason)}">
      <td>${p.id}</td><td>${esc(p.symbol)}</td><td class="${p.side === "BUY" ? "pos" : "neg"}">${p.side}</td>
      <td class="num">${fmt(p.entry)}</td><td class="num">${fmt(p.stoploss)}${(() => { const o = p.trades.find(t => t.outcome === "OPEN"); return o && o.current_sl != null && o.current_sl !== p.stoploss ? ` <span class="pos" title="Abhi ka (trailing) SL">→ ${fmt(o.current_sl)}</span>` : ""; })()}</td><td class="num">${fmt(p.target)}</td>
      <td class="num">${fmt(p.quantity)}</td><td class="dots">${dots}</td>
      <td class="st ${p.status}">${p.status}${exp}</td>
      <td class="num ${cls(pnl)}">${p.trades.some(t => t.pnl != null) ? fmtPnl(pnl) : "–"}</td>
      <td>${active ? `<button class="small-btn" onclick="cancelPlan(${p.id})">Cancel</button>` : ""}</td></tr>`;
  }).join("") : `<tr><td colspan="11" class="empty">Koi plan nahi. Left side se pehla order arm karo.</td></tr>`;

  $("log").innerHTML = s.brain_log.map(b => `<div>
    <span class="t">${new Date(b.ts * 1000).toLocaleTimeString()}</span>
    <span class="agent">${esc(b.agent)}</span>${b.plan_id ? ` <span class="muted">plan #${b.plan_id}</span>` : ""}<br>
    <span class="muted">${esc(b.thought)}</span> → ${esc(b.decision)}</div>`).join("");
}

// ---------- history & stats ----------
function tile(k, v, s = "", c = "") { return `<div class="tile"><div class="k">${k}</div><div class="v ${c}">${v}</div><div class="s">${s}</div></div>`; }

function drawEquity(curve, id = "equity") {
  const svg = $(id);
  if (!curve.length) { svg.innerHTML = `<text x="400" y="95" fill="#8a93a3" font-size="14" text-anchor="middle">Abhi koi closed trade nahi</text>`; return; }
  const pts = [{ equity: 0 }, ...curve], W = 800, H = 180, pad = 12;
  const ys = pts.map(p => p.equity), min = Math.min(0, ...ys), max = Math.max(0, ...ys), span = max - min || 1;
  const x = i => pad + i * (W - 2 * pad) / (pts.length - 1), y = v => H - pad - (v - min) * (H - 2 * pad) / span;
  const path = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.equity).toFixed(1)}`).join(" ");
  const last = ys[ys.length - 1], color = last >= 0 ? "#22c55e" : "#ef4444";
  svg.innerHTML = `<line x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}" stroke="#2a2f3a" stroke-dasharray="4 4"/>
    <path d="${path}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>
    ${pts.map((p, i) => `<circle cx="${x(i)}" cy="${y(p.equity)}" r="3" fill="${color}"><title>${fmtPnl(p.equity)}</title></circle>`).join("")}`;
}

async function loadHistory() {
  let st, h;
  try { [st, h] = await Promise.all([api("/api/stats"), api("/api/history")]); } catch (e) { return; }
  const ps = st.plans_by_status;
  $("tiles").innerHTML =
    tile("Total PnL", fmtPnl(st.total_pnl), `${st.closed_trades} closed trades`, cls(st.total_pnl)) +
    tile("Win rate", st.win_rate == null ? "–" : st.win_rate + "%", `${st.wins} target · ${st.losses} SL`) +
    tile("Avg win / loss", `${fmtPnl(st.avg_win)} / ${fmtPnl(st.avg_loss)}`, "per trade") +
    tile("Max drawdown", fmt(st.max_drawdown?.toFixed(4)), "peak se sabse bada gir", st.max_drawdown > 0 ? "neg" : "") +
    tile("Plans", Object.values(ps).reduce((a, b) => a + b, 0), Object.entries(ps).map(([k, v]) => `${k} ${v}`).join(" · "));
  drawEquity(st.equity_curve);
  $("daily").innerHTML = st.daily_pnl.length ? st.daily_pnl.slice().reverse().map(d => `<tr><td>${d.day}</td><td class="num ${cls(d.pnl)}">${fmtPnl(d.pnl)}</td></tr>`).join("") : `<tr><td colspan="2" class="empty">–</td></tr>`;
  $("bysym").innerHTML = st.by_symbol.length ? st.by_symbol.map(s => `<tr><td>${esc(s.symbol)}</td><td>${s.trades}</td><td>${s.trades ? Math.round(100 * s.wins / s.trades) : 0}%</td><td class="num ${cls(s.pnl)}">${fmtPnl(s.pnl)}</td></tr>`).join("") : `<tr><td colspan="4" class="empty">–</td></tr>`;
  $("history").innerHTML = h.length ? h.map(t => `<tr><td>#${t.plan_id}</td><td>${t.trade_no}</td><td>${esc(t.symbol)}</td>
    <td class="${t.side === "BUY" ? "pos" : "neg"}">${t.side}</td><td class="num">${fmt(t.entry_fill)}</td><td class="num">${fmt(t.exit_fill)}</td>
    <td class="st ${t.outcome}">${t.outcome}</td><td class="num ${cls(t.pnl)}">${fmtPnl(t.pnl)}</td><td>${time(t.entry_time)}</td><td>${time(t.exit_time)}</td></tr>`).join("")
    : `<tr><td colspan="10" class="empty">Abhi koi trade nahi</td></tr>`;
}

// ---------- backtest ----------
$("btRun").onclick = async () => {
  $("btErr").textContent = ""; $("btRun").disabled = true; $("btRun").textContent = "Chal raha hai…";
  try {
    const f = $("bt_file").files[0];
    const body = { symbol: $("bt_symbol").value.trim().toUpperCase(), days: +$("bt_days").value, mode: $("bt_mode").value,
      rr: +$("bt_rr").value, atr_mult: +$("bt_atr").value, max_trades: +$("bt_max").value, risk: +$("bt_risk").value,
      fee_pct: +$("bt_fee").value, valid_hours: +$("bt_valid").value, csv: f ? await f.text() : null };
    const r = await api("/api/backtest", body), s = r.summary;
    $("btSource").textContent = `Data: ${r.source} · ${r.params.from || "–"} se ${r.params.to || "–"}`;
    $("btTiles").innerHTML =
      tile("Total PnL", fmtPnl(s.total_pnl), `risk ${body.risk}/trade`, cls(s.total_pnl)) +
      tile("Plan success", s.plan_success_rate == null ? "–" : s.plan_success_rate + "%", `${s.plans_triggered} triggered / ${s.days} din`) +
      tile("Trade win rate", s.trade_win_rate == null ? "–" : s.trade_win_rate + "%", `${s.trades} trades`) +
      tile("Profit factor", s.profit_factor ?? "–", "jeet ÷ haar") +
      tile("Max drawdown", fmt(s.max_drawdown.toFixed(2)), "peak se gir", s.max_drawdown > 0 ? "neg" : "");
    drawEquity(s.equity_curve, "btEquity");
    const n = s.plans_triggered || 1, pct = v => Math.round(100 * v / n) + "%";
    $("btDist").innerHTML = Object.entries(s.target_on_trade).map(([k, v]) => `<tr><td>Target trade #${k} par</td><td class="num pos">${v}</td><td class="muted">${pct(v)}</td></tr>`).join("")
      + `<tr><td>Saare ${body.max_trades} SL</td><td class="num neg">${s.all_stoploss_plans}</td><td class="muted">${pct(s.all_stoploss_plans)}</td></tr>`;
    $("btPlans").innerHTML = r.plans.slice().reverse().map(p => `<tr><td>${p.day}</td><td class="${p.side === "BUY" ? "pos" : "neg"}">${p.side}</td>
      <td class="num">${fmt(p.entry)}</td><td class="num">${fmt(p.stoploss)}</td><td class="num">${fmt(p.target)}</td>
      <td class="dots">${p.trades.map(t => `<span class="${t.outcome}" title="${t.outcome} ${fmtPnl(t.pnl)}"></span>`).join("") || '<span class="muted" style="background:none;width:auto">no entry</span>'}</td>
      <td class="num ${cls(p.pnl)}">${p.trades.length ? fmtPnl(p.pnl.toFixed(2)) : "–"}</td></tr>`).join("");
  } catch (e) { $("btErr").textContent = e.message; }
  $("btRun").disabled = false; $("btRun").textContent = "▶ Run backtest";
};

// ---------- settings ----------
const CFG = ["api_key", "api_secret", "base_url", "market", "ticker_path", "order_path", "balance_path", "key_header", "sign_header", "ts_header", "sign_mode", "leverage", "telegram_token", "telegram_chat_id",
  "daily_max_loss", "max_plans_per_day", "ws_url", "ws_subscribe", "ws_symbol_key", "ws_price_key",
  "broker_sl_tp", "stop_order_type", "tp_order_type", "stop_price_field", "order_status_path", "cancel_path", "candles_path"];
const SECRET = { api_secret: "has_credentials", telegram_token: "has_telegram" };
function fillCfg(c) {
  CFG.forEach(k => {
    if (SECRET[k]) { $("c_" + k).value = ""; $("c_" + k).placeholder = c[SECRET[k]] ? "saved ✓ (badalna ho to naya daalo)" : ""; }
    else $("c_" + k).value = c[k] ?? "";
  });
  $("tgState").innerHTML = c.has_telegram ? '<span class="dot ok"></span>Configured' : '<span class="dot"></span>Off';
}
async function loadCfg() { try { fillCfg(await api("/api/broker/config")); } catch (e) {} }
async function saveCfg() { const body = {}; CFG.forEach(k => body[k] = $("c_" + k).value); const c = await api("/api/broker/config", body); fillCfg(c); return c; }

$("saveBtn").onclick = async () => { try { await saveCfg(); show("connOut", "Saved ✓"); } catch (e) { show("connOut", "❌ " + e.message); } };
$("testBtn").onclick = async () => {
  show("connOut", "Testing… (koi order nahi lagega)");
  try {
    await saveCfg();
    const r = await api("/api/broker/test?symbol=" + encodeURIComponent($("symbol").value.trim().toUpperCase()), {});
    show("connOut", `Price API: ${r.public_ok ? "✅ OK, LTP " + r.ltp : "❌ " + r.public_error}\nAccount API (key/secret): ${r.private_ok ? "✅ OK" : "❌ " + r.private_error}${r.balance_sample ? "\n\nBalance: " + r.balance_sample : ""}`);
  } catch (e) { show("connOut", "❌ " + e.message); }
};
$("liveBtn").onclick = async () => {
  if (!confirm("LIVE mode: ab Shark Exchange par ASLI orders lagenge. Pakka?")) return;
  try { await saveCfg(); await api("/api/broker/mode", { mode: "shark" }); show("connOut", "✅ LIVE: Shark Exchange connected"); refresh(); }
  catch (e) { show("connOut", "❌ " + e.message); }
};
$("paperBtn").onclick = async () => {
  try { await api("/api/broker/mode", { mode: "paper" }); show("connOut", "Paper mode ON"); refresh(); } catch (e) { show("connOut", "❌ " + e.message); }
};
$("riskSave").onclick = async () => { try { await saveCfg(); show("riskOut", "Saved ✓"); refresh(); } catch (e) { show("riskOut", "❌ " + e.message); } };
$("riskUnlock").onclick = async () => {
  if (!confirm("Aaj ka loss lock hatana hai? Iske baad naye plans arm ho sakenge.")) return;
  try { await api("/api/risk/unlock", {}); show("riskOut", "🔓 Unlocked"); refresh(); } catch (e) { show("riskOut", "❌ " + e.message); }
};
$("tgSave").onclick = async () => { try { await saveCfg(); show("tgOut", "Saved ✓"); } catch (e) { show("tgOut", "❌ " + e.message); } };
$("tgTest").onclick = async () => {
  try { await saveCfg(); await api("/api/telegram/test", {}); show("tgOut", "✅ Message bheja, Telegram check karo"); } catch (e) { show("tgOut", "❌ " + e.message); }
};

// ---------- account, 2FA, users ----------
let me = null;
async function loadMe() {
  me = await api("/api/me");
  document.body.classList.toggle("viewer", me.role !== "admin");
  $("mePill").textContent = `👤 ${me.username} (${me.role})`;
  $("tfaState").innerHTML = me.two_factor ? '<span class="dot ok"></span>2FA ON' : '<span class="dot"></span>2FA OFF';
  $("tfaBtn").hidden = me.two_factor; $("tfaOffRow").hidden = !me.two_factor;
  const warn = [];
  if (me.default_password) warn.push("⚠️ Default password (change-me) use ho raha hai: Settings → Account me turant badlo.");
  if (me.role !== "admin") warn.push("👁️ Viewer account: sirf dekh sakte ho, order / settings nahi badal sakte.");
  $("banner").hidden = !warn.length; $("banner").innerHTML = warn.join("<br>");
  if (me.role === "admin") loadUsers();
}
async function loadUsers() {
  const list = await api("/api/users");
  $("usersT").innerHTML = list.map(u => `<tr><td>${esc(u.username)}${u.id === me.id ? " <span class='muted'>(aap)</span>" : ""}</td><td>${u.role}</td>
    <td>${u.two_factor ? "✅" : "–"}</td><td>${u.id === me.id ? "" : `<button class="small-btn" onclick="delUser(${u.id}, '${esc(u.username)}')">Delete</button>`}</td></tr>`).join("");
}
async function delUser(id, name) {
  if (!confirm(`User ${name} delete karein?`)) return;
  try { await api(`/api/users/${id}/delete`, {}); loadUsers(); } catch (e) { show("usersOut", "❌ " + e.message); }
}
$("nuBtn").onclick = async () => {
  try { await api("/api/users", { username: $("nu_name").value, password: $("nu_pw").value, role: $("nu_role").value });
    $("nu_name").value = $("nu_pw").value = ""; show("usersOut", "✅ User bana"); loadUsers(); }
  catch (e) { show("usersOut", "❌ " + e.message); }
};
$("logoutBtn").onclick = async () => { await fetch("/api/logout", { method: "POST" }); location.href = "/login"; };
$("pwBtn").onclick = async () => {
  try { await api("/api/me/password", { old: $("pw_old").value, new: $("pw_new").value }); alert("Password badla. Dobara login karo."); location.href = "/login"; }
  catch (e) { show("accOut", "❌ " + e.message); }
};
$("tfaBtn").onclick = async () => {
  try { const r = await api("/api/2fa/setup", {}); $("tfaBox").hidden = false; $("tfaSecret").textContent = r.secret.match(/.{1,4}/g).join(" "); $("tfaLink").href = r.uri; }
  catch (e) { show("accOut", "❌ " + e.message); }
};
$("tfaEnable").onclick = async () => {
  try { await api("/api/2fa/enable", { otp: $("tfaCode").value }); $("tfaBox").hidden = true; show("accOut", "✅ 2FA ON: agli baar login par code lagega"); loadMe(); }
  catch (e) { show("accOut", "❌ " + e.message); }
};
$("tfaDisable").onclick = async () => {
  if (!confirm("2FA band karna hai? Account kam safe hoga.")) return;
  try { await api("/api/2fa/disable", { otp: $("tfaOffCode").value }); show("accOut", "2FA OFF"); loadMe(); }
  catch (e) { show("accOut", "❌ " + e.message); }
};
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");

loadMe(); refresh(); loadCfg();
setInterval(() => { refresh(); if (tab === "history") loadHistory(); }, 2000);
