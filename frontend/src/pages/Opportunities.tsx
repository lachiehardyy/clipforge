import { CalendarPlus, LayoutGrid, List } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import ClipTile from '../components/ClipTile';
import { SelectBar, Tick } from '../components/Scheduled';
import ScoreBreakdown, { hookLine } from '../components/ScoreBreakdown';
import { Button, Chip, Empty, Field, Input, Loading, PageHeader, Seg, Select } from '../components/ui';
import { useLive } from '../hooks/live';
import { api, lookups } from '../services/api';
import { fmt, heat, LAYOUT_NAME } from '../services/format';
import type { Clip, Creator, Lookups } from '../types';

export function useClipQuery(initial: Record<string, string>) {
  const [F, setF] = useState(initial);
  const [clips, setClips] = useState<Clip[] | null>(null), [total, setTotal] = useState(0);
  const { tick } = useLive();
  async function load(offset = 0, keep: Clip[] = []) {
    const qs = new URLSearchParams({ offset: String(offset), limit: '24' });
    for (const [k, v] of Object.entries(F)) if (v) qs.set(k, v);
    const r = await api<{ total: number; clips: Clip[] }>('/api/library?' + qs);
    setTotal(r.total); setClips([...keep, ...r.clips]);
  }
  useEffect(() => { const t = setTimeout(() => load().catch(() => {}), 200); return () => clearTimeout(t); }, [JSON.stringify(F)]); // eslint-disable-line
  useEffect(() => { if (tick && clips) load(0).catch(() => {}); }, [tick]); // eslint-disable-line
  return { F, set: (k: string, v: string) => setF(x => ({ ...x, [k]: v })), clips, total, more: () => load(clips?.length || 0, clips || []), reload: () => load() };
}

