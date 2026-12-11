// ---------- Agents tab: brains / agents ka 3D + 2D network, live health ----------
const AG = { data: null, view: "3d", sel: null, hover: null, yaw: 0.55, pitch: 0.32, zoom: 1, drag: null,
  pos: {}, P: {}, raf: null, parts: [], stars: [] };
const ST_COL = { ok: "#d4af37", warn: "#f2a93b", down: "#ff3b4a", idle: "#6d6158" };
const ST_TXT = { ok: "Theek", warn: "Dhyan do", down: "Toota", idle: "Band / set nahi" };
const AG_COLS = ["Input", "Gatekeepers", "Trigger", "Orders", "Trade sambhal", "Seekhna"];
const ago = ts => {
  if (!ts) return "–";
  const s = Date.now() / 1000 - ts;
  return s < 60 ? Math.max(1, Math.round(s)) + "s pehle" : s < 3600 ? Math.round(s / 60) + "m pehle"
    : s < 86400 ? Math.round(s / 3600) + "h pehle" : Math.round(s / 86400) + "d pehle";
};
const chip = s => `<span class="chip ${s}"><i style="background:${ST_COL[s]}"></i>${ST_TXT[s]}</span>`;
const rgba = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };

document.querySelector("nav button[data-tab=agents]").addEventListener("click", () => loadAgents());
$("agRun").onclick = () => loadAgents(true);
document.querySelectorAll("#agView button").forEach(b => b.onclick = () => {
  AG.view = b.dataset.v;
  document.querySelectorAll("#agView button").forEach(x => x.classList.toggle("on", x === b));
  $("ag3dWrap").hidden = AG.view !== "3d"; $("ag2dWrap").hidden = AG.view !== "2d";
  AG.view === "2d" ? draw2d() : start3d();
});
setInterval(() => { if (tab === "agents") loadAgents(); }, 10000);

async function loadAgents(fresh = false) {
  const btn = $("agRun");
  if (fresh) { btn.disabled = true; btn.textContent = "Jaanch chal rahi hai…"; }
  try {
    AG.data = await api("/api/agents" + (fresh ? "?fresh=1" : ""));
  } catch (e) {
    $("agE2E").innerHTML = `<div class="e2e fail">Health check nahi chala: ${esc(e.message)}</div>`;
  } finally { btn.disabled = false; btn.textContent = "▶ End-to-end check"; }
  if (!AG.data) return;
  if (!Object.keys(AG.pos).length) layout3d();
  AG.parts = AG.data.edges.map(() => Math.random());
  renderAgentPanels();
  if (AG.sel) showAgent(AG.sel);
  AG.view === "2d" ? draw2d() : start3d();
}

