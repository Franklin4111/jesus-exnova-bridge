"use strict";
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const money = (n) => (n >= 0 ? "+" : "−") + Math.abs(n).toFixed(2);
const pct = (x, d = 1) => (x == null ? "—" : (x * 100).toFixed(d) + "%");
const EXP = [5, 10, 15, 30, 60, 120, 180, 300];
const expLabel = (s) => (s < 60 ? s + "s" : s / 60 + "m");

let TOKEN = localStorage.getItem("jtp_token") || "";
let S = null, es = null, M = [], mkCat = "all", mkQ = "", mkOnlyOpen = true, mkTimer = null, curTab = "panel";
let chatHist = [], ringKey = "", acctChoice = "demo", autoTried = false;

/* ---------------------------------------------------------------- red */
async function api(path, body, method) {
  const opt = { method: method || (body ? "POST" : "GET"), headers: { Authorization: "Bearer " + TOKEN } };
  if (body) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let d = {};
  try { d = await r.json(); } catch (e) { /* vacío */ }
  if (r.status === 401 && path !== "/api/login") { show("gate"); throw new Error("auth"); }
  return { ok: r.ok, status: r.status, d };
}
function toast(msg, bad) {
  const t = document.createElement("div");
  t.className = "toast" + (bad ? " bad" : ""); t.textContent = msg;
  document.body.appendChild(t); setTimeout(() => t.remove(), 3600);
}
function show(which) {
  for (const id of ["gate", "conn", "app"]) $("#" + id).classList.toggle("hide", id !== which);
  if (which === "app") startStream(); else stopStream();
}

/* ---------------------------------------------------------------- arranque */
async function boot() {
  if (!TOKEN) return show("gate");
  try {
    const { ok, d } = await api("/api/state");
    if (!ok) return show("gate");
    S = d; afterState();
  } catch (e) { /* 401 -> gate */ }
}
function afterState() {
  fillConn();
  if (S.connected) { show("app"); render(); return; }
  show("conn");
  if (S.flags.creds_env && !autoTried && !sessionStorage.getItem("jtp_noauto") && !S.flags.awaiting_2fa) {
    autoTried = true; doConnect("exnova", "demo");   // entra solo a tu DEMO
  }
}
$("#g-go").onclick = async () => {
  const { ok, d } = await api("/api/login", { password: $("#g-pass").value });
  if (!ok) { $("#g-err").textContent = d.error || "No pude entrar"; return; }
  TOKEN = d.token; localStorage.setItem("jtp_token", TOKEN); $("#g-err").textContent = ""; boot();
};
$("#g-pass").addEventListener("keydown", (e) => e.key === "Enter" && $("#g-go").click());

/* ---------------------------------------------------------------- conectar */
function fillConn() {
  const f = S.flags;
  $("#c-envok").classList.toggle("hide", !f.creds_env);
  $("#c-form").classList.toggle("hide", f.creds_env);
  $("#c-hint").textContent = f.email_hint || "";
  $("#c-max").textContent = f.max_real_stake;
  $("#c-sms").classList.toggle("hide", !f.awaiting_2fa);
}
$$("#c-acc button").forEach((b) => (b.onclick = () => {
  acctChoice = b.dataset.v;
  $$("#c-acc button").forEach((x) => x.classList.toggle("on", x === b));
  $("#c-real").classList.toggle("hide", acctChoice !== "real");
  $("#c-go").textContent = acctChoice === "real" ? "Entrar a mi cuenta REAL" : "Entrar a Exnova";
}));
async function doConnect(source, account) {
  const go = $("#c-go"); go.disabled = true; $("#c-err").textContent = "";
  go.textContent = source === "sim" ? "Preparando…" : "Entrando a tu cuenta…";
  $("#c-err").style.color = "var(--mut)";
  if (source === "exnova") $("#c-err").textContent = "Conectando con Exnova, puede tardar unos segundos…";
  try {
    const { ok, d } = await api("/api/connect", {
      source, account, email: $("#c-email").value.trim(), password: $("#c-pw").value,
      confirm: $("#c-conf").value, sms: $("#c-code").value.trim(),
    });
    if (ok) {
      sessionStorage.removeItem("jtp_noauto"); $("#c-pw").value = "";
      const r = await api("/api/state"); S = r.d; show("app"); render(); return;
    }
    $("#c-err").style.color = "var(--loss)";
    if (d.need_2fa) { $("#c-sms").classList.remove("hide"); $("#c-err").textContent = "Exnova te mandó un código por SMS. Escríbelo y pulsa de nuevo."; }
    else $("#c-err").textContent = d.message || "No pude conectar";
  } catch (e) { /* auth */ }
  go.disabled = false; go.textContent = acctChoice === "real" ? "Entrar a mi cuenta REAL" : "Entrar a Exnova";
}
$("#c-go").onclick = () => doConnect("exnova", acctChoice);
$("#c-sim").onclick = () => doConnect("sim", "demo");
$("#b-switch").onclick = async () => {
  if (S && S.trader.running && !confirm("El piloto está en marcha. ¿Detenerlo y desconectar?")) return;
  await api("/api/disconnect", {}); sessionStorage.setItem("jtp_noauto", "1");
  const r = await api("/api/state"); S = r.d; fillConn(); show("conn");
};

