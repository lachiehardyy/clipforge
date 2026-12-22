import { CalendarClock, CalendarPlus, Check as CheckIcon, Clock, ExternalLink, Pencil, Send, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Button, Card, Check, Chip, Field, Input, LinkButton, Loading, Modal, Muted, Select } from './ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { heat } from '../services/format';

type Item = { id: number; clip_id: number; title: string; score: number | null; version: number; has_thumb: boolean; at: number; privacy: string; status: 'waiting' | 'posting' | 'posted' | 'failed' | 'skipped'; message: string | null; url: string | null; late: boolean; manual: boolean; why: string | null; replaces: string | null };
export type SchedState = { items: Item[]; window: [number, number]; per_day: number; post_times: boolean; mode: string; youtube: boolean; waiting: number; approved_on: boolean; privacy: string };
type Plan = { times: { clip_id: number; title: string; score: number | null; at: number }[]; skipped: { clip_id: number; title: string; why: string }[] };

const hour = (h: number) => h === 0 || h === 24 ? 'midnight' : h === 12 ? 'noon' : h < 12 ? `${h} am` : `${h - 12} pm`;
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
export function when(t: number) {
  const d = new Date(t * 1000), today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - today.getTime()) / 86400000);
  const day = days === 0 ? 'Today' : days === 1 ? 'Tomorrow' : days === -1 ? 'Yesterday' : d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
  return `${day}, ${clock(t)}`;
}
const PRIV: [string, string][] = [['public', 'Public'], ['unlisted', 'Unlisted'], ['private', 'Private']];

