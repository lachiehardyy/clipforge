'use strict';
/* ClipForge, part 2: creators, campaigns, instructions, watermarks, library, approve/reject, render history.
   Loaded before app.js; it uses h(), api(), shell(), toast() etc. from there when its functions run. */

const PERTH_TZ = 'Australia/Perth';
function whenText(ts) {
  if (!ts) return '–';
  return new Date(ts * 1000).toLocaleString('en-AU', { timeZone: PERTH_TZ, weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
}
function agoText(ts) {
  if (!ts) return 'never';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 90) return 'just now';
  if (s < 3600) return Math.round(s / 60) + ' min ago';
  if (s < 86400) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' d ago';
}
function lenText(sec) {
  if (!sec) return '';
  const hh = Math.floor(sec / 3600), mm = Math.round(sec % 3600 / 60);
  return hh ? `${hh} h ${mm} min` : `${mm} min`;
}
const PLAT_NAMES = { youtube: 'YouTube', twitch: 'Twitch', kick: 'Kick' };
function optionList(items, selected) {
  return items.map(([v, label]) => h('option', { value: String(v), selected: String(v) === String(selected ?? '') }, label));
}
function chipEl(text, kind, title) { return h('span', { class: 'chip' + (kind ? ' ' + kind : ''), title: title || null }, text); }
function field(label, control, hint) {
  return h('label', { class: 'field' }, h('span', null, label, hint && h('span', { class: 'muted small' }, ' ' + hint)), control);
}
async function lookups() {
  const [campaigns, prof, watermarks] = await Promise.all([api('/api/campaigns'), api('/api/profiles'), api('/api/watermarks')]);
  return { campaigns, profiles: prof.profiles, priorityKeys: prof.priority_keys, watermarks };
}

// ------------------------------------------------------------------ rail badge + hooks used by app.js
async function paintBadge() {
  try {
    const m = await api('/api/monitor');
    const link = document.querySelector('a.nav[href="#/creators"]');
    if (!link) return;
    link.querySelector('.dot')?.remove();
    if (m.unread) link.append(h('span', { class: 'dot', title: m.unread + ' new' }, String(m.unread)));
  } catch (e) { /* not logged in yet */ }
}

// ------------------------------------------------------------------ reject / approve
const REJECT_REASONS = ['Not funny / not interesting', 'Boring or too slow', 'Needs too much context', 'Bad start', 'Cuts off mid-sentence', 'Off-topic for this creator', 'Other'];
function decisionBar(c, onChange) {
  let decision = c.decision || null;
  const host = h('div', { class: 'row wrap decision' });
  const reasonBox = h('div', { class: 'row wrap', style: 'display:none;gap:8px' });
  async function send(verdict, reason) {
    try {
      await api(`/api/clips/${c.id}/decision`, { method: 'POST', body: { verdict, reason } });
      decision = verdict === 'none' ? null : verdict; c.decision = decision; paint(); onChange && onChange(decision);
      if (verdict === 'approved') toast('Approved. ClipForge will look for more like this.');
      if (verdict === 'rejected') toast('Rejected. Noted for next time.');
    } catch (ex) { toast(ex.message, true); }
  }
  function paint() {
    reasonBox.style.display = 'none';
    host.replaceChildren(
      h('button', { class: 'btn sm' + (decision === 'approved' ? ' primary' : ''), type: 'button', 'aria-pressed': String(decision === 'approved'), onclick: () => send(decision === 'approved' ? 'none' : 'approved') }, decision === 'approved' ? '✓ Approved' : 'Approve'),
      h('button', { class: 'btn sm' + (decision === 'rejected' ? ' danger' : ''), type: 'button', 'aria-pressed': String(decision === 'rejected'), onclick: () => {
        if (decision === 'rejected') return send('none');
        reasonBox.style.display = reasonBox.style.display === 'none' ? 'flex' : 'none';
      } }, decision === 'rejected' ? '✗ Rejected' : 'Reject'));
  }
  const sel = h('select', { 'aria-label': 'Why are you rejecting this clip?' }, REJECT_REASONS.map(r => h('option', { value: r }, r)));
  const more = h('input', { type: 'text', placeholder: 'Tell it more (optional)', maxlength: 120, 'aria-label': 'More detail', style: 'min-width:180px' });
  reasonBox.append(sel, more, h('button', { class: 'btn danger sm', type: 'button', onclick: () => send('rejected', sel.value + (more.value.trim() ? ': ' + more.value.trim() : '')) }, 'Reject clip'));
  paint();
  return h('div', { class: 'stack', style: 'gap:8px' }, host, reasonBox);
}

// ------------------------------------------------------------------ campaign rule checks
function checksBlock(c) {
  if (!c.checks || !c.checks.length) return null;
  const bad = c.checks.filter(x => x.kind === 'auto' && !x.ok).length;
  return h('details', { class: 'mini caps', open: bad > 0 },
    h('summary', null, bad ? `Campaign checks: ${bad} to fix` : 'Campaign checks: all passed'),
    h('ul', { class: 'checks' }, c.checks.map(k => h('li', { class: k.kind === 'manual' ? 'manual' : k.ok ? 'ok' : 'bad' },
      h('span', { class: 'mark', 'aria-hidden': 'true' }, k.kind === 'manual' ? '•' : k.ok ? '✓' : '✗'),
      h('span', null, h('strong', null, k.label), k.detail ? ' ' + k.detail : '')))));
}

// ------------------------------------------------------------------ watermark + caption position (re-render without re-downloading)
function posPicker(value, onPick) {
  const cells = ['tl', 'tc', 'tr', 'ml', 'mc', 'mr', 'bl', 'bc', 'br'];
  const wrap = h('div', { class: 'posgrid', role: 'group', 'aria-label': 'Position' });
  const draw = () => wrap.replaceChildren(...cells.map(p => h('button', { type: 'button', 'aria-pressed': String(p === value), 'aria-label': p, onclick: () => { value = p; onPick(p); draw(); } })));
  draw();
  return wrap;
}
function finishPanel(c, proj, refresh) {
  const cur = c.wm || null;
  let mode = !cur ? 'inherit' : cur.mode === 'off' ? 'off' : String(cur.id);
  const box = h('div', { class: 'stack', style: 'gap:12px' }, h('p', { class: 'small muted' }, 'Loading…'));
  const details = h('details', { class: 'mini caps' }, h('summary', null, 'Watermark and caption position'), box);
  let loaded = false;
  details.addEventListener('toggle', async () => {
    if (!details.open || loaded) return; loaded = true;
    let wms = [];
    try { wms = await api('/api/watermarks'); } catch (e) { box.replaceChildren(h('p', { class: 'err' }, e.message)); return; }
    const first = wms.find(w => String(w.id) === mode) || wms[0];
    const st = { size: cur?.size ?? first?.size ?? 0.25, opacity: cur?.opacity ?? first?.opacity ?? 0.8, pos: cur?.pos ?? first?.pos ?? 'tr', start: cur?.start ?? first?.start ?? 0, duration: cur?.duration ?? first?.duration ?? 0 };
    const capAuto = h('input', { type: 'checkbox', checked: c.cap_pos == null });
    const capRange = h('input', { type: 'range', min: 5, max: 70, step: 1, value: c.cap_pos ?? 22, 'aria-label': 'Caption height' });
    const sel = h('select', { 'aria-label': 'Watermark' }, optionList([['inherit', 'Use the creator or campaign default'], ['off', 'No watermark'], ...wms.map(w => [w.id, w.name + (w.enabled ? '' : ' (disabled)')])], mode));
    sel.onchange = () => { mode = sel.value; tweak.style.display = mode === 'inherit' || mode === 'off' ? 'none' : ''; };
    const size = h('input', { type: 'range', min: 5, max: 60, step: 1, value: Math.round(st.size * 100), 'aria-label': 'Size' });
    const op = h('input', { type: 'range', min: 10, max: 100, step: 5, value: Math.round(st.opacity * 100), 'aria-label': 'Opacity' });
    const start = h('input', { type: 'number', min: 0, step: 0.5, value: st.start, style: 'width:80px', 'aria-label': 'Show from (seconds)' });
    const dur = h('input', { type: 'number', min: 0, step: 0.5, value: st.duration, style: 'width:80px', 'aria-label': 'Show for (seconds, 0 = whole clip)' });
    const tweak = h('div', { class: 'stack', style: 'gap:10px;' + (mode === 'inherit' || mode === 'off' ? 'display:none' : '') },
      h('div', { class: 'row wrap' }, h('div', { class: 'field' }, 'Position', posPicker(st.pos, p => { st.pos = p; })),
        h('div', { class: 'stack', style: 'gap:8px;flex:1;min-width:180px' }, field('Size', size), field('Opacity', op))),
      h('div', { class: 'row wrap small muted' }, 'Show from', start, 's, for', dur, 's (0 = the whole clip)'));
    const apply = h('button', { class: 'btn primary sm', type: 'button', onclick: async () => {
      apply.disabled = true;
      let wm = null;
      if (mode === 'off') wm = { mode: 'off' };
      else if (mode !== 'inherit') wm = { mode: 'on', id: +mode, pos: st.pos, size: size.value / 100, opacity: op.value / 100, start: +start.value || 0, duration: +dur.value || 0 };
      try {
        await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: c.start, end: c.end, layout: c.layout, captions: c.captions, wm, cap_pos: capAuto.checked ? null : +capRange.value } });
        toast('Re-rendering from the saved footage. No download needed.'); refresh();
      } catch (ex) { toast(ex.message, true); apply.disabled = false; }
    } }, 'Apply and re-render');
    box.replaceChildren(
      field('Watermark', sel, wms.length ? '' : '(add one under Campaigns → Watermarks)'), tweak,
      h('div', { class: 'stack', style: 'gap:6px' }, h('label', { class: 'check' }, capAuto, h('span', null, 'Place captions automatically')), field('Caption height (from the bottom)', capRange)),
      h('div', { class: 'row wrap' }, apply, h('span', { class: 'small muted' }, 'Uses the footage ClipForge already saved. Your current version is kept under Previous versions.')));
  });
  return details;
}