/* ---------------------------------------------------------------- stream */
function startStream() {
  if (es) return;
  es = new EventSource("/api/stream?token=" + encodeURIComponent(TOKEN));
  es.onmessage = (m) => { try { S = JSON.parse(m.data); render(); } catch (e) { /* ignora */ } };
  es.onerror = () => { stopStream(); setTimeout(() => { if (!$("#app").classList.contains("hide")) startStream(); }, 2500); };
}
function stopStream() { if (es) { es.close(); es = null; } }

/* ---------------------------------------------------------------- render */
function render() {
  if (!S) return;
  if (S.source === "none" && !$("#app").classList.contains("hide")) { fillConn(); show("conn"); return; }
  const st = S.settings, tr = S.trader, real = S.account === "real" && S.source === "exnova";
  document.body.classList.toggle("is-real", real);
  $("#acct").classList.toggle("on", S.connected); $("#acct").classList.toggle("real", real);
  $("#a-kind").textContent = S.source === "sim" ? "PRUEBA" : real ? "REAL" : "DEMO";
  $("#a-bal").textContent = S.balance == null ? "—" : (S.currency && S.currency.length <= 3 && S.currency !== "$" ? S.currency + " " : "$") + Number(S.balance).toFixed(2);
  $("#t-sub").textContent = S.source === "sim" ? "Modo prueba" : S.connected ? "Exnova · conectado" : "Exnova · reconectando…";

  $$("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === st.mode));
  $("#ctrl-auto").classList.toggle("hide", st.mode !== "auto");
  $("#ctrl-man").classList.toggle("hide", st.mode !== "manual");
  const bs = $("#b-start");
  bs.textContent = tr.running ? "Detener piloto" : "Iniciar piloto automático";
  bs.className = "btn " + (tr.running ? "stop" : "go");
  $$("#ctrl-man .btn").forEach((b) => (b.disabled = !!tr.pending || !S.connected));

  drawRing(); drawStatus(); drawSignal(); drawRank(); drawFeed();
  if (curTab === "set") syncSettings();
  if (curTab === "hist") drawHist();
}

/* ---- anillo de la ronda ---- */
function arc(cx, cy, r, a0, a1) {
  const p = (a) => [cx + r * Math.cos((a - 90) * Math.PI / 180), cy + r * Math.sin((a - 90) * Math.PI / 180)];
  const [x0, y0] = p(a0), [x1, y1] = p(a1);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)}A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}
