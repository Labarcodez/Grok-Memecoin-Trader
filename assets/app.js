/* NIGHT SNIPER // SWARM dashboard. Vanilla JS, no dependencies.
 * Everything on screen comes from data/state.json (written by the J.A.R.V.I.S agent) and, on your own machine, from
 * data/prices.json (prices every second, written by swarm/ticker.py) - no price or result is made up in the browser.
 * Token names and symbols are untrusted text from the chain: they are only ever inserted with textContent. */
(function () {
'use strict';
const ISLOCAL = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname) || location.protocol === 'file:';
const REMOTE_STATE = 'https://raw.githubusercontent.com/Labarcodez/Memecoin-SNIPER-SWARM/data/state.json';   // written by the swarm-live workflow
const CFG = Object.assign({
  live: ISLOCAL ? ['data/state.json', REMOTE_STATE] : [REMOTE_STATE, 'data/state.json'],     // on your own machine your own run wins
  replay: 'data/replay/', pollMs: ISLOCAL ? 2000 : 6000, staleS: 1800,
}, window.SWARM_CONFIG || {});
const SUPPLY = 1e9;
const KIND_HUE = { ml: 34, rules: 210, llm: 270, hybrid: 172 };

// ---------------------------------------------------------------- helpers
// token names are untrusted: some carry invisible characters that reverse the text around them
const plain = (v) => typeof v === 'string' ? v.replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, '') : v;
function h(tag, attrs) {
  const el = document.createElement(tag);
  if (attrs) for (const k in attrs) {
    const v = attrs[k];
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = plain(v);
    else if (k === 'style') el.setAttribute('style', v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (let i = 2; i < arguments.length; i++) add(el, arguments[i]);
  return el;
}
function add(el, c) {
  if (c == null || c === false) return;
  if (Array.isArray(c)) c.forEach(x => add(el, x));
  else el.appendChild(c.nodeType ? c : document.createTextNode(plain(String(c))));
}
const svgNS = 'http://www.w3.org/2000/svg';
function s(tag, attrs) {
  const el = document.createElementNS(svgNS, tag);
  for (const k in attrs || {}) el.setAttribute(k, attrs[k]);
  for (let i = 2; i < arguments.length; i++) add(el, arguments[i]);
  return el;
}
const num = (x) => (x == null || !isFinite(x)) ? null : +x;
const F = {
  usd(x, d = 2) { x = num(x); return x == null ? '–' : (x < 0 ? '-$' : '$') + Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }); },
  sgn(x, d = 2) { x = num(x); return x == null ? '–' : (x >= 0 ? '+' : '-') + '$' + Math.abs(x).toFixed(d); },
  pct(x, d = 1) { x = num(x); return x == null ? '–' : (x >= 0 ? '+' : '') + (x * 100).toFixed(d) + '%'; },
  pct0(x, d = 1) { x = num(x); return x == null ? '–' : (x * 100).toFixed(d) + '%'; },
  k(x) { x = num(x); if (x == null) return '–'; const a = Math.abs(x); return a >= 1e9 ? (x / 1e9).toFixed(2) + 'B' : a >= 1e6 ? (x / 1e6).toFixed(2) + 'M' : a >= 1e3 ? (x / 1e3).toFixed(1) + 'K' : x.toFixed(0); },
  n(x) { x = num(x); return x == null ? '–' : x.toLocaleString('en-US'); },
  dur(sec) { sec = num(sec); if (sec == null) return '–'; if (sec < 90) return Math.round(sec) + 's'; if (sec < 5400) return Math.round(sec / 60) + 'm'; return (sec / 3600).toFixed(1) + 'h'; },
  clock(t) { t = num(t); return t == null ? '–' : new Date(t * 1000).toISOString().slice(5, 19).replace('T', ' ') + ' UTC'; },
  hms(t) { t = num(t); return t == null ? '' : new Date(t * 1000).toTimeString().slice(0, 8); },     // the reader's own clock
  short(m) { return m ? m.slice(0, 4) + '…' + m.slice(-4) : ''; },
  sig(x, d = 3) { x = num(x); return x == null ? '–' : x.toPrecision(d); },
};
function hue(str) { let a = 7; for (let i = 0; i < (str || '').length; i++) a = (a * 31 + str.charCodeAt(i)) >>> 0; return a % 360; }
function avatar(sym, mint, cls) {
  const hh = hue(mint || sym);
  return h('div', { class: 'av ' + (cls || ''), style: `background:linear-gradient(145deg,hsl(${hh} 85% 62%),hsl(${(hh + 40) % 360} 80% 48%))`, text: (sym || '?').replace(/[^A-Za-z0-9]/g, '').slice(0, 2).toUpperCase() || '?' });
}
function jget(url) { return fetch(url, { cache: 'no-store' }).then(r => { if (!r.ok) throw new Error(url + ' -> HTTP ' + r.status); return r.json(); }); }

// ---------------------------------------------------------------- state
const S = {
  src: 'live', state: null, frames: null, fi: -1, playing: false, tab: 'desk', trendWin: '1H', botTab: 'tx',
  hideKinds: new Set(['outcome', 'heartbeat']), onlyAgents: new Set(), q: '', rightPane: 'feed', selCase: null, openMsgs: new Set(),
  parity: null, archive: null, agentNames: [], error: null, lastLoad: 0, tradeSel: null,
  px: null, pxStage: 'all', pxq: '', pxSeen: new Map(),
};
const TABS = [['desk', 'Desk'], ['bus', 'Agent bus'], ['trades', 'Trades'], ['agents', 'Agents'], ['evidence', 'Evidence'], ['learning', 'Learning'], ['minds', 'Minds'], ['archive', 'Grok archive']];

async function load(initial) {
  const want = new URLSearchParams(location.search).get('src');
  try {
    let st = null, base = null;
    if (want !== 'replay') {
      for (const u of CFG.live) { try { const d = await jget(u); if (d && d.meta && d.meta.mode === 'live') { st = d; base = u; break; } } catch (e) { /* try next */ } }
    }
    if (st) {
      S.src = 'live';
      const age = Date.now() / 1000 - st.meta.generated_at;
      S.stale = age > CFG.staleS ? age : 0;
    } else {
      S.src = 'replay'; S.stale = 0;
      st = await jget(CFG.replay + 'state.json');
      if (!S.frames) { try { const f = await jget(CFG.replay + 'frames.json'); S.frames = f.frames || []; if (S.fi < 0 && S.frames.length) S.fi = busiestFrame(S.frames); } catch (e) { S.frames = []; } }
    }
    S.state = st;
    mergePrices();
    S.agentNames = ((st.network || {}).nodes || []).map(n => n.name);
    if (initial) {
      try { S.parity = await jget('data/parity.json'); } catch (e) { /* optional */ }
      try { S.archive = await jget('data/archive_grok.json'); } catch (e) { /* optional */ }
    }
    S.error = null; S.lastLoad = Date.now();
  } catch (e) { S.error = String(e.message || e); }
  const stamp = S.state ? S.src + ':' + S.state.meta.generated_at : '';
  if (!initial && !S.error && stamp === S.stamp) { tickStatus(); return; }
  S.stamp = stamp;
  render();
  tickStatus();
}

function busiestFrame(fr) {              // open the replay on the frame with the most going on (positions weigh most)
  let best = fr.length - 1, bs = -1;
  fr.forEach((f, i) => { const c = f.columns || {}; const sc = (c.new_deploys || []).length + (c.near_migration || []).length + (c.new_pairs || []).length + 20 * (f.positions || []).length; if (sc >= bs) { bs = sc; best = i; } });
  return best;
}
// the snapshot the Desk tab draws: a replay frame while scrubbing, else the latest full state
function desk() {
  if (S.src === 'replay' && S.frames && S.frames.length && S.fi >= 0) return S.frames[Math.min(S.fi, S.frames.length - 1)];
  return S.state;
}
const sol = () => (S.state && S.state.meta.sol_usd_assumed) || 60;

// ---------------------------------------------------------------- live prices (data/prices.json, once a second)
F.px = (x) => { x = num(x); if (x == null || x <= 0) return '–'; return '$' + (x >= 1 ? x.toFixed(2) : x.toFixed(Math.min(14, Math.ceil(-Math.log10(x)) + 3))); };
const pxFresh = () => S.src === 'live' && S.px && Date.now() / 1000 - S.px.t < 10;
function mergePrices() {                  // newer prices win over the ones in the slower state file
  if (!pxFresh() || !S.state) return;
  (S.state.positions || []).forEach(p => { const q = S.px.positions[p.case]; if (q) Object.assign(p, { price: q.price, mcap_usd: q.mcap_usd, value_usd: q.value_usd, pnl_usd: q.pnl_usd, pnl_pct: q.pnl_pct }); });
  const b = S.state.balance, n = S.px.balance;
  if (b) Object.assign(b, { equity_usd: n.equity_usd, pnl_usd: n.pnl_usd, multiple: n.multiple });
}
async function loadPrices() {
  if (S.src !== 'live' || !ISLOCAL || document.hidden) return;
  try { const d = await jget('data/prices.json'); if (d && d.rows && (!S.px || d.t >= S.px.t)) S.px = d; } catch (e) { /* the desk is not writing it: keep what we have */ }
  mergePrices();
  paint();
  tickStatus();
}
// elements that carry a live number say which one: data-live = kind, data-key = position case or coin mint
const liveEl = (el, kind, key) => { el.setAttribute('data-live', kind); el.setAttribute('data-key', key || ''); return el; };
const tone = (el, x) => { el.classList.toggle('up', x >= 0); el.classList.toggle('dn', x < 0); };
const balanceLine = (b) => `${(b.multiple || 0).toFixed(2)}× from ${F.usd(b.start_usd, 0)} · ${b.n_trades} trades · ${b.wins}W/${b.losses}L · ${F.sgn(b.pnl_usd)}`;
function paint() {
  if (!S.state || S.src !== 'live') return;
  const pos = {}; (S.state.positions || []).forEach(p => { pos[p.case] = p; });
  const mcap = new Map(); if (S.px) S.px.rows.forEach(r => mcap.set(r[0], r[5]));
  const b = S.state.balance;
  document.querySelectorAll('[data-live]').forEach(el => {
    const kind = el.getAttribute('data-live'), key = el.getAttribute('data-key'), p = pos[key];
    if (kind === 'equity') { el.textContent = F.usd(b.equity_usd); tone(el, b.pnl_usd || 0); }
    else if (kind === 'balance') el.textContent = balanceLine(b);
    else if (kind === 'mcap') { if (mcap.has(key)) el.textContent = '$' + F.k(mcap.get(key)); }
    else if (!p) return;
    else if (kind === 'rowpnl') { el.textContent = F.sgn(p.pnl_usd) + ' · ' + F.pct(p.pnl_pct); tone(el, p.pnl_usd); }
    else if (kind === 'pnl') { el.textContent = F.sgn(p.pnl_usd); tone(el, p.pnl_usd); }
    else if (kind === 'pct') { el.textContent = F.pct(p.pnl_pct); tone(el, p.pnl_pct); }
    else if (kind === 'pct2') { el.textContent = F.pct(p.pnl_pct, 2); tone(el, p.pnl_pct); }
    else if (kind === 'now') el.textContent = '$' + F.k(p.mcap_usd);
    else if (kind === 'value') el.textContent = F.usd(p.value_usd);
    else if (kind === 'entrynow') el.textContent = '$' + F.k(p.entry_mcap_usd) + ' → $' + F.k(p.mcap_usd);
    else if (kind === 'valuecost') el.textContent = F.usd(p.value_usd) + ' / ' + F.usd(p.cost_usd);
  });
  paintPriceRows();
}

