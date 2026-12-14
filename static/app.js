'use strict';
/* ClipForge front end. No framework; DOM is built with h() so user text is never parsed as HTML. */

const state = { user: null, first: false };
const appEl = document.getElementById('app');
let pollTimer = null;

// ------------------------------------------------------------------ helpers
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (['value', 'checked', 'disabled', 'selected', 'indeterminate'].includes(k)) el[k] = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const c of kids.flat(Infinity)) { if (c == null || c === false) continue; el.append(c.nodeType ? c : document.createTextNode(String(c))); }
  return el;
}
const SVGNS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  kids.flat().forEach(c => c && el.append(c));
  return el;
}
function icon(name) {
  const paths = {
    film: 'M4 5h16v14H4zM8 5v14M16 5v14M4 10h4M4 14h4M16 10h4M16 14h4',
    link: 'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1',
    sliders: 'M4 7h9M17 7h3M4 17h3M11 17h9M13 4v6M7 14v6',
    grid: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
    users: 'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14.5a6.5 6.5 0 0 1 3.5 5.5',
    flag: 'M5 21V4M5 4h11l-2 4 2 4H5',
  };
  return svg('svg', { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }, svg('path', { d: paths[name] }));
}
const pad = n => String(n).padStart(2, '0');
function fmt(sec, precise) {
  sec = Math.max(0, sec || 0);
  const h_ = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  const ss = precise ? (s < 10 ? '0' : '') + s.toFixed(1) : pad(Math.floor(s));
  return h_ ? `${h_}:${pad(m)}:${ss}` : `${m}:${ss}`;
}
function parseTime(v) {
  v = String(v || '').trim();
  if (!v) return 0;
  const parts = v.split(':').map(Number);
  if (parts.some(isNaN)) return NaN;
  return parts.reduce((a, x) => a * 60 + x, 0);
}
function heat(score) { return score >= 80 ? 'var(--heat-3)' : score >= 65 ? 'var(--heat-2)' : score >= 50 ? 'var(--heat-1)' : 'var(--heat-0)'; }
function verdict(score) { return score >= 80 ? 'High potential' : score >= 65 ? 'Good potential' : score >= 50 ? 'Average' : 'Weak'; }

function toast(msg, bad) {
  const t = h('div', { class: 'toast' + (bad ? ' bad' : '') }, msg);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), bad ? 7000 : 3800);
}

async function api(path, { method = 'GET', body } = {}) {
  const opts = { method, credentials: 'same-origin', headers: {} };
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (r.status === 401 && !path.startsWith('/api/login') && !path.startsWith('/api/me')) { state.user = null; route(); throw new Error('Please log in.'); }
  if (!r.ok) throw new Error(data && typeof data.detail === 'string' ? data.detail : 'Something went wrong. Try again.');
  return data;
}
function uploadFile(path, fd, onProgress, ctl) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    if (ctl) ctl.abort = () => x.abort();
    x.onabort = () => reject(new Error('Upload cancelled.'));
    x.open('POST', path);
    x.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { /* ignore */ } x.status < 300 ? resolve(d) : reject(new Error(typeof d.detail === 'string' ? d.detail : 'Upload failed.')); };
    x.onerror = () => reject(new Error('Upload failed. Is ClipForge still running?'));
    x.send(fd);
  });
}
function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }

// ------------------------------------------------------------------ shell
function shell(active, ...content) {
  const link = (key, href, label, ic) => h('a', { class: 'nav', href, 'aria-current': active === key ? 'page' : null }, icon(ic), label);
  appEl.replaceChildren(h('div', { class: 'shell' },
    h('nav', { class: 'rail', 'aria-label': 'Main' },
      h('div', { class: 'brand' }, h('span', { class: 'brand-mark' }, svg('svg', { viewBox: '0 0 32 32', width: 16, height: 16 }, svg('path', { d: 'M11 8l12 8-12 8z', fill: '#1d0a14' }))), 'ClipForge'),
      link('projects', '#/', 'Projects', 'film'),
      link('library', '#/library', 'Library', 'grid'),
      link('creators', '#/creators', 'Creators', 'users'),
      link('campaigns', '#/campaigns', 'Campaigns', 'flag'),
      link('connections', '#/connections', 'Connections', 'link'),
      link('settings', '#/settings', 'Settings', 'sliders'),
      h('div', { class: 'rail-foot' }, h('span', { class: 'small muted', style: 'overflow:hidden;text-overflow:ellipsis' }, state.user.username), h('span', { class: 'spacer' }),
        h('button', { class: 'btn quiet sm', onclick: async () => { await api('/api/logout', { method: 'POST' }); state.user = null; route(); } }, 'Log out'))),
    h('main', { class: 'main' }, h('div', { id: 'update-slot' }), ...content)));
  paintUpdate();
  paintBadge();
  if (!state.updateAt || Date.now() - state.updateAt > 600000) checkUpdate(false);
}

// ------------------------------------------------------------------ updates
async function checkUpdate(force) {
  try { state.update = await api('/api/update/check' + (force ? '?force=1' : '')); state.updateAt = Date.now(); } catch (e) { return null; }
  paintUpdate();
  return state.update;
}
function paintUpdate() {
  const slot = document.getElementById('update-slot'); if (!slot) return;
  const u = state.update;
  if (!u || !u.available) { slot.replaceChildren(); return; }
  slot.replaceChildren(h('div', { class: 'card banner' },
    h('div', { class: 'stack', style: 'gap:6px;flex:1;min-width:0' }, h('strong', null, 'A new version of ClipForge is ready'),
      u.notes && h('p', { class: 'muted small', style: 'white-space:pre-line' }, u.notes)),
    u.can_apply ? h('button', { class: 'btn primary', onclick: doUpdate }, 'Update now') : h('span', { class: 'small muted' }, 'Automatic updates need macOS or Linux.')));
}
async function doUpdate() {
  const oldV = state.update ? state.update.current : 0;
  try { await api('/api/update/apply', { method: 'POST' }); } catch (e) { toast(e.message, true); return; }
  const msg = h('p', { class: 'muted' }, 'This takes about 30 seconds. This page reloads by itself when it is ready.');
  appEl.replaceChildren(h('div', { class: 'auth-form', style: 'min-height:100vh' }, h('div', { class: 'stack', style: 'max-width:380px' }, h('h2', null, 'Updating ClipForge…'), msg)));
  const started = Date.now();
  const t = setInterval(async () => {
    try { const r = await fetch('/api/me', { cache: 'no-store' }); const j = await r.json(); if (j.version > oldV) { clearInterval(t); location.reload(); return; } } catch (e) { /* server restarting */ }
    if (Date.now() - started > 240000) { clearInterval(t); msg.textContent = 'This is taking longer than expected. Open ClipForge again from Spotlight (Cmd + Space, type ClipForge). If it still does not open, tell Claude and attach data/update.log and data/server.log from your ClipForge folder.'; }
  }, 1500);
}

// ------------------------------------------------------------------ auth
function renderAuth() {
  stopPolling();
  const first = state.first;
  const err = h('p', { class: 'err', role: 'alert' });
  const user = h('input', { type: 'text', id: 'u', autocomplete: 'username', required: true, placeholder: 'Pick a username' });
  const pass = h('input', { type: 'password', id: 'p', autocomplete: first ? 'new-password' : 'current-password', required: true, placeholder: first ? 'At least 8 characters' : 'Your password' });
  const bars = [38, 52, 30, 71, 44, 90, 66, 35, 58, 84, 41, 28, 62, 47];
  const colors = v => heat(v);
  appEl.replaceChildren(h('div', { class: 'auth' },
    h('section', { class: 'auth-art' },
      h('div', { class: 'brand', style: 'padding:0' }, h('span', { class: 'brand-mark' }, svg('svg', { viewBox: '0 0 32 32', width: 16, height: 16 }, svg('path', { d: 'M11 8l12 8-12 8z', fill: '#1d0a14' }))), 'ClipForge'),
      h('div', null,
        h('h1', null, 'Turn long streams into clips worth posting.'),
        h('p', { class: 'muted', style: 'margin-top:14px;max-width:44ch' }, 'Paste a link. ClipForge finds the strongest moments, captions them, scores each out of 100, and publishes with one click.'),
        h('div', { class: 'mini-strip', 'aria-hidden': 'true' }, bars.map(v => h('i', { style: `height:${v}%;background:${colors(v)}` }))))),
    h('section', { class: 'auth-form' },
      h('form', {
        onsubmit: async e => {
          e.preventDefault(); err.textContent = '';
          try { await api(first ? '/api/signup' : '/api/login', { method: 'POST', body: { username: user.value, password: pass.value } }); await boot(); }
          catch (ex) { err.textContent = ex.message; }
        }
      },
        h('h2', null, first ? 'Create your account' : 'Log in'),
        first && h('p', { class: 'muted small' }, 'This account lives on your computer only. Nothing is sent anywhere.'),
        h('label', { class: 'field' }, 'Username', user),
        h('label', { class: 'field' }, 'Password', pass),
        err,
        h('button', { class: 'btn primary', type: 'submit' }, first ? 'Create account' : 'Log in')))));
  user.focus();
}