function ringMarks() {
  const tr = S.trader, st = S.settings;
  if (st.mode === "auto" || tr.round.done > 0) return tr.round.marks.slice();
  return tr.history.slice().reverse().map((h) => (h.tie ? "t" : h.win ? "w" : "l")).slice(-st.ops_per_round);
}
const CIRC = 2 * Math.PI * 108;
function drawRing() {
  const st = S.settings, tr = S.trader, marks = ringMarks(), N = Math.max(1, st.ops_per_round);
  const cur = tr.running && st.mode === "auto" ? marks.length : -1;
  const key = [N, marks.join(""), cur, tr.pending ? 1 : 0].join("|");
  const svg = $("#ring");
  if (key !== ringKey) {
    ringKey = key;
    const gap = N > 60 ? 0.6 : N > 30 ? 1.6 : 3.4, w = N > 60 ? 7 : N > 30 ? 10 : 13, span = 360 / N;
    let h = "";
    for (let i = 0; i < N; i++) {
      const m = marks[i], cls = m ? m : i === cur ? "cur" : "";
      const a0 = i * span + gap / 2, a1 = (i + 1) * span - gap / 2;
      h += `<path class="seg-arc ${cls}" stroke-width="${w}" d="${arc(150, 150, 130, a0, Math.max(a0 + 0.3, a1))}"/>`;
    }
    h += `<circle class="timer-bg" cx="150" cy="150" r="108"/>`;
    h += `<circle class="timer-arc" id="tarc" cx="150" cy="150" r="108" transform="rotate(-90 150 150)" stroke-dasharray="${CIRC}" stroke-dashoffset="${CIRC}"/>`;
    svg.innerHTML = h;
  }
  const ta = $("#tarc");
  if (ta) {
    const p = tr.pending, f = p ? Math.max(0, Math.min(1, p.left / p.expiry)) : 0;
    ta.setAttribute("stroke-dashoffset", String(CIRC * (1 - f)));
  }
  const sess = tr.session, big = $("#r-big");
  $("#r-lab").textContent = st.mode === "auto" ? "Ronda " + (tr.round.no || 1) : "Sesión";
  big.textContent = money(sess.pnl); big.className = "big num " + (sess.pnl > 0 ? "win" : sess.pnl < 0 ? "loss" : "");
  $("#r-sub").innerHTML = st.mode === "auto"
    ? `<b>${tr.round.wins}</b>G · <b>${tr.round.losses}</b>P · ${tr.round.done}/${st.ops_per_round}`
    : sess.ops ? `<b>${sess.wins}</b>G · <b>${sess.losses}</b>P` : "sin operaciones";
}
function drawStatus() {
  const tr = S.trader, el = $("#status"), p = tr.pending;
  if (!S.connected) { el.textContent = "Sin conexión con Exnova… reintentando"; el.className = "status"; return; }
  if (p) { el.textContent = `Operación abierta · ${p.asset} ${p.dir === "CALL" ? "▲" : "▼"} $${p.stake} · ${Math.ceil(p.left)}s`; el.className = "status live"; return; }
  el.className = "status" + (tr.running ? " live" : "");
  el.textContent = tr.running ? tr.status
    : S.settings.mode === "auto" ? (tr.status && tr.status !== "Detenido" ? tr.status : "Listo. Pulsa iniciar y yo me encargo.")
    : "Modo manual: tú decides cuándo entrar.";
}