const PX_STAGES = [['all', 'All'], ['held', 'Holding'], ['new', 'New'], ['almost', 'Almost migrated'], ['migrated', 'Migrated'], ['older', 'Older']];
function priceRows() {
  if (!S.px) return [];
  const q = S.pxq.trim().toLowerCase();
  return S.px.rows.filter(r => (S.pxStage === 'all' || (S.pxStage === 'held' ? r[10] : r[3] === S.pxStage))
    && (!q || String(r[1]).toLowerCase().indexOf(q) >= 0 || r[0].toLowerCase().indexOf(q) >= 0))
    .sort((a, b) => (b[10] ? 1 : 0) - (a[10] ? 1 : 0) || (b[9] || 0) - (a[9] || 0) || (a[0] < b[0] ? -1 : 1));   // held first, then newest
}
function paintPriceRows() {
  const body = document.getElementById('pxbody');
  if (!body) return;
  const all = priceRows(), rows = all.slice(0, 600), now = Date.now() / 1000;
  const note = document.getElementById('pxnote');
  if (note) note.textContent = !S.px ? 'waiting for the desk to write data/prices.json (it needs the version of the desk that has live prices)'
    : (pxFresh() ? 'updated ' : 'NOT UPDATING since ') + F.hms(S.px.t) + ' · ' + F.n(all.length) + ' coins' + (all.length > rows.length ? ', showing 600: search to narrow' : '');
  const held = S.px ? S.px.positions : {};
  body.textContent = '';
  add(body, rows.map(r => {
    const [mint, sym, pad, stage, price, mc, chg, curve, moved, , kase] = r;
    const last = S.pxSeen.get(mint), flash = last == null || last[0] === price ? (last ? last[1] : '') : price > last[0] ? 'up' : 'dn';
    S.pxSeen.set(mint, [price, flash]);
    const mine = kase ? held[kase] : null;
    return h('tr', { class: kase ? 'click held' : '', title: mint, onclick: kase ? () => openCase(kase) : null },
      h('td', null, String(sym), ' ', h('span', { class: 'pad ' + (pad || 'pump'), text: padName(pad) })),
      h('td', { class: 'num ' + (mine ? (mine.pnl_usd >= 0 ? 'up' : 'dn') : ''), text: mine ? F.sgn(mine.pnl_usd) + ' · ' + F.pct(mine.pnl_pct) : '' }),
      h('td', { class: 'num ' + flash, text: F.px(price) }), h('td', { class: 'num', text: '$' + F.k(mc) }),
      h('td', { class: 'num ' + (!chg ? 'dim' : chg > 0 ? 'up' : 'dn'), text: chg == null ? '–' : F.pct(chg) }),
      h('td', { class: 'dim', text: stage === 'almost' ? 'almost migrated' : stage }),
      h('td', { class: 'num', text: curve == null ? '–' : curve + '%' }), h('td', { class: 'num dim', text: F.dur(Math.max(0, now - moved)) + ' ago' }));
  }));
}
function pricesPanel() {
  const tbody = h('tbody', { id: 'pxbody' });
  return panel('Live prices', 'every coin the desk watches, once a second · newest first, your holdings on top', h('div', null,
    h('div', { class: 'filters pxbar' },
      h('div', { class: 'seg' }, PX_STAGES.map(([k, l]) => h('button', { class: S.pxStage === k ? 'on' : '', onclick: () => { S.pxStage = k; render(); }, text: l }))),
      h('input', { id: 'pxq', type: 'text', placeholder: 'search a coin…', value: S.pxq, oninput: (e) => { S.pxq = e.target.value; paintPriceRows(); } })),
    h('div', { class: 'note', id: 'pxnote', style: 'margin:6px 0' }),
    h('div', { class: 'scroll', style: 'max-height:440px' }, h('table', { class: 'tbl' },
      h('thead', null, h('tr', null, ['TOKEN', 'YOUR P/L', 'PRICE', 'MARKET CAP', '1 MIN', 'STAGE', 'CURVE', 'PRICE MOVED'].map((x, i) => h('th', { class: i && x !== 'STAGE' ? 'num' : '', text: x })))),
      tbody))), { live: pxFresh() });
}

// ---------------------------------------------------------------- shell
function render() {
  const app = document.getElementById('app');
  const ae = document.activeElement, focusId = ae && (ae.id === 'q' || ae.id === 'pxq') ? ae.id : null, keepFocus = focusId ? ae.selectionStart : null;
  const SCROLLERS = '.feed, .thread, .cards, .scroll, .livefeed';
  const keep = { y: window.scrollY, tab: S.drawnTab, tops: Array.from(document.querySelectorAll(SCROLLERS), x => x.scrollTop) };
  S.drawnTab = S.tab;
  app.textContent = '';
  if (!S.state) { app.appendChild(h('div', { class: 'err', text: 'Could not load the swarm state. ' + (S.error || '') + ' Looked for ' + CFG.live.join(', ') + ' and ' + CFG.replay + 'state.json. Run `python -m swarm.cli replay` to create a replay, or `python -m swarm.cli run` for a live paper run.' })); return; }
  const d = S.tab === 'desk' ? desk() : S.state;
  app.appendChild(header(d));
  app.appendChild(strip(d));
  app.appendChild(tabBar());
  const body = h('div', { id: 'body' });
  app.appendChild(body);
  ({ desk: tabDesk, bus: tabBus, trades: tabTrades, agents: tabAgents, evidence: tabEvidence, learning: tabLearning, minds: tabMinds, archive: tabArchive }[S.tab] || tabDesk)(body, d);
  if (S.src === 'replay' && S.frames && S.frames.length && S.tab === 'desk') app.appendChild(replayBar());
  paint();
  requestAnimationFrame(() => {
    window.scrollTo(0, keep.y);
    if (keep.tab === S.tab) document.querySelectorAll(SCROLLERS).forEach((x, i) => { if (keep.tops[i]) x.scrollTop = keep.tops[i]; });
    drawCharts();
    if (keepFocus != null) { const q = document.getElementById(focusId); if (q) { q.focus(); q.setSelectionRange(keepFocus, keepFocus); } }
  });
}

function header(d) {
  const m = d.meta, b = d.balance, e = d.edge || {};
  const up = (b.pnl_usd || 0) >= 0;
  const live = S.src === 'live';
  return h('div', { class: 'top' },
    h('div', null,
      h('div', { class: 'brand' }, h('div', { class: 'logo', text: 'NS' }),
        h('div', null, h('div', { class: 'title' }, 'NIGHT SNIPER ', h('b', { text: '// SWARM' })),
          h('div', { class: 'sub', text: live ? 'live feed · pump.fun, Bonk, StonkFun and Bags · trenches → checks → buy → sell · every message logged' : 'historical replay · pump.fun launches · trenches → checks → buy → sell · every message logged' }))),
      h('div', { class: 'chips' },
        h('span', { class: 'chip hot', text: 'PAPER ONLY' }),
        h('span', { class: 'chip', text: live ? 'LIVE · pump.fun curve' : (m.label || 'REPLAY · historical') }),
        h('span', { class: 'chip', text: 'policy ' + m.policy_version }),
        h('span', { class: 'chip', text: 'SOL assumed $' + (+m.sol_usd_assumed).toFixed(0) }),
        m.flags && m.flags.halted ? h('span', { class: 'chip bad', text: 'HALTED · ' + m.flags.halt_reason }) : null,
        m.flags && m.flags.benched ? h('span', { class: 'chip bad', text: 'BENCHED by edge monitor' }) : null,
        S.stale ? h('span', { class: 'chip warn', text: 'STALE · last update ' + F.dur(S.stale) + ' ago' }) : null,
        h('span', { class: 'chip ' + ({ negative: 'bad', positive: 'good' }[e.status] || 'warn'), text: 'edge: ' + (e.status || 'collecting') }),
        h('span', { class: 'chip', style: 'cursor:pointer', onclick: () => { const u = new URL(location.href); u.searchParams.set('src', live ? 'replay' : 'live'); location.href = u; }, text: live ? 'view replay →' : 'view live →' }))),
    h('div', { class: 'bal' }, h('div', { class: 'lbl', text: 'PAPER BALANCE' }),
      liveEl(h('div', { class: 'big ' + (up ? 'up' : 'dn'), text: F.usd(b.equity_usd) }), 'equity'),
      liveEl(h('div', { class: 'meta', text: balanceLine(b) }), 'balance')));
}

function strip(d) {
  const e = d.edge || {}, neg = e.status === 'negative' || (e.ci_hi != null && e.ci_hi < 0);
  const txt = [h('b', { text: 'Paper money only. ' }), 'No wallet, no keys, no real orders. ',
    (e.n_trades && e.ci_lo != null ? `Edge monitor on ${e.n_trades} closed trades: mean ${F.pct(e.mean_ret)} per trade, 95% CI [${F.pct(e.ci_lo)}, ${F.pct(e.ci_hi)}]. `
      : e.n_trades ? `Only ${e.n_trades} closed trade${e.n_trades === 1 ? '' : 's'} so far: far too few for a confidence interval, so no conclusion about edge can be drawn (an average over this few trades is noise). `
      : 'Edge monitor is collecting its first trades from the model strategy (trench buys are scored separately). '),
    e.live_ready ? '' : 'NOT ready for real money: it needs ≥300 trades with the whole interval above zero, and paper fills ignore MEV, failed transactions and queue position.'];
  return h('div', { class: 'strip' + (neg ? ' neg' : '') }, txt);
}

function tabBar() {
  const st = S.state;
  const cnt = { bus: allMessages(st).length, trades: (st.trades || []).length, agents: ((st.network || {}).nodes || []).length };
  return h('div', { class: 'tabs' }, TABS.map(([k, l]) => h('button', { class: 'tab' + (S.tab === k ? ' on' : ''), onclick: () => { S.tab = k; render(); } }, l, cnt[k] ? h('span', { class: 'n', text: cnt[k] }) : null)));
}

function panel(title, sub, body, extra) {
  return h('div', { class: 'panel' + (extra && extra.cls ? ' ' + extra.cls : ''), style: extra && extra.style },
    h('div', { class: 'ph' }, h('div', { class: 'pt' }, extra && extra.live != null ? h('span', { class: 'live' + (extra.live ? '' : ' off') }) : null, title), sub ? h('div', { class: 'ps', text: sub }) : null), body);
}

// ---------------------------------------------------------------- DESK
const STAGE_OF_KIND = { candidate: 0, safety: 1, scores: 2, anomaly: 3, narrative: 3, proposal: 4, challenge: 5, decision: 5, order: 6, fill: 6, exit_signal: 7 };
function tabDesk(body, d) {
  const live = S.src === 'live';
  if (live) body.appendChild(h('div', { class: 'statusline', id: 'statusline' }));
  body.appendChild(h('div', { class: 'grid g2' }, myTradesPanel(d), liveFeedPanel(d)));
  body.appendChild(h('div', { style: 'height:12px' }));
  if (live) { body.appendChild(pricesPanel()); body.appendChild(h('div', { style: 'height:12px' })); }
  if (S.state.trenches) { body.appendChild(trenchPanel(S.state.trenches)); body.appendChild(h('div', { style: 'height:12px' })); }
  const ai = S.state.llm;
  if (ai && ai.on) { body.appendChild(aiPanel(ai)); body.appendChild(h('div', { style: 'height:12px' })); }
  body.appendChild(pipeline(d));
  body.appendChild(h('div', { style: 'height:12px' }));
  const cols = d.columns || {};
  body.appendChild(h('div', { class: 'grid deskgrid' },
    panel('New deploys', 'every launch the scanner sees', cardList(cols.new_deploys, 'No launches in memory yet.'), { live }),
    panel('Close to migration', 'bonding curve ≥ 55% filled', cardList(cols.near_migration, 'Nothing near migration right now.'), { live }),
    panel('New pairs · sniping', 'latest decisions by the swarm', cardList(cols.new_pairs, 'No decisions yet.'), { live }),
    h('div', { class: 'rightcol', style: 'display:flex;flex-direction:column;gap:12px;min-width:0' }, chartPanel(d), bannerPanel(d))));
  body.appendChild(h('div', { style: 'height:12px' }));
  body.appendChild(h('div', { class: 'grid g2' }, trendingPanel(d), bottomPanel(d)));
  if (S.state.shadow) { body.appendChild(h('div', { style: 'height:12px' })); body.appendChild(shadowPanel(S.state.shadow)); }
}

const STAGE_NAME = { new: 'New pairs', almost: 'Almost migrated', migrated: 'Migrated' };
const PAD_NAME = { bonk: 'Bonk', stonkfun: 'StonkFun', bags: 'Bags' };
const padName = (p) => PAD_NAME[p] || 'pump';
const STAGE_SHORT = { new: 'new', almost: 'almost', migrated: 'migrated' };
const laneTag = (x) => x.stage ? h('span', { class: 'badge TRENCH', title: 'trench buy (' + STAGE_NAME[x.stage] + ', ' + x.style + ' exit): no entry rules, the desk is learning what to buy', text: (x.pad ? padName(x.pad) + ' · ' : '') + STAGE_SHORT[x.stage] + ' · ' + x.style }) : null;