// ------------------------------------------------------------------ projects (home)
function statusChip(p) {
  if (p.status === 'done') return h('span', { class: 'chip ok' }, p.clip_count + ' clips');
  if (p.status === 'error') return h('span', { class: 'chip bad' }, 'Failed');
  const st = { probe: 'Checking', stage1: 'Stage 1', stage2: 'Stage 2', final: 'Final' }[p.stage];
  return h('span', { class: 'chip warn' }, (st ? st + ' · ' : '') + Math.round((p.progress || 0) * 100) + '%');
}

async function renderHome() {
  const picks = await composerPicks();
  const opts = { target: 30, count: 0, layout: 'auto', captions: true, cards: true, dead_air: true, brief: '' };
  let file = null;
  const err = h('p', { class: 'err', role: 'alert' });
  const url = h('input', { type: 'url', placeholder: 'Paste a YouTube, Twitch or video link', 'aria-label': 'Video link' });
  const rights = h('input', { type: 'checkbox', id: 'rights' });
  const from = h('input', { type: 'text', placeholder: '0:00', 'aria-label': 'Analyze from' });
  const to = h('input', { type: 'text', placeholder: 'End', 'aria-label': 'Analyze to' });
  const fileInput = h('input', { type: 'file', accept: 'video/*,.mkv,.ts', style: 'display:none' });
  const fileLabel = h('span', null, 'Drop a video file here, or ');
  const bar = h('div', { class: 'upload-bar', style: 'display:none' }, h('i'));
  const go = h('button', { class: 'btn primary', type: 'submit' }, 'Find clips');
  const upCtl = {};
  const upCancel = h('button', { class: 'btn quiet sm', type: 'button', style: 'display:none', onclick: () => upCtl.abort && upCtl.abort() }, 'Cancel upload');

  function segment(key, items, fmtLabel) {
    const wrap = h('div', { class: 'seg', role: 'group' });
    const draw = () => wrap.replaceChildren(...items.map(v => h('button', { type: 'button', 'aria-pressed': String(opts[key] === v[0]), onclick: () => { opts[key] = v[0]; draw(); } }, v[1])));
    draw(); return wrap;
  }
  const captionsBox = h('input', { type: 'checkbox', checked: true, onchange: e => { opts.captions = e.target.checked; } });
  const cardsBox = h('input', { type: 'checkbox', checked: true, onchange: e => { opts.cards = e.target.checked; } });
  const deadAirBox = h('input', { type: 'checkbox', checked: true, onchange: e => { opts.dead_air = e.target.checked; } });
  const brief = h('textarea', { rows: 3, maxlength: 1500, 'aria-label': 'What you are looking for', placeholder: 'Optional. Tell ClipForge what to look for, e.g. "Kai Cenat reacting to fans, loud funny moments, anything with money or a big loss. Skip donation reading and loading screens."' });
  const countSel = h('select', { onchange: e => { opts.count = +e.target.value; } }, [[0, 'Auto: only the best'], [3, 'Up to 3'], [5, 'Up to 5'], [8, 'Up to 8'], [12, 'Up to 12']].map(o => h('option', { value: o[0], selected: o[0] === 0 }, o[1])));

  function setFile(f) {
    file = f; fileLabel.textContent = f ? f.name + '  ' : 'Drop a video file here, or ';
    url.disabled = !!f; if (f) url.value = '';
  }
  fileInput.onchange = () => setFile(fileInput.files[0] || null);
  const drop = h('div', { class: 'drop',
    ondragover: e => { e.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'),
    ondrop: e => { e.preventDefault(); drop.classList.remove('over'); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); } },
    fileLabel, h('button', { class: 'btn sm', type: 'button', onclick: () => fileInput.click() }, file ? 'Change' : 'browse'),
    h('button', { class: 'btn quiet sm', type: 'button', onclick: () => { setFile(null); fileInput.value = ''; } }, 'Clear'));

  const form = h('form', { class: 'card composer', onsubmit: async e => {
    e.preventDefault(); err.textContent = '';
    const o = { ...opts, brief: brief.value.trim(), range_start: parseTime(from.value), range_end: parseTime(to.value) };
    if (isNaN(o.range_start) || isNaN(o.range_end)) { err.textContent = 'Enter times like 12:30 or 1:05:00.'; return; }
    if (!rights.checked) { err.textContent = 'Confirm you have the right to clip this video.'; return; }
    if (!file && !url.value.trim()) { err.textContent = 'Paste a link or choose a video file.'; return; }
    go.disabled = true;
    try {
      let r;
      if (file) {
        const fd = new FormData(); fd.append('file', file); fd.append('options', JSON.stringify(o)); fd.append('rights', '1');
        for (const [k, v] of Object.entries(picks.values())) fd.append(k, v);
        bar.style.display = 'block'; upCancel.style.display = '';
        r = await uploadFile('/api/projects/upload', fd, f => { bar.firstChild.style.width = (f * 100) + '%'; go.textContent = 'Uploading ' + Math.round(f * 100) + '%'; }, upCtl);
      } else {
        r = await api('/api/projects/url', { method: 'POST', body: { url: url.value.trim(), options: o, rights: true, ...picks.values() } });
      }
      location.hash = '#/p/' + r.id;
    } catch (ex) { err.textContent = ex.message; go.disabled = false; go.textContent = 'Find clips'; bar.style.display = 'none'; upCancel.style.display = 'none'; }
  } },
    h('div', { class: 'url-row' }, url, go),
    drop, bar, upCancel,
    picks.el,
    h('label', { class: 'field' }, h('span', null, 'What are you looking for? ', h('span', { class: 'muted small' }, '(optional: this creator’s style, topics, moments to find or skip)')), brief),
    h('div', { class: 'opts' },
      h('div', { class: 'field' }, 'Clip length', segment('target', [[15, '15s'], [30, '30s'], [45, '45s'], [60, '60s']])),
      h('div', { class: 'field' }, 'Framing', segment('layout', LAYOUT_CHOICES)),
      h('label', { class: 'field' }, 'How many', countSel),
      h('div', { class: 'field' }, 'Analyze only part of the video', h('div', { class: 'row' }, from, h('span', { class: 'muted' }, 'to'), to)),
      h('label', { class: 'check' }, captionsBox, h('span', null, 'Burn in captions')),
      h('label', { class: 'check' }, cardsBox, h('span', null, 'Add a text card on each clip')),
      h('label', { class: 'check', title: 'Cuts out pauses where nobody is talking, so the clip moves faster (jump cuts). Loud reactions with no words are kept.' }, deadAirBox, h('span', null, 'Remove dead air (jump cuts)'))),
    h('p', { class: 'small muted' }, 'Every clip is made 9:16 vertical (1080×1920), the shape TikTok, Reels and YouTube Shorts need. Auto picks the best layout per clip: Split screen for gameplay or charts with a face camera, Follow face for talking heads, Blur fill otherwise.'),
    h('label', { class: 'check' }, rights, h('span', { class: 'small muted' }, 'I own this video or have permission to clip and post it.')),
    err, fileInput);

  const list = h('div');
  shell('projects',
    h('div', { class: 'page-head' }, h('h1', null, 'Find your next clips'), h('p', { class: 'muted' }, 'Longer videos take longer. For links, ClipForge transcribes while the video is still downloading, and shows how long is left.')),
    form, h('h2', { style: 'margin:38px 0 16px' }, 'Your projects'), list);

  async function loadList() {
    const ps = await api('/api/projects');
    if (!ps.length) { list.replaceChildren(h('p', { class: 'muted' }, 'Nothing here yet. Paste a link above to make your first clips.')); return; }
    list.replaceChildren(h('div', { class: 'grid' }, ps.map(p =>
      h('a', { class: 'pcard', href: '#/p/' + p.id },
        h('div', { class: 'pthumb', style: p.has_thumb ? `background-image:url(/media/project/${p.id})` : '' }, h('span', { class: 'badge' }, statusChip(p))),
        h('div', { class: 'pbody' }, h('div', { class: 'ptitle' }, p.title || p.source),
          h('div', { class: 'row small muted' }, p.duration ? fmt(p.duration) + ' source' : p.message,
            p.top_score != null && h('span', { class: 'spacer' }), p.top_score != null && h('span', { style: `color:${heat(p.top_score)};font-weight:700` }, 'Top ' + p.top_score)))))));
    if (ps.some(p => !['done', 'error'].includes(p.status))) return true;
  }
  await loadList();
  pollTimer = setInterval(async () => { try { if (!(await loadList())) stopPolling(); } catch (e) { /* ignore */ } }, 3000);
}

const LAYOUT_CHOICES = [['auto', 'Auto'], ['split', 'Split screen'], ['crop', 'Follow face'], ['blur', 'Blur fill']];
const LAYOUT_NAMES = Object.fromEntries(LAYOUT_CHOICES);