/* ---- señal + gráfico ---- */
function drawSignal() {
  const a = S.analysis, sel = S.selected;
  $("#s-name").textContent = a && a.name ? a.name : sel || "Buscando mercado…";
  $("#s-px").textContent = S.price != null ? S.price.toFixed(S.price > 100 ? 3 : 5) : "";
  const d = a && a.ok ? a.direction : "WAIT", dir = $("#s-dir");
  dir.className = "dir " + d; dir.textContent = d === "CALL" ? "SUBE ▲" : d === "PUT" ? "BAJA ▼" : "ESPERA";
  const why = $("#s-why");
  if (!a || !a.ok) {
    $("#s-pw").textContent = "—"; $("#s-ev").textContent = "—"; $("#s-gr").textContent = "—"; $("#s-rg").textContent = "—";
    $("#m-fill").style.width = "0%"; why.innerHTML = `<li>${esc(a && a.reason ? a.reason : "Reuniendo datos del mercado…")}</li>`;
  } else {
    const sc = (x) => Math.max(0, Math.min(100, ((x - 0.45) / 0.25) * 100));
    $("#m-fill").style.width = sc(a.p_win) + "%";
    const be = $("#m-be"); be.style.left = sc(a.breakeven) + "%"; be.dataset.l = "empate " + pct(a.breakeven, 0);
    $("#s-pw").textContent = pct(a.p_win);
    const ev = $("#s-ev"); ev.textContent = (a.ev >= 0 ? "+" : "") + (a.ev * 100).toFixed(1) + "%"; ev.className = a.ev > 0 ? "win" : "loss";
    $("#s-gr").textContent = a.grade; $("#s-rg").textContent = a.regime;
    const items = a.reasons.map((r) => `<li class="${r.dir}">${esc(r.text)}</li>`);
    items.push(`<li>Validación: acertó ${pct(a.oos_acc, 0)} en ${a.oos_n} casos que no había visto${a.edge_w < 0.2 ? " (poca ventaja real: el modelo pesa poco)" : ""}</li>`);
    why.innerHTML = items.join("");
  }
  $("#s-cd").textContent = S.countdown != null ? `próxima vela ${Math.ceil(S.countdown)}s` : "";
  drawChart(S.bars || []);
}
function drawChart(rows) {
  const cv = $("#chart"), c = cv.getContext("2d"), W = cv.width, H = cv.height;
  c.clearRect(0, 0, W, H);
  if (rows.length < 2) return;
  const hi = Math.max(...rows.map((r) => r[2])), lo = Math.min(...rows.map((r) => r[3])), pad = (hi - lo) * 0.08 || 1e-6;
  const y = (v) => 14 + (H - 28) * (1 - (v - (lo - pad)) / (hi - lo + 2 * pad));
  c.strokeStyle = "#ffffff0d"; c.lineWidth = 1;
  for (let i = 1; i < 4; i++) { const yy = (H / 4) * i; c.beginPath(); c.moveTo(0, yy); c.lineTo(W, yy); c.stroke(); }
  const cw = W / rows.length;
  rows.forEach((r, i) => {
    const x = i * cw + cw / 2, up = r[4] >= r[1];
    c.strokeStyle = c.fillStyle = up ? "#31e5a8" : "#ff5d7a";
    c.lineWidth = Math.max(1, cw * 0.12);
    c.beginPath(); c.moveTo(x, y(r[2])); c.lineTo(x, y(r[3])); c.stroke();
    const t = y(Math.max(r[1], r[4])), b = y(Math.min(r[1], r[4]));
    c.fillRect(x - cw * 0.32, t, cw * 0.64, Math.max(2, b - t));
  });
  const last = rows[rows.length - 1][4];
  c.setLineDash([5, 5]); c.strokeStyle = "#a08bff"; c.lineWidth = 1.2;
  c.beginPath(); c.moveTo(0, y(last)); c.lineTo(W, y(last)); c.stroke(); c.setLineDash([]);
}

/* ---- ranking y actividad ---- */
function drawRank() {
  const el = $("#rank"), list = (S.scanner || []).slice(0, 5);
  if (!list.length) { el.innerHTML = `<div class="mut">${S.connected ? "Escaneando mercados…" : "—"}</div>`; return; }
  el.innerHTML = list.map((r) => `<div class="row mk" data-a="${esc(r.asset)}">
    <div class="a"><b>${esc(r.name)}</b><small>paga ${r.payout}% · ${esc(r.regime || "")}</small></div>
    <span class="chip ${r.direction}">${r.direction === "CALL" ? "SUBE" : r.direction === "PUT" ? "BAJA" : "espera"}</span>
    <span class="num ${r.ev > 0 ? "win" : "mut"}" style="min-width:54px;text-align:right">${r.ev == null ? "—" : (r.ev * 100).toFixed(1) + "%"}</span></div>`).join("");
}
$("#rank").onclick = (e) => { const r = e.target.closest(".row"); if (r) selectAsset(r.dataset.a); };
async function selectAsset(a) {
  const { ok, d } = await api("/api/select", { asset: a });
  if (!ok) return toast(d.error || "No se pudo elegir", true);
  S.selected = a; toast("Mirando " + a);
}
function drawFeed() {
  const ev = (S.events || []).slice(0, 8), t = (x) => new Date(x * 1000).toLocaleTimeString("es", { hour12: false });
  $("#feed").innerHTML = ev.length ? ev.map((e) => `<div class="row"><div class="a"><b class="${e.lvl === "win" ? "win" : e.lvl === "loss" || e.lvl === "error" ? "loss" : ""}" style="white-space:normal">${esc(e.msg)}</b><small>${t(e.t)}</small></div></div>`).join("")
    : `<div class="mut">Aquí verás cada entrada y su resultado.</div>`;
}