function trenchPanel(t) {
  const coin = (c, stage) => h('div', { class: 'tcoin' }, h('b', { text: c.symbol }), h('span', { class: 'pad ' + (c.pad || 'pump'), text: padName(c.pad) }), liveEl(h('span', { text: '$' + F.k(c.mcap_usd) }), 'mcap', c.mint),
    h('span', { class: 'dim', text: stage === 'migrated' ? F.dur(c.ago_s) + ' ago' : stage === 'almost' ? c.curve + '% full' : F.dur(c.age_s) + ' old' }));
  const pads = t.pads ? ' · other launchpads tracked: ' + Object.keys(PAD_NAME).map(k => PAD_NAME[k] + ' ' + ((t.pads.coins || {})[k] || 0)).join(', ') : '';
  const taught = t.past_coins ? 'started with lessons from ' + F.n(t.past_coins) + ' past coins · ' : '';
  return panel('The three stages', taught + 'bought with no entry rules · at most one per stage every ' + t.every_min + ' min · ' + F.n(t.watching) + ' coins being scored' + pads, h('div', { class: 'grid g3' },
    ['new', 'almost', 'migrated'].map(k => {
      const s = t.stages[k];
      return h('div', { class: 'tstage' }, h('div', { class: 's', text: STAGE_NAME[k] }),
        h('div', { class: 'note', text: `${s.buys} bought · ${s.open} open · ${s.closed} sold, ${s.wins} won · ` }, h('b', { class: s.pnl_usd > 0 ? 'up' : s.pnl_usd < 0 ? 'dn' : '', text: F.sgn(s.pnl_usd) })),
        h('div', { class: 'note dim', text: 'learned from ' + F.n(s.learned_from) + ' coins' + (s.best_exit ? ' · best way to sell so far: ' + s.best_exit + ' (' + F.pct(s.best_exit_mean) + ' each)' : '') }),
        h('div', { class: 'note', title: 'Practice results, after fees, for every coin scored. The rating is made before the result is known.', text: s.picker ? `Picking skill (last ${F.n(s.picker.n)}): top-rated ${F.pct(s.picker.top)} · average coin ${F.pct(s.picker.all)}` : 'Picking skill: shown after 50 finished coins.' }),
        (t[k] || []).length ? t[k].map(c => coin(c, k)) : h('div', { class: 'empty', text: k === 'migrated' ? 'No migration seen yet (about one a minute).' : k === 'almost' ? 'None above 60% right now.' : 'Waiting for a launch.' }));
    })), { live: S.src === 'live', cls: 'trenches' });
}

function myTradesPanel(d) {
  const open = d.positions || [], closed = (d.trades || S.state.trades || []).slice(0, 25);
  const rows = open.map(p => h('tr', { class: 'click', onclick: () => openCase(p.case) },
    h('td', null, h('span', { class: 'badge HOLDING', text: 'OPEN' })), h('td', null, p.symbol + ' ', laneTag(p)), h('td', { class: 'num', text: F.usd(p.cost_usd) }),
    liveEl(h('td', { class: 'num ' + (p.pnl_usd >= 0 ? 'up' : 'dn'), text: F.sgn(p.pnl_usd) + ' · ' + F.pct(p.pnl_pct) }), 'rowpnl', p.case), h('td', { class: 'num', text: F.dur(p.hold_s) })))
    .concat(closed.map(t => h('tr', { class: 'click', onclick: () => openCase(t.case) },
      h('td', { class: 'dim', text: F.hms(t.closed_t) }), h('td', null, t.symbol + ' ', laneTag(t)), h('td', { class: 'num', text: F.usd(t.cost_usd) }),
      h('td', { class: 'num ' + (t.pnl_usd >= 0 ? 'up' : 'dn'), text: F.sgn(t.pnl_usd) + ' · ' + F.pct(t.ret) }), h('td', { class: 'num', text: F.dur(t.hold_s) + ' · ' + String(t.reason).replace(/_/g, ' ') }))));
  return panel('Your paper trades', open.length + ' open · ' + ((d.balance || {}).n_trades || 0) + ' closed', h('div', { class: 'scroll', style: 'max-height:300px' }, h('table', { class: 'tbl' },
    h('thead', null, h('tr', null, ['WHEN', 'TOKEN', 'PAID', 'PROFIT / LOSS', 'HELD · EXIT'].map((x, i) => h('th', { class: i > 1 ? 'num' : '', text: x })))),
    h('tbody', null, rows.length ? rows : h('tr', null, h('td', { colspan: 5, class: 'empty', text: 'No trades yet. A buy appears here about a minute after the swarm decides it.' }))))), { live: S.src === 'live' });
}

function liveFeedPanel(d) {
  const all = (S.state.bus_tail || []).filter(l => l.kind !== 'heartbeat' && l.kind !== 'outcome');
  // most launches are Mayhem-mode and rejected on sight: leave them out so the launches the agents actually discuss stay readable
  const mayhem = new Set(all.filter(l => l.case && (l.text || '').indexOf('Mayhem-mode') >= 0).map(l => l.case));
  const lines = all.filter(l => !mayhem.has(l.case)).slice(-60).reverse();
  return panel('What the agents are saying', 'newest first' + (mayhem.size ? ' · ' + mayhem.size + ' Mayhem launches hidden' : '') + ' · click a line for the whole conversation', h('div', { class: 'livefeed' },
    lines.length ? lines.map(l => h('div', { class: 'lf ' + l.kind, onclick: () => { if (l.case) openCase(l.case); } },
      h('span', { class: 'dim', text: F.hms(l.t) }), h('b', { text: l.from }), h('span', { text: l.text }))) : h('div', { class: 'empty', text: 'Waiting for the first message.' })), { live: S.src === 'live' });
}

function aiPanel(ai) {
  const card = ai.scorecard || {}, one = (k) => { const c = card[k] || {}; return `${k}: ${c.trades || 0} closed` + (c.mean == null ? '' : `, average ${F.pct(c.mean)}`); };
  return panel('AI reviewer', ai.label, h('div', null,
    h('div', { class: 'note', text: `Is it useful? Trades it ${one('objected')} · Trades it ${one('accepted')}. It only shows skill if the first group does clearly worse over many trades.` }),
    h('div', { class: 'scroll', style: 'max-height:220px' }, h('table', { class: 'tbl' }, h('tbody', null,
      (ai.reviews || []).length ? ai.reviews.map(r => h('tr', { class: 'click', onclick: () => openCase(r.case) }, h('td', { class: 'dim', text: F.hms(r.t) }), h('td', { text: r.symbol }),
        h('td', { class: r.stance === 'accept' ? 'up' : 'dn', text: r.stance.toUpperCase() }), h('td', { style: 'white-space:normal', text: r.summary + (r.advice_only ? ' (advice only)' : '') })))
        : h('tr', null, h('td', { class: 'empty', text: 'No review yet. It reviews each buy.' })))))), { live: ai.ok });
}

function shadowPanel(sh) {
  const picks = sh.open_picks || [], done = sh.recent || [];
  return panel('1-minute paper test', 'a separate experiment: never touches the balance above', h('div', null,
    h('div', { class: 'note', text: `${sh.trades} finished · ${picks.length} running · ${F.n(sh.scored)} launches checked · average ${sh.mean_net == null ? '–' : F.pct(sh.mean_net)} · ${sh.verdict}` }),
    picks.length || done.length ? h('table', { class: 'tbl', style: 'margin-top:8px' }, h('tbody', null,
      picks.map(p => h('tr', null, h('td', null, h('span', { class: 'badge HOLDING', text: 'RUNNING' })), h('td', { text: p.symbol }), h('td', { class: 'dim', text: 'picked ' + F.hms(p.decided_t) }))),
      done.map(r => h('tr', null, h('td', { class: 'dim', text: F.hms(r.t) }), h('td', { text: r.symbol }), h('td', { class: r.ret_net >= 0 ? 'up' : 'dn', text: F.pct(r.ret_net) + ' · ' + r.exit }))))) : null));
}

// the one line that answers "is it running, and why did it not just buy?"; it ticks every second without redrawing the page
function tickStatus() {
  const el = document.getElementById('statusline');
  if (!el || !S.state) return;
  const st = S.state, m = st.meta, k = st.desk || {}, f = m.feed || {}, now = Date.now() / 1000;
  const age = Math.max(0, now - m.generated_at), alive = age < 30;
  const bits = [h('span', { class: alive ? 'up' : 'dn', text: alive ? '● running · updated ' + Math.round(age) + 's ago' : '● NOT UPDATING for ' + F.dur(age) + ' (is the desk window open and the laptop awake?)' })];
  if (m.errors && now - m.errors.t < 300) bits.push(h('span', { class: 'dn', text: 'DESK ERROR: ' + m.errors.last + ' (see data/errors.log)' }));
  if (f.mayhem_skipped != null) bits.push(h('span', { class: 'dim', text: F.n(f.mayhem_skipped) + ' Mayhem launches ignored' }));
  if (f.source) bits.push(h('span', { class: f.healthy ? '' : 'amb', text: 'feed: ' + (f.mode || f.source) + (f.launches_seen != null ? ' · ' + F.n(f.launches_seen) + ' launches seen' : '') }));
  let next;
  if (k.halted) next = 'halted';
  else if (st.trenches) { const n = st.trenches.stages; next = 'trench buys: ' + (n.new.buys + n.almost.buys + n.migrated.buys) + ' since it started learning'; }
  else next = 'trench buying is off: only the model strategy trades';
  bits.push(h('span', { text: next }));
  if (ISLOCAL && S.src === 'live') bits.push(pxFresh() ? h('span', { class: 'up', text: 'prices live' }) : h('span', { class: 'amb', text: 'prices not live' }));
  if (st.llm && st.llm.on) bits.push(h('span', { class: st.llm.ok ? '' : 'amb', text: 'AI review: ' + st.llm.label }));
  el.textContent = '';
  add(el, bits);
}

function pipeline(d) {
  const p = d.pipeline || { stages: [] };
  // where is the most recent deliberation right now? taken from the real message log, not invented
  let cur = -1, curTok = null;
  const tail = (S.state.bus_tail || []);
  if (S.src === 'live' || d === S.state) {
    const sym = {};                                                       // case -> symbol, from the candidate announcements (their text starts with the symbol)
    tail.forEach(l => { if (l.kind === 'candidate' && l.case) sym[l.case] = (l.text || '').split(' ')[0]; });
    for (let i = tail.length - 1; i >= 0 && cur < 0; i--) { const l = tail[i]; if (l.case && STAGE_OF_KIND[l.kind] != null) { cur = STAGE_OF_KIND[l.kind]; curTok = sym[l.case] || (l.text || '').split(':')[0]; } }
  }
  return panel('Sniper pipeline', 'each stage is one agent; counts are real decisions since the run began', h('div', null,
    h('div', { class: 'pstat' }, h('span', { title: 'every new pair is looked at twice: 2 and 5 minutes after launch' }, h('b', { text: F.n(p.checked) }), 'decision points checked'), h('span', null, h('b', { class: 'up', text: F.n(p.sniped) }), 'sniped (paper)'),
      h('span', null, h('b', { class: 'dn', text: F.n(p.rejected) }), 'rejected'), h('span', null, h('b', { text: F.n(p.new_pairs) }), 'new pairs seen (×2 ages)'),
      p.missed_window ? h('span', { title: 'live only: the free API budget could not fetch these in time' }, h('b', { class: 'amb', text: F.n(p.missed_window) }), 'missed window') : null),
    h('div', { class: 'pipe' }, p.stages.map((st, i) => h('div', { class: 'stage' + (i === cur ? ' cur' : '') },
      i === cur && curTok ? h('div', { class: 'tok', text: curTok }) : null,
      h('div', { class: 'sl', text: st.label }), h('div', { class: 'sa', text: st.agent }),
      h('div', { class: 'sn' }, F.n(st.pass), h('small', { text: ' / ' + F.n(st.in) })),
      h('div', { class: 'bar' }, h('i', { style: `width:${st.in ? Math.max(1, 100 * st.pass / st.in) : 0}%` })))))), { live: S.src === 'live' });
}

function tokCard(c) {
  if (!c) return null;
  const clickCase = c.case || null;
  return h('div', { class: 'tc', onclick: () => { if (clickCase) openCase(clickCase); } },
    avatar(c.symbol, c.mint),
    h('div', { style: 'min-width:0' },
      h('div', { class: 's' }, h('span', { class: 'sym', text: c.symbol || F.short(c.mint) }), c.mayhem ? h('span', { class: 'badge MAYHEM', title: 'Mayhem-mode launch: the desk never buys these', text: 'MAYHEM' }) : null, c.status ? h('span', { class: 'badge ' + c.status, text: c.status }) : null, c.T ? h('span', { class: 'dim mono', style: 'font-size:10px', text: 'T' + c.T }) : null),
      h('div', { class: 'nm', text: c.name || '' }),
      h('div', { class: 'm' }, h('span', null, 'MC ', liveEl(h('b', { text: c.mcap_usd != null ? '$' + F.k(c.mcap_usd) : '–' }), 'mcap', c.mint)), h('span', null, 'VOL ', h('b', { text: c.vol_usd != null ? '$' + F.k(c.vol_usd) : '–' })),
        h('span', null, 'TX ', h('b', { text: c.tx != null ? F.n(c.tx) : '–' })), c.p_grad != null ? h('span', null, 'P(GRAD) ', h('b', { class: 'amb', text: (c.p_grad * 100).toFixed(1) + '%' })) : null),
      c.why ? h('div', { class: 'dim', style: 'font-size:10.5px;margin-top:3px;font-family:var(--mono)', text: (c.fail ? c.fail + ': ' : '') + c.why }) : null,
      c.curve != null ? h('div', { class: 'curvebar' }, h('i', { style: `width:${Math.min(100, c.curve)}%` })) : null),
    h('div', { class: 'r' }, h('div', { text: c.age_s != null ? F.dur(c.age_s) : '' }), c.curve != null ? h('div', { text: c.curve.toFixed(0) + '%' }) : null));
}
function cardList(list, emptyMsg) {
  const cards = (list || []).map(tokCard).filter(Boolean);
  return h('div', { class: 'cards' }, cards.length ? cards : h('div', { class: 'empty', text: emptyMsg }));
}

