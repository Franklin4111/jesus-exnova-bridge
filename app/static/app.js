/* NEXUS AI · frontend. Motor 3D propio en canvas (sin librerías externas). */
(() => {
'use strict';
const $ = (id) => document.getElementById(id);
const TAU = Math.PI * 2;
const GREEN = [38, 240, 160], RED = [255, 77, 121], BLUE = [90, 170, 255], CYAN = [61, 224, 255];
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, k) => a + (b - a) * k;
const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
const store = { get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
                set(k, v) { try { sessionStorage.setItem(k, v); } catch {} },
                del(k) { try { sessionStorage.removeItem(k); } catch {} } };

let TOKEN = store.get('nx_token');
let S = null;               // último estado del servidor
let es = null;
let acctSource = 'sim', acctMode = 'demo';

/* ------------------------------------------------------------------ red */
async function api(path, method = 'GET', body) {
  const r = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json', ...(TOKEN ? { Authorization: 'Bearer ' + TOKEN } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  let j = {};
  try { j = await r.json(); } catch {}
  if (r.status === 401 && path !== '/api/login') { logout(); }
  return { ok: r.ok && j.ok !== false, status: r.status, ...j };
}

function toast(msg, kind = '') {
  const t = $('toast');
  t.textContent = msg; t.className = 'toast ' + kind; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 3800);
}

/* ------------------------------------------------------------------ formato */
function fmtPrice(p) {
  if (p == null) return '—';
  const d = p >= 1000 ? 2 : p >= 100 ? 3 : p >= 10 ? 4 : 5;
  return p.toFixed(d);
}
const pct = (x, d = 1) => (x == null ? '—' : (x * 100).toFixed(d) + '%');
const money = (x) => (x == null ? '—' : (x < 0 ? '-$' : '$') + Math.abs(x).toFixed(2));
const hms = (t) => new Date(t * 1000).toLocaleTimeString('es', { hour12: false });
const dirColor = (d) => (d === 'CALL' ? GREEN : d === 'PUT' ? RED : BLUE);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ================================================================== MOTOR 3D */
function project(x, y, z, cam, W, H) {
  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
  const x1 = x * cy + z * sy, z1 = -x * sy + z * cy;
  const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
  const y1 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;
  const zz = z2 + cam.dist, s = cam.f / zz;
  return [W / 2 + x1 * s, H / 2 - y1 * s, zz, s];
}

function icosphere(level) {
  const t = (1 + Math.sqrt(5)) / 2;
  const norm = (v) => { const l = Math.hypot(...v); return v.map((a) => a / l); };
  const V = [[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
             [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]].map(norm);
  let F = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
           [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]];
  for (let l = 0; l < level; l++) {
    const cache = new Map(), nf = [];
    const mid = (a, b) => {
      const k = a < b ? a + '_' + b : b + '_' + a;
      if (!cache.has(k)) { V.push(norm(V[a].map((v, i) => (v + V[b][i]) / 2))); cache.set(k, V.length - 1); }
      return cache.get(k);
    };
    for (const [a, b, c] of F) { const ab = mid(a, b), bc = mid(b, c), ca = mid(c, a); nf.push([a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]); }
    F = nf;
  }
  const E = new Set();
  for (const [a, b, c] of F) for (const [p, q] of [[a, b], [b, c], [c, a]]) E.add(p < q ? p + ',' + q : q + ',' + p);
  return { V, E: [...E].map((k) => k.split(',').map(Number)) };
}

function fitCanvas(cv, ctx) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const r = cv.getBoundingClientRect();
  const W = Math.max(1, r.width), H = Math.max(1, r.height);
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [W, H];
}

