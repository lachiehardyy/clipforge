import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { lenText, today, when } from '../services/format';
import type { Creator, Lookups, Permission, Stream } from '../types';
import { Button, Check, Chip, Collapse, ErrorText, Field, Input, Muted, Select } from './ui';

export function creatorStatus(c: Creator) {
  if (c.status === 'paused') return <Chip>Paused</Chip>;
  if (c.busy || c.last_status === 'checking') return <Chip tone="warn">Checking…</Chip>;
  if (c.last_status === 'error') return <Chip tone="bad" title={c.last_error || ''}>Connection problem</Chip>;
  if (c.last_status === 'live') return <Chip tone="bad"><span className="size-1.5 animate-pulse rounded-full bg-red-400" />Live</Chip>;
  if (c.last_status === 'ok') return <Chip tone="ok">Offline · monitoring</Chip>;
  return <Chip>Waiting for first check</Chip>;
}
export function streamStatus(s: Stream) {
  const m: Record<string, [string, 'ok' | 'warn' | 'bad' | undefined]> = {
    found: ['Found', undefined], waiting_permission: ['Needs permission', 'warn'], import_off: ['Link import off', 'warn'],
    live_wait: ['Live now', 'warn'], upcoming: ['Upcoming', undefined], queued: ['Queued', 'warn'], processing: ['Processing', 'warn'],
    done: ['Done', 'ok'], skipped: ['Skipped', undefined], error: [s.attempts >= 3 ? 'Failed' : 'Retrying soon', 'bad'],
  };
  const [t, k] = m[s.status] || [s.status, undefined];
  return <Chip tone={k} title={s.error || undefined}>{t}</Chip>;
}
export function permissionChip(c: Creator) {
  const inForce = c.permissions.filter(p => p.in_force);
  if (!inForce.length) return <Chip tone="warn">No permission</Chip>;
  if (inForce.some(p => p.state === 'expiring')) return <Chip tone="warn">Permission expiring</Chip>;
  return <Chip tone="ok">{inForce.some(p => p.basis === 'direct') ? 'Direct permission' : 'Campaign authorised'}</Chip>;
}

const PERM_STATE: Record<Permission['state'], [string, 'ok' | 'warn' | 'bad' | undefined]> = {
  active: ['In force', 'ok'], expiring: ['Expires soon', 'warn'], expired: ['Expired', 'bad'], not_started: ['Not started yet', 'warn'], revoked: ['Revoked', undefined],
};
const PUB: [string, string][] = [['tiktok', 'TikTok'], ['youtube', 'YouTube'], ['instagram', 'Instagram']];