function chartPanel(d) {
  const f = d.focus, pos = (d.positions || [])[0];
  const head = h('div', { class: 'chead' });
  let body;
  if (!f) {
    body = h('div', { class: 'empty', text: 'No position yet. The chart shows the swarm\'s latest paper trade once it has one.' });
  } else {
    const holding = f.holding && pos;
    add(head, [h('div', { style: 'display:flex;gap:8px;align-items:center' }, avatar(f.symbol, f.mint), h('div', null, h('div', { class: 'sym', text: (f.symbol || '?') + ' / SOL · 1m' }), h('div', { class: 'ps', text: 'mcap in USD at assumed SOL price · ' + F.short(f.mint) }))),
      h('div', { style: 'text-align:right' }, holding ? h('span', { class: 'badge HOLDING', text: 'HOLDING' }) : h('span', { class: 'badge', text: 'LAST TRADE' }))]);
    const cv = h('canvas', { id: 'cv-focus', height: '250', 'data-kind': 'candles' });
    body = h('div', null, cv, ticket(f, pos), exitRules());
  }
  return panel('Chart & ticket', 'candles are 1-minute bars from the feed; markers are the paper fills', h('div', null, head, body));
}

function ticket(f, pos) {
  if (!pos || !f.holding) {
    const last = (S.state.trades || []).find(t => t.case === f.case) || (S.state.trades || [])[0];
    if (!last) return h('div', { class: 'ticket' }, h('div', { class: 'mut', text: 'No open position.' }));
    return h('div', { class: 'ticket' }, h('div', { class: 'row' }, h('span', { text: 'Closed' }), h('b', { class: last.pnl_usd >= 0 ? 'up' : 'dn', text: F.sgn(last.pnl_usd) + ' (' + F.pct(last.ret) + ')' })),
      h('div', { class: 'row' }, h('span', { text: 'Exit reason' }), h('b', { text: last.reason })), h('div', { class: 'row' }, h('span', { text: 'Held' }), h('b', { text: F.dur(last.hold_s) })));
  }
  const up = (pos.pnl_pct || 0) >= 0;
  return h('div', { class: 'ticket' },
    h('div', { class: 'row' }, h('span', { text: 'AUTO · paper market order' }), h('span', { class: 'dim', text: 'no MEV, no failed txs modelled' })),
    liveEl(h('div', { class: 'pnlbig ' + (up ? 'up' : 'dn'), text: F.pct(pos.pnl_pct, 2) }), 'pct2', pos.case),
    h('div', { class: 'row' }, h('span', { text: 'Entry MC → now' }), liveEl(h('b', { text: '$' + F.k(pos.entry_mcap_usd) + ' → $' + F.k(pos.mcap_usd) }), 'entrynow', pos.case)),
    h('div', { class: 'row' }, h('span', { text: 'Value / cost' }), liveEl(h('b', { text: F.usd(pos.value_usd) + ' / ' + F.usd(pos.cost_usd) }), 'valuecost', pos.case)),
    h('div', { class: 'row' }, h('span', { text: 'PnL' }), liveEl(h('b', { class: up ? 'up' : 'dn', text: F.sgn(pos.pnl_usd) }), 'pnl', pos.case)),
    h('div', { class: 'row' }, h('span', { text: 'Held / curve' }), h('b', { text: F.dur(pos.hold_s) + ' / ' + (pos.curve != null ? pos.curve.toFixed(0) + '%' : '–') })),
    h('div', { class: 'row' }, h('span', { text: 'Stop price' }), h('b', { class: 'mono', text: pos.stop_price != null ? pos.stop_price.toExponential(3) : '–' })));
}
function exitRules() {
  const r = ((S.state.model_lab || {}).exit_rule) || null;
  if (!r) return null;
  return h('div', { class: 'rules' }, h('div', null, 'curve exit ≥ ', h('b', { text: r.curve_exit_pct + '%' })), h('div', null, 'trailing stop ', h('b', { text: (r.trail_pullback * 100).toFixed(0) + '% from peak' })),
    h('div', null, 'hard stop ', h('b', { text: (r.hard_stop * 100).toFixed(0) + '% below entry' })), h('div', null, 'time stop ', h('b', { text: r.max_hold_min + ' min' })));
}

function bannerPanel(d) {
  const b = (d.banners || []).slice(0, 5);
  return panel('Results', 'latest closed paper trades', b.length ? h('div', null, b.map(x => h('div', { class: 'banner ' + x.kind }, h('span', { text: (x.kind === 'SOLD' ? 'SOLD ' : 'STOPPED ') + x.symbol }), h('span', { text: F.sgn(x.pnl_usd) + ' · ' + F.pct(x.ret) + ' · ' + x.reason })))) : h('div', { class: 'empty', text: 'No closed trades yet.' }));
}

function trendingPanel(d) {
  const tr = d.trending || (S.state.trending) || {};
  const win = ['5M', '1H', '4H', '12H'];
  const rows = (tr[S.trendWin] || []);
  return panel('Trending', 'ranked by volume in the window; trade counts show – when the feed has none', h('div', null,
    h('div', { class: 'seg', style: 'margin-bottom:8px' }, win.map(w => h('button', { class: S.trendWin === w ? 'on' : '', onclick: () => { S.trendWin = w; render(); }, text: w }))),
    h('div', { class: 'scroll', style: 'max-height:300px' }, h('table', { class: 'tbl' },
      h('thead', null, h('tr', null, ['TOKEN', 'MC', 'VOL', 'TX', 'CHG', 'CURVE'].map((x, i) => h('th', { class: i ? 'num' : '', text: x })))),
      h('tbody', null, rows.length ? rows.map(r => h('tr', null, h('td', { text: r.symbol }), h('td', { class: 'num', text: r.mcap_usd != null ? '$' + F.k(r.mcap_usd) : '–' }), h('td', { class: 'num', text: '$' + F.k(r.vol_usd) }),
        h('td', { class: 'num', text: r.tx != null ? F.n(r.tx) : '–' }), h('td', { class: 'num ' + (r.chg >= 0 ? 'up' : 'dn'), text: r.chg != null ? F.pct(r.chg) : '–' }), h('td', { class: 'num', text: r.curve != null ? r.curve.toFixed(0) + '%' : '–' }))) : h('tr', null, h('td', { colspan: 6, class: 'empty', text: 'No bars in this window.' })))))));
}

function bottomPanel(d) {
  const st = S.state;
  const tabs = [['tx', 'Transactions'], ['pos', 'My positions'], ['lau', 'Serial launchers']];
  let body;
  if (S.botTab === 'tx') {
    const tx = d.transactions || st.transactions || [];
    body = h('div', { class: 'scroll', style: 'max-height:300px' }, h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['TIME', 'SIDE', 'TOKEN', 'USD', 'FEE', 'TIP', 'IMPACT', 'WHY'].map((x, i) => h('th', { class: i > 2 && i < 7 ? 'num' : '', text: x })))),
      h('tbody', null, tx.length ? tx.map(t => h('tr', { class: 'click', onclick: () => openCase(t.case) }, h('td', { text: F.hms(t.t) }), h('td', { class: t.side === 'buy' ? 'up' : 'dn', text: t.side.toUpperCase() }), h('td', { text: t.symbol }),
        h('td', { class: 'num', text: F.usd(t.usd) }), h('td', { class: 'num', text: F.usd(t.fee_usd) }), h('td', { class: 'num', text: F.usd(t.tip_usd) }), h('td', { class: 'num', text: (t.impact_bps || 0).toFixed(0) + 'bp' }), h('td', { text: t.reason }))) : h('tr', null, h('td', { colspan: 8, class: 'empty', text: 'No fills yet.' })))));
  } else if (S.botTab === 'pos') {
    const ps = d.positions || [];
    body = h('div', { class: 'cards' }, ps.length ? ps.map(p => h('div', { class: 'tc', onclick: () => openCase(p.case) }, avatar(p.symbol, p.mint),
      h('div', null, h('div', { class: 's' }, h('span', { class: 'sym', text: p.symbol }), h('span', { class: 'badge HOLDING', text: 'HOLDING' }), laneTag(p)), h('div', { class: 'm' }, h('span', null, 'entry $', h('b', { text: F.k(p.entry_mcap_usd) })), h('span', null, 'now ', liveEl(h('b', { text: '$' + F.k(p.mcap_usd) }), 'now', p.case)), h('span', null, F.dur(p.hold_s)))),
      h('div', { class: 'r' }, liveEl(h('div', { class: (p.pnl_pct >= 0 ? 'up' : 'dn'), text: F.pct(p.pnl_pct) }), 'pct', p.case), liveEl(h('div', { text: F.sgn(p.pnl_usd) }), 'pnl', p.case)))) : h('div', { class: 'empty', text: 'No open positions.' }));
  } else {
    const la = d.launchers || st.launchers || [];
    body = h('div', { class: 'scroll', style: 'max-height:300px' }, h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['CREATOR', 'LAUNCHES (12H)', 'PAST TOKENS', 'PAST RUGS'].map((x, i) => h('th', { class: i ? 'num' : '', text: x })))),
      h('tbody', null, la.length ? la.map(c => h('tr', null, h('td', { text: c.creator }), h('td', { class: 'num', text: F.n(c.launches_12h) }), h('td', { class: 'num', text: c.past_tokens != null ? F.n(c.past_tokens) : '–' }), h('td', { class: 'num ' + (c.past_rugs > 0 ? 'dn' : ''), text: c.past_rugs != null ? F.n(c.past_rugs) : '–' }))) : h('tr', null, h('td', { colspan: 4, class: 'empty', text: 'No creator data yet.' })))));
  }
  return panel('Activity', 'fees, tips and price impact are charged on every paper fill', h('div', null, h('div', { class: 'seg', style: 'margin-bottom:8px' }, tabs.map(([k, l]) => h('button', { class: S.botTab === k ? 'on' : '', onclick: () => { S.botTab = k; render(); }, text: l }))), body));
}

function replayBar() {
  const fr = S.frames, i = Math.min(S.fi, fr.length - 1);
  const f = fr[i];
  return h('div', { class: 'rbar' },
    h('button', { onclick: () => { S.playing = !S.playing; tickPlay(); render(); }, text: S.playing ? '❚❚ pause' : '▶ play' }),
    h('input', { type: 'range', min: 0, max: fr.length - 1, value: i, onchange: (e) => { S.fi = +e.target.value; S.playing = false; render(); } }),
    h('div', { class: 'tl', text: 'REPLAY · ' + F.clock(f.meta.sim_time) + ' · frame ' + (i + 1) + '/' + fr.length + ' · historical data, not live' }));
}
function tickPlay() {
  clearTimeout(S._pt);
  if (!S.playing) return;
  S._pt = setTimeout(() => { if (S.fi >= S.frames.length - 1) { S.playing = false; render(); return; } S.fi++; render(); tickPlay(); }, 700);
}