function renderAgentPanels() {
  const d = AG.data, s = d.summary;
  $("agTime").textContent = "Jaanch: " + new Date(d.ts * 1000).toLocaleTimeString();
  $("agTiles").innerHTML =
    tile("Agents theek", `${s.ok}/${s.nodes}`, `${s.warn} dhyan · ${s.idle} band`, s.down ? "" : "pos") +
    tile("Toote agents", s.down, s.down ? "neeche table dekho" : "koi gadbad nahi", s.down ? "neg" : "pos") +
    tile("Links theek", `${s.links_ok}/${s.links}`, `${s.links_bad} toote`, s.links_bad ? "neg" : "") +
    tile("End-to-end verified", `${s.verified}/${s.links}`, "peer-to-peer links", s.verified === s.links ? "pos" : "") +
    tile("E2E test", d.e2e.ok ? "PASS" : "FAIL", `${d.e2e.ms} ms · ${d.e2e.outcomes.join(" → ") || "–"}`, d.e2e.ok ? "pos" : "neg");
  $("agE2E").innerHTML = d.e2e.ok
    ? `<div class="e2e pass">✓ <span><b>End-to-end pass:</b> nakli paper engine me poora cycle chala:
        plan → entry → exchange SL → repeat → entry #2 → breakeven → TP1 → target → journal → learning → alert.
        Har agent ne apna kaam karke agle ko data diya. Asli plans / orders ko chhoota nahi.</span></div>`
    : `<div class="e2e fail">✗ <span><b>End-to-end fail:</b> ${esc(d.e2e.error || "")}. Laal agents / links neeche dekho.</span></div>`;
  const order = { down: 0, warn: 1, idle: 2, ok: 3 };
  $("agTable").innerHTML = d.nodes.slice().sort((a, b) => order[a.status] - order[b.status] || a.layer - b.layer).map(n =>
    `<tr style="cursor:pointer" onclick="showAgent('${n.id}')"><td><b>${esc(n.label)}</b><div class="muted" style="font-size:11px">${esc(n.role)}</div></td>
     <td>${chip(n.status)}</td><td style="white-space:normal;min-width:180px;font-size:12px">${esc(n.detail || "–")}${n.ms != null ? ` <span class="muted">(${n.ms} ms)</span>` : ""}</td>
     <td>${n.e2e === true ? '<span class="pos">✓</span>' : n.e2e === false ? '<span class="neg">✗</span>' : '<span class="muted">–</span>'}</td>
     <td class="muted">${ago(n.last_active)}</td><td class="num">${n.actions_24h}</td></tr>`).join("");
  const lab = id => esc(d.nodes.find(n => n.id === id).label);
  $("lnkTable").innerHTML = d.edges.slice().sort((a, b) => order[a.status] - order[b.status]).map(e =>
    `<tr title="${esc(e.why)}"><td>${lab(e.from)}</td><td>→ ${lab(e.to)}</td><td class="muted">${esc(e.label)}</td>
     <td>${chip(e.status)}</td><td>${e.verified ? '<span class="pos">✓ E2E</span>' : '<span class="muted">–</span>'}</td></tr>`).join("");
}

function showAgent(id) {
  AG.sel = id;
  const d = AG.data, n = d.nodes.find(x => x.id === id);
  if (!n) return;
  const lab = x => esc(d.nodes.find(k => k.id === x).label);
  const ins = d.edges.filter(e => e.to === id), outs = d.edges.filter(e => e.from === id);
  const li = (e, other, arrow) => `<div>${arrow} ${lab(other)} <span class="muted">(${esc(e.label)})</span> ${chip(e.status)}${e.verified ? ' <span class="pos">✓</span>' : ""}</div>`;
  $("agDetail").hidden = false;
  $("agDetail").innerHTML = `<div class="agd"><div class="t">${esc(n.label)} ${chip(n.status)}</div>
    <div class="muted">${esc(n.role)}</div>
    <div><b>Live jaanch:</b> ${esc(n.detail || "–")}${n.ms != null ? ` (${n.ms} ms)` : ""}</div>
    ${n.e2e_detail ? `<div><b>End-to-end:</b> ${n.e2e ? "✓" : "✗"} ${esc(n.e2e_detail)}</div>` : ""}
    <div><b>Aakhri kaam:</b> ${ago(n.last_active)} · 24h me ${n.actions_24h} actions</div>
    <div style="margin-top:6px"><b>Kisse data leta hai:</b></div>${ins.map(e => li(e, e.from, "←")).join("") || '<div class="muted">–</div>'}
    <div style="margin-top:4px"><b>Kisko data deta hai:</b></div>${outs.map(e => li(e, e.to, "→")).join("") || '<div class="muted">–</div>'}
    <div><button class="btn" style="margin-top:8px" onclick="AG.sel=null;$('agDetail').hidden=true">Band karo</button></div></div>`;
  if (AG.view === "2d") draw2d();
}