// ------------------------------------------------------------------ project page
function durText(sec) {
  sec = Math.round(sec);
  if (sec < 60) return sec + ' sec';
  if (sec < 3600) return Math.round(sec / 60) + ' min';
  return Math.floor(sec / 3600) + ' h ' + Math.round(sec % 3600 / 60) + ' min';
}
function timingsLine(t) {
  const parts = ['Finished in ' + durText(t.total)];
  if (t.download != null) parts.push('video download ' + durText(t.download));
  if (t.transcribe != null) parts.push('transcription ' + durText(t.transcribe));
  if (t.render != null) parts.push('rendering ' + durText(t.render));
  let s = parts.join(' · ');
  if (t.overlapped) s += ' (download and transcription ran at the same time)';
  if (t.transcribe && t.audio_seconds) s += `. Speech was transcribed ${Math.max(1, Math.round(t.audio_seconds / t.transcribe))}× faster than real time.`;
  return s;
}

// ------------------------------------------------------------------ trim / extend editor
function trimEditor(c, proj, close, refresh) {
  const box = h('div', { class: 'trim card', style: 'background:var(--bg)' }, h('p', { class: 'muted small' }, 'Loading the words around this clip…'));
  const clamp = (v, a, b) => Math.min(Math.max(v, a), b);
  let s = c.start, e = c.end, lo = 0, hi = 0, wide = false;
  const lay0 = LAYOUT_NAMES[c.layout] ? c.layout : 'auto';
  let layout = lay0, caps = c.captions, deadAir = !!c.dead_air;

  async function load() {
    const span = wide ? 180 : 60;
    const d = await api(`/api/clips/${c.id}/context?before=${span}&after=${span}`);
    lo = d.window[0]; hi = d.window[1]; build(d);
  }
  load().catch(ex => box.replaceChildren(h('p', { class: 'err' }, ex.message)));

  function build(ctx) {
    const lenEl = h('strong', { class: 'num' }), note = h('p', { class: 'small muted', 'aria-live': 'polite' });
    const sIn = h('input', { type: 'text', 'aria-label': 'Start time', style: 'width:96px' });
    const eIn = h('input', { type: 'text', 'aria-label': 'End time', style: 'width:96px' });
    const selEl = h('div', { class: 'sel' }), origEl = h('div', { class: 'orig', title: 'Where the clip started out' });
    const hs = h('div', { class: 'hd', role: 'slider', tabindex: 0, 'aria-label': 'Start of clip' });
    const he = h('div', { class: 'hd', role: 'slider', tabindex: 0, 'aria-label': 'End of clip' });
    const track = h('div', { class: 'tl' }, origEl, selEl, hs, he);
    const setS = t => { s = clamp(t, Math.max(lo, e - 180), e - 5); paint(); };
    const setE = t => { e = clamp(t, s + 5, Math.min(hi, s + 180)); paint(); };
    const tOf = ev => { const r = track.getBoundingClientRect(); return lo + clamp((ev.clientX - r.left) / r.width, 0, 1) * (hi - lo); };
    for (const [hd, set, get] of [[hs, setS, () => s], [he, setE, () => e]]) {
      hd.addEventListener('pointerdown', ev => { hd.setPointerCapture(ev.pointerId); hd.dataset.drag = '1'; ev.preventDefault(); });
      hd.addEventListener('pointermove', ev => { if (hd.dataset.drag) set(tOf(ev)); });
      for (const t of ['pointerup', 'pointercancel']) hd.addEventListener(t, () => { delete hd.dataset.drag; });
      hd.addEventListener('keydown', ev => {
        const step = ev.shiftKey ? 5 : 0.5;
        if (ev.key === 'ArrowLeft') { set(get() - step); ev.preventDefault(); } else if (ev.key === 'ArrowRight') { set(get() + step); ev.preventDefault(); }
      });
    }
    sIn.onchange = () => { const v = parseTime(sIn.value); isNaN(v) ? paint() : setS(v); };
    eIn.onchange = () => { const v = parseTime(eIn.value); isNaN(v) ? paint() : setE(v); };

    // words around the clip: click one to start or end the clip there
    const words = ctx.words.map(([w, ws, we]) => [h('span', { class: 'w', title: 'Click to cut here', onclick: () => { ws < (s + e) / 2 ? setS(ws) : setE(we); } }, w + ' '), ws, we]);
    const wordBox = h('div', { class: 'words' }, words.length ? words.map(x => x[0]) : h('span', { class: 'muted' }, 'No transcript is available around this clip.'));

    // preview of the original footage
    const vp = h('video', { controls: true, preload: 'metadata', playsinline: true, src: ctx.stream ? null : `/media/source/${proj.id}` });
    let off = 0, haveSrc = !ctx.stream;
    async function needSrc() {
      if (haveSrc) return;
      prevHost.append(h('p', { class: 'small muted', id: 'pv-note' }, 'Fetching a small preview of just this part of the recording…'));
      const r = await api(`/api/clips/${c.id}/preview?before=45&after=45`);
      off = r.offset; vp.src = r.url; haveSrc = true;
      const n = prevHost.querySelector('#pv-note'); n && n.remove();
    }
    let stopAt = null;
    vp.addEventListener('timeupdate', () => { if (stopAt != null && vp.currentTime >= stopAt) { vp.pause(); stopAt = null; } });
    const prevHost = h('div', { class: 'stack', style: 'gap:8px' });
    const play = async (a, b) => { try { await needSrc(); } catch (ex) { toast(ex.message, true); return; } if (vp.readyState < 1) await new Promise(r => vp.addEventListener('loadedmetadata', r, { once: true })); vp.currentTime = Math.max(0, a - off); stopAt = b - off; vp.play().catch(() => {}); };
    vp.addEventListener('error', () => prevHost.replaceChildren(h('p', { class: 'small muted' }, 'This video type can’t be previewed in the browser. Your changes still apply when you re-render.')));
    prevHost.append(h('strong', { class: 'small' }, 'Preview (original footage)'), vp,
      h('div', { class: 'row wrap' }, h('button', { class: 'btn sm', type: 'button', onclick: () => play(s, e) }, '▶ Play selection'),
        h('button', { class: 'btn sm', type: 'button', onclick: () => play(Math.max(s, e - 5), e) }, '▶ Last 5s'),
        h('button', { class: 'btn sm', type: 'button', onclick: () => play(s, s + 5) }, '▶ First 5s')));

    const nb = (label, fn) => h('button', { class: 'btn sm', type: 'button', onclick: fn }, label);
    const layoutSel = h('select', { 'aria-label': 'Framing', onchange: ev => { layout = ev.target.value; paint(); } }, LAYOUT_CHOICES.map(o => h('option', { value: o[0], selected: o[0] === layout }, o[1])));
    const capBox = h('input', { type: 'checkbox', checked: caps, onchange: ev => { caps = ev.target.checked; paint(); } });
    const airBox = h('input', { type: 'checkbox', checked: deadAir, onchange: ev => { deadAir = ev.target.checked; paint(); } });
    const apply = h('button', { class: 'btn primary', type: 'button', onclick: async () => {
      apply.disabled = true;
      try { await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: s, end: e, layout, captions: caps, dead_air: deadAir } }); toast('Re-rendering this clip. It will be ready in a moment.'); close(); refresh(); }
      catch (ex) { toast(ex.message, true); apply.disabled = false; }
    } }, 'Apply and re-render');
    const reset = h('button', { class: 'btn quiet', type: 'button', onclick: () => { s = c.start; e = c.end; layout = lay0; caps = c.captions; deadAir = !!c.dead_air; layoutSel.value = layout; capBox.checked = caps; airBox.checked = deadAir; paint(); } }, 'Reset');
    const more = h('button', { class: 'btn quiet sm', type: 'button', onclick: async () => { wide = true; more.disabled = true; try { await load(); } catch (ex) { toast(ex.message, true); } } }, 'Show more of the video');

    function paint() {
      const span = Math.max(hi - lo, 1), p = t => ((t - lo) / span * 100).toFixed(2) + '%';
      const o0 = clamp(c.start, lo, hi), o1 = clamp(c.end, lo, hi);
      selEl.style.left = p(s); selEl.style.width = ((e - s) / span * 100) + '%';
      hs.style.left = p(s); he.style.left = p(e);
      origEl.style.left = p(o0); origEl.style.width = ((o1 - o0) / span * 100) + '%';
      const d = (e - s) - (c.end - c.start);
      lenEl.textContent = Math.round(e - s) + ' s' + (Math.abs(d) >= 0.5 ? ` (${d > 0 ? '+' : '−'}${Math.round(Math.abs(d))} s)` : '');
      if (document.activeElement !== sIn) sIn.value = fmt(s, true);
      if (document.activeElement !== eIn) eIn.value = fmt(e, true);
      for (const [hd, v] of [[hs, s], [he, e]]) { hd.setAttribute('aria-valuemin', lo.toFixed(1)); hd.setAttribute('aria-valuemax', hi.toFixed(1)); hd.setAttribute('aria-valuenow', v.toFixed(1)); hd.setAttribute('aria-valuetext', fmt(v, true)); }
      for (const [sp, ws, we] of words) sp.className = 'w ' + (ws >= s - 0.05 && we <= e + 0.1 ? 'in' : 'out');
      const notes = [];
      if (e - s > 60) notes.push('Over 60 s is fine for TikTok and YouTube Shorts (up to 3 minutes).');
      if (e >= hi - 0.05 && hi < (ctx.analyzed[1] || 0) - 0.5) notes.push('Use “Show more of the video” to go further.');
      else if (e >= hi - 0.05) notes.push('That is the end of the part of the video that was analysed.');
      note.textContent = notes.join(' ');
      apply.disabled = !(Math.abs(s - c.start) > 0.05 || Math.abs(e - c.end) > 0.05 || layout !== lay0 || caps !== c.captions || deadAir !== !!c.dead_air);
    }

    box.replaceChildren(h('div', { class: 'trim-grid' },
      h('div', { class: 'stack' },
        h('div', { class: 'row' }, h('h3', null, 'Trim / extend'), h('span', { class: 'spacer' }), h('span', { class: 'muted small' }, 'Length '), lenEl),
        h('p', { class: 'small muted' }, 'Drag the handles, use the buttons, or click a word below. The faint outline shows where the clip started.'),
        track,
        h('div', { class: 'strip-scale num' }, h('span', null, fmt(lo)), h('span', null, 'in the source video'), h('span', null, fmt(hi))),
        h('div', { class: 'nudge' }, h('span', { class: 'lbl' }, 'Start'), nb('10s earlier', () => setS(s - 10)), nb('5s earlier', () => setS(s - 5)), nb('5s later', () => setS(s + 5)), sIn),
        h('div', { class: 'nudge' }, h('span', { class: 'lbl' }, 'End'), nb('5s earlier', () => setE(e - 5)), nb('5s later', () => setE(e + 5)), nb('10s later', () => setE(e + 10)), nb('20s later', () => setE(e + 20)), eIn),
        note, wordBox,
        h('div', { class: 'row wrap' }, h('label', { class: 'field', style: 'flex-direction:row;align-items:center;gap:8px' }, 'Framing', layoutSel), h('label', { class: 'check' }, capBox, h('span', null, 'Captions')),
          h('label', { class: 'check', title: 'Cut out pauses where nobody is talking (jump cuts)' }, airBox, h('span', null, 'Remove dead air')), more),
        h('div', { class: 'row wrap' }, apply, reset, h('button', { class: 'btn quiet', type: 'button', onclick: close }, 'Cancel'))),
      prevHost));
    paint();
    const first = words.find(x => x[1] >= s - 0.05);
    if (first) wordBox.scrollTop = Math.max(0, first[0].offsetTop - wordBox.offsetTop - 24);
  }
  return box;
}