// ---------------------------------------------------------------- canvases
function drawCharts() {
  const cv = document.getElementById('cv-focus');
  if (cv) { const d = desk(); if (d.focus) drawCandles(cv, d.focus); }
  document.querySelectorAll('canvas[data-eq]').forEach(c => drawEquity(c, JSON.parse(c.getAttribute('data-eq')), +c.getAttribute('data-base')));
  document.querySelectorAll('canvas[data-path]').forEach(c => { const p = (S.state.paths || []).find(x => x.case === c.getAttribute('data-path')); if (p) drawCandles(c, p); });
}
function fitCanvas(cv) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth || 400, hgt = +cv.getAttribute('height') || 240;
  cv.width = w * dpr; cv.height = hgt * dpr; cv.style.height = hgt + 'px';
  const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); return { g, w, h: hgt };
}
function drawCandles(cv, f) {
  const { g, w, h: H } = fitCanvas(cv);
  g.clearRect(0, 0, w, H);
  const cs = f.candles || [];
  if (!cs.length) { g.fillStyle = '#6f6154'; g.font = '12px monospace'; g.fillText('no candles yet', 12, 24); return; }
  const k = SUPPLY * sol(), padR = 62, padB = 18, padT = 8, vh = 0.2 * (H - padB - padT), ph = H - padB - padT - vh - 6, pw = w - padR - 6;
  const lo = Math.min(...cs.map(c => c[3])) * k, hi = Math.max(...cs.map(c => c[2])) * k, span = (hi - lo) || hi * 0.1 || 1;
  const y = (v) => padT + ph * (1 - (v * k - lo) / span);
  const n = cs.length, step = pw / Math.max(n, 30), bw = Math.max(2, step * 0.62);
  const x = (i) => 4 + i * step + step / 2;
  g.strokeStyle = '#2b2019'; g.fillStyle = '#6f6154'; g.font = '10px monospace'; g.lineWidth = 1;
  for (let i = 0; i <= 4; i++) { const v = lo + span * i / 4, yy = padT + ph * (1 - i / 4); g.beginPath(); g.moveTo(0, yy); g.lineTo(w - padR, yy); g.stroke(); g.fillText('$' + F.k(v), w - padR + 4, yy + 3); }
  const vmax = Math.max(...cs.map(c => c[5] || 0)) || 1;
  cs.forEach((c, i) => {
    const up = c[4] >= c[1], col = up ? '#35d68a' : '#ff5b5b';
    g.strokeStyle = col; g.fillStyle = col;
    g.beginPath(); g.moveTo(x(i), y(c[2])); g.lineTo(x(i), y(c[3])); g.stroke();
    const t = y(Math.max(c[1], c[4])), b = y(Math.min(c[1], c[4])); g.fillRect(x(i) - bw / 2, t, bw, Math.max(1, b - t));
    g.globalAlpha = .35; const vhh = vh * (c[5] || 0) / vmax; g.fillRect(x(i) - bw / 2, H - padB - vhh, bw, vhh); g.globalAlpha = 1;
  });
  // 5-bar moving average of the close
  g.strokeStyle = '#ffa21f'; g.lineWidth = 1.4; g.beginPath();
  cs.forEach((c, i) => { const a = cs.slice(Math.max(0, i - 4), i + 1); const m = a.reduce((s, q) => s + q[4], 0) / a.length; i ? g.lineTo(x(i), y(m)) : g.moveTo(x(i), y(m)); }); g.stroke(); g.lineWidth = 1;
  if (f.entry_price) { const yy = y(f.entry_price); g.setLineDash([5, 4]); g.strokeStyle = '#ffd27a'; g.beginPath(); g.moveTo(0, yy); g.lineTo(w - padR, yy); g.stroke(); g.setLineDash([]); g.fillStyle = '#ffd27a'; g.fillText('ENTRY', w - padR + 4, yy - 3); }
  const t0 = cs[0][0];
  (f.markers || []).forEach(m => {
    const i = Math.max(0, Math.min(n - 1, Math.floor((m.t - t0) / 60))), buy = m.side === 'buy', xx = x(i), yy = y(m.price);
    g.fillStyle = buy ? '#35d68a' : '#ff5b5b'; g.strokeStyle = '#0a0705'; g.beginPath();
    if (buy) { g.moveTo(xx, yy - 3); g.lineTo(xx - 6, yy + 9); g.lineTo(xx + 6, yy + 9); } else { g.moveTo(xx, yy + 3); g.lineTo(xx - 6, yy - 9); g.lineTo(xx + 6, yy - 9); }
    g.closePath(); g.fill(); g.stroke(); g.fillStyle = '#f3e9dc'; g.fillText(buy ? 'BUY' : 'SELL', xx - 11, buy ? yy + 21 : yy - 13);
  });
  g.fillStyle = '#6f6154'; g.fillText('age ' + Math.round((cs[n - 1][0] - t0) / 60) + 'm', 4, H - 4);
}
function drawEquity(cv, pts, base) {
  const { g, w, h: H } = fitCanvas(cv); g.clearRect(0, 0, w, H);
  if (!pts || pts.length < 2) { g.fillStyle = '#6f6154'; g.font = '12px monospace'; g.fillText('equity curve appears after the first trades', 12, 24); return; }
  const ys = pts.map(p => p[1]).concat([base]), lo = Math.min(...ys) * 0.995, hi = Math.max(...ys) * 1.005, t0 = pts[0][0], t1 = pts[pts.length - 1][0] || t0 + 1;
  const X = (t) => 6 + (w - 70) * (t - t0) / ((t1 - t0) || 1), Y = (v) => 8 + (H - 22) * (1 - (v - lo) / ((hi - lo) || 1));
  g.strokeStyle = '#3a2b20'; g.setLineDash([4, 4]); g.beginPath(); g.moveTo(0, Y(base)); g.lineTo(w - 62, Y(base)); g.stroke(); g.setLineDash([]);
  g.fillStyle = '#6f6154'; g.font = '10px monospace'; g.fillText(F.usd(base, 0) + ' start', w - 60, Y(base) + 3);
  g.strokeStyle = pts[pts.length - 1][1] >= base ? '#35d68a' : '#ff5b5b'; g.lineWidth = 2; g.beginPath(); pts.forEach((p, i) => i ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1]))); g.stroke();
  g.fillStyle = '#f3e9dc'; g.fillText(F.usd(pts[pts.length - 1][1]), w - 60, Y(pts[pts.length - 1][1]) + 3);
  g.fillStyle = '#6f6154'; g.fillText(F.clock(t0).slice(0, 11), 4, H - 3); g.fillText(F.clock(t1).slice(0, 11), w - 130, H - 3);
}

// ---------------------------------------------------------------- AGENT BUS
function agentColor(name) { const nd = ((S.state.network || {}).nodes || []).find(n => n.name === name); const base = nd ? KIND_HUE[nd.kind] : 30; return `hsl(${(base + hue(name) % 40) % 360} 78% 62%)`; }
function openCase(c) { if (!c) return; S.selCase = c; S.rightPane = 'thread'; S.tab = 'bus'; render(); }
function tabBus(body) {
  const st = S.state;
  body.appendChild(h('div', { class: 'bus' },
    h('div', { style: 'display:flex;flex-direction:column;gap:12px;min-width:0' }, networkPanel(st), conversationsPanel(st)),
    busRight(st)));
}
function networkPanel(st) {
  const net = st.network || { nodes: [], edges: [] };
  const N = net.nodes, W = 420, Hh = 400, cx = W / 2, cy = Hh / 2, R = 150;
  const pos = {}; N.forEach((n, i) => { const a = -Math.PI / 2 + 2 * Math.PI * i / N.length; pos[n.name] = [cx + R * Math.cos(a), cy + R * Math.sin(a)]; });
  const maxn = Math.max(1, ...net.edges.map(e => e.n));
  const svg = s('svg', { viewBox: `0 0 ${W} ${Hh}`, class: 'netsvg' });
  net.edges.forEach(e => { const a = pos[e.from], b = pos[e.to]; if (!a || !b) return; svg.appendChild(s('line', { x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: '#ffa21f', 'stroke-opacity': (0.12 + 0.6 * Math.log1p(e.n) / Math.log1p(maxn)).toFixed(2), 'stroke-width': (0.6 + 3.2 * Math.log1p(e.n) / Math.log1p(maxn)).toFixed(2) }, s('title', {}, `${e.from} → ${e.to}: ${F.n(e.n)} messages`))); });
  N.forEach(n => { const [x, y] = pos[n.name], on = S.onlyAgents.has(n.name);
    const g = s('g', { style: 'cursor:pointer' }, s('circle', { cx: x, cy: y, r: 17, fill: agentColor(n.name), stroke: on ? '#fff' : '#0a0705', 'stroke-width': on ? 3 : 2 }),
      s('text', { x, y: y + 3.5, 'text-anchor': 'middle', 'font-size': 9.5, 'font-weight': 800, fill: '#140a03' }, n.name.slice(0, 1)),
      s('text', { x, y: y + (y > cy ? 32 : -24), 'text-anchor': 'middle', 'font-size': 9.5, fill: '#f3e9dc' }, n.name),
      s('title', {}, `${n.name} (${n.kind})\n${n.role}\nreceived ${F.n(n.received)} · sent ${F.n(n.sent)} · errors ${n.errors}`));
    g.addEventListener('click', () => { S.onlyAgents.has(n.name) ? S.onlyAgents.delete(n.name) : S.onlyAgents.add(n.name); S.rightPane = 'feed'; render(); });
    svg.appendChild(g); });
  return panel('Who talks to whom', 'line width = messages exchanged · click an agent to filter the feed', h('div', null, svg, h('div', { class: 'note', text: `${F.n(net.messages_total)} messages on the bus so far. Agents never call each other directly: they publish typed messages and the bus delivers them in order.` })));
}
function conversationsPanel(st) {
  const dl = st.dialogues || {}, trades = {}; (st.trades || []).forEach(t => trades[t.case] = t);
  const keys = Object.keys(dl);
  const rows = keys.map(c => { const d = dl[c], t = trades[c]; return h('tr', { class: 'click', onclick: () => openCase(c) }, h('td', { text: d.symbol }), h('td', { text: 'T' + (d.T || '?') }),
    h('td', { class: t ? (t.pnl_usd >= 0 ? 'up' : 'dn') : (d.open ? 'amb' : 'mut'), text: t ? F.sgn(t.pnl_usd) : d.open ? 'OPEN' : (d.first_fail ? 'blocked: ' + d.first_fail : 'skipped') })); });
  return panel('Conversations', 'whole deliberations behind trades, open positions and near misses', h('div', { class: 'scroll', style: 'max-height:280px' }, h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['TOKEN', 'AGE', 'RESULT'].map(x => h('th', { text: x })))), h('tbody', null, rows.length ? rows : h('tr', null, h('td', { colspan: 3, class: 'empty', text: 'No kept conversations yet.' }))))));
}
function busRight(st) {
  const seg = h('div', { class: 'seg' }, [['feed', 'Live feed'], ['thread', 'Conversation']].map(([k, l]) => h('button', { class: S.rightPane === k ? 'on' : '', onclick: () => { S.rightPane = k; render(); }, text: l })));
  return panel(S.rightPane === 'feed' ? 'Agent bus · every message' : 'Conversation', S.rightPane === 'feed' ? 'the typed messages the agents actually exchanged, newest first (click a line for the raw payload)' : 'in order, with each agent\'s raw payload', h('div', null, h('div', { style: 'margin-bottom:8px' }, seg), S.rightPane === 'feed' ? feed(st) : thread(st)), { live: S.src === 'live' });
}
function allMessages(st) {                  // the recent tail plus every line of every saved conversation, de-duplicated by message id
  const seen = new Set(), out = [];
  const take = (l) => { if (l && !seen.has(l.id)) { seen.add(l.id); out.push(l); } };
  (st.bus_tail || []).forEach(take);
  Object.keys(st.dialogues || {}).forEach(c => (st.dialogues[c].lines || []).forEach(take));
  return out.sort((a, b) => a.id - b.id);
}
function feed(st) {
  const all = allMessages(st);
  const kinds = {}; all.forEach(l => kinds[l.kind] = (kinds[l.kind] || 0) + 1);
  const q = S.q.trim().toLowerCase();
  const lines = all.filter(l => !S.hideKinds.has(l.kind) && (!S.onlyAgents.size || S.onlyAgents.has(l.from) || (l.to && S.onlyAgents.has(l.to))) &&
    (!q || (l.text + ' ' + (l.case || '') + ' ' + l.from + ' ' + l.kind).toLowerCase().includes(q))).slice(-300).reverse();
  const bar = h('div', { class: 'filters' },
    h('input', { id: 'q', type: 'text', placeholder: 'search text, token, case id…', value: S.q, oninput: (e) => { S.q = e.target.value; clearTimeout(S._qt); S._qt = setTimeout(render, 250); } }),
    S.onlyAgents.size ? h('button', { class: 'fb on', onclick: () => { S.onlyAgents.clear(); render(); }, text: 'agents: ' + [...S.onlyAgents].map(x => x.slice(0, 1)).join(' ') + ' ✕' }) : null);
  const kb = h('div', { class: 'filters' }, Object.keys(kinds).sort((a, b) => kinds[b] - kinds[a]).map(k => h('button', { class: 'fb' + (S.hideKinds.has(k) ? '' : ' on'), title: S.hideKinds.has(k) ? 'hidden: click to show' : 'shown: click to hide', onclick: () => { S.hideKinds.has(k) ? S.hideKinds.delete(k) : S.hideKinds.add(k); render(); }, text: k + ' ' + kinds[k] })));
  const list = h('div', { class: 'feed' }, lines.length ? lines.map(msgLine) : h('div', { class: 'empty', text: 'No messages match. (Per-token "outcome" logs are hidden by default; turn them on above.)' }));
  return h('div', null, bar, kb, list, h('div', { class: 'note', style: 'margin-top:6px', text: `showing ${lines.length} of ${all.length} messages kept in this snapshot (the recent tail plus every saved conversation)` }));
}
function msgLine(l) {
  const open = S.openMsgs.has(l.id);
  return h('div', { class: 'ml', onclick: (e) => { if (e.target.closest('a,.case')) return; open ? S.openMsgs.delete(l.id) : S.openMsgs.add(l.id); render(); } },
    h('div', { class: 'h' }, h('span', { text: F.hms(l.t) }), h('span', { class: 'dot', style: 'background:' + agentColor(l.from) }), h('span', { class: 'who', style: 'color:' + agentColor(l.from), text: l.from }),
      h('span', { text: '→ ' + (l.to || 'all') }), h('span', { class: 'kb ' + l.kind, text: l.kind }), l.case ? h('a', { class: 'case', href: '#', onclick: (e) => { e.preventDefault(); openCase(l.case); }, text: F.short(l.case.split(':')[0]) + ':' + l.case.split(':')[1] }) : null, h('span', { text: '#' + l.id })),
    h('div', { class: 't', text: l.text }), open ? h('pre', { text: JSON.stringify(l.payload, null, 2) }) : null);
}
function thread(st) {
  let dl = (st.dialogues || {})[S.selCase];
  if (S.selCase && !dl) {                                   // not a kept conversation: rebuild what we can from the recent message tail
    const ls = (st.bus_tail || []).filter(l => l.case === S.selCase);
    if (ls.length) { const sc = (ls.find(l => l.kind === 'scores') || {}).payload || {}; dl = { symbol: (ls[0].text || '').split(':')[0], mint: (ls[0].payload || {}).mint, T: S.selCase.split(':')[1], gates: null, open: false, lines: ls, partial: true }; }
  }
  if (!S.selCase || !dl) return h('div', { class: 'empty', text: S.selCase ? 'That conversation is no longer kept in this snapshot (only open positions, recent trades and recent near misses are). The append-only data/trade_log.jsonl has every trade\'s full conversation.' : 'Pick a trade, position or message to read the whole conversation.' });
  const t = (st.trades || []).find(x => x.case === S.selCase);
  const gates = dl.gates || {};
  const head = h('div', { style: 'margin-bottom:8px' }, dl.partial ? h('div', { class: 'note', text: 'Partial: only the messages still in the recent tail.' }) : null,
    h('div', { style: 'display:flex;gap:10px;align-items:center' }, avatar(dl.symbol, dl.mint), h('div', null, h('b', { class: 'mono', text: dl.symbol + ' · decision age T=' + dl.T + 's' }), h('div', { class: 'ps mono', text: S.selCase }))),
    h('div', { class: 'gates' }, Object.keys(gates).map(g => h('span', { class: 'gate ' + (gates[g] ? 'ok' : 'no'), text: (gates[g] ? '✓ ' : '✕ ') + g })),
      t ? h('span', { class: 'gate ' + (t.pnl_usd >= 0 ? 'ok' : 'no'), text: 'closed ' + F.sgn(t.pnl_usd) + ' (' + F.pct(t.ret) + ') · ' + t.reason }) : dl.open ? h('span', { class: 'gate ok', text: 'position open' }) : null));
  return h('div', null, head, h('div', { class: 'thread' }, dl.lines.map(l => {
    const key = 'm' + l.id, open = S.openMsgs.has(key);
    return h('div', { class: 'msg' }, h('div', { class: 'av', style: 'background:' + agentColor(l.from), text: l.from.slice(0, 1) }),
      h('div', { class: 'bub' }, h('div', { class: 'h' }, h('b', { style: 'color:' + agentColor(l.from), text: l.from }), h('span', { text: '→ ' + (l.to || 'all') }), h('span', { class: 'kb ' + l.kind, text: l.kind }), h('span', { text: F.hms(l.t) })),
        h('div', { class: 't', text: l.text }),
        h('details', open ? { open: true, ontoggle: (e) => { if (!e.target.open) S.openMsgs.delete(key); } } : { ontoggle: (e) => { if (e.target.open) S.openMsgs.add(key); } }, h('summary', { text: 'raw payload' }), h('pre', { text: JSON.stringify(l.payload, null, 2) }))));
  })));
}