// ------------------------------------------------------------------ render history
function versionsPanel(c, refresh) {
  const box = h('div', { class: 'stack', style: 'gap:8px' }, h('p', { class: 'small muted' }, 'Loading…'));
  const details = h('details', { class: 'mini caps' }, h('summary', null, 'Previous versions'), box);
  let loaded = false;
  details.addEventListener('toggle', async () => {
    if (!details.open || loaded) return; loaded = true;
    try {
      const vs = await api(`/api/clips/${c.id}/versions`);
      if (vs.length < 2) { box.replaceChildren(h('p', { class: 'small muted' }, 'Only one version so far. Each re-render keeps the one before it (the last 6).')); return; }
      const player = h('div');
      box.replaceChildren(...vs.map(v => h('div', { class: 'row wrap small' },
        h('strong', null, 'v' + v.version), h('span', { class: 'muted' }, whenText(v.created)),
        h('span', { class: 'muted num' }, v.start != null ? `${fmt(v.start)}–${fmt(v.end)}` : ''), v.watermark && chipEl('watermark'),
        v.current ? chipEl('current', 'ok') : null, h('span', { class: 'spacer' }),
        v.exists && h('button', { class: 'btn quiet sm', type: 'button', onclick: () => player.replaceChildren(h('video', { controls: true, autoplay: true, playsinline: true, src: `/media/clipversion/${v.id}`, style: 'max-height:360px;border-radius:8px' })) }, 'Preview'),
        !v.current && v.exists && h('button', { class: 'btn sm', type: 'button', onclick: async () => {
          try { await api(`/api/clips/${c.id}/revert`, { method: 'POST', body: { version_id: v.id } }); toast('Restored v' + v.version); refresh(); } catch (ex) { toast(ex.message, true); }
        } }, 'Restore'))), player);
    } catch (e) { box.replaceChildren(h('p', { class: 'err' }, e.message)); }
  });
  return details;
}

// everything app.js's clipCard adds for ready clips (approve / reject, checks, watermark, history)
function clipExtras(c, proj, refresh) {
  if (c.status !== 'ready') return [];
  const qa = c.qa === 'fail' ? chipEl('Needs fixes', 'bad', 'This clip breaks a campaign rule. See the checks below.')
    : c.qa === 'pass' ? chipEl('Meets campaign rules', 'ok') : null;
  return [h('div', { class: 'row wrap' }, decisionBar(c), qa), checksBlock(c), finishPanel(c, proj, refresh), versionsPanel(c, refresh)];
}

// ------------------------------------------------------------------ composer: pick a campaign / instruction profile
async function composerPicks() {
  let L = { campaigns: [], profiles: [] };
  try { L = await lookups(); } catch (e) { /* keep empty */ }
  if (!L.campaigns.length && !L.profiles.length) return { el: null, values: () => ({}) };
  const camp = h('select', { 'aria-label': 'Campaign' }, optionList([['', 'No campaign'], ...L.campaigns.filter(x => x.active).map(x => [x.id, x.name])], ''));
  const prof = h('select', { 'aria-label': 'Instruction profile' }, optionList([['', 'No saved instructions'], ...L.profiles.map(x => [x.id, x.name])], ''));
  camp.onchange = () => { const k = L.campaigns.find(x => String(x.id) === camp.value); if (k && k.profile_id && !prof.value) prof.value = String(k.profile_id); };
  return { el: h('div', { class: 'row wrap', style: 'gap:14px' }, field('Campaign', camp), field('Instruction profile', prof)),
    values: () => ({ campaign_id: camp.value, profile_id: prof.value }) };
}

// ------------------------------------------------------------------ creators page
function streamStatus(s) {
  const m = {
    found: ['Found', ''], waiting_permission: ['Needs your OK', 'warn'], live_wait: ['Live now', 'warn'], upcoming: ['Upcoming', ''],
    queued: ['Queued', 'warn'], processing: ['Processing', 'warn'], done: ['Done', 'ok'], skipped: ['Skipped', ''],
    error: [s.attempts >= 3 ? 'Failed' : 'Retrying soon', 'bad'],
  };
  const [t, k] = m[s.status] || [s.status, ''];
  return chipEl(t, k, s.error || null);
}
function creatorStatus(c) {
  if (c.status === 'paused') return chipEl('Paused', '');
  if (c.busy || c.last_status === 'checking') return chipEl('Checking…', 'warn');
  if (c.last_status === 'error') return chipEl('Problem', 'bad', c.last_error || '');
  if (c.last_status === 'live') return chipEl('Live now', 'warn');
  if (c.last_status === 'ok') return chipEl('Monitoring', 'ok');
  return chipEl('Waiting for first check', '');
}

function streamsList(c, onAction) {
  const box = h('div', { class: 'stack', style: 'gap:8px' }, h('p', { class: 'small muted' }, 'Loading…'));
  (async () => {
    try {
      const ss = await api(`/api/creators/${c.id}/streams`);
      if (!ss.length) { box.replaceChildren(h('p', { class: 'small muted' }, 'No livestreams found yet. Press “Check now”.')); return; }
      box.replaceChildren(...ss.map(s => h('div', { class: 'streamrow' },
        h('div', { class: 'stack', style: 'gap:2px;min-width:0;flex:1' },
          h('a', { href: s.url, target: '_blank', rel: 'noopener', class: 'ptitle' }, s.title),
          h('span', { class: 'small muted' }, [whenText(s.started), lenText(s.duration), s.state === 'live' ? 'live now' : null].filter(Boolean).join(' · '))),
        streamStatus(s),
        s.project_id && h('a', { class: 'btn quiet sm', href: '#/p/' + s.project_id }, 'Open'),
        ['found', 'waiting_permission', 'skipped'].includes(s.status) && s.state === 'replay' && h('button', { class: 'btn sm', type: 'button', onclick: async () => {
          if (!confirm('Download and clip this stream? Only do this if you have permission to use this creator’s footage.')) return;
          try { const r = await api(`/api/streams/${s.id}/process`, { method: 'POST', body: { rights: true } }); toast('Started.'); location.hash = '#/p/' + r.project_id; } catch (ex) { toast(ex.message, true); }
        } }, 'Process'),
        s.status === 'error' && h('button', { class: 'btn sm', type: 'button', onclick: async () => { await api(`/api/streams/${s.id}/retry`, { method: 'POST' }); toast('Trying again.'); onAction(); } }, 'Try again'))));
    } catch (e) { box.replaceChildren(h('p', { class: 'err' }, e.message)); }
  })();
  return box;
}