function ring(score) {
  const r = 40, c = 2 * Math.PI * r;
  return h('div', { class: 'ring', role: 'img', 'aria-label': `Viral score ${score} out of 100` },
    svg('svg', { viewBox: '0 0 100 100' },
      svg('circle', { cx: 50, cy: 50, r, fill: 'none', stroke: 'var(--bg)', 'stroke-width': 9 }),
      svg('circle', { cx: 50, cy: 50, r, fill: 'none', stroke: heat(score), 'stroke-width': 9, 'stroke-linecap': 'round', 'stroke-dasharray': `${c * score / 100} ${c}` })),
    h('div', { class: 'n num', style: `color:${heat(score)}` }, score), h('div', { class: 'lbl' }, 'of 100'));
}

async function copyToClipboard(text, what) {
  try { await navigator.clipboard.writeText(text); toast(what + ' copied'); }
  catch (e) {
    const t = h('textarea', { style: 'position:fixed;opacity:0' }, text); document.body.append(t); t.select();
    try { document.execCommand('copy'); toast(what + ' copied'); } catch (e2) { toast('Could not copy. Select the text and copy it yourself.', true); }
    t.remove();
  }
}

// Caption, two alternatives, hashtags and on-screen title for a clip. Edits save by themselves.
function captionPanel(c) {
  const cap = c.cap || { main: '', alts: ['', ''], tags: [], title: '' };
  const state = { pick: 0 };                       // 0 = main caption, 1 and 2 = the alternatives
  const texts = [cap.main || '', cap.alts[0] || '', cap.alts[1] || ''];
  const labels = ['Main caption', 'Funny option', 'Curiosity option'];
  const tags = h('input', { type: 'text', value: (cap.tags || []).join(' '), 'aria-label': 'Hashtags' });
  const onScreen = h('input', { type: 'text', value: cap.title || '', 'aria-label': 'On-screen title', maxlength: 120 });
  const areas = texts.map((t, i) => h('textarea', { rows: 2, 'aria-label': labels[i], onchange: () => { texts[i] = areas[i].value; save(); } }, t));
  const radios = texts.map((_, i) => h('input', { type: 'radio', name: 'cap-' + c.id, checked: i === 0, 'aria-label': 'Use ' + labels[i], onchange: () => { state.pick = i; } }));
  const current = () => ({ main: texts[0], alts: [texts[1], texts[2]], tags: tags.value.split(/\s+/).filter(Boolean), title: onScreen.value });
  let t = null;
  function save() { clearTimeout(t); t = setTimeout(() => api(`/api/clips/${c.id}`, { method: 'PATCH', body: { cap: current() } }).catch(e => toast(e.message, true)), 300); }
  tags.onchange = save; onScreen.onchange = save;
  const tagText = () => current().tags.map(x => x.startsWith('#') ? x : '#' + x).join(' ');
  const chosen = () => texts[state.pick].trim();
  const rewrite = h('button', { class: 'btn quiet sm', type: 'button', onclick: async () => {
    rewrite.disabled = true; rewrite.textContent = 'Writing…';
    try {
      const r = await api(`/api/clips/${c.id}/captions`, { method: 'POST' });
      if (r.cap) { texts[0] = r.cap.main; texts[1] = r.cap.alts[0]; texts[2] = r.cap.alts[1]; areas.forEach((a, i) => { a.value = texts[i]; }); tags.value = r.cap.tags.join(' '); onScreen.value = r.cap.title; c.cap = r.cap; }
    } catch (ex) { toast(ex.message, true); }
    rewrite.disabled = false; rewrite.textContent = 'Write new ones';
  } }, 'Write new ones');
  const el = h('details', { class: 'mini caps', open: true }, h('summary', null, 'Caption and hashtags'),
    h('div', { class: 'stack', style: 'gap:10px' },
      texts.map((_, i) => h('div', { class: 'capopt' }, h('label', { class: 'check', style: 'align-items:center' }, radios[i], h('strong', { class: 'small' }, labels[i] + (i === 0 ? ' (recommended)' : ''))), areas[i])),
      h('label', { class: 'field' }, 'Hashtags', tags),
      h('label', { class: 'field' }, 'On-screen title (for your own use or editing)', onScreen),
      h('div', { class: 'row wrap' },
        h('button', { class: 'btn sm', type: 'button', onclick: () => copyToClipboard(chosen(), 'Caption') }, 'Copy caption'),
        h('button', { class: 'btn sm', type: 'button', onclick: () => copyToClipboard(tagText(), 'Hashtags') }, 'Copy hashtags'),
        h('button', { class: 'btn sm primary', type: 'button', onclick: () => copyToClipboard((chosen() + '\n\n' + tagText()).trim(), 'Caption and hashtags') }, 'Copy everything'),
        rewrite)));
  return { el, text: () => (chosen() + (tagText() ? '\n\n' + tagText() : '')).trim(), title: () => onScreen.value.trim() };
}