/* ---------------------------------------------------------------- orbe IA */
const Core = (() => {
  const cv = $('core'), ctx = cv.getContext('2d');
  const o2 = icosphere(2), o1 = icosphere(1);
  const stars = Array.from({ length: 110 }, () => {
    const u = Math.random() * 2 - 1, a = Math.random() * TAU, r = Math.sqrt(1 - u * u), k = 2.4 + Math.random() * 2.6;
    return [r * Math.cos(a) * k, u * k, r * Math.sin(a) * k, Math.random()];
  });
  const ring = (n, rad) => Array.from({ length: n }, (_, i) => ({ a: (i / n) * TAU, r: rad + (Math.random() - .5) * .12, s: Math.random() }));
  const ringA = ring(80, 1.55), ringB = ring(60, 1.85);
  const spokes = Array.from({ length: 34 }, () => { const u = Math.random() * 2 - 1, a = Math.random() * TAU, r = Math.sqrt(1 - u * u); return [r * Math.cos(a), u, r * Math.sin(a), Math.random()]; });
  const waves = []; let lastDir = null;
  const cur = { c: BLUE.slice(), energy: .35, bias: 0 };
  const cam = { yaw: 0, pitch: .25, dist: 3.6, f: 400 };
  let dragYaw = 0, lastDrag = 0;

  function targets() {
    const a = S && S.analysis && S.analysis.ok ? S.analysis : null;
    if (!S || !S.connected) return { c: [120, 130, 170], energy: .18, bias: 0 };
    if (!a) return { c: BLUE, energy: .45, bias: 0 };
    const lean = Math.abs(a.p_up - .5) * 2;
    return { c: dirColor(a.direction), energy: .35 + lean * 1.6 + (a.direction === 'WAIT' ? 0 : .25), bias: (a.p_up - .5) * 2 };
  }

  function frame(t) {
    const [W, H] = fitCanvas(cv, ctx);
    const T = targets();
    const dirNow = S && S.analysis && S.analysis.ok ? S.analysis.direction : null;
    if (dirNow && lastDir !== null && dirNow !== lastDir) waves.push(t);
    lastDir = dirNow;
    for (let i = 0; i < 3; i++) cur.c[i] = lerp(cur.c[i], T.c[i], .06);
    cur.energy = lerp(cur.energy, T.energy, .05); cur.bias = lerp(cur.bias, T.bias, .05);
    cam.f = Math.min(W, H) * 1.18;
    const sway = performance.now() - lastDrag > 4000 ? Math.sin(t * .25) * .25 : 0;
    cam.yaw = t * .22 + dragYaw + sway;
    const cx = W / 2, cy = H * .47;
    ctx.clearRect(0, 0, W, H);

    // halo
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, Math.min(W, H) * .62);
    g.addColorStop(0, rgba(cur.c, .22 + cur.energy * .08)); g.addColorStop(.55, rgba(cur.c, .06)); g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    const g2 = ctx.createRadialGradient(cx, cy, 0, cx, cy, Math.min(W, H) * .3);
    g2.addColorStop(0, rgba(cur.c, .18 + .12 * Math.sin(t * 2.4) * cur.energy)); g2.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g2; ctx.fillRect(0, 0, W, H);

    const P = (x, y, z) => { const p = project(x, y, z, cam, W, H); p[1] += (cy - H / 2); return p; };
    ctx.globalCompositeOperation = 'lighter';

    // estrellas
    for (const s of stars) {
      const p = P(s[0], s[1], s[2]); if (p[2] < .6) continue;
      const a = .15 + .35 * (.5 + .5 * Math.sin(t * 1.5 + s[3] * 20));
      ctx.fillStyle = rgba([200, 215, 255], a * clamp(1.6 - p[2] / 7, .1, 1));
      ctx.fillRect(p[0], p[1], 1.4 + s[3], 1.4 + s[3]);
    }

    // malla de la esfera, desplazada por "energía"
    const draw = (ico, radius, amp, speed, rot, widthPx, aMul) => {
      const pv = ico.V.map((v) => {
        const n = (Math.sin(v[0] * 3.1 + t * speed) + Math.sin(v[1] * 3.7 + t * speed * 1.2) + Math.sin(v[2] * 4.3 + t * speed * .8)) / 3;
        const r = radius * (1 + amp * n + cur.bias * .12 * v[1]);
        const c = Math.cos(rot), s = Math.sin(rot);
        return P((v[0] * c - v[2] * s) * r, v[1] * r, (v[0] * s + v[2] * c) * r);
      });
      const bins = [[], [], [], []];
      for (const [a, b] of ico.E) {
        const za = pv[a][2], zb = pv[b][2];
        const tt = clamp(((za + zb) / 2 - (cam.dist - radius * 1.4)) / (radius * 2.8), 0, .999);
        bins[(tt * 4) | 0].push(a, b);
      }
      ctx.lineWidth = widthPx;
      for (let k = 0; k < 4; k++) {
        ctx.strokeStyle = rgba(cur.c, (.85 - k * .2) * aMul); ctx.beginPath();
        const arr = bins[k];
        for (let i = 0; i < arr.length; i += 2) { const A = pv[arr[i]], B = pv[arr[i + 1]]; ctx.moveTo(A[0], A[1]); ctx.lineTo(B[0], B[1]); }
        ctx.stroke();
      }
      return pv;
    };
    const amp = .035 + cur.energy * .09, spd = 1.1 + cur.energy * 1.6;
    const pv = draw(o2, 1, amp, spd, 0, 1, 1);
    draw(o1, .52, amp * 1.4, spd * 1.3, -t * .7, 1.2, .9);
    // nodos
    ctx.fillStyle = rgba(cur.c, .9);
    for (let i = 0; i < pv.length; i += 4) { const p = pv[i]; if (p[2] < cam.dist + .2) ctx.fillRect(p[0] - 1.2, p[1] - 1.2, 2.4, 2.4); }

    // anillos orbitales
    const orbit = (arr, tilt, sp) => {
      for (const q of arr) {
        const a = q.a + t * sp * (.6 + q.s * .8);
        const x = Math.cos(a) * q.r, z = Math.sin(a) * q.r;
        const y = z * Math.sin(tilt), z2 = z * Math.cos(tilt);
        const p = P(x, y, z2);
        ctx.fillStyle = rgba(q.s > .85 ? [255, 255, 255] : cur.c, .55 * clamp(1.5 - p[2] / 5, .15, 1));
        const s = (1 + q.s * 1.8) * (cam.f / p[2]) * .006 * 60 / 60 * 1.2;
        ctx.beginPath(); ctx.arc(p[0], p[1], clamp(s, .6, 3), 0, TAU); ctx.fill();
      }
    };
    orbit(ringA, .5, .55 + cur.energy * .5); orbit(ringB, -.9, -.35 - cur.energy * .35);

    // suelo holográfico
    ctx.lineWidth = 1;
    for (let k = 1; k <= 5; k++) {
      ctx.strokeStyle = rgba(cur.c, .10 + (k % 2) * .05); ctx.beginPath();
      for (let i = 0; i <= 64; i++) { const a = (i / 64) * TAU, p = P(Math.cos(a) * k * .55, -1.45, Math.sin(a) * k * .55); i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]); }
      ctx.stroke();
    }
    ctx.strokeStyle = rgba(cur.c, .09); ctx.beginPath();
    for (let i = 0; i < 16; i++) { const a = (i / 16) * TAU + t * .1, p = P(Math.cos(a) * .55, -1.45, Math.sin(a) * .55), q = P(Math.cos(a) * 2.75, -1.45, Math.sin(a) * 2.75); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); }
    ctx.stroke();
    // rayos de energía
    for (const sp of spokes) {
      const len = .18 + .55 * cur.energy * (.5 + .5 * Math.sin(t * 2.2 + sp[3] * 30)), r0 = 1.2, r1 = 1.2 + len;
      const a = P(sp[0] * r0, sp[1] * r0, sp[2] * r0), b = P(sp[0] * r1, sp[1] * r1, sp[2] * r1);
      ctx.strokeStyle = rgba(cur.c, .22 + .4 * cur.energy * sp[3]); ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    }
    // ondas de choque cuando cambia la señal
    for (let w = waves.length - 1; w >= 0; w--) {
      const age = t - waves[w]; if (age > 1.8) { waves.splice(w, 1); continue; }
      const rr = 1.1 + age * 1.7;
      ctx.strokeStyle = rgba([255, 255, 255], (1 - age / 1.8) * .75); ctx.lineWidth = 2.2; ctx.beginPath();
      for (let i = 0; i <= 64; i++) { const a = (i / 64) * TAU, p = P(Math.cos(a) * rr, 0, Math.sin(a) * rr); i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]); }
      ctx.stroke(); ctx.lineWidth = 1;
    }
    // barrido de escáner
    const sy = Math.sin(t * .8) * .92, sr = Math.sqrt(1 - sy * sy) * 1.13;
    ctx.strokeStyle = rgba([255, 255, 255], .5); ctx.lineWidth = 1.4; ctx.beginPath();
    for (let i = 0; i <= 56; i++) { const a = (i / 56) * TAU, p = P(Math.cos(a) * sr, sy, Math.sin(a) * sr); i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]); }
    ctx.stroke();
    ctx.globalCompositeOperation = 'source-over';
  }

  // arrastrar para girar
  let down = false, lx = 0;
  cv.parentElement.addEventListener('pointerdown', (e) => { if (e.target.closest('button')) return; down = true; lx = e.clientX; });
  window.addEventListener('pointermove', (e) => { if (!down) return; dragYaw += (e.clientX - lx) * .008; lx = e.clientX; lastDrag = performance.now(); });
  window.addEventListener('pointerup', () => (down = false));
  return { frame, el: cv };
})();