// ======================= 3D (canvas, bina library) =======================
function layout3d() {
  const by = {};
  AG.data.nodes.forEach(n => (by[n.layer] = by[n.layer] || []).push(n));
  for (const [L, arr] of Object.entries(by)) {
    const l = +L;
    if (l === 6) { arr.forEach(n => AG.pos[n.id] = [0, 0, 0]); continue; }
    const x = (l - 2.5) * 160, r = 105 + arr.length * 20;
    arr.forEach((n, i) => {
      const a = (i / arr.length) * Math.PI * 2 + l * 0.9;
      AG.pos[n.id] = [x, Math.sin(a) * r * 0.7, Math.cos(a) * r];
    });
  }
  AG.stars = Array.from({ length: 140 }, () => [Math.random(), Math.random(), Math.random() * 1.2 + 0.2, Math.random() * 6]);
}

function proj([x, y, z], W, H) {
  const cy = Math.cos(AG.yaw), sy = Math.sin(AG.yaw), cp = Math.cos(AG.pitch), sp = Math.sin(AG.pitch);
  const X = x * cy - z * sy; let Z = x * sy + z * cy;
  const Y = y * cp - Z * sp; Z = y * sp + Z * cp;
  const fit = Math.max(0.5, Math.min(1.7, Math.min(W / 780, H / 480)));
  const s = (680 * AG.zoom * fit) / (900 + Z);
  return { x: W / 2 + X * s, y: H / 2 - 18 + Y * s, s, z: Z };
}

function start3d() { if (!AG.raf && AG.data) AG.raf = requestAnimationFrame(frame3d); }