// Text cards burned into the clip (like a title label in the middle of the screen). Edit the words and timing, then re-render.
function cardsPanel(c, proj, refresh, getVideo) {
  let cards = (c.cards || []).map(x => ({ ...x }));
  const rows = h('div', { class: 'stack', style: 'gap:8px' });
  const apply = h('button', { class: 'btn primary sm', type: 'button', disabled: true }, 'Apply and re-render');
  const dirty = () => { apply.disabled = false; };
  function paint() {
    rows.replaceChildren(...(cards.length ? cards.map((cd, i) => h('div', { class: 'cardrow' },
      h('input', { type: 'text', value: cd.text, maxlength: 90, 'aria-label': 'Card text', placeholder: 'Text on screen', oninput: e => { cd.text = e.target.value; dirty(); } }),
      h('label', { class: 'small muted' }, 'from ', h('input', { type: 'number', min: 0, step: 0.1, value: cd.start, 'aria-label': 'Card start (seconds)', style: 'width:72px', oninput: e => { cd.start = parseFloat(e.target.value) || 0; dirty(); } })),
      h('label', { class: 'small muted' }, 'to ', h('input', { type: 'number', min: 0, step: 0.1, value: cd.end, 'aria-label': 'Card end (seconds)', style: 'width:72px', oninput: e => { cd.end = parseFloat(e.target.value) || 0; dirty(); } })),
      h('button', { class: 'btn quiet sm', type: 'button', onclick: () => { cards.splice(i, 1); dirty(); paint(); } }, 'Remove')))
      : [h('p', { class: 'small muted' }, 'No text cards on this clip.')]));
  }
  paint();
  const add = h('button', { class: 'btn sm', type: 'button', onclick: () => {
    const v = getVideo && getVideo();
    const t = v && isFinite(v.currentTime) ? Math.round(v.currentTime * 10) / 10 : 0.5;
    cards.push({ text: '', start: t, end: Math.round((t + 3) * 10) / 10 }); dirty(); paint();
    const inputs = rows.querySelectorAll('input[type=text]'); inputs[inputs.length - 1] && inputs[inputs.length - 1].focus();
  } }, 'Add a text card');
  apply.onclick = async () => {
    apply.disabled = true;
    const clean = cards.filter(x => x.text.trim() && x.end > x.start);
    try { await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: c.start, end: c.end, layout: c.layout, captions: c.captions, cards: clean } }); toast('Re-rendering with your text.'); refresh(); }
    catch (ex) { toast(ex.message, true); apply.disabled = false; }
  };
  return h('details', { class: 'mini caps' }, h('summary', null, 'Text on screen'),
    h('div', { class: 'stack', style: 'gap:10px' },
      h('p', { class: 'small muted' }, 'Times are seconds into the clip. Emoji can’t be burned into the video, so they are left out. Pause the video where you want a card, then press Add.'),
      rows, h('div', { class: 'row wrap' }, add, apply)));
}

function clipCard(c, proj, refresh) {
  const subs = c.subs || {};
  const labels = [['hook', 'Hook'], ['flow', 'Flow'], ['value', 'Value'], ['trend', 'Trend']];
  const title = h('input', { class: 'title-input', type: 'text', value: c.title || '', 'aria-label': 'Clip title', maxlength: 200,
    onchange: () => api(`/api/clips/${c.id}`, { method: 'PATCH', body: { title: title.value } }).catch(e => toast(e.message, true)) });
  const ready = c.status === 'ready';
  const vid = h('div', { class: 'vid' }, ready
    ? h('video', { controls: true, preload: 'metadata', playsinline: true, poster: c.has_thumb ? `/media/clipthumb/${c.id}?v=${c.version}` : null, src: `/media/clip/${c.id}?v=${c.version}` })
    : (c.status === 'error' ? h('span', { class: 'err' }, 'Render failed: ' + (c.error || 'unknown error')) : h('span', null, c.status === 'rendering' ? 'Rendering…' : 'Waiting in line…')));

  const pubs = h('div', { class: 'pubs' });
  const capsP = c.cap ? captionPanel(c) : null;
  const cardsP = ready ? cardsPanel(c, proj, refresh, () => vid.querySelector('video')) : null;
  const trimHost = h('div');
  const trimBtn = h('button', { class: 'btn', type: 'button', disabled: !ready, 'aria-expanded': 'false', onclick: () => {
    const open = trimBtn.getAttribute('aria-expanded') === 'true';
    trimBtn.setAttribute('aria-expanded', String(!open));
    trimBtn.textContent = open ? 'Trim / extend' : 'Close editor';
    if (open) trimHost.replaceChildren();
    else trimHost.replaceChildren(trimEditor(c, proj, () => { trimBtn.setAttribute('aria-expanded', 'false'); trimBtn.textContent = 'Trim / extend'; trimHost.replaceChildren(); }, refresh));
  } }, 'Trim / extend');
  const shape = !ready || !c.w ? null : (c.w === 1080 && c.h === 1920
    ? h('span', { class: 'chip ok', title: 'Vertical, ready for TikTok, Reels and Shorts' }, '9:16 · 1080×1920')
    : h('span', { class: 'chip bad' }, `${c.w}×${c.h}: being fixed to 9:16…`));
  const jc = ready && c.jumpcut ? h('span', { class: 'chip', title: 'Pauses where nobody was talking were cut out' }, `${c.jumpcut.cuts} jump cut${c.jumpcut.cuts === 1 ? '' : 's'} · ${(+c.jumpcut.removed).toFixed(1)}s of dead air removed`) : null;
  const lay = ready && c.used ? h('span', { class: 'chip', title: 'How this clip was framed' }, (c.layout === 'auto' ? 'Auto → ' : '') + (LAYOUT_NAMES[c.used] || c.used)) : null;

  const el = h('article', { class: 'card clip', id: 'clip-' + c.id },
    vid,
    h('div', { class: 'clip-body' },
      h('div', { class: 'clip-top' },
        h('div', { class: 'stack', style: 'gap:8px;min-width:0' }, title,
          h('div', { class: 'row wrap small muted' }, h('span', { class: 'num' }, `${fmt(c.start)} – ${fmt(c.end)} in the source`), h('span', null, '·'), h('span', { class: 'num' }, Math.round(c.jumpcut ? c.jumpcut.length : c.duration) + 's'),
            h('span', { class: 'chip', style: `color:${heat(c.score)}` }, verdict(c.score)), shape, lay, jc)),
        ring(c.score)),
      h('div', { class: 'subs' }, labels.map(([k, l]) => h('div', { class: 'sub' }, h('span', { class: 'muted' }, l),
        h('div', { class: 'bar' }, h('i', { style: `width:${subs[k] || 0}%;background:${heat(subs[k] || 0)}` })), h('span', { class: 'num' }, subs[k] ?? '–')))),
      c.reasons.length > 0 && h('div', { class: 'reasons' }, c.reasons.map(r => h('span', { class: 'chip' + (r.startsWith('⚠') ? ' warn' : '') }, r))),
      capsP && capsP.el,
      cardsP,
      ...clipExtras(c, proj, refresh),
      h('details', { class: 'mini' }, h('summary', null, 'Transcript'), h('p', { class: 'transcript' }, c.transcript)),
      h('div', { class: 'actions' },
        h('button', { class: 'btn primary', disabled: !ready, onclick: () => openPublish(c, proj, () => loadPubs(), capsP) }, 'Publish'),
        h('a', { class: 'btn', href: ready ? `/media/clip/${c.id}?dl=1` : null, 'aria-disabled': String(!ready), style: ready ? '' : 'opacity:.5;pointer-events:none' }, 'Download'),
        trimBtn),
      trimHost,
      pubs));
  async function loadPubs() {
    if (!ready) return;
    try {
      const rows = await api(`/api/clips/${c.id}/publishes`);
      pubs.replaceChildren(...rows.slice(0, 4).map(p => h('div', { class: 'row small' },
        h('span', { class: 'chip ' + (p.status === 'done' ? 'ok' : p.status === 'error' ? 'bad' : 'warn') }, p.platform === 'youtube' ? 'YouTube' : 'TikTok'),
        h('span', { class: 'muted' }, p.message), p.url && h('a', { href: p.url, target: '_blank', rel: 'noopener' }, 'Open'))));
    } catch (e) { /* ignore */ }
  }
  loadPubs();
  return el;
}