/* ---------------------------------------------------------------- mercado 3D */
const Mkt = (() => {
  const cv = $('market'), ctx = cv.getContext('2d');
  const cam = { yaw: .55, pitch: .42, dist: 10.5, f: 500 };
  let userYaw = 0, userPitch = 0, lastDrag = 0, down = false, lx = 0, ly = 0;

  const FACES = [[0, 1, 2, 3, .82], [4, 5, 6, 7, .5], [0, 3, 7, 4, .56], [1, 2, 6, 5, .66], [3, 2, 6, 7, 1], [0, 1, 5, 4, .35]];

  function frame(t) {
    const [W, H] = fitCanvas(cv, ctx);
    cam.f = Math.min(W * .98, H * 1.55);
    const idle = performance.now() - lastDrag > 5000;
    cam.yaw = .55 + userYaw + (idle ? Math.sin(t * .22) * .22 : 0);
    cam.pitch = clamp(.42 + userPitch, .12, 1.0);
    ctx.clearRect(0, 0, W, H);
    const bars = S && S.bars;
    if (!bars || bars.length < 3) {
      ctx.fillStyle = 'rgba(180,195,240,.7)'; ctx.font = '14px system-ui'; ctx.textAlign = 'center';
      ctx.fillText(S && S.connected ? 'Reuniendo velas…' : 'Conecta una cuenta para ver el mercado en 3D', W / 2, H / 2);
      return;
    }
    const n = bars.length;
    let lo = Infinity, hi = -Infinity;
    for (const b of bars) { lo = Math.min(lo, b[3]); hi = Math.max(hi, b[2]); }
    const a = S.analysis && S.analysis.ok ? S.analysis : null;
    const last = bars[n - 1][4];
    // espacio extra a la derecha para el cono de pronóstico
    const pad = (hi - lo) * .25 || last * 1e-4;
    lo -= pad * .4; hi += pad * .4;
    const rng = hi - lo || 1e-9, mid = (hi + lo) / 2;
    const Y = (p) => ((p - mid) / rng) * 4.7;
    const sp = .21, X = (i) => (i - (n - 1) / 2) * sp - 1.0;
    const P = (x, y, z) => project(x, y, z, cam, W, H);
    const floorY = -2.5;

    // rejilla del suelo
    ctx.lineWidth = 1;
    for (let i = -8; i <= 8; i++) {
      const alpha = .16 - Math.abs(i) * .008;
      ctx.strokeStyle = rgba(CYAN, Math.max(.03, alpha));
      let p = P(i * .9, floorY, -3), q = P(i * .9, floorY, 3); ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke();
      p = P(-7.2, floorY, i * .38); q = P(7.2, floorY, i * .38); ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke();
    }
    // líneas de precio en pared trasera
    ctx.strokeStyle = 'rgba(140,165,255,.10)';
    for (let k = 0; k <= 4; k++) {
      const y = -1.7 + k * .85; const p = P(-7, y, 1.6), q = P(7, y, 1.6); ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke();
    }

    // plano de barrido neón
    {
      const sx = -6 + ((t * .9) % 1) * 12, pa = P(sx, floorY, 0), pb = P(sx, 1.9, 0), g = ctx.createLinearGradient(pa[0], pa[1], pb[0], pb[1]);
      g.addColorStop(0, rgba(CYAN, .0)); g.addColorStop(.5, rgba(CYAN, .22)); g.addColorStop(1, rgba(CYAN, 0));
      ctx.strokeStyle = g; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(pa[0], pa[1]); ctx.lineTo(pb[0], pb[1]); ctx.stroke(); ctx.lineWidth = 1;
    }
    // velas (de lejos a cerca)
    const items = bars.map((b, i) => {
      const x = X(i), up = b[4] >= b[1];
      const y0 = Y(Math.min(b[1], b[4])), y1 = Math.max(Y(Math.max(b[1], b[4])), y0 + .035);
      const w = sp * .36, d = sp * .36;
      const c = P(x, (y0 + y1) / 2, 0);
      return { i, b, x, up, y0, y1, w, d, z: c[2] };
    }).sort((p, q) => q.z - p.z);

    for (const it of items) {
      const col = it.up ? GREEN : RED, live = it.i === n - 1;
      const { x, w, d, y0, y1 } = it;
      // mecha
      const wa = P(x, Y(it.b[3]), 0), wb = P(x, Y(it.b[2]), 0);
      ctx.strokeStyle = rgba(col, .75); ctx.lineWidth = 1.2; ctx.beginPath(); ctx.moveTo(wa[0], wa[1]); ctx.lineTo(wb[0], wb[1]); ctx.stroke();
      // sombra en el suelo
      const sa = P(x - w / 2, floorY, -d / 2), sb = P(x + w / 2, floorY, d / 2);
      ctx.fillStyle = rgba(col, .07); ctx.fillRect(Math.min(sa[0], sb[0]), Math.min(sa[1], sb[1]), Math.abs(sb[0] - sa[0]) + 1, Math.abs(sb[1] - sa[1]) + 1);
      const v = [[x - w / 2, y0, -d / 2], [x + w / 2, y0, -d / 2], [x + w / 2, y1, -d / 2], [x - w / 2, y1, -d / 2],
                 [x - w / 2, y0, d / 2], [x + w / 2, y0, d / 2], [x + w / 2, y1, d / 2], [x - w / 2, y1, d / 2]].map((q) => P(q[0], q[1], q[2]));
      const fog = clamp(1.3 - (it.z - 8) / 9, .5, 1);
      const faces = FACES.map((f) => ({ f, z: (v[f[0]][2] + v[f[1]][2] + v[f[2]][2] + v[f[3]][2]) / 4 })).sort((p, q) => q.z - p.z);
      for (const { f } of faces) {
        ctx.beginPath(); ctx.moveTo(v[f[0]][0], v[f[0]][1]);
        for (let k = 1; k < 4; k++) ctx.lineTo(v[f[k]][0], v[f[k]][1]);
        ctx.closePath();
        const sh = f[4] * (live ? 1.15 : 1);
        ctx.fillStyle = rgba([col[0] * sh, col[1] * sh, col[2] * sh], (live ? .98 : .88) * fog); ctx.fill();
        if (live) { ctx.save(); ctx.shadowColor = rgba(col, .9); ctx.shadowBlur = 14; ctx.strokeStyle = rgba(col, .9); ctx.lineWidth = 1.2; ctx.stroke(); ctx.restore(); }
        ctx.strokeStyle = rgba(col, .35); ctx.lineWidth = .6; ctx.stroke();
      }
    }

    // cinta de cierres (en frente)
    ctx.beginPath(); ctx.lineWidth = 1.2; ctx.strokeStyle = rgba(CYAN, .16);
    bars.forEach((b, i) => { const p = P(X(i), floorY - (Y(b[4]) - floorY) * .35, -.55); i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]); });
    ctx.stroke();   // reflejo en el suelo
    ctx.save(); ctx.shadowColor = rgba(CYAN, .9); ctx.shadowBlur = 12; ctx.beginPath(); ctx.lineWidth = 2.2; ctx.strokeStyle = rgba(CYAN, .85);
    bars.forEach((b, i) => { const p = P(X(i), Y(b[4]), -.55); i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]); });
    ctx.stroke(); ctx.restore();

    // línea de precio actual
    const pa = P(X(n - 1), Y(last), 0), pb = P(X(n - 1) + 4.2, Y(last), 0);
    ctx.setLineDash([4, 5]); ctx.strokeStyle = 'rgba(255,255,255,.5)'; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(pa[0], pa[1]); ctx.lineTo(pb[0], pb[1]); ctx.stroke(); ctx.setLineDash([]);

    // cono de pronóstico IA
    if (a) {
      const col = dirColor(a.direction), x0 = X(n - 1) + .25, len = 3.6;
      const dy = (a.p_up - .5) * 2 * 2.6;
      const y0 = Y(last);
      const tip = [x0 + len, y0 + dy], spr = .15 + (1 - Math.abs(a.p_up - .5) * 2) * .65;
      const A = P(x0, y0, 0), B = P(tip[0], tip[1] + spr, 0), C = P(tip[0], tip[1] - spr, 0), D = P(tip[0], tip[1], 0);
      const grad = ctx.createLinearGradient(A[0], A[1], D[0], D[1]);
      grad.addColorStop(0, rgba(col, .05)); grad.addColorStop(1, rgba(col, .38));
      ctx.fillStyle = grad; ctx.beginPath(); ctx.moveTo(A[0], A[1]); ctx.lineTo(B[0], B[1]); ctx.lineTo(C[0], C[1]); ctx.closePath(); ctx.fill();
      ctx.strokeStyle = rgba(col, .9); ctx.lineWidth = 2; ctx.setLineDash([7, 6]); ctx.lineDashOffset = -t * 22;
      ctx.beginPath(); ctx.moveTo(A[0], A[1]); ctx.lineTo(D[0], D[1]); ctx.stroke(); ctx.setLineDash([]);
      ctx.fillStyle = rgba(col, 1); ctx.beginPath(); ctx.arc(D[0], D[1], 4 + Math.sin(t * 4) * 1.2, 0, TAU); ctx.fill();
      ctx.fillStyle = '#fff'; ctx.font = '700 12px system-ui'; ctx.textAlign = 'left';
      ctx.fillText(`${a.direction === 'WAIT' ? 'ESPERAR' : a.direction} ${(a.p_win * 100).toFixed(1)}%`, D[0] + 9, D[1] + 4);
    }
    $('mk-hi').textContent = fmtPrice(hi); $('mk-lo').textContent = fmtPrice(lo);
  }

  const st = (e) => { down = true; lx = e.clientX; ly = e.clientY; cv.setPointerCapture && cv.setPointerCapture(e.pointerId); };
  cv.addEventListener('pointerdown', st);
  cv.addEventListener('pointermove', (e) => {
    if (!down) return;
    userYaw += (e.clientX - lx) * .008; userPitch += (e.clientY - ly) * .004; lx = e.clientX; ly = e.clientY; lastDrag = performance.now();
  });
  const up = () => (down = false);
  cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', up);
  return { frame, el: cv };
})();