function frame3d(now) {
  AG.raf = null;
  if (tab !== "agents" || AG.view !== "3d" || !AG.data) return;
  const cv = $("ag3d"), dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W) return;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  if (!AG.drag) AG.yaw += 0.0022;
  const t = now / 1000;

  // sona-dhool (stars)
  for (const [sx, sy, r, ph] of AG.stars) {
    g.fillStyle = `rgba(236,210,127,${0.10 + 0.12 * Math.sin(t * 0.8 + ph)})`;
    g.beginPath(); g.arc(sx * W, sy * H, r, 0, 7); g.fill();
  }
  // layer rings
  for (let l = 0; l < 6; l++) {
    const ids = AG.data.nodes.filter(n => n.layer === l);
    const r = 105 + ids.length * 20, x = (l - 2.5) * 160;
    g.beginPath();
    for (let i = 0; i <= 64; i++) {
      const a = (i / 64) * Math.PI * 2, p = proj([x, Math.sin(a) * r * 0.7, Math.cos(a) * r], W, H);
      i ? g.lineTo(p.x, p.y) : g.moveTo(p.x, p.y);
    }
    g.strokeStyle = "rgba(212,175,55,.07)"; g.lineWidth = 1; g.setLineDash([]); g.stroke();
  }
  const P = {};
  AG.data.nodes.forEach(n => P[n.id] = proj(AG.pos[n.id], W, H));
  AG.P = P;
  const focus = AG.sel || AG.hover;
  const inc = e => !focus || e.from === focus || e.to === focus;
  const depthA = z => Math.max(0.25, Math.min(1, 0.95 - z / 900));
  const ctrl = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 26 * Math.min(a.s, b.s) });

  // memory spokes (saajha yaad)
  const mem = P.Memory;
  AG.data.nodes.forEach(n => {
    if (n.id === "Memory") return;
    const p = P[n.id];
    g.strokeStyle = `rgba(212,175,55,${0.045 * depthA(p.z)})`; g.lineWidth = 1;
    g.beginPath(); g.moveTo(p.x, p.y); g.lineTo(mem.x, mem.y); g.stroke();
  });
  // links
  AG.data.edges.map((e, i) => ({ e, i, z: (P[e.from].z + P[e.to].z) / 2 })).sort((a, b) => b.z - a.z).forEach(({ e, i, z }) => {
    const a = P[e.from], b = P[e.to], c = ctrl(a, b), col = ST_COL[e.status];
    let al = depthA(z) * (inc(e) ? 1 : 0.12);
    if (e.status === "down") al *= 0.55 + 0.45 * Math.sin(t * 6);
    g.setLineDash(e.status === "down" ? [6, 5] : e.status === "idle" ? [2, 5] : []);
    g.strokeStyle = rgba(col, (e.status === "ok" ? 0.42 : 0.7) * al);
    g.lineWidth = (focus && inc(e) ? 2 : 1.2) * Math.min(1.3, a.s * 1.05);
    g.beginPath(); g.moveTo(a.x, a.y); g.quadraticCurveTo(c.x, c.y, b.x, b.y); g.stroke();
    g.setLineDash([]);
    if (e.status === "ok" || e.status === "warn") {  // data flow particles
      AG.parts[i] = (AG.parts[i] + (e.verified ? 0.0065 : 0.003)) % 1;
      for (const off of [0, 0.5]) {
        const u = (AG.parts[i] + off) % 1, v = 1 - u;
        const px = v * v * a.x + 2 * v * u * c.x + u * u * b.x, py = v * v * a.y + 2 * v * u * c.y + u * u * b.y;
        const rr = 2.2 * Math.min(1.4, a.s);
        const gr = g.createRadialGradient(px, py, 0, px, py, rr * 3);
        gr.addColorStop(0, rgba(e.verified ? "#fff1c1" : col, 0.95 * al)); gr.addColorStop(1, rgba(col, 0));
        g.fillStyle = gr; g.beginPath(); g.arc(px, py, rr * 3, 0, 7); g.fill();
      }
    }
  });
  // nodes (door se paas)
  AG.data.nodes.slice().sort((a, b) => P[b.id].z - P[a.id].z).forEach(n => {
    const p = P[n.id], col = ST_COL[n.status];
    const base = n.id === "Memory" ? 22 : n.group === "core" ? 15 : n.group === "infra" ? 11 : 10;
    const r = base * p.s * 1.05, al = depthA(p.z) * (focus && focus !== n.id && !AG.data.edges.some(e =>
      (e.from === focus && e.to === n.id) || (e.to === focus && e.from === n.id)) ? 0.35 : 1);
    const pulse = n.status === "down" ? 1 + 0.35 * Math.sin(t * 6) : 1 + 0.08 * Math.sin(t * 2 + p.x / 50);
    const glow = g.createRadialGradient(p.x, p.y, r * 0.4, p.x, p.y, r * 3.2 * pulse);
    glow.addColorStop(0, rgba(col, 0.45 * al)); glow.addColorStop(1, rgba(col, 0));
    g.fillStyle = glow; g.beginPath(); g.arc(p.x, p.y, r * 3.2 * pulse, 0, 7); g.fill();
    const sph = g.createRadialGradient(p.x - r * 0.35, p.y - r * 0.4, r * 0.1, p.x, p.y, r);
    sph.addColorStop(0, rgba("#fff4d6", al)); sph.addColorStop(0.35, rgba(col, al)); sph.addColorStop(1, rgba("#2a0a0e", al));
    g.fillStyle = sph; g.beginPath(); g.arc(p.x, p.y, r, 0, 7); g.fill();
    if (n.id === "Memory" || focus === n.id) {
      g.strokeStyle = rgba("#ecd27f", 0.8 * al); g.lineWidth = 1.2;
      g.beginPath(); g.arc(p.x, p.y, r + 5 + 2 * Math.sin(t * 2), 0, 7); g.stroke();
    }
    g.font = `${n.group === "core" ? 700 : 600} ${Math.max(9, 11.5 * Math.min(1.25, p.s))}px Inter, system-ui, sans-serif`;
    g.textAlign = "center";
    g.fillStyle = `rgba(243,236,224,${0.92 * al})`;
    g.fillText(n.label, p.x, p.y + r + 14);
    if (n.status !== "ok") {
      g.fillStyle = rgba(col, 0.95 * al);
      g.font = `600 ${Math.max(8, 9.5 * Math.min(1.2, p.s))}px Inter, sans-serif`;
      g.fillText(ST_TXT[n.status].toUpperCase(), p.x, p.y + r + 26);
    }
  });
  AG.raf = requestAnimationFrame(frame3d);
}