// ---------------------------------------------------------------- TRADES
function tabTrades(body) {
  const st = S.state, e = st.edge || {}, b = st.balance, trades = st.trades || [];
  body.appendChild(h('div', { class: 'grid g2' },
    panel('Scorecard', 'every number below is computed from the paper broker\'s closed trades', h('div', null, h('div', { class: 'kpi' },
      kpi('Trades', F.n(b.n_trades)), kpi('Win rate', e.hit_rate != null ? F.pct0(e.hit_rate, 0) : '–'), kpi('Mean / trade', F.pct(e.mean_ret), e.mean_ret >= 0 ? 'up' : 'dn'), kpi('Median / trade', F.pct(e.median_ret)),
      kpi('Profit factor', e.profit_factor != null ? e.profit_factor.toFixed(2) : '–'), kpi('Realized', F.sgn(b.realized_usd), b.realized_usd >= 0 ? 'up' : 'dn')), ciBar(e))),
    panel('Equity curve', 'paper equity over time (marked to market)', h('canvas', { height: '210', 'data-eq': JSON.stringify(e.equity_curve || []), 'data-base': b.start_usd }))));
  body.appendChild(h('div', { style: 'height:12px' }));
  // exit reasons, computed here from the trade list
  const by = {}; trades.forEach(t => { const r = by[t.reason] = by[t.reason] || { n: 0, sum: 0, w: 0 }; r.n++; r.sum += t.ret; r.w += t.pnl_usd > 0 ? 1 : 0; });
  body.appendChild(h('div', { class: 'grid g2' },
    panel('How trades ended', 'exit reasons from M.E.R.C.U.R.Y', h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['REASON', 'N', 'WIN', 'MEAN RET'].map((x, i) => h('th', { class: i ? 'num' : '', text: x })))),
      h('tbody', null, Object.keys(by).sort((a, c) => by[c].n - by[a].n).map(k => h('tr', null, h('td', { text: k }), h('td', { class: 'num', text: by[k].n }), h('td', { class: 'num', text: F.pct0(by[k].w / by[k].n, 0) }), h('td', { class: 'num ' + (by[k].sum >= 0 ? 'up' : 'dn'), text: F.pct(by[k].sum / by[k].n) })))))),
    panel('Open positions', 'marked at the latest price, before the selling fee', h('div', { class: 'cards', style: 'max-height:240px' }, (st.positions || []).length ? st.positions.map(p => h('div', { class: 'tc', onclick: () => openCase(p.case) }, avatar(p.symbol, p.mint),
      h('div', null, h('div', { class: 's', text: p.symbol }), h('div', { class: 'm' }, h('span', null, 'cost ', h('b', { text: F.usd(p.cost_usd) })), h('span', null, 'value ', liveEl(h('b', { text: F.usd(p.value_usd) }), 'value', p.case)), h('span', { text: F.dur(p.hold_s) }))),
      h('div', { class: 'r' }, liveEl(h('div', { class: p.pnl_pct >= 0 ? 'up' : 'dn', text: F.pct(p.pnl_pct) }), 'pct', p.case)))) : h('div', { class: 'empty', text: 'Flat: no open positions.' })))));
  body.appendChild(h('div', { style: 'height:12px' }));
  const sel = S.tradeSel && trades.find(t => t.case === S.tradeSel);
  body.appendChild(panel('Every paper trade', `${trades.length} shown (newest first) · full history is in data/trade_log.jsonl · click a row for the chart and what the bots said`, h('div', null,
    h('div', { class: 'scroll', style: 'max-height:420px' }, h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['OPENED', 'TOKEN', 'COST', 'PNL', 'RETURN', 'HELD', 'EXIT'].map((x, i) => h('th', { class: i > 1 && i < 6 ? 'num' : '', text: x })))),
      h('tbody', null, trades.map(t => h('tr', { class: 'click', onclick: () => { S.tradeSel = t.case; render(); } }, h('td', { text: F.clock(t.opened_t) }), h('td', null, t.symbol + ' ', laneTag(t)), h('td', { class: 'num', text: F.usd(t.cost_usd) }),
        h('td', { class: 'num ' + (t.pnl_usd >= 0 ? 'up' : 'dn'), text: F.sgn(t.pnl_usd) }), h('td', { class: 'num ' + (t.ret >= 0 ? 'up' : 'dn'), text: F.pct(t.ret) }), h('td', { class: 'num', text: F.dur(t.hold_s) }), h('td', { text: t.reason })))))),
    sel ? tradeDetail(sel) : null)));
}
function tradeDetail(t) {
  const st = S.state, dl = (st.dialogues || {})[t.case], path = (st.paths || []).find(p => p.case === t.case);
  return h('div', { class: 'ticket', style: 'margin-top:12px' }, h('div', { class: 'pt', style: 'margin-bottom:8px', text: t.symbol + ' · ' + F.clock(t.opened_t) + ' → ' + t.reason }),
    h('div', { class: 'grid g2' }, path ? h('canvas', { height: '230', 'data-path': t.case }) : h('div', { class: 'note', text: 'Candles for this older trade are no longer in the snapshot.' }),
      dl ? h('div', null, h('div', { class: 'gates' }, Object.keys(dl.gates || {}).map(g => h('span', { class: 'gate ' + (dl.gates[g] ? 'ok' : 'no'), text: (dl.gates[g] ? '✓ ' : '✕ ') + g }))),
        h('div', { class: 'thread', style: 'max-height:260px' }, dl.lines.map(l => h('div', { class: 'msg' }, h('div', { class: 'av', style: 'background:' + agentColor(l.from), text: l.from.slice(0, 1) }), h('div', { class: 'bub' }, h('div', { class: 'h' }, h('b', { style: 'color:' + agentColor(l.from), text: l.from }), h('span', { class: 'kb ' + l.kind, text: l.kind }), h('span', { text: F.hms(l.t) })), h('div', { class: 't', text: l.text })))))
        , h('div', { class: 'ps', style: 'margin-top:6px' }, h('a', { href: '#', onclick: (e) => { e.preventDefault(); openCase(t.case); }, text: 'open raw payloads in the Agent bus →' }))) : h('div', { class: 'note', text: 'The conversation for this older trade is only in data/trade_log.jsonl.' })));
}
function kpi(l, v, cls) { return h('div', null, h('div', { class: 'l', text: l }), h('div', { class: 'v ' + (cls || ''), text: v })); }
function ciBar(e) {
  if (e.mean_ret == null || e.ci_lo == null) return h('div', { class: 'note', style: 'margin-top:10px', text: 'No confidence interval yet (needs closed trades).' });
  const lo = Math.min(-0.5, e.ci_lo - 0.05), hi = Math.max(0.5, e.ci_hi + 0.05), p = (v) => (100 * (v - lo) / (hi - lo)).toFixed(1) + '%';
  return h('div', { style: 'margin-top:12px' }, h('div', { class: 'ps', text: `Mean return per trade with a 95% cluster-bootstrap interval (trades from the same creator are not treated as independent)` }),
    h('div', { class: 'ci' }, h('div', { class: 'zero', style: 'left:' + p(0) }), h('div', { class: 'rng', style: `left:${p(e.ci_lo)};width:calc(${p(e.ci_hi)} - ${p(e.ci_lo)});background:${e.ci_lo > 0 ? '#35d68a99' : e.ci_hi < 0 ? '#ff5b5b99' : '#ffa21f88'}` }), h('div', { class: 'dotm', style: 'left:' + p(e.mean_ret) })),
    h('div', { class: 'ps mono', text: `${F.pct(e.ci_lo)}  ·  mean ${F.pct(e.mean_ret)}  ·  ${F.pct(e.ci_hi)}   (the amber line is break-even)` }));
}

// ---------------------------------------------------------------- AGENTS
function tabAgents(body) {
  const st = S.state, net = st.network || { nodes: [], kinds: [] };
  const kinds = {}; (net.kinds || []).forEach(k => (kinds[k.agent] = kinds[k.agent] || []).push(k));
  body.appendChild(h('div', { class: 'note', style: 'margin-bottom:10px', text: 'Design rule: the language models propose and annotate, the ML models score, and the risk agent disposes. The red-team agent can only shrink or veto a position. Only V.E.R.O.N.I.C.A can change policy, and only after A.T.L.A.S validates the change on data it was not fitted on.' }));
  body.appendChild(h('div', { class: 'grid g3' }, net.nodes.map(n => panel(n.name, n.kind.toUpperCase(), h('div', { class: 'ag' },
    h('div', { class: 'rl', text: n.role }),
    h('div', { class: 'st' }, h('span', null, 'received ', h('b', { text: F.n(n.received) })), h('span', null, 'sent ', h('b', { text: F.n(n.sent) })), h('span', null, 'errors ', h('b', { class: n.errors ? 'dn' : '', text: n.errors }))),
    h('div', { class: 'ps', text: n.subscribes && n.subscribes.length ? 'listens to: ' + n.subscribes.join(', ').replace(/^\*$/, 'every message on the bus') : 'no bus subscriptions: reads the market feed directly' }),
    h('div', { class: 'ps', text: 'says:' }), h('div', { class: 'kinds' }, (kinds[n.name] || []).map(k => h('span', { class: 'kb ' + k.kind, text: k.kind + ' ×' + F.k(k.n) }))),
    n.last_error ? h('div', { class: 'dn mono', style: 'font-size:11px', text: 'last error: ' + n.last_error }) : null,
    h('div', { class: 'ps', style: 'cursor:pointer;color:var(--amber)', onclick: () => { S.onlyAgents = new Set([n.name]); S.rightPane = 'feed'; S.tab = 'bus'; render(); }, text: 'read its messages →' })), { style: 'border-left:3px solid ' + agentColor(n.name) }))));
}