function creatorCard(c, L, reload) {
  const latest = c.latest;
  const auto = h('input', { type: 'checkbox', checked: !!c.auto });
  const camp = h('select', null, optionList([['', 'No campaign'], ...L.campaigns.map(x => [x.id, x.name])], c.campaign_id));
  const prof = h('select', null, optionList([['', 'No saved instructions'], ...L.profiles.map(x => [x.id, x.name])], c.profile_id));
  const wm = h('select', null, optionList([['', 'No watermark'], ...L.watermarks.map(x => [x.id, x.name])], c.watermark_id));
  const instr = h('textarea', { rows: 3, maxlength: 2000, placeholder: 'What to look for in this creator’s streams, e.g. "chat arguments, rage moments, anything with Kai. Skip long donation reading."' }, c.instructions || '');
  const streams = h('div');
  const streamsD = h('details', { class: 'mini caps' }, h('summary', null, 'Recent livestreams'), streams);
  streamsD.addEventListener('toggle', () => { if (streamsD.open) streams.replaceChildren(streamsList(c, reload)); });
  const set = h('details', { class: 'mini caps' }, h('summary', null, 'Settings for this creator'),
    h('div', { class: 'stack', style: 'gap:12px' },
      h('label', { class: 'check' }, auto, h('span', null, 'Start clipping new livestreams automatically')),
      h('div', { class: 'row wrap', style: 'gap:14px' }, field('Campaign', camp), field('Instruction profile', prof), field('Watermark', wm)),
      field('Extra instructions for this creator', instr),
      h('div', { class: 'row' }, h('button', { class: 'btn primary sm', type: 'button', onclick: async () => {
        try {
          await api('/api/creators/' + c.id, { method: 'PATCH', body: { auto: auto.checked, campaign_id: camp.value, profile_id: prof.value, watermark_id: wm.value, instructions: instr.value } });
          toast('Saved'); reload();
        } catch (ex) { toast(ex.message, true); }
      } }, 'Save'))));
  const lastBits = [`Checked ${agoText(c.last_check)}`, c.status === 'active' && c.next_scan ? `next ${whenText(c.next_scan)} Perth time` : null, c.processed ? `${c.processed} stream${c.processed === 1 ? '' : 's'} processed` : null].filter(Boolean).join(' · ');
  return h('article', { class: 'card creator' },
    h('div', { class: 'row wrap', style: 'align-items:flex-start' },
      h('div', { class: 'stack', style: 'gap:4px;min-width:0;flex:1' },
        h('div', { class: 'row wrap' }, h('h3', { style: 'margin:0' }, c.name || c.handle), chipEl(PLAT_NAMES[c.platform] || c.platform), creatorStatus(c),
          chipEl(c.automation.label, c.automation.level === 'auto' ? 'ok' : 'warn', c.automation.how), !c.permission && chipEl('No permission recorded', 'warn')),
        h('a', { class: 'small muted', href: c.url, target: '_blank', rel: 'noopener' }, c.url),
        h('p', { class: 'small muted' }, lastBits),
        c.last_status === 'error' && h('p', { class: 'small err' }, c.last_error || 'The last check failed.', c.fails ? ` Retrying automatically (attempt ${c.fails}).` : ''),
        !c.verified && c.last_status !== 'error' && h('p', { class: 'small muted' }, 'The account is not confirmed yet. ClipForge checks again at the next scan.')),
      h('div', { class: 'row wrap' },
        h('button', { class: 'btn sm', type: 'button', onclick: async () => { await api(`/api/creators/${c.id}/scan`, { method: 'POST' }); toast('Checking now…'); setTimeout(reload, 1500); } }, 'Check now'),
        h('button', { class: 'btn sm', type: 'button', onclick: async () => { await api('/api/creators/' + c.id, { method: 'PATCH', body: { status: c.status === 'active' ? 'paused' : 'active' } }); reload(); } }, c.status === 'active' ? 'Pause' : 'Resume'),
        h('button', { class: 'btn danger sm', type: 'button', onclick: async () => {
          if (!confirm(`Stop monitoring ${c.name || c.handle}? Clips already made are kept.`)) return;
          await api('/api/creators/' + c.id, { method: 'DELETE' }); toast('Removed.'); reload();
        } }, 'Remove'))),
    latest && h('div', { class: 'latest' }, h('span', { class: 'small muted' }, 'Latest livestream'),
      h('div', { class: 'row wrap' }, h('a', { href: latest.url, target: '_blank', rel: 'noopener', class: 'ptitle' }, latest.title), streamStatus(latest),
        h('span', { class: 'small muted' }, [whenText(latest.started), lenText(latest.duration)].filter(Boolean).join(' · ')),
        latest.project_id && h('a', { class: 'btn quiet sm', href: '#/p/' + latest.project_id }, 'Open clips'))),
    permissionsPanel(c, L, reload), streamsD, set);
}

const PERM_STATE = { active: ['In force', 'ok'], expiring: ['Expires soon', 'warn'], expired: ['Expired', 'bad'], not_started: ['Not started yet', 'warn'], revoked: ['Revoked', ''] };
const PUB_PLATS = [['tiktok', 'TikTok'], ['youtube', 'YouTube'], ['instagram', 'Instagram']];
function permissionsPanel(c, L, reload) {
  const perms = c.permissions || [];
  const campName = id => (L.campaigns.find(x => String(x.id) === String(id)) || {}).name || ('campaign ' + id);
  const rows = perms.map(p => h('div', { class: 'card', style: 'padding:10px' },
    h('div', { class: 'row wrap' }, h('strong', null, p.basis === 'campaign' ? 'Campaign authorisation' : 'Direct creator permission'),
      chipEl(...PERM_STATE[p.state]), h('span', { class: 'spacer' }),
      p.status === 'active' && h('button', { class: 'btn quiet sm', type: 'button', onclick: async () => {
        if (!confirm('Revoke this permission? ClipForge stops clipping and publishing under it. The record is kept.')) return;
        try { await api('/api/permissions/' + p.id, { method: 'DELETE' }); toast('Revoked'); reload(); } catch (ex) { toast(ex.message, true); }
      } }, 'Revoke')),
    h('div', { class: 'small' }, p.source),
    p.evidence && h('div', { class: 'small muted' }, 'Evidence: ' + p.evidence),
    h('div', { class: 'small muted' }, [`Granted ${p.granted || '–'}`, p.expires ? `expires ${p.expires}` : 'no expiry',
      p.platforms.length ? 'publish to ' + p.platforms.join(', ') : 'any platform (not restricted)',
      p.basis === 'campaign' ? 'campaigns: ' + p.campaign_ids.map(campName).join(', ') : null].filter(Boolean).join(' · ')),
    p.editing && h('div', { class: 'small muted' }, 'Editing allowed: ' + p.editing)));
  const basis = h('select', null, optionList([['direct', 'Direct permission from the creator'], ['campaign', 'Campaign authorisation']], 'direct'));
  const source = h('input', { type: 'text', maxlength: 300, placeholder: 'e.g. "DM from the creator on Discord" or the campaign name' });
  const evidence = h('input', { type: 'text', maxlength: 1000, placeholder: 'Link, screenshot file name or message reference' });
  const granted = h('input', { type: 'date', value: new Date().toISOString().slice(0, 10) });
  const expires = h('input', { type: 'date' });
  const editing = h('input', { type: 'text', maxlength: 1000, placeholder: 'e.g. cuts, captions, vertical crop; no voiceover' });
  const platBoxes = PUB_PLATS.map(([v, label]) => [v, h('input', { type: 'checkbox', checked: true }), label]);
  const campBoxes = L.campaigns.map(x => [x.id, h('input', { type: 'checkbox', checked: String(x.id) === String(c.campaign_id) }), x.name]);
  const campWrap = h('div', { class: 'row wrap', style: 'gap:10px' }, ...(campBoxes.length ? campBoxes.map(([, b, n]) => h('label', { class: 'check' }, b, h('span', { class: 'small' }, n))) : [h('span', { class: 'small muted' }, 'Add the campaign on the Campaigns page first.')]));
  const campField = field('Campaigns it covers', campWrap);
  const showCamp = () => { campField.style.display = basis.value === 'campaign' ? '' : 'none'; };
  basis.addEventListener('change', showCamp); showCamp();
  const err = h('p', { class: 'err small', role: 'alert' });
  const form = h('div', { class: 'stack', style: 'gap:10px' },
    h('div', { class: 'row wrap', style: 'gap:14px' }, field('Basis', basis), field('Granted', granted), field('Expires', expires, '(optional)')),
    field('Where it comes from', source), field('Evidence or reference', evidence), campField,
    field('May publish to', h('div', { class: 'row wrap', style: 'gap:10px' }, ...platBoxes.map(([, b, n]) => h('label', { class: 'check' }, b, h('span', { class: 'small' }, n))))),
    field('Editing allowed', editing), err,
    h('div', { class: 'row' }, h('button', { class: 'btn primary sm', type: 'button', onclick: async () => {
      err.textContent = '';
      try {
        await api(`/api/creators/${c.id}/permissions`, { method: 'POST', body: { basis: basis.value, source: source.value, evidence: evidence.value,
          granted: granted.value, expires: expires.value, editing: editing.value,
          platforms: platBoxes.filter(([, b]) => b.checked).map(([v]) => v),
          campaign_ids: basis.value === 'campaign' ? campBoxes.filter(([, b]) => b.checked).map(([v]) => v) : [] } });
        toast('Permission recorded'); reload();
      } catch (ex) { err.textContent = ex.message; }
    } }, 'Save permission')));
  const inForce = perms.some(p => p.in_force);
  return h('details', { class: 'mini caps', open: !inForce || null },
    h('summary', null, `Footage permission (${perms.filter(p => p.in_force).length} in force)`),
    h('div', { class: 'stack', style: 'gap:10px' },
      !inForce && h('p', { class: 'small warn' }, 'No permission in force. ClipForge lists this creator’s streams but won’t download, clip or publish their footage until you record one. A campaign listing alone is not permission.'),
      ...rows, h('details', { class: 'mini' }, h('summary', null, 'Record a permission'), form)));
}