/* ---------------------------------------------------------------- controles */
async function cfg(patch) {
  const { ok, d } = await api("/api/config", patch);
  if (ok && S) Object.assign(S.settings, d.settings);
  return ok;
}
$$("#mode button").forEach((b) => (b.onclick = async () => { await cfg({ mode: b.dataset.v }); S.settings.mode = b.dataset.v; render(); }));
$("#b-start").onclick = async () => {
  const run = S.trader.running;
  const { ok, d } = await api(run ? "/api/trader/stop" : "/api/trader/start", {});
  if (!ok) toast(d.message || d.error || "No pude iniciar", true);
};
$$("#ctrl-man .btn").forEach((b) => (b.onclick = async () => {
  b.disabled = true;
  const { ok, d } = await api("/api/trade", { direction: b.dataset.d });
  if (!ok) toast(d.message || "No se pudo operar", true);
}));
$$("#nav button").forEach((b) => (b.onclick = () => openTab(b.dataset.t)));
function openTab(t) {
  curTab = t;
  $$("#nav button").forEach((x) => x.classList.toggle("on", x.dataset.t === t));
  $$(".tab").forEach((x) => x.classList.toggle("on", x.id === "t-" + t));
  clearInterval(mkTimer);
  if (t === "mk") { loadMarkets(); mkTimer = setInterval(loadMarkets, 8000); }
  if (t === "set") syncSettings(true);
  if (t === "hist") drawHist();
  window.scrollTo({ top: 0 });
}