// ---------------------------------------------------------------- EVIDENCE
function tabEvidence(body) {
  const st = S.state, ml = st.model_lab || {}, e = st.edge || {}, off = ml.offline_eval || {}, par = S.parity;
  const rankTbl = h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['T', 'AUC', 'PR-AUC', 'BASE', 'LIFT 1%', 'LIFT 5%'].map(x => h('th', { text: x })))),
    h('tbody', null, (off.ranking || []).map(r => h('tr', null, [r.T + 's', r.auc, r.pr_auc, r.base_rate, r.lift_1pct, r.lift_5pct].map(x => h('td', { text: String(x) }))))));
  const tradeTbl = h('table', { class: 'tbl' }, h('thead', null, h('tr', null, ['T', 'SELECTION', 'N', 'MEAN', '95% CI', 'WIN'].map(x => h('th', { text: x })))),
    h('tbody', null, (off.trading || []).map(r => h('tr', null, h('td', { text: r.T + 's' }), h('td', { text: r.selection }), h('td', { text: F.n(r.trades) }),
      h('td', { class: r.mean_pct >= 0 ? 'up' : 'dn', text: r.mean_pct + '%' }), h('td', { text: '[' + r.lo_pct + ', ' + r.hi_pct + ']' }), h('td', { text: r.win_rate })))));
  const verdict = h('div', null,
    h('ul', { class: 'clean' }, (e.reasons || []).map(r => h('li', { text: r })), h('li', { text: e.live_ready_note || '' })), ciBar(e),
    h('div', { class: 'kpi', style: 'margin-top:10px' }, kpi('Traded trades', F.n(e.n_trades)), kpi('Shadow n', F.n(e.shadow_n)), kpi('Shadow mean', F.pct(e.shadow_mean)), kpi('Random baseline', F.pct(e.baseline_mean))));
  const offline = h('div', null, h('div', { class: 'scroll', style: 'max-height:180px' }, rankTbl),
    h('div', { class: 'note', style: 'margin:8px 0', text: 'Ranking works: the models really do find the launches that graduate. Trading it does not: every selection below loses after fees, tips, price impact and the 60-second delay.' }),
    h('div', { class: 'scroll', style: 'max-height:210px' }, tradeTbl));
  const sh = st.shadow;
  if (sh) {
    const off = sh.offline_test || {};
    body.appendChild(panel('Shadow paper test: ' + sh.name, 'runs beside the desk and never touches its balance', h('div', null,
      h('div', { class: 'kpi' }, kpi('Closed', F.n(sh.trades)), kpi('Open', F.n(sh.open)), kpi('Mean return', sh.mean_net == null ? '–' : F.pct(sh.mean_net), sh.mean_net < 0 ? 'dn' : ''),
        kpi('Without best 3', sh.mean_without_best_3 == null ? '–' : F.pct(sh.mean_without_best_3)), kpi('Win rate', sh.win_rate == null ? '–' : F.pct0(sh.win_rate)),
        kpi('Scored', F.n(sh.scored)), kpi('Lost', F.n(sh.lost))),
      h('div', { class: 'note', style: 'margin-top:8px', text: 'Verdict: ' + sh.verdict + (off.picks ? `. On historical test days: ${off.picks} picks, mean ${(100 * off.mean_net).toFixed(1)}%, range ${(100 * off.ci95[0]).toFixed(1)}% to ${(100 * off.ci95[1]).toFixed(1)}%. It was the best of hundreds of setups tried, so expect live results to be worse.` : '') }))));
    body.appendChild(h('div', { style: 'height:12px' }));
  }
  body.appendChild(h('div', { class: 'grid g2' },
    panel("Is there an edge? W.A.R.D.E.N's verdict: " + (e.status || 'collecting').toUpperCase(), 'the swarm benches itself when the interval is proven negative', verdict),
    panel('Offline evaluation', off.source || 'from the ML repo', offline)));
  body.appendChild(h('div', { style: 'height:12px' }));
  body.appendChild(h('div', { class: 'grid g2' },
    panel('Does the swarm match the research code?', 'full test block, replayed through the live agents with no gate and no limits', par ? h('div', null,
      h('div', { class: 'kpi' }, kpi('Offline trades', F.n(par.offline_rows)), kpi('Swarm trades', F.n(par.swarm_closed)), kpi('Same exit reason', F.pct0(par.exit_reason_identical_frac, 2)), kpi('Mean ret offline', F.pct(par.mean_ret_offline, 2)), kpi('Mean ret swarm', F.pct(par.mean_ret_swarm, 2)), kpi('Within 0.5pp', F.pct0(par.within_0_5pp || par['within_0.5pp'], 1))),
      h('div', { class: 'note', style: 'margin-top:8px', text: par.what + ' ' + par.note })) : h('div', { class: 'empty', text: 'data/parity.json not found.' })),
    panel('Model calibration (does 5% mean 5%?)', 'bins of predicted graduation score vs how often those launches really graduated (validation data)', reliability(ml))));
  body.appendChild(h('div', { style: 'height:12px' }));
  body.appendChild(h('div', { class: 'grid g2' },
    panel('Drift & labels', 'population-stability index of live inputs vs training (≥0.25 means a regime shift)', h('div', { class: 'kpi' }, ['120', '300'].map(T => kpi('PSI T=' + T, (ml.psi || {})[T] != null ? ml.psi[T].toFixed(3) : '–', (ml.psi || {})[T] > .25 ? 'dn' : ''))
      .concat(['120', '300'].map(T => kpi('Labels T=' + T, F.n((ml.labels || {})[T])))), kpi('Regime shift', ml.regime_shift ? 'YES' : 'no', ml.regime_shift ? 'dn' : ''))),
    panel('What this paper test does NOT model', 'all of these make real trading worse than the paper result', h('ul', { class: 'clean' },
      ['MEV and sniper competition: other bots buy before you', 'Sandwiching, failed transactions and RPC lag', 'Partial fills and queue position', 'Creator and holder data are not available from the free live feeds, so those inputs are missing live', 'Live uses a random sample of launches (API budget), the research used every launch', 'SOL price is an assumption (shown in the header)'].map(x => h('li', { text: x }))))));
}
function reliability(ml) {
  const rel = ml.reliability || {}; const out = h('div');
  ['120', '300'].forEach(T => {
    const bins = rel[T] || []; if (!bins.length) return;
    out.appendChild(h('div', { class: 'ps', style: 'margin:8px 0 4px', text: 'T = ' + T + ' s' }));
    const mx = Math.max(0.05, ...bins.map(b => b.wilson_hi || b.rate));
    bins.forEach(b => { const mid = (b.lo + b.hi) / 2; out.appendChild(h('div', { class: 'rel' }, h('span', { text: 'p≈' + (mid * 100).toFixed(1) + '%' }),
      h('div', { class: 'b', title: `n=${b.n} · observed ${(b.rate * 100).toFixed(2)}% [${(b.wilson_lo * 100).toFixed(2)}, ${(b.wilson_hi * 100).toFixed(2)}]` }, h('i', { style: `width:${100 * b.rate / mx}%` }), h('u', { style: `left:${100 * mid / mx}%` })),
      h('span', { text: (b.rate * 100).toFixed(1) + '%' }))); });
  });
  out.appendChild(h('div', { class: 'note', style: 'margin-top:6px', text: 'Bar = how often launches in that score bin really graduated; white tick = the score itself. Ticks sitting on the bar end mean the score is honest.' }));
  return out;
}

// ---------------------------------------------------------------- LEARNING
function tabLearning(body) {
  const st = S.state, ml = st.model_lab || {}, props = ml.proposals || [], vals = {}; (ml.validations || []).forEach(v => vals[v.pid] = v);
  body.appendChild(h('div', { class: 'note', style: 'margin-bottom:10px', text: 'The loop: E.V.O.L.V.E labels every launch 75 minutes after the decision, fits recalibrations and exit-rule alternatives, A.T.L.A.S tests each on labels the fit never saw, and V.E.R.O.N.I.C.A applies only the ones that pass. Nothing changes silently: each proposal and its verdict is below.' }));
  body.appendChild(h('div', { class: 'grid g2' },
    panel('Current policy', 'version ' + st.meta.policy_version, h('div', null,
      h('div', { class: 'ps', text: 'Entry gate (calibrated P(graduate) must be ≥)' }), h('div', { class: 'kpi' }, Object.keys(ml.gate || {}).map(T => kpi('T=' + T + 's', ((ml.gate[T]) * 100).toFixed(1) + '%'))),
      h('div', { class: 'ps', style: 'margin-top:10px', text: 'Exit rule' }), h('div', { class: 'kpi' }, Object.keys(ml.exit_rule || {}).map(k => kpi(k.replace(/_/g, ' '), String(ml.exit_rule[k])))),
      h('div', { class: 'ps', style: 'margin-top:10px', text: 'Risk limits' }), h('div', { class: 'kpi' }, Object.keys(ml.limits || {}).map(k => kpi(k.replace(/_/g, ' '), ml.limits[k] == null ? 'auto' : String(ml.limits[k])))))),
    panel('Policy history', 'every accepted change', (ml.policy_history || []).length ? h('table', { class: 'tbl' }, h('tbody', null, ml.policy_history.map(p => h('tr', null, h('td', { text: F.clock(p.ts) }), h('td', { text: p.from + ' → ' + p.to }), h('td', { text: p.why }))))) : h('div', { class: 'empty', text: 'No policy change has passed validation yet. The first version is still in force.' }))));
  body.appendChild(h('div', { style: 'height:12px' }));
  body.appendChild(panel('Proposals and their verdicts', 'a proposal needs an out-of-sample improvement whose 95% interval excludes zero', h('div', { class: 'scroll', style: 'max-height:520px' }, h('table', { class: 'tbl' },
    h('thead', null, h('tr', null, ['ID', 'WHAT', 'WHY', 'VERDICT'].map(x => h('th', { text: x })))),
    h('tbody', null, props.length ? props.slice().reverse().map(p => { const v = vals[p.pid];
      return h('tr', null, h('td', { text: p.pid }), h('td', { style: 'white-space:normal;max-width:260px', text: p.path + (p.old != null ? ' : ' + JSON.stringify(p.old) + ' → ' : ' → ') + JSON.stringify(p.new) }), h('td', { style: 'white-space:normal;max-width:360px', text: p.rationale }),
        h('td', { style: 'white-space:normal;max-width:360px', class: v ? (v.accept ? 'up' : 'dn') : 'amb', text: v ? (v.accept ? 'ACCEPTED · ' : 'rejected · ') + (v.reasons || []).join('; ') : 'pending' })); }) : h('tr', null, h('td', { colspan: 4, class: 'empty', text: 'No proposals yet: the learner needs enough labelled launches first.' })))))));
  body.appendChild(h('div', { style: 'height:12px' }));
  body.appendChild(panel('Hourly digests', 'J.A.R.V.I.S\'s own summary lines', h('ul', { class: 'clean' }, (st.digests || []).map(d => h('li', { text: F.clock(d.t) + ' — ' + d.text })))));
}