async function renderCreators() {
  const list = h('div', { class: 'stack' }), inbox = h('div'), top = h('div');
  let L = { campaigns: [], profiles: [], watermarks: [] };
  const err = h('p', { class: 'err', role: 'alert' });
  const name = h('input', { type: 'text', placeholder: 'Streamer name or channel link, e.g. kick.com/adinross', 'aria-label': 'Streamer name or link', maxlength: 200 });
  const plat = h('select', { 'aria-label': 'Platform' }, optionList([['', 'Detect from link'], ['kick', 'Kick'], ['twitch', 'Twitch'], ['youtube', 'YouTube']], ''));
  const perm = h('input', { type: 'checkbox' });
  const addBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Add and start monitoring');
  const form = h('form', { class: 'card stack', onsubmit: async e => {
    e.preventDefault(); err.textContent = ''; addBtn.disabled = true;
    try {
      const r = await api('/api/creators', { method: 'POST', body: { name: name.value, platform: plat.value, permission: perm.checked } });
      name.value = ''; toast(r.warning ? 'Added. ' + r.warning : 'Added. Checking for their latest livestream…'); await load();
    } catch (ex) { err.textContent = ex.message; } finally { addBtn.disabled = false; }
  } },
    h('div', { class: 'url-row' }, name, plat, addBtn),
    h('label', { class: 'check' }, perm, h('span', { class: 'small muted' }, 'I have permission to download and clip this creator’s streams (e.g. through a Content Rewards campaign). Without this, ClipForge only lists their streams and never downloads.')),
    err);
  let info = null;
  async function load() {
    const [cs, m, ns] = await Promise.all([api('/api/creators'), api('/api/monitor'), api('/api/notifications')]);
    info = m;
    try { L = await lookups(); } catch (e) { /* ignore */ }
    paintTop(m, cs);
    const unseen = ns.filter(n => !n.seen);
    inbox.replaceChildren(unseen.length ? h('div', { class: 'card inbox' }, h('div', { class: 'row' }, h('strong', null, 'Ready for review'), h('span', { class: 'spacer' }),
      h('button', { class: 'btn quiet sm', type: 'button', onclick: async () => { await api('/api/notifications/seen', { method: 'POST' }); load(); paintBadge(); } }, 'Mark as seen')),
      ...unseen.map(n => h('div', { class: 'small' }, n.link ? h('a', { href: n.link }, n.text) : n.text))) : '');
    list.replaceChildren(...(cs.length ? cs.map(c => creatorCard(c, L, load)) : [h('p', { class: 'muted' }, 'No creators yet. Add a streamer above and ClipForge will start checking their livestreams.')]));
    paintBadge();
    return cs.some(c => c.busy || c.last_status === 'checking' || (c.latest && ['processing', 'queued'].includes(c.latest.status)));
  }
  function paintTop(m, cs) {
    top.replaceChildren(h('div', { class: 'row wrap' },
      h('p', { class: 'muted small', style: 'flex:1;min-width:240px' }, `Every active creator is checked once a day at ${m.scan_hour}:00 Perth time (next: ${m.next_scan_text}). The scan only runs while ClipForge is open; if it was closed at that time it catches up when you open it.`),
      h('button', { class: 'btn', type: 'button', disabled: !cs.some(c => c.status === 'active'), onclick: async () => { await api('/api/creators/scan', { method: 'POST' }); toast('Checking every active creator…'); setTimeout(load, 1500); } }, 'Check all now')),
      h('details', { class: 'mini' }, h('summary', null, 'What can be automated on each platform'),
        h('div', { class: 'stack', style: 'gap:6px' }, Object.entries(m.platforms).map(([k, v]) => h('div', { class: 'small' }, h('strong', null, PLAT_NAMES[k] + ': '), v.label + '. ', h('span', { class: 'muted' }, v.how + '.'))),
          h('p', { class: 'small muted' }, 'Whenever a platform blocks a download, upload the video yourself on the Projects page and ClipForge does the rest.'))));
  }
  shell('creators', h('div', { class: 'page-head' }, h('h1', null, 'Creators'), h('p', { class: 'muted' }, 'Add the streamers and YouTubers you clip. ClipForge finds their latest livestream replay every day and turns it into clips.')),
    top, inbox, form, h('div', { style: 'height:8px' }), list);
  await load();
  pollTimer = setInterval(async () => {
    if (list.querySelector('details[open]') || list.contains(document.activeElement)) return;
    try { await load(); } catch (e) { /* ignore */ }
  }, 5000);
}

// ------------------------------------------------------------------ campaigns, instructions, watermarks
function tabs(active, items) {
  return h('div', { class: 'seg', role: 'tablist', style: 'margin-bottom:18px' }, items.map(([k, label]) =>
    h('a', { class: 'tabbtn', href: '#/campaigns' + (k === 'campaigns' ? '' : '?tab=' + k), 'aria-current': active === k ? 'page' : null, style: 'text-decoration:none' }, label)));
}

function campaignEditor(c, L, creators, reload) {
  const isNew = !c;
  c = c || { name: '', url: '', start_date: '', end_date: '', platforms: '', min_len: 0, max_len: 0, attribution: '', hashtags: '', editing: '', restrictions: '', instructions: '', active: 1, creators: [] };
  const f = {
    name: h('input', { type: 'text', value: c.name, maxlength: 120, placeholder: 'e.g. Kai Cenat Content Rewards' }),
    url: h('input', { type: 'url', value: c.url || '', placeholder: 'Link to the campaign page' }),
    start_date: h('input', { type: 'date', value: c.start_date || '' }), end_date: h('input', { type: 'date', value: c.end_date || '' }),
    platforms: h('input', { type: 'text', value: c.platforms || '', placeholder: 'e.g. TikTok, YouTube Shorts (empty = any)' }),
    min_len: h('input', { type: 'number', min: 0, max: 600, value: c.min_len || '', placeholder: 'any', style: 'width:90px' }),
    max_len: h('input', { type: 'number', min: 0, max: 600, value: c.max_len || '', placeholder: 'any', style: 'width:90px' }),
    watermark_id: h('select', null, optionList([['', 'No watermark'], ...L.watermarks.map(x => [x.id, x.name])], c.watermark_id)),
    profile_id: h('select', null, optionList([['', 'No saved instructions'], ...L.profiles.map(x => [x.id, x.name])], c.profile_id)),
    attribution: h('input', { type: 'text', value: c.attribution || '', placeholder: 'e.g. Credit @kaicenat in the caption' }),
    hashtags: h('input', { type: 'text', value: c.hashtags || '', placeholder: '#kaicenat #contentrewards' }),
    editing: h('textarea', { rows: 2, placeholder: 'Editing requirements, e.g. "no music, captions required, 9:16 only"' }, c.editing || ''),
    restrictions: h('textarea', { rows: 2, placeholder: 'Content to avoid or not allowed, e.g. "no gambling, no profanity in the first 3 seconds"' }, c.restrictions || ''),
    instructions: h('textarea', { rows: 3, placeholder: 'What the AI should look for in this campaign’s footage' }, c.instructions || ''),
  };
  const mine = new Set((c.creators || []).map(x => x.id));
  const picks = creators.map(cr => ({ cr, box: h('input', { type: 'checkbox', checked: mine.has(cr.id) }) }));
  const pauseOthers = h('input', { type: 'checkbox' });
  const err = h('p', { class: 'err', role: 'alert' });
  const body = () => ({ name: f.name.value, url: f.url.value, start_date: f.start_date.value, end_date: f.end_date.value, platforms: f.platforms.value,
    min_len: f.min_len.value, max_len: f.max_len.value, watermark_id: f.watermark_id.value, profile_id: f.profile_id.value, attribution: f.attribution.value,
    hashtags: f.hashtags.value, editing: f.editing.value, restrictions: f.restrictions.value, instructions: f.instructions.value });
  async function save() {
    err.textContent = '';
    try {
      const saved = await api(isNew ? '/api/campaigns' : '/api/campaigns/' + c.id, { method: isNew ? 'POST' : 'PATCH', body: body() });
      if (creators.length && (picks.some(p => p.box.checked) || !isNew)) {
        await api(`/api/campaigns/${saved.id}/creators`, { method: 'POST', body: { creator_ids: picks.filter(p => p.box.checked).map(p => p.cr.id), pause_others: pauseOthers.checked } });
      }
      toast('Saved'); reload();
    } catch (ex) { err.textContent = ex.message; }
  }
  return h('div', { class: 'stack', style: 'gap:12px' },
    h('div', { class: 'row wrap', style: 'gap:14px' }, field('Campaign name', f.name), field('Reference link', f.url)),
    h('div', { class: 'row wrap', style: 'gap:14px' }, field('Starts', f.start_date), field('Ends', f.end_date), field('Platforms', f.platforms),
      field('Clip length (seconds)', h('div', { class: 'row' }, f.min_len, h('span', { class: 'muted' }, 'to'), f.max_len))),
    h('div', { class: 'row wrap', style: 'gap:14px' }, field('Watermark', f.watermark_id), field('Instruction profile', f.profile_id)),
    h('div', { class: 'row wrap', style: 'gap:14px' }, field('Required hashtags', f.hashtags), field('Attribution', f.attribution)),
    field('Editing requirements', f.editing, '(listed on each clip for you to confirm)'), field('Content restrictions', f.restrictions, '(also steers the AI away from these)'),
    field('Custom AI instructions for this campaign', f.instructions),
    creators.length > 0 && h('div', { class: 'field' }, 'Creators in this campaign', h('div', { class: 'row wrap' }, picks.map(p => h('label', { class: 'check' }, p.box, h('span', null, p.cr.name || p.cr.handle)))),
      h('label', { class: 'check' }, pauseOthers, h('span', { class: 'small muted' }, 'Pause every other creator (switch to this campaign)'))),
    h('p', { class: 'small muted' }, 'A campaign page is not permission to use anyone’s footage. Confirm permission for each creator on the Creators page.'),
    err, h('div', { class: 'row' }, h('button', { class: 'btn primary', type: 'button', onclick: save }, isNew ? 'Create campaign' : 'Save campaign'),
      !isNew && h('button', { class: 'btn danger', type: 'button', onclick: async () => { if (!confirm('Delete this campaign? Clips already made are kept.')) return; await api('/api/campaigns/' + c.id, { method: 'DELETE' }); reload(); } }, 'Delete')));
}