/* ---------------------------------------------------------------- mercados */
const CATS = [["all", "Todos"], ["otc", "OTC"], ["forex", "Forex"], ["crypto", "Cripto"], ["stocks", "Acciones"], ["commodities", "Materias"], ["other", "Otros"]];
function mkMode() { const s = S.settings; return !s.auto_pick ? "single" : s.markets_mode; }
async function loadMarkets() {
  try { const { d } = await api("/api/markets"); if (d.ok) { M = d.markets; if (S) Object.assign(S.settings, d.settings); drawMarkets(); } } catch (e) { /* */ }
}
function drawMarkets() {
  const mode = mkMode(), st = S.settings, wl = new Set(st.watchlist);
  $$("#mk-mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === mode));
  $("#mk-help").innerHTML = mode === "auto"
    ? `El bot escanea los <b>${st.universe}</b> mercados que mejor pagan y entra donde ve más ventaja. Lo cambias en Ajustes.`
    : mode === "custom" ? `El bot solo escanea y opera los mercados que marques. Llevas <b>${wl.size}</b> marcados.`
    : `El bot opera solo el mercado que toques: <b>${esc(S.selected || "ninguno")}</b>.`;
  $("#mk-cats").innerHTML = CATS.map(([k, l]) => `<button class="pill ${mkCat === k ? "on" : ""}" data-c="${k}">${l}</button>`).join("")
    + `<button class="pill ${mkOnlyOpen ? "on" : ""}" data-o="1">Solo abiertos</button>`;
  const q = mkQ.toLowerCase();
  const rows = M.filter((m) => (mkCat === "all" || m.cat === mkCat) && (!mkOnlyOpen || m.open)
    && (!q || m.asset.toLowerCase().includes(q) || m.name.toLowerCase().includes(q))).slice(0, 160);
  $("#mk-list").innerHTML = rows.length ? rows.map((m) => `<div class="row mk ${S.selected === m.asset ? "sel" : ""}" data-a="${esc(m.asset)}">
    ${mode === "custom" ? `<div class="chk ${wl.has(m.asset) ? "on" : ""}" data-chk="1"><svg><use href="#i-ok"/></svg></div>` : ""}
    <span class="dot ${m.open ? "o" : ""}"></span>
    <div class="a"><b>${esc(m.name)}</b><small>paga ${m.payout}%${m.open ? "" : " · cerrado"}</small></div>
    ${m.dir ? `<span class="chip ${m.dir}">${m.dir === "CALL" ? "SUBE" : m.dir === "PUT" ? "BAJA" : "espera"}</span>` : ""}</div>`).join("")
    : `<div class="mut">${M.length ? "Nada con ese filtro." : "Cargando mercados…"}</div>`;
}
$("#mk-cats").onclick = (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.o) mkOnlyOpen = !mkOnlyOpen; else mkCat = b.dataset.c;
  drawMarkets();
};
$("#mk-q").oninput = (e) => { mkQ = e.target.value.trim(); drawMarkets(); };
$("#mk-mode").onclick = async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  const v = b.dataset.v;
  const patch = v === "single" ? { auto_pick: false } : { auto_pick: true, markets_mode: v };
  await cfg(patch); Object.assign(S.settings, patch);
  if (v === "custom" && !S.settings.watchlist.length) toast("Marca los mercados donde quieres que opere");
  drawMarkets();
};
$("#mk-list").onclick = async (e) => {
  const row = e.target.closest(".row"); if (!row) return;
  const a = row.dataset.a, mode = mkMode();
  if (e.target.closest("[data-chk]")) {
    const wl = new Set(S.settings.watchlist); wl.has(a) ? wl.delete(a) : wl.add(a);
    S.settings.watchlist = [...wl]; drawMarkets(); await cfg({ watchlist: [...wl] });
  } else { await selectAsset(a); drawMarkets(); }
};

/* ---------------------------------------------------------------- ajustes */
const NUM = { "f-stake": "stake", "f-loss": "session_loss_limit", "f-tp": "session_profit_target", "f-ops": "ops_per_round",
  "f-ml": "max_losses", "f-rd": "restart_delay", "f-pay": "min_payout", "f-cd": "cooldown", "f-uni": "universe" };
$("#exps").innerHTML = EXP.map((s) => `<button data-s="${s}">${expLabel(s)}<small>${s < 60 ? "blitz" : "turbo"}</small></button>`).join("");
$("#exps").onclick = async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  S.settings.expiry = +b.dataset.s; await cfg({ expiry: +b.dataset.s }); syncSettings(true);
};
Object.entries(NUM).forEach(([id, key]) => {
  $("#" + id).onchange = async (e) => {
    let v = parseFloat(e.target.value);
    if (isNaN(v)) return syncSettings(true);
    if (key === "stake" && S.account === "real") v = Math.min(v, S.flags.max_real_stake);
    await cfg({ [key]: v }); syncSettings(true);
  };
});
$("#f-ac").onclick = async () => { await cfg({ auto_continue: !S.settings.auto_continue }); syncSettings(true); };
$("#f-otc").onclick = async () => { await cfg({ include_otc: !S.settings.include_otc }); syncSettings(true); };
$("#f-edge").onclick = async (e) => { const b = e.target.closest("button"); if (!b) return; await cfg({ min_edge: +b.dataset.v }); syncSettings(true); };
function syncSettings(force) {
  const st = S.settings;
  $$("#exps button").forEach((b) => b.classList.toggle("on", +b.dataset.s === st.expiry));
  $("#exp-note").textContent = st.expiry < 60
    ? "Blitz: ultrarrápidas. Pagan menos y el ruido pesa más; aquí es más difícil ganar de forma constante."
    : "Turbo: entre 1 y 5 minutos. Dan más tiempo a que el análisis se cumpla.";
  Object.entries(NUM).forEach(([id, key]) => { const el = $("#" + id); if (force || document.activeElement !== el) el.value = st[key]; });
  $("#f-ac").classList.toggle("on", st.auto_continue); $("#f-otc").classList.toggle("on", st.include_otc);
  const edge = [0.05, 0.03, 0.01].reduce((a, b) => (Math.abs(b - st.min_edge) < Math.abs(a - st.min_edge) ? b : a));
  $$("#f-edge button").forEach((b) => b.classList.toggle("on", +b.dataset.v === edge));
  const real = S.account === "real" && S.source === "exnova";
  $("#st-max").textContent = real ? `Máximo en cuenta real: ${S.flags.max_real_stake}` : "Mínimo 1";
  $("#ac-t").textContent = (S.source === "sim" ? "Modo prueba" : real ? "Cuenta REAL" : "Cuenta DEMO") + (S.source === "exnova" ? " · Exnova" : "");
  $("#ac-s").textContent = S.source === "exnova" ? (S.flags.email_hint || "") : "Saldo ficticio, sin broker";
}

