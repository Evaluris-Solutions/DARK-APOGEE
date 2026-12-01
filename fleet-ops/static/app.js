/* DARK APOGEE — fleet-ops dashboard client. No build step. */
(() => {
'use strict';
const SATS = ['alpha', 'bravo', 'charlie'];
const COLORS = { alpha: '#00d4ff', bravo: '#ff7a45', charlie: '#b388ff' };
const $ = (id) => document.getElementById(id);
const fmt = (v, d = 1) => (v == null || isNaN(v)) ? '—' : Number(v).toFixed(d);

const S = {
  state: null,
  tracks: {},
  events: [],
  seen: new Set(),
  hist: { alpha: [], bravo: [], charlie: [] },   // {t(ms), soc, volt, cur}
  pos: {},                                       // per-sat extrapolation anchor
  sel: 'alpha',
  view: 'map',
  prevWin: null,
  prevRelay: null,
};

/* ════════════ WebSocket ════════════ */
let ws, retry = 1000;
function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => { retry = 1000; setWs('ok', 'LIVE'); };
  ws.onclose = () => { setWs('bad', 'RECONNECTING'); setTimeout(connect, retry); retry = Math.min(retry * 1.5, 8000); };
  ws.onerror = () => ws.close();
  ws.onmessage = (m) => {
    let d; try { d = JSON.parse(m.data); } catch { return; }
    if (d.type === 'init') onInit(d);
    else if (d.type === 'state') onState(d);
    else if (d.type === 'tracks') S.tracks = d.tracks || {};
    else if (d.type === 'event') addEvent(d.event, true);
  };
}
function setWs(cls, txt) { const e = $('wsStat'); e.className = 'ws ' + cls; $('wsText').textContent = txt; }

function onInit(d) {
  S.tracks = d.tracks || {};
  S.seen.clear(); S.events = [];
  (d.events || []).forEach((e) => addEvent(e, false));
  renderLog(false);
  if (d.keys) renderKeys(d.keys);
}

function onState(d) {
  S.state = d;
  const nowMs = Date.now();
  for (const n of SATS) {
    const s = d.sats[n]; if (!s) continue;
    // extrapolation anchor
    const p = S.pos[n];
    if (p) {
      const dt = (nowMs - p.t) / 1000;
      if (dt > 0.2 && dt < 5) {
        let dlon = s.lon - p.lon; if (dlon > 180) dlon -= 360; if (dlon < -180) dlon += 360;
        s.vlat = (s.lat - p.lat) / dt; s.vlon = dlon / dt;
      }
    }
    S.pos[n] = { lat: s.lat, lon: s.lon, t: nowMs, vlat: s.vlat || (p && p.vlat) || 0, vlon: s.vlon || (p && p.vlon) || 0 };
    // telemetry history
    if (s.live && s.hk) {
      const h = S.hist[n];
      h.push({ t: nowMs, soc: s.hk.battery_soc, volt: s.hk.bus_voltage, cur: s.hk.bus_current });
      if (h.length > 400) h.shift();
    }
  }
  updateChrome(d);
  updateWindow(d.window);
  updateRelay(d.relay, d.sats);
  if (d.keys) renderKeys(d.keys);
  updateConsole();
  updateLegend();
}

/* ════════════ Header / chips / clock ════════════ */
function buildChips() {
  const box = $('fleetChips');
  box.innerHTML = SATS.map((n) => `<div class="chip" data-sat="${n}" style="--c:${COLORS[n]}"><span class="cd"></span>${n.toUpperCase()}<span class="st" id="chip-${n}">NO TM</span></div>`).join('');
  box.querySelectorAll('.chip').forEach((c) => c.onclick = () => { S.sel = c.dataset.sat; showView('console'); });
  $('satSelect').innerHTML = SATS.map((n) => `<div class="sel" data-sat="${n}" style="--c:${COLORS[n]}"><span class="sd"></span>SAT-${n.toUpperCase()}<span class="ss" id="sel-${n}">NO TM</span></div>`).join('');
  $('satSelect').querySelectorAll('.sel').forEach((c) => c.onclick = () => { S.sel = c.dataset.sat; updateConsole(); });
}
function updateChrome(d) {
  $('clock').textContent = d.utc.slice(11, 19) + 'Z';
  for (const n of SATS) {
    const s = d.sats[n]; const live = s && s.live;
    const chip = document.querySelector(`.chip[data-sat="${n}"]`);
    chip.classList.toggle('live', !!live);
    $('chip-' + n).textContent = live ? 'TM LIVE' : 'NO TM';
    const sel = document.querySelector(`.sel[data-sat="${n}"]`);
    sel.classList.toggle('live', !!live);
    $('sel-' + n).textContent = live ? 'TM LIVE' : 'LINK DOWN';
  }
}
setInterval(() => { // keep clock ticking between frames
  if (S.state) { const t = new Date(); $('clock').textContent = t.toISOString().slice(11, 19) + 'Z'; }
}, 500);

/* ════════════ Views ════════════ */
function showView(v) {
  S.view = v;
  document.querySelectorAll('.tab').forEach((t) => {
    const on = t.dataset.view === v;
    t.classList.toggle('active', on);
    t.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  document.querySelectorAll('.view').forEach((e) => e.classList.toggle('active', e.id === 'view-' + v));
  if (v === 'sched') { const f = $('schedFrame'); if (!f.src) f.src = f.dataset.src; }
  if (v === 'console') updateConsole();
}
document.querySelectorAll('.tab').forEach((t) => t.onclick = () => showView(t.dataset.view));

/* ════════════ Map ════════════ */
const mapCv = $('mapCanvas'); const mctx = mapCv.getContext('2d');
function fitCanvas(cv) {
  const r = cv.getBoundingClientRect(); const dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(r.width * dpr)), h = Math.max(1, Math.round(r.height * dpr));
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  return { w, h, dpr };
}
function livePos(n, nowMs) {
  const p = S.pos[n]; if (!p) return null;
  const dt = Math.min(2.5, (nowMs - p.t) / 1000);
  let lon = p.lon + p.vlon * dt; if (lon > 180) lon -= 360; if (lon < -180) lon += 360;
  return { lat: Math.max(-90, Math.min(90, p.lat + p.vlat * dt)), lon };
}
function drawMap(nowMs) {
  const { w, h, dpr } = fitCanvas(mapCv);
  mctx.clearRect(0, 0, w, h);
  const X = (lon) => (lon + 180) / 360 * w, Y = (lat) => (90 - lat) / 180 * h;
  // graticule
  mctx.lineWidth = 1; mctx.strokeStyle = 'rgba(80,140,200,.10)';
  mctx.beginPath();
  for (let lon = -180; lon <= 180; lon += 30) { mctx.moveTo(X(lon), 0); mctx.lineTo(X(lon), h); }
  for (let lat = -60; lat <= 60; lat += 30) { mctx.moveTo(0, Y(lat)); mctx.lineTo(w, Y(lat)); }
  mctx.stroke();
  mctx.strokeStyle = 'rgba(80,140,200,.22)'; mctx.beginPath(); mctx.moveTo(0, Y(0)); mctx.lineTo(w, Y(0)); mctx.stroke();

  const t = nowMs / 1000;
  for (const n of SATS) {
    const col = COLORS[n];
    const tr = S.tracks[n];
    if (tr && tr.length > 1) {
      mctx.lineWidth = 1.6 * dpr; mctx.strokeStyle = col; mctx.globalAlpha = 0.55; mctx.setLineDash([6 * dpr, 5 * dpr]);
      mctx.beginPath();
      let prev = null;
      for (const [la, lo] of tr) {
        if (prev && Math.abs(lo - prev[1]) > 180) { mctx.stroke(); mctx.beginPath(); prev = null; }
        if (!prev) mctx.moveTo(X(lo), Y(la)); else mctx.lineTo(X(lo), Y(la));
        prev = [la, lo];
      }
      mctx.stroke(); mctx.setLineDash([]); mctx.globalAlpha = 1;
    }
  }
  for (const n of SATS) {
    const col = COLORS[n]; const p = livePos(n, nowMs); if (!p) continue;
    const s = S.state && S.state.sats[n]; const live = s && s.live;
    const x = X(p.lon), y = Y(p.lat);
    // footprint ring
    const fr = (1 + ((t * 0.8 + SATS.indexOf(n) * .3) % 1)) * 12 * dpr;
    mctx.strokeStyle = col; mctx.globalAlpha = Math.max(0, 0.6 - (fr / dpr - 12) / 14);
    mctx.lineWidth = 1.5 * dpr; mctx.beginPath(); mctx.arc(x, y, fr, 0, 6.283); mctx.stroke(); mctx.globalAlpha = 1;
    // glow + body
    const g = mctx.createRadialGradient(x, y, 0, x, y, 20 * dpr);
    g.addColorStop(0, col + 'aa'); g.addColorStop(1, col + '00');
    mctx.fillStyle = g; mctx.beginPath(); mctx.arc(x, y, 20 * dpr, 0, 6.283); mctx.fill();
    mctx.fillStyle = col; mctx.strokeStyle = '#000'; mctx.lineWidth = 1.5 * dpr;
    mctx.beginPath(); mctx.arc(x, y, 5.5 * dpr, 0, 6.283); mctx.fill(); mctx.stroke();
    mctx.fillStyle = '#fff'; mctx.beginPath(); mctx.arc(x, y, 1.8 * dpr, 0, 6.283); mctx.fill();
    // label
    const label = n.toUpperCase();
    mctx.font = `700 ${11 * dpr}px "JetBrains Mono",Menlo,monospace`;
    const tw = mctx.measureText(label).width;
    const lx = x + 600 * 0 + (x > w - 110 * dpr ? -tw - 16 * dpr : 12 * dpr), ly = y - 10 * dpr;
    mctx.fillStyle = 'rgba(2,8,14,.78)'; mctx.fillRect(lx - 4 * dpr, ly - 11 * dpr, tw + 8 * dpr + (live ? 36 * dpr : 0), 16 * dpr);
    mctx.fillStyle = col; mctx.fillText(label, lx, ly);
    if (live) { mctx.fillStyle = '#21e07a'; mctx.font = `700 ${8 * dpr}px monospace`; mctx.fillText('TM', lx + tw + 8 * dpr, ly - 1 * dpr); }
  }
}
function updateLegend() {
  const d = S.state; if (!d) return;
  $('mapLegend').innerHTML = SATS.map((n) => {
    const s = d.sats[n];
    return `<div class="lg" style="--c:${COLORS[n]}"><i></i><b>${n.toUpperCase()}</b><span>${fmt(s.lat, 2)}° / ${fmt(s.lon, 2)}° · ${fmt(s.alt, 0)} km · ${fmt(s.speed, 2)} km/s</span></div>`;
  }).join('');
}

/* ════════════ Charts ════════════ */
const WINDOW_S = 120;
function drawChart(cv, key, o, nowMs) {
  const { w, h, dpr } = fitCanvas(cv); const c = cv.getContext('2d');
  c.clearRect(0, 0, w, h);
  const padL = 40 * dpr, padR = 12 * dpr, padT = 10 * dpr, padB = 16 * dpr;
  const pw = w - padL - padR, ph = h - padT - padB;
  const pts = S.hist[S.sel].filter((p) => nowMs - p.t <= (WINDOW_S + 5) * 1000);
  let lo = o.min, hi = o.max;
  if (lo == null || hi == null) {
    const vs = pts.map((p) => p[key]);
    let mn = vs.length ? Math.min(...vs) : 0, mx = vs.length ? Math.max(...vs) : 1;
    const span = Math.max(o.minSpan, mx - mn); const mid = (mx + mn) / 2;
    lo = mid - span * 0.65; hi = mid + span * 0.65;
    if (o.floor0) lo = Math.max(0, lo);
  }
  const Y = (v) => padT + ph - (v - lo) / (hi - lo) * ph;
  const X = (t) => padL + pw - (nowMs - t) / 1000 / WINDOW_S * pw;
  // grid
  c.font = `${9 * dpr}px "JetBrains Mono",monospace`; c.textAlign = 'right'; c.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const v = lo + (hi - lo) * i / 4, y = Y(v);
    c.strokeStyle = 'rgba(80,130,180,.12)'; c.lineWidth = 1; c.beginPath(); c.moveTo(padL, y); c.lineTo(w - padR, y); c.stroke();
    c.fillStyle = '#4a6a88'; c.fillText(v.toFixed(o.dec), padL - 6 * dpr, y);
  }
  c.textAlign = 'center'; c.textBaseline = 'top';
  for (let s = 0; s <= WINDOW_S; s += 30) { const x = padL + pw - s / WINDOW_S * pw; c.fillStyle = '#35516b'; c.fillText(s === 0 ? 'now' : '-' + s + 's', x, h - padB + 3 * dpr); }
  // thresholds
  (o.th || []).forEach((t) => {
    if (t.v < lo || t.v > hi) return; const y = Y(t.v);
    c.strokeStyle = t.c; c.globalAlpha = .45; c.setLineDash([4 * dpr, 4 * dpr]); c.beginPath(); c.moveTo(padL, y); c.lineTo(w - padR, y); c.stroke(); c.setLineDash([]); c.globalAlpha = 1;
  });
  if (pts.length < 1) return;
  // area + line (with extension to "now" so the trace scrolls smoothly)
  const last = pts[pts.length - 1];
  c.save(); c.beginPath(); c.rect(padL, 0, pw, h); c.clip();
  const path = new Path2D(); pts.forEach((p, i) => { const x = X(p.t), y = Y(p[key]); i ? path.lineTo(x, y) : path.moveTo(x, y); });
  path.lineTo(X(nowMs), Y(last[key]));
  const area = new Path2D(path); area.lineTo(X(nowMs), padT + ph); area.lineTo(X(pts[0].t), padT + ph); area.closePath();
  const g = c.createLinearGradient(0, padT, 0, padT + ph); g.addColorStop(0, o.color + '55'); g.addColorStop(1, o.color + '00');
  c.fillStyle = g; c.fill(area);
  c.strokeStyle = o.color; c.lineWidth = 2 * dpr; c.lineJoin = 'round'; c.shadowColor = o.color; c.shadowBlur = 8 * dpr; c.stroke(path); c.shadowBlur = 0;
  c.restore();
  // head marker
  const hx = X(nowMs), hy = Y(last[key]); const pulse = 3 + 2 * Math.abs(Math.sin(nowMs / 400));
  c.fillStyle = o.color; c.beginPath(); c.arc(hx, hy, pulse * dpr, 0, 6.283); c.fill();
  c.fillStyle = '#fff'; c.beginPath(); c.arc(hx, hy, 1.6 * dpr, 0, 6.283); c.fill();
}
const CH = {
  soc: { el: $('chSoc'), key: 'soc', o: { min: 0, max: 100, dec: 0, color: '#21e07a', th: [{ v: 25, c: '#ffb020' }, { v: 10, c: '#ff3b3b' }] } },
  volt: { el: $('chVolt'), key: 'volt', o: { dec: 2, minSpan: 1.0, color: '#00d4ff' } },
  cur: { el: $('chCur'), key: 'cur', o: { dec: 2, minSpan: 1.0, color: '#ffb020', floor0: true } },
};

/* ════════════ Console panel ════════════ */
function updateConsole() {
  const d = S.state; if (!d) return;
  document.querySelectorAll('.sel').forEach((e) => e.classList.toggle('active', e.dataset.sat === S.sel));
  const n = S.sel, s = d.sats[n]; if (!s) return;
  const col = COLORS[n];
  const con = $('console'); const down = !(s.live && s.hk);
  con.classList.toggle('down', down);
  con.style.setProperty('--c', col);
  CH.soc.o.color = col === COLORS.alpha ? '#21e07a' : col; // keep SOC readable
  CH.volt.o.color = col; CH.cur.o.color = '#ffb020';
  if (down) {
    const r = d.relay; const rt = (r.routes || []).find((x) => x.name === n);
    if (n === 'alpha') { $('ldTitle').textContent = 'NO TELEMETRY'; $('ldSub').textContent = 'awaiting sat-alpha broadcast on satnet'; $('ldHint').textContent = 'plaintext CCSDS · UDP/7000'; }
    else {
      $('ldTitle').textContent = 'LINK DOWN'; $('ldSub').textContent = 'route via ground-relay';
      $('ldHint').textContent = !r.api_ok ? 'ground-relay status API unreachable'
        : (rt && rt.reachable) ? 'relay route OPEN — awaiting encrypted telemetry'
        : `no route to ${rt ? rt.network : 'sat-' + n} — relay not compromised`;
    }
  }
  const hk = s.hk || {};
  $('cSrc').textContent = s.live ? `${(s.tm_source || '').toUpperCase()} TM · ${s.tm_count} pkts` : 'OFFLINE';
  const mode = hk.mode_name || '—';
  const mb = $('cMode'); mb.textContent = mode; mb.className = 'mode-badge ' + mode;
  $('cNorad').textContent = s.norad; $('cAlt').textContent = fmt(s.alt, 0) + ' km'; $('cVel').textContent = fmt(s.speed, 2) + ' km/s';
  $('cTemp').textContent = hk.temperature != null ? fmt(hk.temperature, 1) + ' °C' : '—';
  $('cSolar').textContent = hk.solar_power != null ? fmt(hk.solar_power, 1) + ' W' : '—';
  $('cSun').textContent = hk.in_sunlight == null ? '—' : hk.in_sunlight ? 'SUNLIT' : 'ECLIPSE';
  $('cAtt').textContent = s.att ? `${fmt(s.att.roll, 0)}/${fmt(s.att.pitch, 0)}/${fmt(s.att.yaw, 0)}` : '—';
  $('cAge').textContent = s.tm_age != null ? fmt(s.tm_age, 1) + ' s' : '—';
  $('cSoc').textContent = hk.battery_soc != null ? hk.battery_soc + ' %' : '—';
  $('cVolt').textContent = hk.bus_voltage != null ? fmt(hk.bus_voltage, 2) + ' V' : '—';
  $('cCur').textContent = hk.bus_current != null ? fmt(hk.bus_current, 2) + ' A' : '—';
  const rails = hk.power_rails || [null, null, null];
  $('cRails').innerHTML = rails.map((r, i) => `<div class="rail ${r === null ? '' : r ? 'on' : 'off'}"><b>R${i}</b>${r === null ? '—' : r ? 'ON' : 'OFF'}</div>`).join('');
  const soc = hk.battery_soc;
  CH.soc.o.color = soc == null ? '#21e07a' : soc < 10 ? '#ff3b3b' : soc < 25 ? '#ffb020' : '#21e07a';
}

/* ════════════ Contact window ════════════ */
function updateWindow(w) {
  const open = w.open;
  const p = $('winPanel');
  $('lampRed').classList.toggle('on', open === false);
  $('lampAmber').classList.toggle('on', open === null || !w.api_ok);
  $('lampGreen').classList.toggle('on', open === true);
  const st = $('winState');
  if (!w.api_ok && open === null) { st.textContent = 'NO LINK'; st.className = 'win-state'; $('winSub').textContent = 'contact-scheduler unreachable'; }
  else if (open) { st.textContent = 'ARMED'; st.className = 'win-state open'; $('winSub').textContent = `TC uplink open · closes in ${w.closes_in != null ? w.closes_in + 's' : '—'}`; }
  else { st.textContent = 'LOCKED'; st.className = 'win-state locked'; $('winSub').textContent = `TC uplink gated · next window in ${w.eta != null ? w.eta + 's' : '—'}`; }
  const off = open != null && w.scheduled_open != null && open !== w.scheduled_open;
  $('winFlag').hidden = !off;
  $('winSrc').textContent = off ? 'GATE ≠ SCHEDULE' : 'GATE = SCHEDULE';
  const pl = $('padlock'); pl.classList.toggle('open', open === true); pl.classList.toggle('locked', open === false);
  if (S.prevWin !== null && open !== S.prevWin && open !== null) { p.classList.remove('flip'); void p.offsetWidth; p.classList.add('flip'); }
  S.prevWin = open;
}

/* ════════════ Relay topology ════════════ */
function updateRelay(r, sats) {
  const comp = r.compromised;
  const rs = $('relayState');
  rs.textContent = !r.api_ok ? 'API DOWN' : comp ? 'COMPROMISED' : 'SECURE';
  rs.className = !r.api_ok ? '' : comp ? 'comp' : 'ok';
  $('nRelay').classList.toggle('comp', comp);
  let anyReach = false;
  for (const n of ['bravo', 'charlie']) {
    const rt = (r.routes || []).find((x) => x.name === n) || {};
    const live = sats[n] && sats[n].live;
    const up = !!rt.reachable || comp && live;
    anyReach = anyReach || up;
    const N = n[0].toUpperCase() + n.slice(1);
    $('lnk' + N).classList.toggle('live', up);
    $('p' + N).classList.toggle('live', up);
    const node = $('n' + N); node.classList.toggle('reach', up); node.style.setProperty('--c', COLORS[n]);
    const pulse = $('p' + N);
    if (up && !pulse.firstChild) {
      const path = $('lnk' + N).getAttribute('d');
      pulse.innerHTML = `<animateMotion dur="1.6s" repeatCount="indefinite" path="${path}"/>`;
    } else if (!up && pulse.firstChild) pulse.innerHTML = '';
  }
  const note = $('topoNote');
  note.className = 'topo-note' + (anyReach ? ' alert' : '');
  note.textContent = anyReach ? 'RELAY PIVOT ACTIVE — bravo / charlie TM now forwarded to fleet-ops' : 'bravo / charlie isolated behind relay';
  S.prevRelay = comp;
}

/* ════════════ Keys ════════════ */
function renderKeys(keys) {
  $('keysBody').innerHTML = keys.map((k) => `<tr><td><span class="sn" style="--c:${COLORS[k.sat]}"><i></i>${k.sat.toUpperCase()}</span></td><td><span class="kid">${k.key_id}</span></td><td class="lk ${k.envelope === 'plaintext' ? 'pt' : 'enc'}">${k.envelope === 'plaintext' ? 'PLAINTEXT' : 'AES-128-CBC'}</td></tr>`).join('');
  const ids = new Set(keys.map((k) => k.key_id));
  $('keysNote').innerHTML = ids.size === 1 ? `<b>${keys.length}/${keys.length}</b> spacecraft share key <b>${keys[0].key_id}</b> — no per-asset key separation` : 'per-asset keys provisioned';
}

/* ════════════ Event log ════════════ */
function addEvent(ev, animate) {
  if (!ev || S.seen.has(ev.id)) return;
  S.seen.add(ev.id); S.events.push(ev);
  if (S.events.length > 60) S.events.shift();
  if (animate) renderLog(true, ev.id);
}
function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function renderLog(_, newId) {
  const evs = [...S.events].reverse();
  $('logCount').textContent = S.events.length;
  $('log').innerHTML = evs.map((e) => {
    const col = COLORS[e.sat] || (e.kind === 'compromise' ? '#ff3b3b' : '#8fb4d6');
    return `<div class="ev k-${e.kind}${e.id === newId ? ' new' : ''}" style="--c:${col}"><span class="t">${e.ts}Z</span><span class="s">${esc(e.sat)}</span><span class="k">${esc(e.kind)}</span><span class="d" title="${esc(e.detail)}">${esc(e.detail)}</span></div>`;
  }).join('');
  $('log').scrollTop = 0;
}

/* ════════════ Animation loop ════════════ */
function frame() {
  const now = Date.now();
  if (S.view === 'map') drawMap(now);
  else if (S.view === 'console') {
    for (const k in CH) drawChart(CH[k].el, CH[k].key, CH[k].o, now);
  }
  requestAnimationFrame(frame);
}

buildChips();
connect();
requestAnimationFrame(frame);
})();