function agHit(mx, my) {
  let best = null;
  for (const n of AG.data?.nodes || []) {
    const p = AG.P[n.id];
    if (!p) continue;
    const r = (n.id === "Memory" ? 22 : 12) * p.s + 6, dx = mx - p.x, dy = my - p.y;
    if (dx * dx + dy * dy <= r * r && (!best || p.z < AG.P[best.id].z)) best = n;
  }
  return best;
}
(() => {
  const cv = $("ag3d"), tip = $("agTip");
  cv.addEventListener("pointerdown", e => { AG.drag = { x: e.clientX, y: e.clientY, yaw: AG.yaw, pitch: AG.pitch, moved: 0 }; cv.setPointerCapture(e.pointerId); });
  cv.addEventListener("pointermove", e => {
    const rc = cv.getBoundingClientRect(), mx = e.clientX - rc.left, my = e.clientY - rc.top;
    if (AG.drag) {
      const dx = e.clientX - AG.drag.x, dy = e.clientY - AG.drag.y;
      AG.drag.moved = Math.max(AG.drag.moved, Math.abs(dx) + Math.abs(dy));
      AG.yaw = AG.drag.yaw + dx * 0.006;
      AG.pitch = Math.max(-1.25, Math.min(1.25, AG.drag.pitch + dy * 0.005));
      return;
    }
    const n = agHit(mx, my);
    AG.hover = n ? n.id : null;
    if (!n) { tip.hidden = true; return; }
    tip.hidden = false;
    tip.innerHTML = `<b>${esc(n.label)}</b> ${chip(n.status)}<div class="muted" style="margin:3px 0">${esc(n.role)}</div>
      <div>${esc(n.detail || "")}</div>${n.e2e_detail ? `<div class="muted">E2E: ${n.e2e ? "✓" : "✗"} ${esc(n.e2e_detail)}</div>` : ""}
      <div class="muted">Aakhri kaam: ${ago(n.last_active)}</div>`;
    tip.style.left = Math.min(mx + 16, rc.width - 290) + "px"; tip.style.top = Math.min(my + 14, rc.height - 140) + "px";
  });
  const end = e => {
    if (AG.drag && AG.drag.moved < 5) {
      const rc = cv.getBoundingClientRect(), n = agHit(e.clientX - rc.left, e.clientY - rc.top);
      if (n) showAgent(n.id); else { AG.sel = null; $("agDetail").hidden = true; }
    }
    AG.drag = null;
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointerleave", () => { AG.hover = null; tip.hidden = true; });
  cv.addEventListener("wheel", e => { e.preventDefault(); AG.zoom = Math.max(0.55, Math.min(2.2, AG.zoom * (e.deltaY < 0 ? 1.08 : 0.93))); }, { passive: false });
})();

// ======================= 2D (SVG flow) =======================
function draw2d() {
  const d = AG.data;
  if (!d) return;
  const W = 1260, colW = W / 6, padR = 70, nw = 178, nh = 52, gap = 18, top = 52;
  const cols = AG_COLS.map((_, l) => d.nodes.filter(n => n.layer === l));
  const maxN = Math.max(...cols.map(c => c.length));
  const H = top + maxN * (nh + gap) + 96;
  const pos = {};
  cols.forEach((arr, l) => {
    const x = l * colW + (colW - nw) / 2, h = arr.length * (nh + gap) - gap, y0 = top + (maxN * (nh + gap) - gap - h) / 2;
    arr.forEach((n, i) => pos[n.id] = { x, y: y0 + i * (nh + gap), w: nw, h: nh });
  });
  const mem = d.nodes.find(n => n.layer === 6);
  pos[mem.id] = { x: W / 2 - 230, y: H - 70, w: 460, h: 50 };
  const focus = AG.sel;
  let links = "";
  d.edges.forEach(e => {
    const a = pos[e.from], b = pos[e.to], col = ST_COL[e.status];
    let p;
    if (e.to === mem.id) {
      const sx = a.x + a.w / 2, sy = a.y + a.h, ex = Math.max(b.x + 20, Math.min(b.x + b.w - 20, sx));
      p = `M${sx},${sy} C${sx},${sy + 60} ${ex},${b.y - 60} ${ex},${b.y}`;
    } else if (b.x > a.x) {
      const sx = a.x + a.w, sy = a.y + a.h / 2, ex = b.x, ey = b.y + b.h / 2, k = (ex - sx) / 2;
      p = `M${sx},${sy} C${sx + k},${sy} ${ex - k},${ey} ${ex},${ey}`;
    } else if (b.x === a.x) {  // same column
      const sx = a.x + a.w, sy = a.y + a.h / 2, ey = b.y + b.h / 2;
      p = `M${sx},${sy} C${sx + 46},${sy} ${sx + 46},${ey} ${sx},${ey}`;
    } else {  // peeche ki taraf (feedback loop): neeche se ghoom ke
      const sx = a.x + a.w / 2, sy = a.y + a.h, ex = b.x + b.w / 2, ey = b.y + b.h;
      const dip = Math.max(sy, ey) + 34;
      p = `M${sx},${sy} C${sx},${dip} ${ex},${dip} ${ex},${ey}`;
    }
    const dim = focus && e.from !== focus && e.to !== focus;
    const cls = e.status === "down" ? "broken" : (e.status === "ok" || e.status === "warn") && e.verified ? "flow" : "";
    links += `<path class="link" d="${p}" stroke="${col}" stroke-opacity="${dim ? 0.08 : e.status === "ok" ? 0.25 : 0.55}"/>`
      + (cls ? `<path class="link ${cls}" d="${p}" stroke="${e.status === "ok" ? "#ecd27f" : col}" stroke-opacity="${dim ? 0.1 : 0.9}"><title>${esc(e.label)}: ${esc(e.why)}</title></path>` : "");
  });
  let nodes = AG_COLS.map((c, l) => `<text class="colh" x="${l * colW + colW / 2}" y="24" text-anchor="middle">${c}</text>`).join("");
  d.nodes.forEach(n => {
    const q = pos[n.id], col = ST_COL[n.status], dim = focus && focus !== n.id && !d.edges.some(e =>
      (e.from === focus && e.to === n.id) || (e.to === focus && e.from === n.id));
    const sub = (n.detail || n.role || "").slice(0, n.id === mem.id ? 70 : 30) + ((n.detail || "").length > 30 && n.id !== mem.id ? "…" : "");
    nodes += `<g class="node" style="cursor:pointer;opacity:${dim ? 0.35 : 1}" onclick="showAgent('${n.id}')">
      <rect x="${q.x}" y="${q.y}" width="${q.w}" height="${q.h}" rx="10" stroke="${col}" stroke-opacity="${focus === n.id ? 1 : 0.65}"
        ${focus === n.id ? 'stroke-width="2.2"' : ""}/>
      <circle cx="${q.x + 15}" cy="${q.y + 18}" r="5" fill="${col}">${n.status === "down" ? '<animate attributeName="opacity" values="1;.2;1" dur="1s" repeatCount="indefinite"/>' : ""}</circle>
      <text x="${q.x + 27}" y="${q.y + 22}">${esc(n.label)}</text>
      <text class="sub" x="${q.x + 14}" y="${q.y + 40}">${esc(sub)}</text>
      <title>${esc(n.label)}: ${ST_TXT[n.status]}\n${esc(n.detail || "")}</title></g>`;
  });
  const svg = $("ag2d");
  svg.setAttribute("viewBox", `0 0 ${W + padR} ${H}`);
  svg.innerHTML = `<defs><linearGradient id="memg" x1="0" x2="1"><stop offset="0" stop-color="#4d0710"/><stop offset=".5" stop-color="#9e1222"/><stop offset="1" stop-color="#4d0710"/></linearGradient></defs>
    ${links}${nodes}`;
  svg.querySelectorAll("g.node").forEach(gn => { if (gn.getAttribute("onclick").includes(`'${mem.id}'`)) gn.querySelector("rect").style.fill = "url(#memg)"; });
}