export default function Opportunities() {
  const q = useClipQuery({ sort: 'score', status: '', creator_id: '', campaign_id: '', q: '' });
  const [L, setL] = useState<Lookups | null>(null), [creators, setCreators] = useState<Creator[]>([]);
  const [view, setView] = useState<'grid' | 'list'>('grid');
  const [selOn, setSelOn] = useState(false);
  const [ids, setIds] = useState<Set<number>>(new Set());
  const toggle = (id: number) => setIds(p => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const stopSel = () => { setSelOn(false); setIds(new Set()); };
  useEffect(() => { lookups().then(setL).catch(() => {}); api<Creator[]>('/api/creators').then(setCreators).catch(() => {}); }, []);
  return (
    <>
      <PageHeader title="Clip Opportunities" sub="Every clip ClipForge has made, ranked. Scores are estimates of how strong a clip is, not a prediction of views."
        right={<div className="flex items-center gap-2"><Button size="sm" variant={selOn ? 'primary' : 'default'} aria-pressed={selOn} onClick={() => selOn ? stopSel() : (setSelOn(true), setView('grid'))}><CalendarPlus className="size-3.5" />{selOn ? 'Done selecting' : 'Select clips to schedule'}</Button><Seg value={view} onChange={setView} options={[['grid', 'Grid'], ['list', 'Details']]} /></div>} />
      <div className="mb-5 grid grid-cols-2 gap-3 rounded-2xl border border-ink-700 bg-ink-900/80 p-4 md:grid-cols-5">
        <Field label="Sort by"><Select value={q.F.sort} onChange={e => q.set('sort', e.target.value)} options={[['score', 'Highest clip score'], ['judge', 'Highest Viral Judge score'], ['newest', 'Newest'], ['creator', 'Creator'], ['campaign', 'Campaign'], ['status', 'Processing status']]} /></Field>
        <Field label="Creator"><Select value={q.F.creator_id} onChange={e => q.set('creator_id', e.target.value)} options={[['', 'All'], ...creators.map(c => [c.id, c.name || c.handle] as [number, string])]} /></Field>
        <Field label="Campaign"><Select value={q.F.campaign_id} onChange={e => q.set('campaign_id', e.target.value)} options={[['', 'All'], ...(L?.campaigns || []).map(c => [c.id, c.name] as [number, string])]} /></Field>
        <Field label="Show"><Select value={q.F.status} onChange={e => q.set('status', e.target.value)} options={[['', 'Everything'], ['pending', 'Awaiting review'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['needs_fixes', 'Needs fixes'], ['let_go', 'Taken out by the AI'], ['below_min', 'Below your minimum score'], ['held_back', 'Held back (under your bar or past 3 per stream)'], ['rendering', 'Rendering'], ['error', 'Failed']]} /></Field>
        <Field label="Search"><Input type="search" value={q.F.q} onChange={e => q.set('q', e.target.value)} placeholder="Titles and words" /></Field>
      </div>
      {!q.clips ? <Loading /> : !q.clips.length ? <Empty>No clips match. Import a video or process one from a creator to get started.</Empty> : view === 'grid' ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">{q.clips.map(c => selOn ? (
          <div key={c.id + ':' + c.version} className="relative">
            <ClipTile c={c} showSource onChange={q.reload} />
            <button type="button" aria-pressed={ids.has(c.id)} aria-label={'Select ' + c.title} onClick={() => toggle(c.id)}
              className={'absolute inset-0 rounded-2xl border-2 transition ' + (ids.has(c.id) ? 'border-brand-400 bg-brand-500/15' : 'border-transparent hover:bg-white/5')}>
              <span className="absolute top-2 left-2 scale-125"><Tick on={ids.has(c.id)} /></span></button>
          </div>) : <ClipTile key={c.id + ':' + c.version} c={c} showSource onChange={q.reload} />)}</div>
      ) : (
        <div className="flex flex-col gap-3">{q.clips.map(c => (
          <div key={c.id} className="grid gap-4 rounded-2xl border border-ink-700 bg-ink-900/80 p-4 md:grid-cols-[120px_1fr_280px]">
            <Link to={'/clip/' + c.id} className="relative aspect-[9/16] w-[120px] overflow-hidden rounded-lg bg-ink-800 bg-cover bg-center" style={c.has_thumb ? { backgroundImage: `url(/media/clipthumb/${c.id}?v=${c.version})` } : undefined}>
              <span className="num absolute top-1.5 right-1.5 rounded-full bg-black/70 px-2 py-0.5 text-xs font-bold" style={{ color: heat(c.score) }}>{c.score}</span></Link>
            <div className="min-w-0">
              <Link to={'/clip/' + c.id} className="font-semibold text-white hover:text-brand-300">{c.title}</Link>
              <div className="mt-1 flex flex-wrap gap-1.5">{c.creator && <Chip>{c.creator}</Chip>}{c.campaign && <Chip tone="brand">{c.campaign}</Chip>}<Chip>{fmt(c.start)} · {Math.round(c.duration)}s</Chip><Chip>Layout: {LAYOUT_NAME[c.used || c.layout] || c.layout}</Chip>
                <Chip tone={c.status === 'ready' ? (c.decision === 'approved' ? 'ok' : c.decision === 'rejected' ? 'bad' : 'warn') : c.status === 'error' ? 'bad' : 'warn'}>{c.status === 'ready' ? c.decision || 'awaiting review' : c.status}</Chip></div>
              <p className="mt-2 text-[13px] text-zinc-300"><span className="text-zinc-500">Opening hook: </span>“{hookLine(c)}”</p>
              <p className="mt-1 line-clamp-3 text-[13px] text-zinc-500">{c.transcript}</p>
            </div>
            <ScoreBreakdown c={c} />
          </div>
        ))}</div>
      )}
      {q.clips && q.clips.length < q.total && <div className="mt-6 flex justify-center"><Button onClick={q.more}>Show more ({q.total - q.clips.length} left)</Button></div>}
      <p className="mt-4 text-[12px] text-zinc-500"><LayoutGrid className="inline size-3" /> / <List className="inline size-3" /> {q.clips ? `${q.clips.length} of ${q.total}` : ''}</p>
      <SelectBar ids={[...ids]} clear={stopSel} onDone={q.reload} />
    </>
  );
}