/* ---------------------------------------------------------------- fondo del login */
const Bg = (() => {
  const cv = $('bg'), ctx = cv.getContext('2d');
  const pts = Array.from({ length: 140 }, () => ({ x: (Math.random() - .5) * 10, y: (Math.random() - .5) * 10, z: Math.random() * 6 }));
  function frame(t) {
    const [W, H] = fitCanvas(cv, ctx);
    ctx.clearRect(0, 0, W, H); ctx.globalCompositeOperation = 'lighter';
    for (const p of pts) {
      p.z -= .012; if (p.z < .3) p.z = 6;
      const s = Math.min(W, H) * .9 / p.z, x = W / 2 + p.x * s * .3, y = H / 2 + p.y * s * .3;
      ctx.fillStyle = `rgba(110,170,255,${clamp(1.2 - p.z / 6, .05, .8)})`; ctx.fillRect(x, y, 1.6, 1.6);
    }
    ctx.globalCompositeOperation = 'source-over';
  }
  return { frame, el: cv };
})();

/* ---------------------------------------------------------------- bucle de render */
function loop(ms) {
  const t = ms / 1000;
  if (!document.hidden) {
    for (const s of [Core, Mkt, Bg]) {
      if (s.el.offsetParent !== null) { try { s.frame(t); } catch (e) { console.error(e); } }
    }
  }
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);