// ---------------------------------------------------------------- MINDS: mood, reward ledger, lives, the learner
function meter(label, v, lo, hi, tone) {
  const p = Math.max(0, Math.min(100, 100 * ((v == null ? lo : v) - lo) / (hi - lo)));
  return h('div', { class: 'meter' }, h('div', { class: 'ml', text: label }),
    h('div', { class: 'mb' }, h('i', { class: tone || '', style: 'width:' + p.toFixed(1) + '%' })), h('div', { class: 'mv', text: v == null ? '–' : (v >= 0 && lo < 0 ? '+' : '') + (+v).toFixed(2) }));
}
function lineChart(series, w, hgt, lo, hi) {
  const svg = s('svg', { viewBox: `0 0 ${w} ${hgt}`, class: 'lc', preserveAspectRatio: 'none' });
  [0, 0.5, 1].forEach(f => svg.appendChild(s('line', { x1: 0, x2: w, y1: hgt * f, y2: hgt * f, stroke: '#2b2019', 'stroke-width': 1 })));
  series.forEach(se => {
    const n = se.v.length; if (n < 2) return;
    const pts = se.v.map((v, i) => `${(w * i / (n - 1)).toFixed(1)},${(hgt * (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo))).toFixed(1)}`).join(' ');
    svg.appendChild(s('polyline', { points: pts, fill: 'none', stroke: se.c, 'stroke-width': 1.6 }));
  });
  return svg;
}
function calibChart(cal) {
  const W = 360, H = 260, pad = 34, lo = -0.30, hi = 0.30;
  const X = v => pad + (W - pad - 8) * (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo), Y = v => H - pad - (H - pad - 8) * (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo);
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'cal' });
  [-0.3, -0.15, 0, 0.15, 0.3].forEach(v => { svg.appendChild(s('line', { x1: X(v), x2: X(v), y1: 8, y2: H - pad, stroke: '#2b2019' })); svg.appendChild(s('line', { x1: pad, x2: W - 8, y1: Y(v), y2: Y(v), stroke: '#2b2019' }));
    svg.appendChild(s('text', { x: X(v), y: H - pad + 14, fill: '#6f6154', 'font-size': 9, 'text-anchor': 'middle' }, (v * 100).toFixed(0) + '%')); svg.appendChild(s('text', { x: pad - 4, y: Y(v) + 3, fill: '#6f6154', 'font-size': 9, 'text-anchor': 'end' }, (v * 100).toFixed(0) + '%')); });
  svg.appendChild(s('line', { x1: X(lo), y1: Y(lo), x2: X(hi), y2: Y(hi), stroke: '#6f6154', 'stroke-dasharray': '4 3' }));
  svg.appendChild(s('line', { x1: pad, x2: W - 8, y1: Y(0), y2: Y(0), stroke: '#ffa21f', 'stroke-width': 1, opacity: .6 }));
  cal.forEach(c => { const r = Math.max(3, Math.min(11, 2 + Math.log10(c.n + 1) * 2.2)); svg.appendChild(s('circle', { cx: X(+c.pred), cy: Y(+c.real), r, fill: c.T === 120 ? '#6aa8ff' : '#b48cff', opacity: .75 }, s('title', {}, `T=${c.T}s · predicted ${(c.pred * 100).toFixed(1)}% · realised ${(c.real * 100).toFixed(1)}% · n=${c.n}`))); });
  svg.appendChild(s('text', { x: W / 2, y: H - 4, fill: '#a2907c', 'font-size': 10, 'text-anchor': 'middle' }, 'predicted net return of the candidate'));
  svg.appendChild(s('text', { x: 10, y: 14, fill: '#a2907c', 'font-size': 10 }, 'realised'));
  return svg;
}
function tabMinds(body) {
  const st = S.state, m = st.minds;
  if (!m || !m.darwin) { body.appendChild(h('div', { class: 'empty', text: 'This state file was written before the self-learning agents existed (no "minds" block). Run `python -m swarm.cli replay` or `run` with the current version.' })); return; }
  const d = m.darwin, sg = m.sage || {}, a = d.affect || {}, hist = d.history || [];
  body.appendChild(h('div', { class: 'note', style: 'margin-bottom:10px' },
    h('b', { text: 'What this tab is. ' }), 'The "mood" numbers are control signals computed from paper outcomes. They make the desk smaller or more selective after losses (never bigger than the policy caps). They are not feelings, and nothing here experiences anything. ' +
    'The ledger is a selection rule: an advisor whose recent calls keep costing the desk is benched (its binding veto is suspended) until it earns its way back. ' +
    'A "life" ends when the paper bankroll can no longer fund a minimum position; the next life starts with a fresh paper sleeve and keeps everything learned. Profile: ' + (m.profile || '?') + '.'));
  body.appendChild(h('div', { class: 'kpi', style: 'margin-bottom:12px' },
    kpi('Profile', m.profile || '–'), kpi('Life', '#' + d.life), kpi('Death below', F.usd(d.ruin_equity)),
    kpi('S.A.G.E labels', F.n((sg.n_labels || {})['120']) + ' / ' + F.n((sg.n_labels || {})['300'])),
    kpi('Decisions', ['enter', 'probe', 'skip'].map(k => k + ' ' + F.n((sg.decisions || {})[k] || 0)).join(' · ')),
    kpi('Own trades', 'exploit ' + (((sg.trades || {}).exploit || {}).n || 0) + ' · probe ' + (((sg.trades || {}).probe || {}).n || 0))));
  const col = (i) => hist.map(r => r[i]);
  body.appendChild(h('div', { class: 'grid g2' },
    panel('Desk mood', a.enabled ? 'updated after every closed paper trade' : 'mood is switched off in this profile', h('div', null,
      meter('valence', a.valence, -1, 1, a.valence >= 0 ? 'up' : 'dn'), meter('confidence', a.confidence, 0, 1), meter('fear', a.fear, 0, 1, 'dn'), meter('frustration', a.frustration, 0, 1, 'dn'), meter('curiosity', a.curiosity, 0, 1),
      h('div', { class: 'kpi', style: 'margin-top:10px' }, kpi('Size multiplier', '×' + (a.size_mult == null ? '–' : (+a.size_mult).toFixed(2)), a.size_mult < 0.999 ? 'amb' : ''), kpi('Entry strictness', '×' + (a.kappa_mult == null ? '–' : (+a.kappa_mult).toFixed(2))),
        kpi('Losing streak', String(a.streak == null ? '–' : a.streak)), kpi('Cooling off', a.cooling ? 'yes · ' + F.dur(a.cooldown_left_s) : 'no', a.cooling ? 'dn' : '')),
      hist.length > 2 ? h('div', { style: 'margin-top:12px' }, h('div', { class: 'ps', text: 'history: fear (red) · confidence (blue) · valence (green)' }),
        lineChart([{ v: col(3), c: '#ff5b5b' }, { v: col(2), c: '#6aa8ff' }, { v: col(1), c: '#35d68a' }], 360, 90, -1, 1)) : h('div', { class: 'ps', style: 'margin-top:10px', text: 'The mood only moves when a paper trade closes, so a desk that is mostly watching has a flat mood.' }))),
    panel('Lives', 'the desk "dies" when its bankroll cannot fund a minimum position', h('div', { class: 'scroll', style: 'max-height:300px' }, h('table', { class: 'tbl' },
      h('thead', null, h('tr', null, ['LIFE', 'TRADES', 'START', 'PEAK', 'END', 'PNL'].map(x => h('th', { text: x })))),
      h('tbody', null, (d.lives || []).slice().reverse().map(l => h('tr', null, h('td', { text: '#' + l.life + (l.died_t == null ? ' · alive' : '') }), h('td', { text: String(l.trades) }), h('td', { text: F.usd(l.start_usd, 0) }), h('td', { text: F.usd(l.peak_usd, 0) }),
        h('td', { text: l.end_usd == null ? '–' : F.usd(l.end_usd) }), h('td', { class: l.pnl_usd >= 0 ? 'up' : 'dn', text: F.sgn(l.pnl_usd) })))))))));
  body.appendChild(h('div', { style: 'height:12px' }));
  body.appendChild(panel('Reward ledger', 'reward = what the call did for the desk compared with not trading (blocking a loser pays, letting one through costs). 0 calls = no call whose outcome could be measured yet; e.g. S.E.N.T.I.N.E.L\'s Mayhem-mode exclusions have no measurable return', h('div', { class: 'scroll', style: 'max-height:420px' }, h('table', { class: 'tbl' },
    h('thead', null, h('tr', null, ['AGENT', 'TRUST', 'AVG REWARD', 'CALLS', 'STATUS', 'LAST REASON'].map(x => h('th', { text: x })))),
    h('tbody', null, (d.ledger || []).map(r => h('tr', null, h('td', { text: r.agent, style: 'color:' + agentColor(r.agent) }),
      h('td', null, h('div', { class: 'tb' }, h('i', { style: 'width:' + (100 * r.trust).toFixed(0) + '%' })), ' ' + (+r.trust).toFixed(2)),
      h('td', { class: r.recent == null ? '' : (r.recent >= 0 ? 'up' : 'dn'), text: r.recent == null ? '–' : (r.recent >= 0 ? '+' : '') + (+r.recent).toFixed(2) }), h('td', { text: F.n(r.n) }),
      h('td', { class: r.benched ? 'dn' : '', text: r.benched ? 'BENCHED · probation ' + r.probation : (r.bench_count ? 'active (benched ' + r.bench_count + '×)' : 'active') }),
      h('td', { style: 'white-space:normal;max-width:380px', text: r.why || '' }))))))));
  if ((d.events || []).length) body.appendChild(h('div', { class: 'note', style: 'margin:8px 2px', text: 'Status changes: ' + d.events.slice(-6).map(e => `${e.agent} ${e.event} (${e.why})`).join(' · ') }));
  body.appendChild(h('div', { style: 'height:12px' }));
  const cal = sg.calibration || [];
  body.appendChild(h('div', { class: 'grid g2' },
    panel('S.A.G.E calibration', 'dots on the dashed line = honest predictions; below it in the positive half = over-optimistic (blue T=120s, violet T=300s)', cal.length ? h('div', null, calibChart(cal),
      h('div', { class: 'ps', text: 'Each dot is a group of past candidates with similar predictions: x = what S.A.G.E predicted, y = what they actually earned net of costs. S.A.G.E only enters when this realised record, for predictions at least as optimistic, is itself above zero with a margin (the winner\'s-curse guard).' })) :
      h('div', { class: 'empty', text: 'No calibration data yet: S.A.G.E needs labelled candidates (75 minutes after each decision).' })),
    panel('What S.A.G.E has learned', 'weights are on standardised features: their size shows influence, not a promise of profit', h('div', null,
      h('div', { class: 'kpi' }, kpi('Skill vs naive mean', sg.skill_vs_naive == null ? '–' : (sg.skill_vs_naive >= 0 ? '+' : '') + (+sg.skill_vs_naive).toFixed(5), sg.skill_vs_naive > 0 ? 'up' : 'amb'),
        kpi('Exploit trades', String(((sg.trades || {}).exploit || {}).n || 0) + ' · mean ' + F.pct(((sg.trades || {}).exploit || {}).mean)), kpi('Probe trades', String(((sg.trades || {}).probe || {}).n || 0) + ' · mean ' + F.pct(((sg.trades || {}).probe || {}).mean))),
      h('table', { class: 'tbl', style: 'margin-top:10px' }, h('thead', null, h('tr', null, ['FEATURE (T=' + (sg.weights_T || '?') + 's)', 'WEIGHT'].map(x => h('th', { text: x })))),
        h('tbody', null, (sg.weights || []).map(w => h('tr', null, h('td', { text: w.feature }), h('td', { class: w.w >= 0 ? 'up' : 'dn', text: (w.w >= 0 ? '+' : '') + w.w }))))),
      sg.prior ? h('div', { class: 'ps', style: 'margin-top:8px', text: 'Started from a prior learned on the validation block (' + Object.values(sg.prior.n || {}).join(' / ') + ' labels), never on the test block.' }) : h('div', { class: 'ps', style: 'margin-top:8px', text: 'Started blank: no prior.' })))));
}

// ---------------------------------------------------------------- ARCHIVE
function tabArchive(body) {
  const a = S.archive;
  if (!a) { body.appendChild(h('div', { class: 'empty', text: 'data/archive_grok.json not found.' })); return; }
  body.appendChild(panel('RETIRED · Grok-era results', a.status, h('div', null,
    h('div', { class: 'kpi' }, kpi('Reported equity', F.usd(a.reported.equity_usd)), kpi('Reported total', F.sgn(a.reported.total_pnl_usd)), kpi('Closed trades', a.reported.closed.wins + 'W/' + a.reported.closed.losses + 'L'), kpi('As of', a.reported_as_of)),
    h('table', { class: 'tbl', style: 'margin-top:10px' }, h('thead', null, h('tr', null, ['TRADE', 'ID', 'RESULT', 'PNL'].map(x => h('th', { text: x })))), h('tbody', null, a.closed_trades.map(t => h('tr', null, h('td', { text: t.symbol }), h('td', { text: t.id }), h('td', { text: t.result }), h('td', { class: t.pnl_usd >= 0 ? 'up' : 'dn', text: F.sgn(t.pnl_usd) }))))),
    h('div', { class: 'ps', style: 'margin-top:8px', text: 'Open when retired: ' + a.open_positions.join(' · ') }),
    h('ul', { class: 'clean' }, a.caveats.map(c => h('li', { text: c })))), { cls: 'archive' }));
}

// ---------------------------------------------------------------- boot
(function () { const q = new URLSearchParams(location.search); const t = q.get('tab'); if (t && TABS.some(x => x[0] === t)) S.tab = t; if (q.get('pane')) S.rightPane = q.get('pane'); if (q.get('case')) S.selCase = q.get('case'); if (q.get('trade')) S.tradeSel = q.get('trade'); })();
window.addEventListener('resize', () => { clearTimeout(S._rt); S._rt = setTimeout(drawCharts, 150); });
load(true);
setInterval(() => { if (S.src === 'live' && !document.hidden) load(false); }, CFG.pollMs);
setInterval(tickStatus, 1000);
setInterval(loadPrices, 1000);
})();