async function campaignsTab(host) {
  const [L, creators] = await Promise.all([lookups(), api('/api/creators')]);
  const reload = () => campaignsTab(host);
  host.replaceChildren(
    h('details', { class: 'card', open: !L.campaigns.length }, h('summary', { class: 'big-summary' }, '+ New campaign'), campaignEditor(null, L, creators, reload)),
    ...L.campaigns.map(c => h('details', { class: 'card' },
      h('summary', { class: 'big-summary' }, h('strong', null, c.name), ' ', c.end_date && chipEl('ends ' + c.end_date), c.min_len || c.max_len ? chipEl(`${c.min_len || 0}–${c.max_len || 'any'} s`) : null,
        chipEl(`${c.creators.length} creator${c.creators.length === 1 ? '' : 's'}`), chipEl(`${c.clips} clip${c.clips === 1 ? '' : 's'}`)),
      campaignEditor(c, L, creators, reload))));
}

const LEVELS = [[0, 'Ignore'], [1, 'Normal'], [2, 'High'], [3, 'Top priority']];
function profileEditor(p, keys, reload) {
  const isNew = !p;
  p = p || { name: '', instructions: '', avoid: '', priorities: {} };
  const name = h('input', { type: 'text', value: p.name, maxlength: 80, placeholder: 'e.g. Chaos and funny reactions' });
  const ins = h('textarea', { rows: 5, maxlength: 3000, placeholder: 'Look for funny, unexpected moments involving the streamer. Prioritise ridiculous reactions, awkward interactions, controversial comments and moments that would make someone stop scrolling. Focus on strong openings and clips with a clear payoff.' }, p.instructions);
  const avoid = h('textarea', { rows: 3, maxlength: 1500, placeholder: 'One per line, e.g.\nlong introductions\ndonation reading\nmoments that need too much context' }, p.avoid);
  const sels = Object.entries(keys).map(([k, label]) => [k, h('select', null, optionList(LEVELS, (p.priorities || {})[k] ?? 1))]);
  const err = h('p', { class: 'err', role: 'alert' });
  return h('div', { class: 'stack', style: 'gap:12px' },
    field('Profile name', name), field('What to look for', ins, '(plain English)'), field('What to avoid', avoid),
    h('div', { class: 'field' }, 'How much each kind of moment matters', h('div', { class: 'row wrap', style: 'gap:14px' }, sels.map(([k, s]) => h('label', { class: 'field', style: 'min-width:170px' }, keys[k], s)))),
    err, h('div', { class: 'row' }, h('button', { class: 'btn primary', type: 'button', onclick: async () => {
      err.textContent = '';
      const body = { name: name.value, instructions: ins.value, avoid: avoid.value, priorities: Object.fromEntries(sels.map(([k, s]) => [k, +s.value])) };
      try { await api(isNew ? '/api/profiles' : '/api/profiles/' + p.id, { method: isNew ? 'POST' : 'PATCH', body }); toast('Saved'); reload(); } catch (ex) { err.textContent = ex.message; }
    } }, isNew ? 'Create profile' : 'Save profile'),
    !isNew && h('button', { class: 'btn danger', type: 'button', onclick: async () => { if (!confirm('Delete this profile?' + (p.used_by ? ` It is used by ${p.used_by} creator(s)/campaign(s), which will go back to no saved instructions.` : ''))) return; await api('/api/profiles/' + p.id, { method: 'DELETE' }); reload(); } }, 'Delete'),
    !isNew && p.used_by > 0 && h('span', { class: 'small muted' }, `Used by ${p.used_by}`)));
}

async function learningCard() {
  const L = await api('/api/learning');
  return h('section', { class: 'card stack' }, h('h2', null, 'What ClipForge has learned from you'),
    h('p', { class: 'small muted' }, `${L.approved} approved · ${L.rejected} rejected. Learning only nudges which clips are picked. It never edits your saved instructions.`),
    ...L.notes.map(n => h('p', { class: 'small' }, '• ' + n)),
    (L.approved || L.rejected) ? h('button', { class: 'btn danger sm', style: 'width:fit-content', type: 'button', onclick: async () => { if (!confirm('Forget everything learned from your approvals and rejections?')) return; await api('/api/learning', { method: 'DELETE' }); toast('Forgotten.'); route(); } }, 'Reset what it learned') : null);
}

async function profilesTab(host) {
  const L = await lookups();
  const reload = () => profilesTab(host);
  host.replaceChildren(
    h('p', { class: 'muted small' }, 'An instruction profile tells the AI what “good” means for a creator or campaign. Give different creators or campaigns different profiles. Instructions stack in this order: profile → campaign → creator → the note you type for one video.'),
    h('details', { class: 'card', open: !L.profiles.length }, h('summary', { class: 'big-summary' }, '+ New profile'), profileEditor(null, L.priorityKeys, reload)),
    ...L.profiles.map(p => h('details', { class: 'card' }, h('summary', { class: 'big-summary' }, h('strong', null, p.name), ' ', p.used_by ? chipEl(`used by ${p.used_by}`) : null), profileEditor(p, L.priorityKeys, reload))),
    await learningCard());
}

function wmEditor(w, reload) {
  const isNew = !w;
  w = w || { name: '', kind: 'image', text: '', size: 0.25, pos: 'tr', opacity: 0.8, start: 0, duration: 0, enabled: 1 };
  let kind = w.kind, pos = w.pos;
  const name = h('input', { type: 'text', value: w.name, maxlength: 80, placeholder: 'e.g. Campaign logo' });
  const text = h('input', { type: 'text', value: w.text || '', maxlength: 60, placeholder: '@yourhandle' });
  const file = h('input', { type: 'file', accept: 'image/png' });
  const size = h('input', { type: 'range', min: 5, max: 60, step: 1, value: Math.round(w.size * 100) });
  const op = h('input', { type: 'range', min: 10, max: 100, step: 5, value: Math.round(w.opacity * 100) });
  const start = h('input', { type: 'number', min: 0, step: 0.5, value: w.start, style: 'width:80px' });
  const dur = h('input', { type: 'number', min: 0, step: 0.5, value: w.duration, style: 'width:80px' });
  const enabled = h('input', { type: 'checkbox', checked: !!w.enabled });
  const err = h('p', { class: 'err', role: 'alert' });
  const kindSeg = h('div', { class: 'seg' });
  const textRow = field('Text', text), fileRow = field('PNG image (transparent background works best)', file);
  const drawKind = () => {
    kindSeg.replaceChildren(...[['image', 'Image (PNG)'], ['text', 'Text']].map(([k, l]) => h('button', { type: 'button', 'aria-pressed': String(kind === k), disabled: !isNew, onclick: () => { kind = k; drawKind(); } }, l)));
    textRow.style.display = kind === 'text' ? '' : 'none'; fileRow.style.display = kind === 'image' && isNew ? '' : 'none';
  };
  drawKind();
  const preview = !isNew ? h('img', { src: `/media/watermark/${w.id}?v=${Date.now()}`, alt: 'Watermark preview', class: 'wmprev' }) : null;
  return h('div', { class: 'stack', style: 'gap:12px' },
    h('div', { class: 'row wrap', style: 'align-items:flex-start;gap:18px' },
      h('div', { class: 'stack', style: 'gap:12px;flex:1;min-width:260px' }, field('Name', name), isNew && kindSeg, textRow, isNew && fileRow,
        field('Size', size), field('Opacity', op),
        h('div', { class: 'row wrap small muted' }, 'Show from', start, 's, for', dur, 's (0 = the whole clip)')),
      h('div', { class: 'stack', style: 'gap:12px' }, h('div', { class: 'field' }, 'Position', posPicker(pos, p => { pos = p; })), preview)),
    h('label', { class: 'check' }, enabled, h('span', null, 'Enabled (switch off to stop it appearing on new renders)')),
    err, h('div', { class: 'row' }, h('button', { class: 'btn primary', type: 'button', onclick: async () => {
      err.textContent = '';
      try {
        if (isNew) {
          const fd = new FormData(); fd.append('name', name.value); fd.append('kind', kind); fd.append('text', text.value); fd.append('size', size.value / 100); fd.append('pos', pos);
          fd.append('opacity', op.value / 100); fd.append('start', start.value || 0); fd.append('duration', dur.value || 0);
          if (kind === 'image') { if (!file.files[0]) throw new Error('Choose a PNG file.'); fd.append('file', file.files[0]); }
          const r = await fetch('/api/watermarks', { method: 'POST', body: fd });
          if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not save.');
        } else {
          await api('/api/watermarks/' + w.id, { method: 'PATCH', body: { name: name.value, text: text.value, size: size.value / 100, pos, opacity: op.value / 100, start: +start.value || 0, duration: +dur.value || 0, enabled: enabled.checked } });
        }
        toast('Saved'); reload();
      } catch (ex) { err.textContent = ex.message; }
    } }, isNew ? 'Add watermark' : 'Save watermark'),
    !isNew && h('button', { class: 'btn danger', type: 'button', onclick: async () => { if (!confirm('Delete this watermark?')) return; await api('/api/watermarks/' + w.id, { method: 'DELETE' }); reload(); } }, 'Delete'),
    !isNew && w.used_by > 0 && h('span', { class: 'small muted' }, `Assigned to ${w.used_by} creator(s)/campaign(s)`)),
    isNew && h('p', { class: 'small muted' }, 'Watermarks are added when a clip is rendered. You can add, change or remove one on any finished clip later without downloading the stream again.'));
}