async function renderProject(id) {
  const head = h('div'), prog = h('div'), pipeBox = h('div'), briefHost = h('div'), stripBox = h('div'), list = h('div');
  const cards = new Map();
  shell('projects', head, prog, pipeBox, briefHost, stripBox, list);
  let briefKey = '';
  let busyClips = false;

  async function refresh() {
    let p;
    try { p = await api('/api/projects/' + id); } catch (e) { stopPolling(); head.replaceChildren(h('p', { class: 'err' }, e.message)); return; }
    head.replaceChildren(
      h('a', { class: 'crumb', href: '#/' }, '← All projects'),
      h('div', { class: 'row wrap', style: 'align-items:flex-start' },
        h('div', { class: 'page-head', style: 'margin:0;min-width:0;flex:1' }, h('h1', { style: 'font-size:28px;word-break:break-word' }, p.title || 'Untitled'),
          h('p', { class: 'muted small' }, p.duration ? `${fmt(p.duration)} source · ` : '', p.kind === 'url' ? p.source : 'Uploaded file')),
        h('button', { class: 'btn danger sm', disabled: p.status === 'cancelling', onclick: async () => {
          const busy = !['done', 'error'].includes(p.status);
          if (!confirm(busy ? 'Cancel this and throw it away? Anything downloaded so far is deleted.' : 'Delete this project and its clips?')) return;
          try { await api('/api/projects/' + id, { method: 'DELETE' }); stopPolling(); toast(busy ? 'Cancelled.' : 'Deleted.'); location.hash = '#/'; } catch (ex) { toast(ex.message, true); }
        } }, !['done', 'error'].includes(p.status) ? (p.status === 'cancelling' ? 'Cancelling…' : 'Cancel') : 'Delete')));
    const working = !['done', 'error'].includes(p.status);
    if (p.status === 'done' && p.timings && p.timings.total) head.append(h('p', { class: 'small muted', style: 'margin-top:6px' }, timingsLine(p.timings)));
    if (working) {
      prog.replaceChildren(h('div', { class: 'card stack', style: 'margin:20px 0' }, h('div', { class: 'row' }, h('strong', null, p.message), h('span', { class: 'spacer' }), h('span', { class: 'muted num' }, Math.round(p.progress * 100) + '%')),
        h('div', { class: 'progress' }, h('i', { style: `width:${Math.max(2, p.progress * 100)}%` })),
        h('p', { class: 'muted small' }, 'You can leave this page. It keeps working in the background.')));
    } else if (p.status === 'error') {
      prog.replaceChildren(h('div', { class: 'card stack', style: 'margin:20px 0;border-color:var(--danger)' }, h('strong', null, 'This project failed'), h('p', { class: 'err' }, p.error || 'Unknown error'), h('div', { class: 'row' }, h('button', { class: 'btn primary', onclick: async () => { try { await api(`/api/projects/${id}/retry`, { method: 'POST' }); if (!pollTimer) pollTimer = setInterval(refresh, 2000); refresh(); } catch (ex) { toast(ex.message, true); } } }, 'Try again'))));
    } else prog.replaceChildren();

    updatePipeline(pipeBox, id, refresh);

    // "tell me what you're looking for": looks again at the same video (no new download)
    const bk = p.status + '|' + (working ? '' : 1);
    if (bk !== briefKey) {
      briefKey = bk;
      if (!working && (p.status === 'done' || p.clips.length)) {
        const ta = h('textarea', { rows: 3, maxlength: 1500, 'aria-label': 'What you are looking for', placeholder: 'e.g. "more rage and big reactions, anything where he loses money, skip the donation reading"' }, (p.opts && p.opts.brief) || '');
        const go = h('button', { class: 'btn primary sm', type: 'button', onclick: async () => {
          go.disabled = true;
          try { await api(`/api/projects/${id}/refind`, { method: 'POST', body: { brief: ta.value.trim() } }); briefKey = ''; if (!pollTimer) pollTimer = setInterval(refresh, 2000); refresh(); }
          catch (ex) { toast(ex.message, true); go.disabled = false; }
        } }, 'Find more clips like this');
        briefHost.replaceChildren(h('details', { class: 'card mini caps', style: 'margin:0 0 18px' }, h('summary', null, 'Tell ClipForge what you’re looking for'),
          h('div', { class: 'stack', style: 'gap:10px;margin-top:10px' },
            h('p', { class: 'small muted' }, 'Describe the creator’s style or the moments you want (or don’t want). ClipForge looks through the same video again in seconds, with no new download, and adds new clips that don’t overlap the ones you have.'),
            ta, h('div', { class: 'row' }, go))));
      } else briefHost.replaceChildren();
    }

    // heat strip
    if (p.clips.length && p.duration) {
      stripBox.replaceChildren(h('div', { style: 'margin:22px 0 26px' },
        h('div', { class: 'row', style: 'margin-bottom:8px' }, h('h3', null, 'Where the best moments are'), h('span', { class: 'spacer' }), h('span', { class: 'small muted' }, 'Hotter colour = higher score')),
        h('div', { class: 'strip' }, p.clips.map(c => h('button', { type: 'button', title: `${c.title} · ${c.score}`, 'aria-label': `Jump to clip: ${c.title}, score ${c.score}`,
          style: `position:absolute;top:8px;bottom:8px;border:0;border-radius:4px;cursor:pointer;left:${c.start / p.duration * 100}%;width:max(6px,${(c.end - c.start) / p.duration * 100}%);background:${heat(c.score)}`,
          onclick: () => { const t = document.getElementById('clip-' + c.id); t && t.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }))),
        h('div', { class: 'strip-scale num' }, h('span', null, '0:00'), h('span', null, fmt(p.duration / 2)), h('span', null, fmt(p.duration)))));
    } else stripBox.replaceChildren();

    // clip cards (replace only the ones that changed so playing videos aren't interrupted)
    const ids = new Set(p.clips.map(c => c.id));
    for (const [cid, v] of cards) if (!ids.has(cid)) { v.el.remove(); cards.delete(cid); }
    p.clips.forEach((c, i) => {
      const sig = [c.status, c.version, c.score, c.layout, c.captions, c.start, c.end, c.w, c.h, c.used, c.cap ? 1 : 0, c.dead_air, c.jumpcut ? c.jumpcut.length : 0].join('|');
      const old = cards.get(c.id);
      if (!old || old.sig !== sig) {
        const el = clipCard(c, p, refresh);
        if (old) old.el.replaceWith(el); else list.append(el);
        cards.set(c.id, { el, sig });
      }
    });
    p.clips.forEach((c, i) => { const el = cards.get(c.id).el; if (list.children[i] !== el) list.insertBefore(el, list.children[i] || null); });
    if (!p.clips.length && !working && p.status === 'done') list.replaceChildren(h('p', { class: 'muted' }, 'No clips were found in this video.'));

    busyClips = p.clips.some(c => ['queued', 'rendering'].includes(c.status));
    if (!working && !busyClips) stopPolling();
    else if (!pollTimer) pollTimer = setInterval(refresh, 2000);
  }
  await refresh();
}

// ------------------------------------------------------------------ publish modal
async function openPublish(clip, proj, onDone, capsP) {
  const conns = await api('/api/connections');
  const by = Object.fromEntries(conns.map(c => [c.platform, c]));
  const picked = { youtube: !!by.youtube.connected, tiktok: false };
  const title = h('input', { type: 'text', value: (capsP && capsP.title()) || clip.title || '', maxlength: 100, 'aria-label': 'Title' });
  const desc = h('textarea', { 'aria-label': 'Description', rows: 5 }, (capsP && capsP.text()) || '#shorts #fyp');
  const ytPriv = h('select', null, [['private', 'Private'], ['unlisted', 'Unlisted'], ['public', 'Public']].map(o => h('option', { value: o[0] }, o[1])));
  const ttMode = h('select', null, [['direct', 'Post now'], ['draft', 'Send to my TikTok drafts']].map(o => h('option', { value: o[0] }, o[1])));
  const ttPriv = h('select', null, [['SELF_ONLY', 'Only me'], ['MUTUAL_FOLLOW_FRIENDS', 'Friends'], ['PUBLIC_TO_EVERYONE', 'Everyone']].map(o => h('option', { value: o[0] }, o[1])));
  const rights = h('input', { type: 'checkbox' });
  const err = h('p', { class: 'err', role: 'alert' });
  const results = h('div', { class: 'stack', style: 'gap:8px' });
  const go = h('button', { class: 'btn primary', type: 'button' }, 'Publish');
  let timer = null;
  const close = () => { clearInterval(timer); scrim.remove(); document.removeEventListener('keydown', onKey); onDone && onDone(); };
  const onKey = e => { if (e.key === 'Escape') close(); };

  function platRow(key, label, extra) {
    const c = by[key];
    const box = h('input', { type: 'checkbox', checked: picked[key], disabled: !c.connected, onchange: e => { picked[key] = e.target.checked; extraBox.style.display = e.target.checked ? '' : 'none'; } });
    const extraBox = h('div', { class: 'stack', style: 'gap:10px;margin-top:12px;' + (picked[key] ? '' : 'display:none') }, extra);
    return h('div', { class: 'plat' + (c.connected ? '' : ' off'), style: 'flex-wrap:wrap' },
      h('label', { class: 'check', style: 'align-items:center;flex:1' }, box, h('strong', null, label)),
      c.connected ? h('span', { class: 'small muted' }, c.account) : h('a', { class: 'small', href: '#/connections', onclick: close }, 'Connect ' + label),
      h('div', { style: 'flex-basis:100%' }, extraBox));
  }

  function handBlock(plat, label, url, openLabel, open, getText, copyWhat, note) {
    return h('details', { class: 'mini', open },
      h('summary', null, `Post to ${label} by hand (no connection needed)`),
      h('div', { class: 'stack', style: 'gap:10px' },
        h('p', { class: 'small muted' }, note + ' ClipForge gets the video and text ready; you upload it.'),
        h('ol', { class: 'small', style: 'margin:0;padding-left:20px;display:flex;flex-direction:column;gap:6px' },
          h('li', null, h('a', { class: 'btn sm', href: `/media/clip/${clip.id}?dl=1` }, 'Download the clip')),
          h('li', null, h('button', { class: 'btn sm', type: 'button', onclick: () => copyToClipboard(getText(), copyWhat) }, 'Copy ' + copyWhat.toLowerCase())),
          h('li', null, h('button', { class: 'btn sm', type: 'button', onclick: () => window.open(url, '_blank', 'noopener') }, openLabel), ' then choose the downloaded file and paste the text.'),
          h('li', null, h('button', { class: 'btn sm', type: 'button', onclick: async () => { try { await api(`/api/clips/${clip.id}/manual-publish`, { method: 'POST', body: { platform: plat } }); toast('Noted. It will show as posted by hand.'); } catch (ex) { toast(ex.message, true); } } }, 'I posted it')))));
  }

  const scrim = h('div', { class: 'scrim', onclick: e => { if (e.target === scrim) close(); } },
    h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Publish clip' },
      h('div', { class: 'row' }, h('h2', null, 'Publish clip'), h('span', { class: 'spacer' }), h('button', { class: 'btn quiet sm', onclick: close }, 'Close')),
      h('label', { class: 'field' }, 'Title', title), h('label', { class: 'field' }, 'Description', desc),
      platRow('youtube', 'YouTube Shorts', [h('label', { class: 'field' }, 'Visibility', ytPriv), h('p', { class: 'small muted' }, 'Until Google approves your API project, YouTube keeps uploads private.')]),
      platRow('tiktok', 'TikTok', [h('label', { class: 'field' }, 'How', ttMode), h('label', { class: 'field' }, 'Who can watch', ttPriv), h('p', { class: 'small muted' }, 'Until TikTok approves your app, direct posts are limited to “Only me”.')]),
      h('label', { class: 'check' }, rights, h('span', { class: 'small muted' }, 'I own this content or have permission to post it.')),
      err, results, go,
      handBlock('tiktok', 'TikTok', 'https://www.tiktok.com/tiktokstudio/upload', 'Open TikTok upload page', !by.tiktok.connected,
        () => [desc.value.trim(), (clip.cap && clip.cap.attribution) || ''].filter(Boolean).join('\n\n'), 'Caption and hashtags',
        'Works with any TikTok account, as long as you are signed in to TikTok in this browser. On your phone instead? AirDrop the downloaded clip to yourself and post it from the TikTok app.'),
      handBlock('youtube', 'YouTube Shorts', 'https://www.youtube.com/upload', 'Open YouTube upload page', !by.youtube.connected,
        () => title.value.trim() + '\n\n' + desc.value.trim(), 'Title and description',
        'Works with any YouTube channel you are signed in to in this browser. Vertical clips under 3 minutes are posted as Shorts automatically.')));
  document.body.append(scrim); document.addEventListener('keydown', onKey);

  go.onclick = async () => {
    err.textContent = '';
    const platforms = Object.keys(picked).filter(k => picked[k]);
    if (!platforms.length) { err.textContent = 'Pick at least one platform.'; return; }
    if (!rights.checked) { err.textContent = 'Confirm you have the right to post this content.'; return; }
    go.disabled = true;
    try {
      const pubBody = { platforms, rights: true, title: title.value, description: desc.value, yt_privacy: ytPriv.value, tt_mode: ttMode.value, tt_privacy: ttPriv.value };
      try { await api(`/api/clips/${clip.id}/publish`, { method: 'POST', body: pubBody }); }
      catch (ex) { if (/campaign/i.test(ex.message) && confirm(ex.message + '\n\nPublish anyway?')) await api(`/api/clips/${clip.id}/publish`, { method: 'POST', body: { ...pubBody, override: true } }); else throw ex; }
      const tick = async () => {
        const rows = (await api(`/api/clips/${clip.id}/publishes`)).slice(0, platforms.length);
        results.replaceChildren(...rows.map(p => h('div', { class: 'row small' },
          h('span', { class: 'chip ' + (p.status === 'done' ? 'ok' : p.status === 'error' ? 'bad' : 'warn') }, p.platform === 'youtube' ? 'YouTube' : 'TikTok'),
          h('span', { class: p.status === 'error' ? 'err' : 'muted' }, p.message), p.url && h('a', { href: p.url, target: '_blank', rel: 'noopener' }, 'Open'))));
        if (rows.every(p => ['done', 'error'].includes(p.status))) { clearInterval(timer); go.disabled = false; go.textContent = 'Publish again'; }
      };
      await tick(); timer = setInterval(() => tick().catch(() => {}), 2000);
    } catch (ex) { err.textContent = ex.message; go.disabled = false; }
  };
}