/* ================================================================== UI */
const cache = {};
function setHtml(el, html) { if (cache[el.id] !== html) { cache[el.id] = html; el.innerHTML = html; } }

function scanRows(list, sel) {
  if (!list.length) return '<div class="empty">El escáner está reuniendo datos…</div>';
  return list.map((r) => {
    const p = r.p_up == null ? .5 : r.p_up;
    return `<button class="srow ${r.asset === sel ? 'sel' : ''}" data-asset="${esc(r.asset)}" type="button">
      <span class="n">${esc(r.name)}<small>${r.payout}%</small>${r.go ? '<i class="go" title="luz verde"></i>' : ''}</span>
      <span class="badge ${r.direction}">${r.direction === 'CALL' ? '▲ CALL' : r.direction === 'PUT' ? '▼ PUT' : 'ESPERAR'}</span>
      <span class="bar"><i style="left:${(p * 100).toFixed(1)}%"></i></span>
      <span class="ex"><span>${r.ok ? 'Sube ' + pct(p, 0) : 'analizando…'} · ${r.regime || ''}</span><span>${r.ev != null ? 'EV ' + (r.ev * 100 >= 0 ? '+' : '') + (r.ev * 100).toFixed(1) + '%' : ''} ${r.grade ? '· ' + r.grade : ''}</span></span>
    </button>`;
  }).join('');
}

function render(s) {
  S = s;
  const a = s.analysis, ok = a && a.ok, set = s.settings, tr = s.trader;

  // cabecera
  const pc = $('pill-conn');
  pc.textContent = s.connected ? 'en vivo' : s.connecting ? 'conectando' : 'sin conexión';
  pc.className = 'pill ' + (s.connected ? 'on' : 'off');
  const ps = $('pill-src');
  if (!s.connected) { ps.textContent = '—'; ps.className = 'pill'; }
  else if (s.source === 'sim') { ps.textContent = 'SIM'; ps.className = 'pill sim'; }
  else { ps.textContent = s.account === 'real' ? 'REAL' : 'DEMO'; ps.className = 'pill ' + s.account; }
  $('real-banner').hidden = !(s.connected && s.source === 'pocket' && s.account === 'real');
  $('bal').textContent = money(s.balance);

  // héroe
  $('asset-btn').textContent = s.selected ? (s.scanner.find((x) => x.asset === s.selected)?.name || s.selected) + ' ▾' : 'Elegir activo ▾';
  $('price').textContent = fmtPrice(s.price);
  const lab = $('sig-label'), pr = $('sig-prob'), sub = $('sig-sub');
  if (!s.connected) {
    lab.textContent = 'CONECTA UNA CUENTA'; lab.style.color = ''; pr.textContent = '—';
    sub.textContent = 'Ve a la pestaña Cuenta y pulsa Conectar (el simulador sirve para probar).';
  } else if (!ok) {
    lab.textContent = 'ANALIZANDO…'; lab.style.color = rgba(BLUE, 1); pr.textContent = '—';
    sub.textContent = a && a.reason ? a.reason : 'Reuniendo datos del mercado';
  } else {
    const d = a.direction, c = dirColor(d);
    lab.textContent = d === 'CALL' ? '▲ SUBE' : d === 'PUT' ? '▼ BAJA' : 'ESPERAR';
    lab.style.color = rgba(c, 1); pr.style.color = rgba(c, 1);
    pr.textContent = (Math.max(a.p_up, 1 - a.p_up) * 100).toFixed(1) + '%';
    sub.textContent = d === 'WAIT'
      ? `Sin ventaja suficiente (hace falta > ${((a.breakeven + .005) * 100).toFixed(1)}% por el payout)`
      : `probabilidad de ganar · equilibrio ${(a.breakeven * 100).toFixed(1)}% · grado ${a.grade}`;
  }
  // semáforo: ¿conviene operar ahora?
  const gt = $('gate');
  if (s.connected && ok && a.gate) {
    gt.hidden = false;
    gt.className = 'gate ' + (a.gate.go ? 'go' : 'no');
    gt.textContent = a.gate.go ? '🟢 LUZ VERDE · se puede operar' : '⛔ NO OPERAR · ' + (a.gate.why[0] || 'esperando mejor momento');
  } else gt.hidden = true;
  // anillo de cuenta atrás
  if (s.countdown != null && s.bar) {
    $('ring-fg').style.strokeDashoffset = (97.4 * (1 - clamp(s.countdown / s.bar, 0, 1))).toFixed(1);
    $('ring-t').textContent = Math.ceil(s.countdown);
  }

  // tarjeta de señal
  const pu = ok ? a.p_up : .5;
  $('pb-down').style.width = ((1 - pu) * 100) + '%'; $('pb-up').style.width = (pu * 100) + '%'; $('pb-mark').style.left = ((1 - pu) * 100) + '%';
  $('pd-v').textContent = ok ? pct(1 - pu) : '—'; $('pu-v').textContent = ok ? pct(pu) : '—';
  $('m-pwin').textContent = ok ? pct(a.p_win) : '—';
  $('m-be').textContent = ok ? pct(a.breakeven) : '—';
  const ev = $('m-ev'); ev.textContent = ok ? (a.ev >= 0 ? '+' : '') + (a.ev * 100).toFixed(1) + '%' : '—'; ev.className = ok ? (a.ev > 0 ? 'green' : 'red') : '';
  $('m-grade').textContent = ok ? a.grade : '—';
  $('m-regime').textContent = ok ? a.regime : '—';
  $('m-payout').textContent = ok ? Math.round(a.payout * 100) + '%' : '—';
  const hn = $('honesty');
  if (ok) {
    let txt, good = false;
    if (a.oos_z >= 2) { txt = `Validación: acertó ${pct(a.oos_acc)} en ${a.oos_n} casos que NO había visto (z=${a.oos_z}). Hay respaldo estadístico, aunque el pasado no garantiza nada.`; good = true; }
    else if (a.oos_z >= 1) txt = `Validación floja: ${pct(a.oos_acc)} de acierto fuera de muestra (z=${a.oos_z}). Úsalo con cautela.`;
    else txt = `⚠ Aquí el modelo NO supera al azar (${pct(a.oos_acc)} fuera de muestra, z=${a.oos_z}). La señal es solo referencia.`;
    if (s.shadow && s.shadow.n >= 8) txt += ` · Marcador en vivo de señales: ${s.shadow.wins}/${s.shadow.n} (${pct(s.shadow.wins / s.shadow.n, 0)}).`;
    hn.textContent = txt; hn.className = 'honesty' + (good ? ' good' : '');
  } else hn.textContent = '';
  setHtml($('reasons'), ok ? a.reasons.map((r) => `<span class="${r.dir}">${esc(r.text)}</span>`).join('') : '');
  const busy = !!tr.pending;
  $('btn-call').disabled = !s.connected || busy; $('btn-put').disabled = !s.connected || busy;
  const pd = $('pending');
  if (tr.pending) { pd.hidden = false; pd.textContent = `Operación abierta: ${tr.pending.dir === 'CALL' ? '▲ CALL' : '▼ PUT'} ${tr.pending.asset} · $${tr.pending.stake} · quedan ${Math.ceil(tr.pending.left)}s`; }
  else pd.hidden = true;

  // listas
  setHtml($('scanner'), scanRows(s.scanner, s.selected));
  if (!$('sheet').hidden) renderSheet();
  setHtml($('mk-chips'), s.scanner.slice(0, 6).map((r) => `<button class="chip ${r.asset === s.selected ? 'on' : ''}" data-asset="${esc(r.asset)}" type="button">${esc(r.name)}</button>`).join(''));

  renderAuto(s);
  renderAccount(s);
  $('chat-engine').textContent = s.flags.ai_chat ? 'IA en la nube' : 'analista local';
}