export function PermissionsPanel({ c, L, reload }: { c: Creator; L: Lookups; reload: () => void }) {
  const toast = useToast();
  const [basis, setBasis] = useState<'direct' | 'campaign'>('direct');
  const [source, setSource] = useState(''), [evidence, setEvidence] = useState(''), [editing, setEditing] = useState('');
  const [granted, setGranted] = useState(today()), [expires, setExpires] = useState('');
  const [plats, setPlats] = useState<string[]>(['tiktok', 'youtube', 'instagram']);
  const [camps, setCamps] = useState<number[]>(c.campaign_id ? [c.campaign_id] : []);
  const [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  const campName = (id: number) => L.campaigns.find(x => x.id === id)?.name || 'campaign ' + id;
  const toggle = <T,>(xs: T[], x: T) => (xs.includes(x) ? xs.filter(y => y !== x) : [...xs, x]);
  const inForce = c.permissions.filter(p => p.in_force).length;
  return (
    <Collapse open={!inForce} title={`Footage permission (${inForce} in force)`}>
      <div className="flex flex-col gap-3">
        {!inForce && <p className="text-[13px] text-amber-300">No permission in force. ClipForge lists this creator’s videos but won’t clip or publish their footage until you record one. A public campaign listing alone is not permission.</p>}
        {c.permissions.map(p => (
          <div key={p.id} className="rounded-xl border border-ink-700 bg-ink-850 p-3 text-[13px]">
            <div className="flex flex-wrap items-center gap-2"><strong className="text-white">{p.basis === 'campaign' ? 'Campaign authorisation' : 'Direct creator permission'}</strong>
              <Chip tone={PERM_STATE[p.state][1]}>{PERM_STATE[p.state][0]}</Chip><span className="flex-1" />
              {p.status === 'active' && <Button size="sm" variant="quiet" onClick={async () => {
                if (!confirm('Revoke this permission? ClipForge stops clipping and publishing under it. The record is kept.')) return;
                try { await api('/api/permissions/' + p.id, { method: 'DELETE' }); toast('Revoked'); reload(); } catch (ex) { toast((ex as Error).message, true); }
              }}>Revoke</Button>}</div>
            <div className="mt-1 text-zinc-200">{p.source}</div>
            {p.evidence && <div className="text-zinc-400">Evidence: {p.evidence}</div>}
            <div className="text-zinc-500">{[`Granted ${p.granted || '–'}`, p.expires ? `expires ${p.expires}` : 'no expiry',
              p.platforms.length ? 'publish to ' + p.platforms.join(', ') : 'any platform (not restricted)',
              p.basis === 'campaign' ? 'campaigns: ' + p.campaign_ids.map(campName).join(', ') : null].filter(Boolean).join(' · ')}</div>
            {p.editing && <div className="text-zinc-500">Editing allowed: {p.editing}</div>}
          </div>
        ))}
        <Collapse title="Record a permission">
          <div className="flex flex-col gap-3">
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Basis"><Select value={basis} onChange={e => setBasis(e.target.value as 'direct' | 'campaign')} options={[['direct', 'Direct permission from the creator'], ['campaign', 'Campaign authorisation']]} /></Field>
              <Field label="Granted"><Input type="date" value={granted} onChange={e => setGranted(e.target.value)} /></Field>
              <Field label="Expires" hint="(optional)"><Input type="date" value={expires} onChange={e => setExpires(e.target.value)} /></Field>
            </div>
            <Field label="Where it comes from"><Input value={source} maxLength={300} onChange={e => setSource(e.target.value)} placeholder='e.g. "DM from the creator on Discord" or the campaign name' /></Field>
            <Field label="Evidence or reference"><Input value={evidence} maxLength={1000} onChange={e => setEvidence(e.target.value)} placeholder="Link, screenshot file name or message reference" /></Field>
            {basis === 'campaign' && <Field label="Campaigns it covers">{L.campaigns.length ? <div className="flex flex-wrap gap-4">{L.campaigns.map(x => <Check key={x.id} checked={camps.includes(x.id)} onChange={() => setCamps(toggle(camps, x.id))}>{x.name}</Check>)}</div> : <Muted>Add the campaign in Campaign Manager first.</Muted>}</Field>}
            <Field label="May publish to"><div className="flex flex-wrap gap-4">{PUB.map(([v, l]) => <Check key={v} checked={plats.includes(v)} onChange={() => setPlats(toggle(plats, v))}>{l}</Check>)}</div></Field>
            <Field label="Editing allowed"><Input value={editing} maxLength={1000} onChange={e => setEditing(e.target.value)} placeholder="e.g. cuts, captions, vertical crop; no voiceover" /></Field>
            <ErrorText>{err}</ErrorText>
            <div><Button size="sm" variant="primary" busy={busy} onClick={async () => {
              setErr(''); setBusy(true);
              try {
                await api(`/api/creators/${c.id}/permissions`, { method: 'POST', body: { basis, source, evidence, granted, expires, editing, platforms: plats, campaign_ids: basis === 'campaign' ? camps : [] } });
                toast('Permission recorded'); setSource(''); setEvidence(''); reload();
              } catch (ex) { setErr((ex as Error).message); } finally { setBusy(false); }
            }}>Save permission</Button></div>
          </div>
        </Collapse>
      </div>
    </Collapse>
  );
}

export function StreamsList({ c, onAction }: { c: Creator; onAction: () => void }) {
  const toast = useToast();
  const [rows, setRows] = useState<Stream[] | null>(null), [err, setErr] = useState('');
  useEffect(() => { api<Stream[]>(`/api/creators/${c.id}/streams`).then(setRows).catch(e => setErr(e.message)); }, [c.id, c.last_check]);
  if (err) return <ErrorText>{err}</ErrorText>;
  if (!rows) return <Muted>Loading…</Muted>;
  if (!rows.length) return <Muted>No uploads or streams found yet. Press “Check now”.</Muted>;
  return <div className="flex flex-col divide-y divide-ink-700">{rows.map(s => <StreamRow key={s.id} s={s} onAction={() => { onAction(); toast('Done'); }} />)}</div>;
}

export function StreamRow({ s, onAction, showCreator }: { s: Stream; onAction: () => void; showCreator?: boolean }) {
  const toast = useToast();
  return (
    <div className="flex flex-wrap items-center gap-3 py-2.5 text-[13px]">
      <div className="min-w-0 flex-1">
        <a href={s.url} target="_blank" rel="noopener" className="block truncate font-medium text-zinc-100 hover:text-brand-300">{s.title}</a>
        <span className="text-zinc-500">{[showCreator ? s.creator : null, when(s.started), lenText(s.duration), s.state === 'live' ? 'live now' : s.state === 'upcoming' ? 'upcoming' : null].filter(Boolean).join(' · ')}</span>
      </div>
      {streamStatus(s)}
      {s.project_id && <Link to={'/p/' + s.project_id} className="text-brand-300 hover:underline">Open clips</Link>}
      {['found', 'waiting_permission', 'import_off', 'skipped'].includes(s.status) && s.state === 'replay' && (
        <Button size="sm" onClick={async () => {
          if (!confirm('Fetch and clip this video? Only do this if you have permission to use this creator’s footage.')) return;
          try { const r = await api(`/api/streams/${s.id}/process`, { method: 'POST', body: { rights: true } }); toast('Started.'); location.hash = '#/p/' + r.project_id; } catch (ex) { toast((ex as Error).message, true); }
        }}>Process</Button>)}
      {s.status === 'error' && <Button size="sm" onClick={async () => { await api(`/api/streams/${s.id}/retry`, { method: 'POST' }); onAction(); }}>Try again</Button>}
    </div>
  );
}