/* ---------------------------------------------------------------- historial */
function drawHist() {
  const tr = S.trader, s = tr.session, p = $("#h-p");
  $("#h-w").textContent = s.wins; $("#h-l").textContent = s.losses;
  $("#h-r").textContent = s.winrate == null ? "—" : pct(s.winrate, 0);
  p.textContent = money(s.pnl); p.className = s.pnl > 0 ? "win" : s.pnl < 0 ? "loss" : "";
  const why = { complete: "completa", losses: "cortada por pérdidas" };
  $("#h-rounds").innerHTML = tr.rounds.length ? tr.rounds.map((r) => `<div class="row"><div class="a"><b>Ronda ${r.no}</b><small>${r.wins}G · ${r.losses}P · ${why[r.why] || r.why}</small></div><b class="num ${r.pnl >= 0 ? "win" : "loss"}">${money(r.pnl)}</b></div>`).join("")
    : `<div class="mut">Aún no hay rondas terminadas.</div>`;
  const t = (x) => new Date(x * 1000).toLocaleTimeString("es", { hour12: false });
  $("#h-list").innerHTML = tr.history.length ? tr.history.map((h) => `<div class="row"><span class="chip ${h.tie ? "" : h.win ? "win" : "loss"}">${h.tie ? "EMPATE" : h.win ? "GANÓ" : "PERDIÓ"}</span>
    <div class="a"><b>${esc(h.asset)} ${h.dir === "CALL" ? "▲" : "▼"}</b><small>${t(h.t)} · $${h.stake}${h.exp ? " · " + expLabel(h.exp) : ""}${h.manual ? " · manual" : ""} · <span class="${h.demo ? "" : "gold"}">${h.demo ? "demo" : "REAL"}</span></small></div>
    <b class="num ${h.profit > 0 ? "win" : h.profit < 0 ? "loss" : "mut"}">${money(h.profit)}</b></div>`).join("") : `<div class="mut">Aún no hay operaciones.</div>`;
  const sh = S.shadow;
  $("#h-shadow").textContent = sh && sh.n ? `Las señales acertaron ${sh.wins} de ${sh.n} (${pct(sh.wins / sh.n, 0)}) sin arriesgar dinero.` : "Aún midiendo… cada señal se comprueba sin arriesgar dinero.";
}

/* ---------------------------------------------------------------- chat */
async function sendChat() {
  const inp = $("#c-in"), msg = inp.value.trim(); if (!msg) return;
  inp.value = ""; addMsg("u", msg);
  const { ok, d } = await api("/api/chat", { message: msg, history: chatHist.slice(-10) });
  const txt = ok ? d.text : d.error || "No pude responder";
  addMsg("a", txt); chatHist.push({ role: "user", content: msg }, { role: "assistant", content: txt });
}
function addMsg(k, t) {
  const el = document.createElement("div"); el.className = "msg " + k; el.textContent = t;
  const c = $("#chat"); c.appendChild(el); c.scrollTop = c.scrollHeight;
}
$("#c-send").onclick = sendChat;
$("#c-in").addEventListener("keydown", (e) => e.key === "Enter" && sendChat());

boot();