function renderAuto(s) {
  const set = s.settings, tr = s.trader;
  document.querySelectorAll('#seg-mode button').forEach((b) => b.classList.toggle('on', b.dataset.mode === set.mode));
  document.querySelectorAll('#seg-sel button').forEach((b) => b.classList.toggle('on', b.dataset.sel === set.selectivity));
  document.querySelectorAll('#seg-scan button').forEach((b) => b.classList.toggle('on', b.dataset.scan === set.scan_mode));
  $('sel-hint').textContent = { normal: 'Entra con cualquier señal que supere el payout. Más operaciones, más ruido.',
    estricta: 'Pide ≥56% de probabilidad, modelo validado, mercado sin volatilidad extrema y señal estable 2 velas.',
    ultra: 'Pide ≥60%, validación fuerte y señal estable 3 velas. Operará poco; muchas veces no operará nada.' }[set.selectivity] || '';
  $('scan-note').textContent = set.scan_mode === 'mine' ? `escaneando ${s.scanner.length} de tus mercados` : `escaneando ${s.scanner.length} mercados`;
  const pb = $('btn-pilot');
  if (tr.running) { pb.textContent = '■ DETENER PILOTO'; pb.classList.add('run'); pb.disabled = false; }
  else { pb.textContent = set.mode === 'auto' ? '▶ INICIAR PILOTO' : 'Cambia a Automático para el piloto'; pb.classList.remove('run'); pb.disabled = set.mode !== 'auto' || !s.connected; }
  $('pilot-status').textContent = tr.status + (tr.running ? ` · ronda ${tr.round.no}: ${tr.round.done}/${tr.round.ops} ops · ${tr.round.losses}/${tr.round.max_losses} pérdidas` : '');
  const r = tr.round, nd = Math.min(r.ops, 60);
  setHtml($('dots'), r.ops > 60 ? '' : Array.from({ length: nd }, (_, i) => `<i class="${r.marks[i] || ''}"></i>`).join(''));
  $('t-w').textContent = tr.session.wins; $('t-l').textContent = tr.session.losses;
  const pnl = $('t-pnl'); pnl.textContent = (tr.session.pnl >= 0 ? '+' : '') + tr.session.pnl.toFixed(2); pnl.className = tr.session.pnl > 0 ? 'green' : tr.session.pnl < 0 ? 'red' : '';
  $('t-wr').textContent = tr.session.winrate == null ? '—' : pct(tr.session.winrate, 0);
  const a = s.analysis;
  $('shadow-line').textContent = a && a.ok ? `Para empatar en este activo necesitas acertar más de ${pct(a.breakeven)}.` : '';

  // ajustes: no pisar lo que el usuario está editando
  const sync = (id, v) => { const el = $(id); if (document.activeElement !== el) el.value = v; };
  sync('s-stake', set.stake); sync('s-expiry', set.expiry); sync('s-ops', set.ops_per_round); sync('s-maxloss', set.max_losses);
  sync('s-restart', set.restart_delay); sync('s-sessloss', set.session_loss_limit); sync('s-minpayout', set.min_payout); sync('s-cooldown', set.cooldown);
  if (document.activeElement !== $('s-edge')) $('s-edge').value = set.min_edge * 100;
  $('s-edge-v').textContent = (set.min_edge * 100).toFixed(1) + '%';
  $('s-autopick').checked = set.auto_pick; $('s-autocont').checked = set.auto_continue; $('s-otc').checked = set.include_otc;

  setHtml($('history'), tr.history.length ? tr.history.map((h) =>
    `<div class="hrow"><span>${hms(h.t)} · ${h.dir === 'CALL' ? '▲' : '▼'} ${esc(h.asset)}${h.manual ? ' · manual' : ''}</span><b class="${h.tie ? '' : h.profit > 0 ? 'p' : 'n'}">${h.tie ? 'empate' : (h.profit > 0 ? '+' : '') + h.profit.toFixed(2)}</b></div>`).join('')
    : '<div class="empty">Aún no hay operaciones.</div>');
  $('rounds-note').textContent = tr.rounds.length ? 'rondas: ' + tr.rounds.map((x) => `#${x.no} ${x.pnl >= 0 ? '+' : ''}${x.pnl.toFixed(1)}`).join(' · ') : '';
  setHtml($('log'), s.events.length ? s.events.map((e) => `<div class="lrow ${e.lvl}"><span>${esc(e.msg)}</span><time>${hms(e.t)}</time></div>`).join('') : '<div class="empty">Sin eventos.</div>');
}