// ------------------------------------------------------------------ connections
function copyCode(text) {
  return h('code', { class: 'copy', title: 'Click to copy', onclick: () => { navigator.clipboard && navigator.clipboard.writeText(text); toast('Copied'); } }, text);
}

async function renderConnections(q) {
  const [conns, s] = await Promise.all([api('/api/connections'), api('/api/settings')]);
  if (q.get('connected')) toast('Connected ' + (q.get('connected') === 'youtube' ? 'YouTube' : 'TikTok'));
  if (q.get('error')) toast(q.get('error'), true);

  function card(c) {
    const isYt = c.platform === 'youtube';
    const idKey = isYt ? 'yt_client_id' : 'tt_client_key', secKey = isYt ? 'yt_client_secret' : 'tt_client_secret';
    const idIn = h('input', { type: 'text', value: s[idKey] || '', autocomplete: 'off', 'aria-label': isYt ? 'Client ID' : 'Client key' });
    const secIn = h('input', { type: 'password', placeholder: s.secrets_set[secKey] ? 'Saved. Type to replace.' : '', autocomplete: 'off', 'aria-label': 'Client secret' });
    const steps = isYt ? [
      h('li', null, 'Open ', h('b', null, 'console.cloud.google.com'), ' and create a project.'),
      h('li', null, 'Enable ', h('b', null, 'YouTube Data API v3'), '.'),
      h('li', null, 'Set up the ', h('b', null, 'OAuth consent screen'), ' (External) and add your own Google account as a test user.'),
      h('li', null, 'Create ', h('b', null, 'Credentials → OAuth client ID → Web application'), ' and paste the redirect address below.'),
      h('li', null, 'Copy the client ID and secret into the boxes here.')] : [
      h('li', null, 'Open ', h('b', null, 'developers.tiktok.com'), ' and create an app.'),
      h('li', null, 'Add ', h('b', null, 'Login Kit'), ' and ', h('b', null, 'Content Posting API'), ' with scopes user.info.basic, video.publish and video.upload.'),
      h('li', null, 'TikTok needs an ', h('b', null, 'https'), ' redirect address. Use a tunnel (for example Cloudflare Tunnel), put its address in Settings → Public address, then register the redirect below.'),
      h('li', null, 'Copy the client key and secret into the boxes here.'),
      h('li', null, h('b', null, 'Don’t want to set this up?'), ' You don’t have to. Open any clip → Publish → “Post to TikTok by hand” and ClipForge prepares the video and caption for you.')];
    return h('section', { class: 'card stack' },
      h('div', { class: 'row' }, h('h2', null, c.label), h('span', { class: 'spacer' }),
        c.connected ? h('span', { class: 'chip ok' }, 'Connected as ' + c.account) : h('span', { class: 'chip' }, 'Not connected')),
      h('label', { class: 'field' }, isYt ? 'Client ID' : 'Client key', idIn), h('label', { class: 'field' }, 'Client secret', secIn),
      h('div', { class: 'field' }, 'Redirect address to register', copyCode(s.redirects[c.platform])),
      h('div', { class: 'row wrap' },
        h('button', { class: 'btn', onclick: async () => { await api('/api/settings', { method: 'PUT', body: { [idKey]: idIn.value, [secKey]: secIn.value } }); toast('Saved'); renderConnections(new URLSearchParams()); } }, 'Save credentials'),
        c.configured || (idIn.value && s.secrets_set[secKey]) ? h('a', { class: 'btn primary', href: `/oauth/${c.platform}/start` }, c.connected ? 'Reconnect' : 'Connect ' + c.label) : null,
        c.connected && h('button', { class: 'btn danger', onclick: async () => { await api('/api/connections/' + c.platform, { method: 'DELETE' }); renderConnections(new URLSearchParams()); } }, 'Disconnect')),
      h('details', { class: 'mini' }, h('summary', null, 'How to get these credentials'), h('ol', { class: 'steps' }, steps)));
  }
  shell('connections',
    h('div', { class: 'page-head' }, h('h1', null, 'Connections'), h('p', { class: 'muted' }, 'Link your own accounts so Publish can post for you. You bring your own developer keys, so there are no per-post fees.')),
    h('div', { class: 'cgrid' }, conns.map(card)));
}