/** Pick → preview the posting times → confirm. */
export function ScheduleModal({ ids, onClose, onDone }: { ids: number[]; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [plan, setPlan] = useState<Plan | null>(null);
  const [err, setErr] = useState('');
  const [privacy, setPrivacy] = useState('public');
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<SchedState | null>(null);
  useEffect(() => {
    api<Plan>('/api/schedule', { method: 'POST', body: { clip_ids: ids, preview: true } }).then(setPlan).catch(e => setErr((e as Error).message));
    api<SchedState>('/api/schedule').then(s => { setInfo(s); setPrivacy(s.privacy || 'public'); }).catch(() => {});
  }, [ids]);
  const go = async () => {
    setBusy(true);
    try {
      const r = await api<Plan>('/api/schedule', { method: 'POST', body: { clip_ids: ids, privacy } });
      toast(`${r.times.length} clip${r.times.length === 1 ? '' : 's'} scheduled for YouTube Shorts`);
      onDone(); onClose();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Schedule ${ids.length} clip${ids.length === 1 ? '' : 's'} to YouTube Shorts`} onClose={onClose}>
      {err ? <p className="text-sm text-red-300">{err}</p> : !plan ? <Loading /> : <div className="flex flex-col gap-4">
        {info && <Muted>Each clip gets its own time from your posting plan: {info.per_day} a day, {info.post_times ? 'shared over your posting times' : `evenly spread from ${hour(info.window[0])} to ${hour(info.window[1])}`} (change them on the Publishing page, the same times Campaign automation uses). When today’s times are used up, the rest go tomorrow. Your phone gets a Bark alert as each one goes up.</Muted>}
        {info && !info.youtube && <p className="text-sm text-amber-300">YouTube isn’t connected yet. Connect it on the Publishing page first.</p>}
        {plan.times.length > 0 && <ol className="flex max-h-[340px] flex-col divide-y divide-ink-800 overflow-y-auto rounded-xl border border-ink-700">{plan.times.map(t => (
          <li key={t.clip_id} className="flex items-center gap-3 px-3 py-2">
            <span className="w-[150px] shrink-0 text-[13px] font-semibold text-brand-200">{when(t.at)}</span>
            {t.score != null && <span className="num text-[12.5px] font-bold" style={{ color: heat(t.score) }}>{t.score}</span>}
            <span className="min-w-0 flex-1 truncate text-[13.5px] text-zinc-200" title={t.title}>{t.title}</span>
          </li>))}</ol>}
        {plan.skipped.length > 0 && <div className="text-[13px] text-zinc-400"><div className="mb-1 font-semibold text-zinc-300">Not scheduled</div>{plan.skipped.map(s => <div key={s.clip_id}>• {s.title}: {s.why}</div>)}</div>}
        <Field label="YouTube visibility"><Select value={privacy} onChange={e => setPrivacy(e.target.value)} options={PRIV} /></Field>
        <Muted>Scheduling a clip also approves it. Until it goes up you can change its time, post it straight away, or take it off the schedule.</Muted>
        <div className="flex justify-end gap-2">
          <Button variant="quiet" onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!plan.times.length || (info ? !info.youtube : false)} onClick={go}><CalendarPlus className="size-4" />Schedule {plan.times.length}</Button>
        </div>
      </div>}
    </Modal>
  );
}

/** A bar pinned to the bottom of the page while clips are selected. */
export function SelectBar({ ids, clear, onDone }: { ids: number[]; clear: () => void; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  if (!ids.length) return null;
  return (
    <>
      <div className="fixed inset-x-0 bottom-4 z-30 flex justify-center px-4">
        <div className="flex items-center gap-3 rounded-2xl border border-brand-500/50 bg-ink-900/95 px-4 py-3 shadow-2xl backdrop-blur">
          <Chip tone="brand">{ids.length} selected</Chip>
          <Button variant="primary" onClick={() => setOpen(true)}><CalendarPlus className="size-4" />Schedule to YouTube Shorts</Button>
          <Button variant="quiet" onClick={clear}><X className="size-4" />Clear</Button>
        </div>
      </div>
      {open && <ScheduleModal ids={ids} onClose={() => setOpen(false)} onDone={() => { clear(); onDone(); }} />}
    </>
  );
}

/** A tick in the corner of a thumbnail while selecting. */
export function Tick({ on }: { on: boolean }) {
  return <span className={'absolute top-1 left-1 grid size-5 place-items-center rounded-full border-2 ' + (on ? 'border-brand-400 bg-brand-500 text-white' : 'border-white/70 bg-black/40')}>{on && <CheckIcon className="size-3" strokeWidth={3} />}</span>;
}

const HOURS: [string, string][] = Array.from({ length: 25 }, (_, h) => [String(h), hour(h)]);

/** Posting hours and clips a day: the same settings Campaign automation uses, so they can be set here in any mode. */
function Hours({ d, save }: { d: SchedState; save: (b: Record<string, string>) => void }) {
  const toast = useToast();
  const [f, setF] = useState({ daily_posts: String(d.per_day), post_from: String(d.window[0]), post_until: String(d.window[1]) });
  return (
    <div className="flex flex-wrap items-end gap-3">
      <Field label="Clips to post a day" className="w-[140px]"><Input type="number" min={1} max={24} value={f.daily_posts} onChange={e => setF({ ...f, daily_posts: e.target.value })} /></Field>
      {!d.post_times && <><Field label="Post from" className="w-[130px]"><Select value={f.post_from} onChange={e => setF({ ...f, post_from: e.target.value })} options={HOURS.slice(0, 24)} /></Field>
      <Field label="Post until" className="w-[130px]"><Select value={f.post_until} onChange={e => setF({ ...f, post_until: e.target.value })} options={HOURS.slice(1)} /></Field></>}
      <Button onClick={() => { if (+f.post_until <= +f.post_from) { toast('“Post until” must be later than “Post from”.', true); return; } save(f); }}>Save times</Button>
      <Field label="Visibility for approved clips" className="w-[200px]"><Select value={d.privacy} onChange={e => save({ sched_privacy: e.target.value })} options={PRIV} /></Field>
      <Muted className="w-full">{d.post_times ? 'Clips go up in the posting times you picked above. ' : ''}These are the same posting times as Campaign automation. New times apply to clips you schedule from now on; clips already scheduled keep theirs.</Muted>
    </div>
  );
}

const toLocal = (t: number) => { const d = new Date(t * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };

function Row({ it, cancel, reload }: { it: Item; cancel: (id: number) => void; reload: () => void }) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [val, setVal] = useState(toLocal(it.at));
  const [busy, setBusy] = useState(false);
  const waiting = it.status === 'waiting';
  const now = async () => {
    if (!confirm(`Post “${it.title}” to YouTube Shorts now?`)) return;
    setBusy(true);
    try { await api(`/api/schedule/${it.id}/now`, { method: 'POST' }); toast('Posting now. Your phone gets an alert when it’s up.'); reload(); }
    catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const move = async () => {
    const t = new Date(val).getTime() / 1000;
    if (!val || Number.isNaN(t)) { toast('Pick a date and time.', true); return; }
    try { await api(`/api/schedule/${it.id}`, { method: 'PUT', body: { at: t } }); toast('Time changed to ' + when(t)); setEditing(false); reload(); }
    catch (e) { toast((e as Error).message, true); }
  };
  const chip = waiting ? (it.why ? <Chip tone="warn">{it.why}</Chip> : <Chip>{it.privacy}{it.manual ? ' · your time' : ''}</Chip>)
    : it.status === 'posting' ? <Chip tone="brand">{it.message || 'Uploading…'}</Chip>
    : it.status === 'posted' ? <Chip tone="ok">Posted</Chip>
    : <Chip tone="bad" title={it.message || ''}>{it.status === 'failed' ? 'Failed' : 'Skipped'}{it.message ? `: ${it.message.replace(/^Skipped: /, '')}` : ''}</Chip>;
  return (
    <div className="flex flex-wrap items-center gap-3 px-4 py-2.5">
      <div className="aspect-[9/16] w-[34px] shrink-0 rounded border border-ink-700 bg-ink-800 bg-cover bg-center" style={it.has_thumb ? { backgroundImage: `url(/media/clipthumb/${it.clip_id}?v=${it.version})` } : undefined} />
      {editing ? <span className="flex shrink-0 items-center gap-1.5">
        <Input type="datetime-local" className="!h-8 w-[200px] !py-0 text-[13px]" value={val} onChange={e => setVal(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') move(); if (e.key === 'Escape') setEditing(false); }} autoFocus />
        <Button size="sm" variant="primary" onClick={move}>Save</Button><Button size="sm" variant="quiet" onClick={() => setEditing(false)}>Cancel</Button></span>
        : <button type="button" disabled={!waiting} onClick={() => { setVal(toLocal(it.at)); setEditing(true); }} title={waiting ? 'Change the date and time' : undefined}
          className={'w-[140px] shrink-0 text-left text-[13px] font-semibold text-brand-200 ' + (waiting ? 'flex items-center gap-1 hover:text-white' : '')}>{when(it.at)}{waiting && <Pencil className="size-3 opacity-60" />}</button>}
      {it.score != null && <span className="num text-[12.5px] font-bold" style={{ color: heat(it.score) }}>{it.score}</span>}
      <a href={'#/clip/' + it.clip_id} className="min-w-0 flex-1 truncate text-[13.5px] text-zinc-200 hover:text-brand-300" title={it.title}>{it.title}</a>
      {it.replaces && <a href={it.replaces} target="_blank" rel="noopener" className="text-[12px] text-amber-300 hover:underline" title="This fixed version replaces that post. Delete the old one on YouTube and this goes up by itself.">Replaces old post ↗</a>}
      {chip}
      {it.url && <LinkButton size="sm" href={it.url} target="_blank" rel="noopener"><ExternalLink className="size-3.5" />Open</LinkButton>}
      {(waiting || it.status === 'failed' || it.status === 'skipped') && <Button size="sm" variant="primary" busy={busy} onClick={now}><Send className="size-3.5" />Post now</Button>}
      {waiting && !editing && <Button size="sm" variant="quiet" onClick={() => { setVal(toLocal(it.at)); setEditing(true); }}><Clock className="size-3.5" />Change time</Button>}
      {waiting && <Button size="sm" variant="quiet" onClick={() => cancel(it.id)}>Take off</Button>}
    </div>
  );
}

/** Upcoming scheduled posts (and the last day of ones that went up). With `settings`, also the "approved clips" switch. */
export function ScheduledPosts({ settings, hideEmpty, refresh }: { settings?: boolean; hideEmpty?: boolean; refresh?: number }) {
  const toast = useToast();
  const s = useData(() => api<SchedState>('/api/schedule'), [refresh], true);
  useEffect(() => { const t = setInterval(() => s.reload(), 60000); return () => clearInterval(t); }, [s.reload]);
  if (!s.data) return settings ? <Card><Loading /></Card> : null;
  const d = s.data;
  if (hideEmpty && !d.items.length) return null;
  const cancel = async (id: number) => { try { await api(`/api/schedule/${id}`, { method: 'DELETE' }); toast('Taken off the schedule'); s.reload(); } catch (e) { toast((e as Error).message, true); } };
  const set = async (body: Record<string, string>) => { try { await api('/api/settings', { method: 'PUT', body }); s.reload(); toast('Saved'); } catch (e) { toast((e as Error).message, true); } };
  return (
    <Card className="mb-6 !p-0">
      <div className="flex flex-wrap items-center gap-2 border-b border-ink-700 px-4 py-3">
        <CalendarClock className="size-4 text-brand-300" /><h3 className="flex-1 font-semibold text-white">Scheduled for YouTube Shorts</h3>
        <Chip tone={d.waiting ? 'brand' : undefined}>{d.waiting} waiting</Chip>
        <span className="text-[12.5px] text-zinc-500">{d.per_day} a day, {d.post_times ? 'in your posting times' : `${hour(d.window[0])} to ${hour(d.window[1])}`}</span>
      </div>
      {settings && <div className="flex flex-col gap-3 border-b border-ink-700 px-4 py-3">
        <Check checked={d.approved_on} onChange={v => set({ sched_approved: v ? '1' : '0' })}>Post approved clips by themselves: every clip you approve gets the next free time and goes up on YouTube Shorts, with a Bark alert</Check>
        <Hours d={d} save={set} />
        {!d.youtube && <p className="text-[13px] text-amber-300">Connect YouTube below for scheduled posts to go up.</p>}
        {d.mode === 'full_manual' && <p className="text-[13px] text-amber-300">Full manual never uploads, so nothing scheduled goes up while it’s picked.</p>}
      </div>}
      {d.items.length ? <div className="max-h-[360px] divide-y divide-ink-800 overflow-y-auto">{d.items.map(it => <Row key={it.id + ':' + it.at} it={it} cancel={cancel} reload={s.reload} />)}</div>
        : <p className="px-4 py-3 text-[13px] text-zinc-500">Nothing scheduled. {d.approved_on ? 'Approve a clip, or tick' : 'Tick'} clips in the Review Queue and press “Schedule to YouTube Shorts”.</p>}
    </Card>
  );
}
