import { Loader2, TrendingUp } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, PLAT } from '../services/format';
import type { RisingPick, RisingState } from '../types';
import { Button, Card, Check, Chip, Collapse, Muted, Select } from './ui';

function Pick({ r, act, busy }: { r: RisingPick; act: (r: RisingPick, action: 'add' | 'keep' | 'dismiss') => void; busy: boolean }) {
  const added = r.status === 'added';
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2.5 text-[13px]">
      <Chip>{PLAT[r.platform]}</Chip>
      <div className="min-w-0 flex-1 basis-56">
        <a href={r.url} target="_blank" rel="noopener" className="font-medium text-zinc-100 hover:text-brand-300">{r.name || r.handle}</a>
        {r.category && <span className="text-zinc-500"> · {r.category}</span>}
        <div className="text-[12px] text-zinc-400">{r.why}{added && r.added ? ` · added ${ago(r.added)}` : ''}</div>
      </div>
      <Chip tone={added ? 'ok' : undefined} title="How fast they are growing, how many people watch and how often they are live">{Math.round(r.score)}/100</Chip>
      <div className="flex gap-2">
        {added ? <Button size="sm" disabled={busy} onClick={() => act(r, 'keep')} title="Keep following them even when they cool down">Always keep</Button>
          : <Button size="sm" variant="primary" disabled={busy} onClick={() => act(r, 'add')}>Add now</Button>}
        <Button size="sm" disabled={busy} onClick={() => act(r, 'dismiss')}>{added ? 'Stop' : 'Not this one'}</Button>
      </div>
    </div>
  );
}

/** Streamers ClipForge found blowing up, the ones it follows because of that, and the switches for it. */
export function Rising({ reload }: { reload: () => void }) {
  const toast = useToast();
  const d = useData(() => api<RisingState>('/api/rising'));
  const [busy, setBusy] = useState(false);
  if (!d.data) return <Card className="mb-6"><Muted><Loader2 className="inline size-3.5 animate-spin" /> Looking for trending streamers…</Muted></Card>;
  const { settings: s, sources, following, candidates, dropped, blocked, bar } = d.data;
  const on = s.rising_on === '1';
  const ready = sources.filter(x => x.ready);
  const kick = sources.find(x => x.platform === 'kick');
  const run = async (f: () => Promise<unknown>, msg: string) => {
    setBusy(true);
    try { await f(); toast(msg); d.reload(); reload(); } catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); }
  };
  const act = (r: RisingPick, action: 'add' | 'keep' | 'dismiss') => run(() => api(`/api/rising/${r.id}/${action}`, { method: 'POST' }),
    action === 'add' ? `Following ${r.name}` : action === 'keep' ? `${r.name} stays, trending or not` : `${r.name} won’t be added again`);
  const set = (k: string, v: string) => run(() => api('/api/settings', { method: 'PUT', body: { [k]: v } }), 'Saved');
  return (
    <Card className="mb-6 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="flex flex-1 items-center gap-2 font-semibold text-white"><TrendingUp className="size-4 text-brand-300" />Trending streamers</h2>
        <Check checked={on} disabled={busy} onChange={v => set('rising_on', v ? '1' : '0')}>Find and add them for me</Check>
      </div>
      <Muted>ClipForge watches the most-watched English streams and adds a streamer when they’re clearly blowing up. When they cool down it stops following them. Gambling, mature, sports, film and 24/7 channels are left out.</Muted>
      {on && !ready.length && <p className="text-[13px] text-amber-300">Nothing to look at yet: connect YouTube on the <Link className="underline" to="/connections">Publishing page</Link>, or add your Twitch or Kick app keys in <Link className="underline" to="/settings">Settings</Link>.</p>}
      {on && <div className="flex flex-wrap gap-2">{sources.map(x => (
        <Chip key={x.platform} tone={!x.ready ? undefined : x.error ? 'bad' : x.learning ? 'warn' : 'ok'} title={x.error || undefined}>
          {PLAT[x.platform]}: {!x.ready ? 'not connected' : x.error ? 'last look failed, trying again' : x.learning ? `learning, day ${Math.max(1, x.days)} of 7` : x.last ? `looked ${ago(x.last)}` : 'first look soon'}
        </Chip>))}</div>}
      {on && kick?.learning && <Muted>Kick doesn’t share past viewer numbers, so ClipForge needs about a week of its own before it can tell who is growing there.</Muted>}
      {!!following.length && <div><h3 className="text-[13px] font-medium text-zinc-300">Following now</h3><div className="divide-y divide-ink-700">{following.map(r => <Pick key={r.id} r={r} act={act} busy={busy} />)}</div></div>}
      {on && <div><h3 className="text-[13px] font-medium text-zinc-300">Growing fast</h3>
        {candidates.length ? <div className="divide-y divide-ink-700">{candidates.map(r => <Pick key={r.id} r={r} act={act} busy={busy} />)}</div> : <Muted className="mt-1">Nobody stands out yet.</Muted>}
        {!!candidates.length && <Muted className="mt-1">{blocked || `The best one at ${bar} or more is added at the next look.`}</Muted>}
      </div>}
      <Collapse title="Options">
        <div className="flex flex-col gap-3">
          <label className="flex flex-wrap items-center gap-2 text-[13px] text-zinc-300">Follow at most
            <Select className="w-20" disabled={busy} value={s.rising_max} onChange={e => set('rising_max', e.target.value)} options={['1', '2', '3', '5', '8', '10'].map(n => [n, n] as [string, string])} />trending creators at once</label>
          <label className="flex flex-wrap items-center gap-2 text-[13px] text-zinc-300">Only streamers with at least
            <Select className="w-28" disabled={busy} value={s.rising_min_viewers} onChange={e => set('rising_min_viewers', e.target.value)} options={[['500', '500'], ['1000', '1,000'], ['2000', '2,000'], ['5000', '5,000'], ['10000', '10,000'], ['20000', '20,000']]} />viewers</label>
          <Check checked={s.rising_post === '1'} disabled={busy} onChange={v => set('rising_post', v ? '1' : '0')}>Post their clips by themselves, even without a campaign</Check>
          <Muted>These streamers haven’t given you permission, so a copyright strike is possible. Switched off, their clips wait in the Review Queue until you approve them or link the creator to a campaign.</Muted>
          {!!dropped.length && <Muted>Stopped following: {dropped.map(r => `${r.name} (${r.ended_why})`).join(', ')}</Muted>}
        </div>
      </Collapse>
    </Card>
  );
}