// ------------------------------------------------------------------ settings
function updatesCard(s, up) {
  const repo = h('input', { type: 'text', value: s.update_repo || '', placeholder: 'your-name/clipforge' });
  const token = h('input', { type: 'password', placeholder: s.secrets_set.update_token ? 'Saved. Type to replace.' : 'Only needed if the repository is private', autocomplete: 'off' });
  const status = h('p', { class: 'small muted' }, statusText(up));
  function statusText(u) {
    if (!u) return '';
    if (u.error) return u.error;
    if (!u.configured) return 'Enter the GitHub repository ClipForge updates from.';
    return u.available ? `Version ${u.latest_pretty} is available.` : 'You have the latest version.';
  }
  return h('section', { class: 'card stack' }, h('h2', null, 'Updates'),
    h('p', { class: 'muted small' }, `Installed version ${up.current_pretty}`),
    h('label', { class: 'field' }, 'Update source (GitHub repository)', repo),
    h('label', { class: 'field' }, 'Access token (optional)', token),
    status,
    h('div', { class: 'row wrap' },
      h('button', { class: 'btn', onclick: async () => {
        await api('/api/settings', { method: 'PUT', body: { update_repo: repo.value, update_token: token.value } });
        const u = await checkUpdate(true); status.textContent = statusText(u); toast('Saved');
      } }, 'Save and check'),
      up.available && h('button', { class: 'btn primary', onclick: doUpdate }, 'Update now')));
}
async function renderSettings() {
  const [s, hl, up] = await Promise.all([api('/api/settings'), api('/api/health'), api('/api/update/check')]);
  const model = h('select', null, [['', `Automatic (${hl.default_model}, ${hl.device})`], ['tiny', 'tiny – fastest'], ['base', 'base'], ['small', 'small'], ['medium', 'medium'], ['large-v3', 'large-v3 – most accurate']].map(o => h('option', { value: o[0], selected: o[0] === (s.whisper_model || '') }, o[1])));
  const llm = h('input', { type: 'text', value: s.ollama_model || '', placeholder: 'For example llama3.1:8b (leave empty to skip)' });
  const geo = h('input', { type: 'text', value: s.trends_geo || 'US', maxlength: 2 });
  const pub = h('input', { type: 'text', value: s.public_url || '', placeholder: 'https://… (only needed for TikTok)' });
  shell('settings',
    h('div', { class: 'page-head' }, h('h1', null, 'Settings')),
    h('div', { class: 'cgrid' },
      h('section', { class: 'card stack' }, h('h2', null, 'Analysis'),
        h('label', { class: 'field' }, 'Speech recognition model', model),
        h('label', { class: 'field' }, 'Local AI second opinion (Ollama)', llm),
        h('label', { class: 'field' }, 'Trend region (two-letter code)', geo),
        h('label', { class: 'field' }, 'Public address (for TikTok sign-in)', pub),
        h('button', { class: 'btn primary', onclick: async () => { await api('/api/settings', { method: 'PUT', body: { whisper_model: model.value, ollama_model: llm.value, trends_geo: geo.value.toUpperCase(), public_url: pub.value } }); toast('Saved'); } }, 'Save settings')),
      h('section', { class: 'card stack' }, h('h2', null, 'This computer'),
        h('div', { class: 'row' }, h('span', { class: 'chip ' + (hl.ffmpeg ? 'ok' : 'bad') }, hl.ffmpeg ? 'Video tools ready' : 'Video tools missing')),
        h('div', { class: 'row' }, h('span', { class: 'chip ' + (hl.captions ? 'ok' : 'bad') }, hl.captions ? 'Captions available' : 'Captions unavailable on this ffmpeg build')),
        h('p', { class: 'muted small' }, `Speech runs on your ${hl.device === 'cuda' ? 'graphics card' : 'processor'}. ${hl.device === 'cuda' ? '' : 'An NVIDIA graphics card makes transcription many times faster.'}`),
        h('p', { class: 'muted small' }, 'Add your own trending topics (one per line) to data/trends.txt to boost matching clips in the Trend score.')),
      monitorSettingsCard(s),
      streamSettingsCard(s),
      updatesCard(s, up),
      launcherCard(),
      h('section', { class: 'card stack' }, h('h2', null, 'Stop ClipForge'),
        h('p', { class: 'muted small' }, 'ClipForge keeps running quietly in the background after you close this tab. Quit it here if you want it fully stopped; open it again any time from Spotlight.'),
        h('button', { class: 'btn danger', onclick: async () => {
          if (!confirm('Quit ClipForge? Anything still processing will be lost.')) return;
          try { await fetch('/api/quit', { method: 'POST', headers: { 'X-ClipForge': '1' } }); } catch (e) { /* server already gone */ }
          appEl.replaceChildren(h('div', { class: 'auth-form', style: 'min-height:100vh' }, h('div', { class: 'stack', style: 'max-width:380px' }, h('h2', null, 'ClipForge has stopped'), h('p', { class: 'muted' }, 'You can close this tab. To start it again, press Cmd + Space, type ClipForge, and press Enter.'))));
        } }, 'Quit ClipForge'))));
}

// "Open from Spotlight, no Terminal": installs or repairs the ClipForge app in Applications
function launcherCard() {
  const box = h('section', { class: 'card stack' }, h('h2', null, 'Open ClipForge without Terminal'), h('p', { class: 'muted small' }, 'Checking…'));
  (async () => {
    let st;
    try { st = await api('/api/launcher'); } catch (e) { box.replaceChildren(); box.style.display = 'none'; return; }
    if (!st.mac) { box.style.display = 'none'; return; }
    const msg = h('p', { class: 'muted small' });
    const btn = h('button', { class: 'btn' + (st.installed ? '' : ' primary'), type: 'button', onclick: async () => {
      btn.disabled = true; msg.textContent = 'Installing…';
      try {
        await fetch('/api/launcher', { method: 'POST', headers: { 'X-ClipForge': '1' }, credentials: 'same-origin' }).then(async r => { if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Failed'); });
        msg.textContent = 'Done. Now quit ClipForge below, close the Terminal window, and from then on press Cmd + Space, type ClipForge and press Enter.';
        btn.textContent = 'Reinstall the app';
      } catch (ex) { msg.textContent = ex.message; }
      btn.disabled = false;
    } }, st.installed ? 'Reinstall the app' : 'Install the ClipForge app');
    msg.textContent = st.installed
      ? 'The ClipForge app is installed. Open it with Cmd + Space, type ClipForge, press Enter. No Terminal needed. If you started ClipForge from Terminal this time, quit it below and close Terminal first.'
      : 'Not installed yet. Install it here, then you can open ClipForge from Spotlight without ever using Terminal.';
    const rows = [['App in Applications', st.installed ? 'yes' : 'NO'], ['Launcher is the fixed version', st.launcher_ok ? 'yes' : 'NO'],
      ['Start script present', st.has_launch_sh ? 'yes' : 'NO'], ['ClipForge environment found', st.has_venv ? 'yes' : 'NO'], ['ClipForge folder', st.folder], ['App location', st.path]];
    const details = h('details', { class: 'mini' }, h('summary', null, 'Details (send me a screenshot of this if it doesn’t work)'),
      h('div', { class: 'stack', style: 'gap:6px;font-size:13px' }, rows.map(r => h('div', null, h('strong', null, r[0] + ': '), h('span', { style: 'word-break:break-all' }, r[1]))),
        st.launcher_log && h('pre', { style: 'white-space:pre-wrap;font-size:12px;max-height:160px;overflow:auto' }, 'Launcher log:\n' + st.launcher_log),
        st.server_log && h('pre', { style: 'white-space:pre-wrap;font-size:12px;max-height:160px;overflow:auto' }, 'Server log:\n' + st.server_log)));
    let fix = null;
    if (st.protected) {
      const fixBtn = h('button', { class: 'btn primary', type: 'button', onclick: async () => {
        if (!confirm('ClipForge will restart and move itself to ' + st.new_home + '. Your clips and accounts move with it. This takes about a minute. Continue?')) return;
        fixBtn.disabled = true;
        try {
          const r = await fetch('/api/relocate', { method: 'POST', headers: { 'X-ClipForge': '1' }, credentials: 'same-origin' });
          if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Failed');
          appEl.replaceChildren(h('div', { class: 'auth-form', style: 'min-height:100vh' }, h('div', { class: 'stack', style: 'max-width:420px' }, h('h2', null, 'Moving ClipForge…'),
            h('p', { class: 'muted' }, 'ClipForge is moving to a place macOS lets it start from. It will reopen in Chrome by itself in about a minute. If it doesn’t, press Cmd + Space, type ClipForge and press Enter. You can then close Terminal.'))));
        } catch (ex) { toast(ex.message, true); fixBtn.disabled = false; }
      } }, 'Fix it: move ClipForge to a safe place');
      fix = h('div', { class: 'stack', style: 'gap:8px;border:1px solid var(--danger);border-radius:12px;padding:14px' },
        h('strong', null, 'This is why the app won’t open on its own'),
        h('p', { class: 'small muted' }, 'ClipForge is in your Downloads, Documents or Desktop folder. macOS blocks background apps from reading those folders, so the ClipForge app can’t start it (Terminal is allowed, which is why that works). Moving it fixes this.'),
        fixBtn);
    }
    box.replaceChildren(h('h2', null, 'Open ClipForge without Terminal'), fix, msg, h('div', { class: 'row' }, btn), details);
  })();
  return box;
}

// ------------------------------------------------------------------ router
async function route() {
  stopPolling();
  if (!state.user) return renderAuth();
  const [path, qs] = (location.hash.slice(1) || '/').split('?');
  const q = new URLSearchParams(qs || '');
  try {
    if (path === '/connections') await renderConnections(q);
    else if (path === '/settings') await renderSettings();
    else if (path === '/creators') await renderCreators();
    else if (path === '/campaigns') await renderCampaigns(q);
    else if (path === '/library') await renderLibrary();
    else if (path.startsWith('/p/')) await renderProject(+path.slice(3));
    else await renderHome();
  } catch (e) { toast(e.message, true); }
}
async function boot() {
  const me = await api('/api/me');
  state.user = me.user; state.first = me.first_run;
  route();
}
window.addEventListener('hashchange', route);
boot();