function renderAccount(s) {
  $('login-saved').textContent = s.flags.login_saved ? '🔐 guardada en memoria (' + (s.flags.login_hint || '') + ')' : '';
  const age = s.flags.ssid_push_age;
  $('push-note').textContent = age == null ? '' : `🔑 SSID automático recibido hace ${age < 90 ? age + ' s' : Math.round(age / 60) + ' min'}`;
  document.querySelectorAll('#seg-source button').forEach((b) => b.classList.toggle('on', b.dataset.src === acctSource));
  document.querySelectorAll('#seg-acc button').forEach((b) => b.classList.toggle('on', b.dataset.acc === acctMode));
  $('po-box').hidden = acctSource !== 'pocket';
  $('real-box').hidden = !(acctSource === 'pocket' && acctMode === 'real');
  $('real-note').textContent = s.flags.allow_real
    ? `El servidor permite cuenta real (stake máximo $${s.flags.max_real_stake}). Piénsalo dos veces.`
    : 'El servidor tiene la cuenta real BLOQUEADA (ALLOW_REAL=0). Es lo recomendado hasta que pruebes bastante en demo.';
}

/* ---------------------------------------------------------------- eventos de UI */
document.querySelectorAll('.tabbar button').forEach((b) => b.addEventListener('click', () => {
  document.querySelectorAll('.tabbar button').forEach((x) => x.classList.toggle('on', x === b));
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + b.dataset.tab));
  window.scrollTo({ top: 0 });
}));

async function selectAsset(asset) {
  const r = await api('/api/select', 'POST', { asset });
  if (!r.ok) toast(r.error || 'No se pudo elegir el activo', 'bad');
}
['scanner', 'mk-chips'].forEach((id) => $(id).addEventListener('click', (e) => {
  const el = e.target.closest('[data-asset]'); if (!el) return;
  selectAsset(el.dataset.asset); $('sheet').hidden = true;
}));
let ASSETS = [];
function renderSheet() {
  const q = $('sheet-q').value.trim().toLowerCase(), w = new Set((S && S.settings.watchlist) || []);
  const rows = ASSETS.filter((x) => !q || (x.name + ' ' + x.asset).toLowerCase().includes(q));
  setHtml($('sheet-list'), rows.length ? rows.map((x) => `<div class="arow ${x.asset === (S && S.selected) ? 'sel' : ''} ${x.available ? '' : 'off'}" data-asset="${esc(x.asset)}">
    <span class="n">${esc(x.name)}<small>${x.payout}%${x.available ? '' : ' · cerrado'}</small></span>
    <button class="star ${w.has(x.asset) ? 'on' : ''}" data-star="${esc(x.asset)}" type="button" aria-label="Escanear">★</button></div>`).join('') : '<div class="empty">Sin resultados.</div>');
}
async function openSheet() {
  $('sheet').hidden = false;
  if (!S || !S.connected) { setHtml($('sheet-list'), '<div class="empty">Conecta una cuenta primero.</div>'); return; }
  const r = await api('/api/assets'); ASSETS = r.assets || []; renderSheet();
}
$('sheet-q').addEventListener('input', renderSheet);
$('sheet-list').addEventListener('click', async (e) => {
  const st = e.target.closest('[data-star]');
  if (st) {
    const on = !st.classList.contains('on');
    const r = await api('/api/watch', 'POST', { asset: st.dataset.star, on });
    if (r.ok && S) { S.settings.watchlist = r.watchlist; renderSheet(); } else toast(r.error || 'No se pudo cambiar', 'bad');
    return;
  }
  const row = e.target.closest('[data-asset]'); if (row) { selectAsset(row.dataset.asset); $('sheet').hidden = true; }
});
$('btn-pick').addEventListener('click', openSheet);
$('asset-btn').addEventListener('click', openSheet);
$('sheet-x').addEventListener('click', () => ($('sheet').hidden = true));
document.querySelector('.sheet-bg').addEventListener('click', () => ($('sheet').hidden = true));

async function trade(dir) {
  if (S && S.account === 'real' && S.source === 'pocket' && !confirm(`Vas a abrir una operación REAL (${dir}) de $${S.settings.stake}. ¿Confirmas?`)) return;
  const g = S && S.analysis && S.analysis.gate;
  if (g && !g.go && !confirm('El filtro dice NO OPERAR (' + (g.why[0] || 'sin ventaja') + '). ¿Operar igual?')) return;
  const r = await api('/api/trade', 'POST', { direction: dir });
  toast(r.message || r.error || '', r.ok ? 'ok' : 'bad');
}
$('btn-call').addEventListener('click', () => trade('CALL'));
$('btn-put').addEventListener('click', () => trade('PUT'));

// ajustes
const FIELDS = { 's-stake': ['stake', Number], 's-expiry': ['expiry', Number], 's-ops': ['ops_per_round', Number], 's-maxloss': ['max_losses', Number],
  's-restart': ['restart_delay', Number], 's-sessloss': ['session_loss_limit', Number], 's-minpayout': ['min_payout', Number], 's-cooldown': ['cooldown', Number] };
for (const [id, [key, conv]] of Object.entries(FIELDS)) $(id).addEventListener('change', async () => {
  const v = conv($(id).value); if (Number.isNaN(v)) return;
  const r = await api('/api/config', 'POST', { [key]: v }); if (!r.ok) toast('No se pudo guardar', 'bad');
});
$('s-edge').addEventListener('input', () => ($('s-edge-v').textContent = Number($('s-edge').value).toFixed(1) + '%'));
$('s-edge').addEventListener('change', () => api('/api/config', 'POST', { min_edge: Number($('s-edge').value) / 100 }));
for (const [id, key] of [['s-autopick', 'auto_pick'], ['s-autocont', 'auto_continue'], ['s-otc', 'include_otc']])
  $(id).addEventListener('change', () => api('/api/config', 'POST', { [key]: $(id).checked }));