async function watermarksTab(host) {
  const ws = await api('/api/watermarks');
  const reload = () => watermarksTab(host);
  host.replaceChildren(
    h('details', { class: 'card', open: !ws.length }, h('summary', { class: 'big-summary' }, '+ New watermark'), wmEditor(null, reload)),
    ...ws.map(w => h('details', { class: 'card' }, h('summary', { class: 'big-summary' }, h('strong', null, w.name), ' ', chipEl(w.kind === 'text' ? 'Text' : 'Image'), !w.enabled && chipEl('disabled', 'warn')), wmEditor(w, reload))));
}

async function renderCampaigns(q) {
  const tab = ['instructions', 'watermarks'].includes(q.get('tab')) ? q.get('tab') : 'campaigns';
  const host = h('div', { class: 'stack' });
  shell('campaigns', h('div', { class: 'page-head' }, h('h1', null, 'Campaigns'), h('p', { class: 'muted' }, 'Campaign rules, AI instruction profiles and watermarks. Clips are checked against the campaign before they are marked as meeting its rules.')),
    tabs(tab, [['campaigns', 'Campaigns'], ['instructions', 'AI instructions'], ['watermarks', 'Watermarks']]), host);
  await ({ campaigns: campaignsTab, instructions: profilesTab, watermarks: watermarksTab }[tab])(host);
}