document.querySelectorAll('#seg-mode button').forEach((b) => b.addEventListener('click', () => api('/api/config', 'POST', { mode: b.dataset.mode })));
document.querySelectorAll('#seg-sel button').forEach((b) => b.addEventListener('click', () => api('/api/config', 'POST', { selectivity: b.dataset.sel })));
document.querySelectorAll('#seg-scan button').forEach((b) => b.addEventListener('click', () => api('/api/config', 'POST', { scan_mode: b.dataset.scan })));
$('btn-pilot').addEventListener('click', async () => {
  if (S && S.trader.running) { await api('/api/trader/stop', 'POST'); return; }
  if (S && S.account === 'real' && S.source === 'pocket' && !confirm('El piloto va a operar con dinero REAL de forma automática. ¿Seguro?')) return;
  const r = await api('/api/trader/start', 'POST'); if (!r.ok) toast(r.message || r.error, 'bad');
});

// cuenta
document.querySelectorAll('#seg-source button').forEach((b) => b.addEventListener('click', () => { acctSource = b.dataset.src; if (S) renderAccount(S); }));
document.querySelectorAll('#seg-acc button').forEach((b) => b.addEventListener('click', () => { acctMode = b.dataset.acc; if (S) renderAccount(S); }));
$('btn-connect').addEventListener('click', async () => {
  const btn = $('btn-connect'), msg = $('conn-msg');
  btn.disabled = true; msg.className = 'status-line'; msg.textContent = 'Conectando…';
  const r = await api('/api/connect', 'POST', { source: acctSource, account: acctMode, ssid: $('ssid').value.trim(), session: $('po-session').value.trim(), uid: $('po-uid').value.trim(), confirm: $('real-confirm').value });
  btn.disabled = false;
  msg.textContent = r.message || r.error || ''; msg.className = 'status-line ' + (r.ok ? 'ok' : 'bad');
  if (r.ok) { $('ssid').value = ''; $('po-session').value = ''; $('po-uid').value = ''; $('real-confirm').value = ''; document.querySelector('.tabbar [data-tab="radar"]').click(); }
});
$('btn-logout').addEventListener('click', logout);
$('btn-login').addEventListener('click', async () => {
  const btn = $('btn-login'), msg = $('login-msg');
  btn.disabled = true; msg.className = 'status-line'; msg.textContent = 'Iniciando sesión en PocketOption…';
  const r = await api('/api/po-login', 'POST', { email: $('po-email').value.trim(), password: $('po-pass').value, account: acctMode, confirm: $('real-confirm').value });
  btn.disabled = false; $('po-pass').value = '';
  msg.textContent = r.message || r.error || ''; msg.className = 'status-line ' + (r.ok ? 'ok' : 'bad');
  if (r.ok) { $('po-email').value = ''; document.querySelector('.tabbar [data-tab="radar"]').click(); }
});
$('btn-forget').addEventListener('click', async () => { await api('/api/po-logout', 'POST'); toast('Borré tu clave de la memoria del servidor', 'ok'); });

// chat
const hist = [];
function addMsg(role, text) {
  const d = document.createElement('div'); d.className = 'msg ' + (role === 'me' ? 'me' : 'ai'); d.textContent = text;
  $('msgs').appendChild(d); $('msgs').scrollTop = $('msgs').scrollHeight; return d;
}
function typewriter(el, text) {
  let i = 0; el.textContent = '';
  const step = () => { i = Math.min(text.length, i + 2); el.textContent = text.slice(0, i); $('msgs').scrollTop = $('msgs').scrollHeight; if (i < text.length) setTimeout(step, 14); };
  step();
}
async function ask(text) {
  addMsg('me', text); hist.push({ role: 'user', content: text });
  const bub = addMsg('ai', ''); bub.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
  const r = await api('/api/chat', 'POST', { message: text, history: hist.slice(-10, -1) });
  const out = r.text || r.error || 'No pude responder ahora.';
  typewriter(bub, out); hist.push({ role: 'assistant', content: out });
  if (r.engine) $('chat-engine').textContent = r.engine === 'claude' ? 'IA en la nube' : 'analista local';
}
$('chat-form').addEventListener('submit', (e) => { e.preventDefault(); const t = $('chat-text').value.trim(); if (!t) return; $('chat-text').value = ''; ask(t); });
$('quick').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) { document.querySelector('.tabbar [data-tab="chat"]').click(); ask(b.textContent); } });
addMsg('ai', '¡Hola! Soy NEXUS, tu analista. Puedo explicarte la señal del activo elegido, comparar mercados, repasar tus rondas y aclararte el riesgo. Ojo: soy una ayuda para decidir, no una bola de cristal.');

/* ---------------------------------------------------------------- sesión / stream */
function openStream() {
  closeStream();
  es = new EventSource('/api/stream?token=' + encodeURIComponent(TOKEN));
  es.onmessage = (e) => { try { render(JSON.parse(e.data)); } catch (err) { console.error(err); } };
  es.onerror = () => {
    closeStream();
    const pc = $('pill-conn'); pc.textContent = 'reconectando'; pc.className = 'pill off';
    setTimeout(async () => { if (!TOKEN) return; const r = await api('/api/state'); if (r.status !== 401 && TOKEN) openStream(); else if (TOKEN) setTimeout(openStream, 2000); }, 1500);
  };
}
function closeStream() { if (es) { es.close(); es = null; } }

function showApp() {
  $('login').hidden = true; $('app').hidden = false;
  const sel = $('s-expiry');
  if (!sel.options.length) [5, 10, 15, 30, 60, 120, 180, 300].forEach((v) => { const o = document.createElement('option'); o.value = v; o.textContent = v < 60 ? v + ' s' : (v / 60) + ' min'; sel.appendChild(o); });
  openStream();
}
function logout() {
  TOKEN = null; store.del('nx_token'); closeStream();
  $('app').hidden = true; $('login').hidden = false; $('pw').value = '';
}
$('login-form').addEventListener('submit', async (e) => {
  e.preventDefault(); $('login-err').textContent = '';
  const r = await api('/api/login', 'POST', { password: $('pw').value });
  if (r.ok) { TOKEN = r.token; store.set('nx_token', TOKEN); showApp(); } else $('login-err').textContent = r.error || 'No se pudo entrar';
});
(async () => { if (TOKEN) { const r = await api('/api/state'); if (r.status === 200) { showApp(); render(r); return; } TOKEN = null; store.del('nx_token'); } })();
})();