// ------------------------------------------------------------------ library
async function renderLibrary() {
  const L = await lookups();
  const creators = await api('/api/creators');
  const F = { creator_id: '', campaign_id: '', status: '', q: '', date_from: '', date_to: '', sort: 'newest' };
  const grid = h('div', { class: 'libgrid' }), more = h('div'), count = h('p', { class: 'small muted' });
  let offset = 0, total = 0;
  const sel = (key, items) => h('select', { 'aria-label': key, onchange: e => { F[key] = e.target.value; reset(); } }, optionList(items, F[key]));
  const search = h('input', { type: 'search', placeholder: 'Search titles and words…', 'aria-label': 'Search', oninput: e => { F.q = e.target.value; clearTimeout(search._t); search._t = setTimeout(reset, 300); } });
  const filters = h('div', { class: 'card row wrap', style: 'gap:12px;align-items:flex-end' },
    field('Creator', sel('creator_id', [['', 'All'], ...creators.map(c => [c.id, c.name || c.handle])])),
    field('Campaign', sel('campaign_id', [['', 'All'], ...L.campaigns.map(c => [c.id, c.name])])),
    field('Show', sel('status', [['', 'Everything'], ['pending', 'Waiting for my review'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['needs_fixes', 'Needs fixes'], ['ready', 'Ready'], ['rendering', 'Rendering'], ['error', 'Failed']])),
    field('From', h('input', { type: 'date', onchange: e => { F.date_from = e.target.value; reset(); } })),
    field('To', h('input', { type: 'date', onchange: e => { F.date_to = e.target.value; reset(); } })),
    field('Sort', sel('sort', [['newest', 'Newest'], ['score', 'Highest score']])), field('Search', search));

  function libCard(c) {
    const ready = c.status === 'ready';
    const holder = h('div', { class: 'libthumb', style: c.has_thumb ? `background-image:url(/media/clipthumb/${c.id}?v=${c.version})` : '' },
      ready && h('button', { class: 'playbtn', type: 'button', 'aria-label': 'Play', onclick: () => holder.replaceChildren(h('video', { controls: true, autoplay: true, playsinline: true, src: `/media/clip/${c.id}?v=${c.version}` })) }, '▶'),
      !ready && h('span', { class: 'badge' }, c.status === 'error' ? 'Failed' : 'Rendering…'));
    const card = h('article', { class: 'card libcard' }, holder,
      h('div', { class: 'stack', style: 'gap:8px;padding-top:10px' },
        h('div', { class: 'row' }, h('div', { class: 'ptitle', style: 'flex:1' }, c.title || 'Untitled'), h('span', { class: 'chip', style: `color:${heat(c.score)};font-weight:700` }, String(c.score ?? '–'))),
        h('div', { class: 'row wrap small muted' }, c.creator && chipEl(c.creator), c.platform && chipEl(PLAT_NAMES[c.platform] || c.platform), c.campaign && chipEl(c.campaign), c.qa === 'fail' && chipEl('Needs fixes', 'bad'), c.qa === 'pass' && chipEl('Meets rules', 'ok'),
          h('span', null, whenText(c.created)), h('span', { class: 'num' }, Math.round(c.duration) + 's')),
        ready && decisionBar(c),
        h('div', { class: 'row wrap' }, h('a', { class: 'btn sm', href: `#/p/${c.project_id}` }, 'Edit / re-render'),
          ready && h('a', { class: 'btn sm', href: `/media/clip/${c.id}?dl=1` }, 'Download'),
          h('button', { class: 'btn danger sm', type: 'button', onclick: async () => {
            if (!confirm('Delete this clip? (The project and its footage stay.)')) return;
            try { await api('/api/clips/' + c.id, { method: 'DELETE' }); card.remove(); toast('Deleted'); } catch (ex) { toast(ex.message, true); }
          } }, 'Delete'))));
    return card;
  }
  async function load() {
    const qs = new URLSearchParams({ offset, limit: 24 });
    for (const [k, v] of Object.entries(F)) if (v !== '' && v != null) qs.set(k, v);
    const r = await api('/api/library?' + qs);
    total = r.total;
    if (!offset) grid.replaceChildren();
    r.clips.forEach(c => grid.append(libCard(c)));
    offset += r.clips.length;
    count.textContent = total ? `Showing ${offset} of ${total} clips` : 'No clips match these filters yet.';
    more.replaceChildren(offset < total ? h('button', { class: 'btn', type: 'button', onclick: load }, 'Show more') : '');
  }
  function reset() { offset = 0; load().catch(e => toast(e.message, true)); }
  shell('library', h('div', { class: 'page-head' }, h('h1', null, 'Library'), h('p', { class: 'muted' }, 'Every clip from every project and creator in one place. Approve the good ones and reject the bad ones. ClipForge learns what you like.')), filters, count, grid, more);
  await load();
}

// ------------------------------------------------------------------ settings card for monitoring
function monitorSettingsCard(s) {
  const id = h('input', { type: 'text', value: s.twitch_client_id || '', placeholder: 'Twitch Client ID (optional)', autocomplete: 'off' });
  const sec = h('input', { type: 'password', value: '', placeholder: s.secrets_set && s.secrets_set.twitch_client_secret ? '••••••• saved (leave blank to keep)' : 'Twitch Client Secret (optional)', autocomplete: 'off' });
  const hour = h('select', null, optionList(Array.from({ length: 24 }, (_, i) => [i, `${i % 12 || 12}:00 ${i < 12 ? 'am' : 'pm'}`]), s.scan_hour || 6));
  const mins = h('input', { type: 'number', min: 1, max: 600, value: s.min_stream_minutes || 20, style: 'width:90px' });
  return h('section', { class: 'card stack' }, h('h2', null, 'Creator monitoring'),
    field('Daily check time (Perth)', hour), field('Ignore livestreams shorter than (minutes)', mins),
    h('p', { class: 'small muted' }, 'Twitch’s official API lists a channel’s past broadcasts more reliably. Make a free app at dev.twitch.tv/console, then paste its Client ID and Secret here. It is optional; without it ClipForge reads public replays with yt-dlp.'),
    field('Twitch Client ID', id), field('Twitch Client Secret', sec),
    h('button', { class: 'btn primary', type: 'button', onclick: async () => {
      await api('/api/settings', { method: 'PUT', body: { twitch_client_id: id.value, twitch_client_secret: sec.value, scan_hour: String(hour.value), min_stream_minutes: String(mins.value) } });
      toast('Saved'); } }, 'Save'));
}

// ------------------------------------------------------------------ the three-stage pipeline panel (project page)
const STAGE_ORDER = ['probe', 'stage1', 'stage2', 'final', 'done'];
const CRIT_NAMES = { hook: 'Opening hook', entertainment: 'Entertainment', retention: 'Retention', engagement: 'Engagement',
  context: 'Context & clarity', payoff: 'Payoff', shortform: 'Short-form fit', campaign: 'Campaign fit' };
const AGENT_LABEL = { conversation: 'Conversation & Humour', audio: 'Audio & Reaction', visual: 'Visual', selector: 'Viral Clip Selection' };
const pipeOpen = new Set();

function mbText(b) {
  if (b == null) return '–';
  const mb = b / 1e6;
  return mb >= 1000 ? (mb / 1000).toFixed(2) + ' GB' : mb >= 10 ? Math.round(mb) + ' MB' : mb.toFixed(1) + ' MB';
}
function hmsText(t) {
  t = Math.max(0, Math.round(t || 0));
  const hh = Math.floor(t / 3600), mm = Math.floor(t % 3600 / 60), ss = t % 60;
  return (hh ? hh + ':' + String(mm).padStart(2, '0') : mm) + ':' + String(ss).padStart(2, '0');
}
function stageState(st, name) {
  const cur = STAGE_ORDER.indexOf(st.stage || (st.status === 'done' ? 'done' : 'probe'));
  const mine = STAGE_ORDER.indexOf(name);
  if (st.status === 'error' && cur === mine) return 'bad';
  if (cur > mine) return 'ok';
  if (cur === mine) return 'warn';
  return '';
}
function methodChip(st) {
  const kind = st.mode === 'stream_first' ? 'ok' : st.mode === 'full_download' ? 'warn' : '';
  const text = st.mode === 'stream_first' ? (st.label || 'Remote analysis') : st.mode === 'full_download' ? 'Full download, then analysis' : 'Working out how to read this video…';
  return chipEl(text, kind, st.mode === 'full_download' && st.fallback ? 'Why: ' + st.fallback.reason : '');
}

function stage1Panel(st) {
  const s = st.stage1, state = stageState(st, 'stage1');
  const cells = (s.coverage || []).map(c => h('i', { class: 'sec ' + c.status, title: `${c.label} · ${c.status}${c.moments != null ? ' · ' + c.moments + ' spots' : ''}${c.error ? ' · ' + c.error : ''}` }));
  return h('section', { class: 'card stack stagebox' },
    h('div', { class: 'row' }, h('h3', null, 'Stage 1 · Discovery scan'), h('span', { class: 'spacer' }), chipEl(state === 'ok' ? 'Done' : state === 'warn' ? 'Running' : state === 'bad' ? 'Stopped' : 'Waiting', state)),
    h('p', { class: 'small' }, h('strong', null, st.title || 'This recording'), st.creator ? ' · ' + st.creator : ''),
    h('div', { class: 'kv' }, kv('Recording length', st.duration ? hmsText(st.duration) : '–'), kv('Sections', `${s.sections_done} of ${s.sections_total}${s.cached ? ` (${s.cached} reused)` : ''}`),
      kv('Spots found', s.moments), kv('Shortlisted', s.shortlist != null ? s.shortlist : '–')),
    h('div', { class: 'progress' }, h('i', { style: `width:${Math.max(2, (s.progress || 0) * 100)}%` })),
    cells.length ? h('div', { class: 'seccells', 'aria-label': 'Which parts of the recording have been scanned' }, cells) : null,
    h('p', { class: 'small muted' }, s.asr ? `Listened with: ${s.asr === 'captions' ? 'the platform’s own captions' : 'speech recognition (fast model)'}.` : 'Listens to the audio only, in overlapping sections.',
      s.frames ? ` ${s.frames} sparse frames checked for on-screen activity.` : ''),
    s.failed ? h('p', { class: 'small err' }, `${s.failed} section(s) could not be read and are marked as gaps, not skipped silently.`) : null);
}
function kv(k, v) { return h('div', null, h('span', { class: 'muted small' }, k), h('strong', { class: 'num' }, String(v))); }

function critBars(crit) {
  return h('div', { class: 'crit' }, Object.keys(CRIT_NAMES).filter(k => crit && crit[k] != null).map(k =>
    h('div', { class: 'crow' }, h('span', { class: 'small' }, CRIT_NAMES[k]), h('span', { class: 'bar' }, h('i', { style: `width:${crit[k]}%;background:${heat(crit[k])}` })), h('span', { class: 'num small' }, crit[k]))));
}

function stage2Panel(st, id, refresh) {
  const s = st.stage2, state = stageState(st, 'stage2');
  const rows = s.candidates.map(c => {
    const open = pipeOpen.has('c' + c.id);
    const chip = c.status === 'accepted' ? chipEl('Accepted', 'ok') : c.status === 'rejected' ? chipEl('Rejected', 'bad') : c.status === 'reviewing' ? chipEl('Reviewing', 'warn') : c.status === 'failed' ? chipEl('Failed', 'bad') : chipEl('Found');
    return h('details', { class: 'cand', open, ontoggle: e => e.target.open ? pipeOpen.add('c' + c.id) : pipeOpen.delete('c' + c.id) },
      h('summary', null, h('span', { class: 'num' }, hmsText(c.t0) + '–' + hmsText(c.t1)), h('span', { class: 'cscore', style: `color:${heat(c.score ?? c.initial)}` }, c.score ?? '~' + c.initial), chip,
        h('span', { class: 'small muted ctext' }, c.description || '')),
      h('div', { class: 'stack', style: 'gap:8px;padding:8px 0 4px' },
        c.transcript ? h('p', { class: 'small', style: 'font-style:italic' }, '“' + c.transcript + '”') : null,
        h('p', { class: 'small muted' }, 'Why: ' + (c.why || '–')),
        c.reasons && c.reasons.length ? h('p', { class: 'small muted' }, 'Signals: ' + c.reasons.join(' · ')) : null,
        c.audio ? h('p', { class: 'small muted' }, 'Audio: ' + (typeof c.audio === 'string' ? c.audio : JSON.stringify(c.audio))) : null,
        c.criteria ? critBars(c.criteria) : null,
        Object.entries(c.agents || {}).map(([k, a]) => h('p', { class: 'small' }, h('strong', null, (AGENT_LABEL[k] || k) + ': '), (a.notes || []).join('; ') || (a.error || '–'))),
        c.how ? h('p', { class: 'small muted' }, 'Transcript for this moment: ' + c.how) : null,
        c.status === 'rejected' && !c.clip_id ? h('button', { class: 'btn sm', type: 'button', onclick: async ev => {
          ev.target.disabled = true;
          try { await api(`/api/candidates/${c.id}/produce`, { method: 'POST' }); toast('Making this clip (no analysis repeated)…'); refresh(); } catch (ex) { toast(ex.message, true); ev.target.disabled = false; }
        } }, 'Make this clip anyway') : null));
  });
  return h('section', { class: 'card stack stagebox' },
    h('div', { class: 'row' }, h('h3', null, 'Stage 2 · Deep analysis'), h('span', { class: 'spacer' }), chipEl(state === 'ok' ? 'Done' : state === 'warn' ? 'Running' : state === 'bad' ? 'Stopped' : 'Waiting', state)),
    h('div', { class: 'kv' }, kv('Moments', s.total), kv('Reviewed', `${s.reviewed} of ${s.total}`), kv('Accepted', s.accepted), kv('Rejected', s.rejected)),
    h('p', { class: 'small muted' }, `Quality bar: ${s.threshold ?? '–'} / 100. ${s.agents_running.length ? 'Analysts working now: ' + s.agents_running.map(a => a.label).join(', ') : s.agents_total ? `${s.agents_done} analyst reports filed.` : 'Four analysts (conversation, audio, visual, selection) share one case file per moment.'}`),
    s.strongest.length ? h('div', { class: 'stack', style: 'gap:4px' }, h('span', { class: 'small muted' }, 'Strongest so far'),
      s.strongest.map(c => h('div', { class: 'row small' }, h('span', { class: 'cscore', style: `color:${heat(c.score)}` }, c.score), h('span', { class: 'num' }, hmsText(c.t0)), h('span', { class: 'ctext' }, c.description || '')))) : null,
    rows.length ? h('div', { class: 'candlist' }, rows) : null);
}

function finalPanel(st) {
  const f = st.final, d = st.data, state = stageState(st, 'final');
  const segs = f.segments.map(x => h('div', { class: 'row small' }, h('span', { class: 'num' }, x.label), h('span', { class: 'spacer' }),
    h('span', { class: 'muted' }, x.status === 'done' && x.info ? `${mbText(x.info.bytes)} · ${x.info.method || ''}` : x.status)));
  return h('section', { class: 'card stack stagebox' },
    h('div', { class: 'row' }, h('h3', null, 'Final · Clip production'), h('span', { class: 'spacer' }), chipEl(state === 'ok' ? 'Done' : state === 'warn' ? 'Running' : state === 'bad' ? 'Stopped' : 'Waiting', state)),
    h('div', { class: 'kv' }, kv('Selected', f.total), kv('Completed', f.ready), kv('Rendering', f.rendering + f.waiting), kv('Failed', f.failed)),
    f.retrieving.length ? h('p', { class: 'small' }, 'Retrieving now: ' + f.retrieving.map(x => x.label).join(', ')) : null,
    f.clips.length ? h('div', { class: 'stack', style: 'gap:4px' }, f.clips.map(c => h('div', { class: 'row small' },
      h('span', { class: 'num' }, hmsText(c.t0) + '–' + hmsText(c.t1)), h('span', { class: 'ctext' }, c.title || ''), h('span', { class: 'spacer' }),
      c.status === 'ready' ? chipEl('Ready', 'ok') : c.status === 'error' ? chipEl('Failed', 'bad', c.error) : chipEl(c.status === 'rendering' ? 'Rendering' : 'Waiting', 'warn')))) : h('p', { class: 'small muted' }, 'Only the moments that clear the bar are fetched and rendered.'),
    segs.length ? h('details', { class: 'mini' }, h('summary', null, `Footage retrieved for these clips (${segs.length})`), h('div', { class: 'stack', style: 'gap:4px;margin-top:8px' }, segs)) : null,
    h('p', { class: 'small muted' }, 'Changing a title, caption or watermark re-renders from the kept footage: no new analysis and nothing downloaded again.'),
    f.failed ? h('p', { class: 'small err' }, f.clips.filter(c => c.status === 'error').map(c => c.error).join(' ')) : null);
}

function dataLine(st) {
  const d = st.data;
  if (st.mode === 'stream_first') {
    const est = d.full_download_estimate_mb;
    const pct = est && d.bytes ? Math.round(d.bytes / 1e6 / est * 100) : null;
    return `Data retrieved so far: ${mbText(d.bytes)}${est ? ` of roughly ${est >= 1000 ? (est / 1000).toFixed(1) + ' GB' : est + ' MB'} for the whole recording${pct != null ? ` (${pct}%)` : ''}` : ''}. Kept on disk: ${mbText(d.cache_bytes)} of the footage actually used.${d.exact ? '' : ' (some byte counts are estimates)'}`;
  }
  return '';
}

function updatePipeline(host, id, refresh) {
  api(`/api/projects/${id}/pipeline`).then(st => {
    if (!st.mode) { host.replaceChildren(); return; }
    const key = JSON.stringify(st);
    if (host.dataset.key === key) return;
    host.dataset.key = key;
    if (st.mode === 'full_download' && !st.fallback && !(st.stage1 && st.stage1.sections_total)) {
      host.replaceChildren(h('div', { class: 'row', style: 'margin:10px 0 18px;gap:10px' }, methodChip(st),
        h('span', { class: 'small muted' }, 'This one was analysed the original way: the whole video is downloaded, then analysed. Stream-first is used for links that allow it (Settings → Stream-first analysis).')));
      return;
    }
    const head = h('div', { class: 'stack', style: 'gap:8px;margin:10px 0 14px' },
      h('div', { class: 'row wrap', style: 'gap:10px' }, methodChip(st),
        st.verified ? chipEl(`Verified: heard ${st.verified.seconds}s from ${hmsText(st.verified.at)} by ${st.verified.method === 'hls_segments' ? 'HLS segments' : st.verified.method === 'ffmpeg_range' ? 'range request' : st.verified.method}`, 'ok', 'Before relying on a link, ClipForge reads a few seconds from the middle of the recording to prove the audio is really reachable.') : null),
      st.fallback ? h('p', { class: 'small', style: 'color:var(--heat-3)' }, 'Fell back to a full download. Why: ' + st.fallback.reason) : null,
      dataLine(st) ? h('p', { class: 'small muted' }, dataLine(st)) : null);
    const grid = h('div', { class: 'pipegrid' }, stage1Panel(st), stage2Panel(st, id, refresh), finalPanel(st));
    const stalled = st.stage1.gaps && st.stage1.gaps.length;
    host.replaceChildren(h('details', { class: 'pipe', open: pipeOpen.has('pipe') || ['probe', 'stage1', 'stage2', 'final'].includes(st.stage) || st.status === 'error', ontoggle: e => e.target.open ? pipeOpen.add('pipe') : pipeOpen.delete('pipe') },
      h('summary', null, 'How ClipForge analysed this recording (three stages)'), head, grid,
      stalled ? h('p', { class: 'small err' }, 'Parts of the recording that could not be scanned: ' + st.stage1.gaps.map(g => hmsText(g[0]) + '–' + hmsText(g[1])).join(', ')) : null));
  }).catch(() => {});
}

function probeText(r) {
  const L = [r.verdict || '', r.title ? `Video: ${r.title}${r.duration ? ' (' + hmsText(r.duration) + ')' : ''}` : '', r.platform ? 'Source type: ' + r.platform : ''];
  let won = false;
  (r.steps || []).forEach(x => {
    const listen = x.step.startsWith('Listen');
    if (listen && won && !x.ok) { L.push(`– Backup method also tried, not needed: ${x.step.replace(/^Listen to /, '')}`); return; }
    if (listen && x.ok) won = true;
    L.push(`${x.ok ? '✓' : '✗'} ${x.step}${x.ok ? '' : ': ' + (x.error || '').slice(-220)}${x.bytes != null ? ' · ' + mbText(x.bytes) + ' retrieved' : ''} (${x.seconds}s)`);
  });
  if (r.duration && r.steps) { const w = r.steps.find(x => x.ok && x.step.startsWith('Listen') && x.bytes); if (w) L.push(`Scanning the whole recording this way would fetch roughly ${mbText(w.bytes / 20 * r.duration)} of audio.`); }
  if (r.full_download_estimate_mb) L.push(`A full download would be roughly ${r.full_download_estimate_mb} MB.`);
  if (r.advice) L.push('What to do: ' + r.advice);
  return L.filter(Boolean).join('\n');
}

// ------------------------------------------------------------------ settings card: stream-first analysis
function streamSettingsCard(s) {
  const mode = h('select', null, optionList([['auto', 'Automatic: read it part by part, fall back to a full download only if that’s impossible'], ['stream_first', 'Stream-first only (never download a whole recording)'], ['full_download', 'Always download the whole video first (the older way)']], s.ingest_mode || 'auto'));
  const fb = h('input', { type: 'checkbox', checked: s.allow_fallback !== '0' });
  const thr = h('input', { type: 'number', min: 0, max: 95, value: s.quality_threshold || 55, style: 'width:90px' });
  const sec = h('input', { type: 'number', min: 2, max: 30, value: Math.round((s.section_len || 600) / 60), style: 'width:90px' });
  const bef = h('input', { type: 'number', min: 0, max: 60, value: s.ctx_before || 12, style: 'width:90px' });
  const aft = h('input', { type: 'number', min: 0, max: 60, value: s.ctx_after || 10, style: 'width:90px' });
  const m1 = h('select', null, optionList([['', 'Automatic (fast)'], ['tiny', 'tiny'], ['base', 'base'], ['small', 'small']], s.stage1_model || ''));
  const m2 = h('select', null, optionList([['', 'Automatic (same as the main speech model)'], ['base', 'base'], ['small', 'small'], ['medium', 'medium'], ['large-v3', 'large-v3']], s.stage2_model || ''));
  const frames = h('select', null, optionList([['0', 'Off (audio only)'], ['30', 'Every 30 s'], ['60', 'Every minute'], ['120', 'Every 2 min']], s.frame_every || '60'));
  const vis = h('input', { type: 'checkbox', checked: s.visual_check !== '0' });
  const maxh = h('select', null, optionList([['720', '720p'], ['1080', '1080p'], ['1440', '1440p'], ['2160', '4K']], s.max_height || '1080'));
  const pw = h('select', null, optionList([['1', '1 at a time'], ['2', '2 at a time'], ['3', '3 at a time'], ['4', '4 at a time']], s.project_workers || '2'));
  const probeUrl = h('input', { type: 'text', placeholder: 'Paste a recording link to test it for real' });
  const probeOut = h('pre', { style: 'white-space:pre-wrap;font-size:12.5px;max-height:260px;overflow:auto;display:none' });
  return h('section', { class: 'card stack' }, h('h2', null, 'Stream-first analysis'),
    h('p', { class: 'small muted' }, 'ClipForge looks for clips by reading only the audio (and a few tiny frames) of a recording from the platform, section by section, then fetches just the footage for the clips it picks. It only does this with links that allow it, never with DRM-protected or sign-in-only video.'),
    field('How to read recordings', mode),
    h('label', { class: 'row' }, fb, h('span', { class: 'small' }, 'Allow a full download when a recording truly can’t be read part by part (Automatic mode)')),
    field('Quality bar for clips (0–95)', thr, 'Moments scoring below this are listed as rejected, not rendered. Higher = fewer, better clips.'),
    field('Section length (minutes)', sec), field('Context kept before a clip (seconds)', bef), field('Context kept after a clip (seconds)', aft),
    field('Fast scan model (Stage 1)', m1), field('Deep analysis model (Stage 2)', m2), field('Peek at the picture every', frames),
    h('label', { class: 'row' }, vis, h('span', { class: 'small' }, 'Let the visual analyst look at the strongest moments (fetches a small low-quality copy of just those seconds)')),
    field('Highest quality to fetch for clips', maxh), field('Recordings processed at once', pw),
    h('button', { class: 'btn primary', type: 'button', onclick: async () => {
      await api('/api/settings', { method: 'PUT', body: { ingest_mode: mode.value, allow_fallback: fb.checked ? '1' : '0', quality_threshold: String(thr.value), section_len: String(Math.round(sec.value * 60)),
        ctx_before: String(bef.value), ctx_after: String(aft.value), stage1_model: m1.value, stage2_model: m2.value, frame_every: frames.value, visual_check: vis.checked ? '1' : '0', max_height: maxh.value, project_workers: pw.value } });
      toast('Saved. Recordings processed at once applies the next time ClipForge starts.'); } }, 'Save'),
    h('details', { class: 'mini' }, h('summary', null, 'Test a link (what can ClipForge really read from it?)'),
      h('div', { class: 'stack', style: 'gap:8px;margin-top:10px' }, probeUrl, h('button', { class: 'btn sm', type: 'button', onclick: async ev => {
        ev.target.disabled = true; probeOut.style.display = ''; probeOut.textContent = 'Trying it for real: finding the video, then listening to 20 seconds from the middle…';
        try { const r = await api('/api/probe', { method: 'POST', body: { url: probeUrl.value.trim() } }); probeOut.textContent = probeText(r); } catch (ex) { probeOut.textContent = ex.message; }
        ev.target.disabled = false;
      } }, 'Test'), probeOut)));
}
