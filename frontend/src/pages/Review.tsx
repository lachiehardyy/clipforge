import { CalendarPlus, ChevronLeft, ChevronRight, Download, Pencil, Radio, Scissors } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { AiQueue, AutoPosted } from '../components/AutoPosted';
import { ScheduledPosts, SelectBar, Tick } from '../components/Scheduled';
import DecisionBar from '../components/DecisionBar';
import QuickTrim from '../components/QuickTrim';
import JudgePanel, { QCChip } from '../components/JudgePanel';
import ScoreBreakdown, { hookLine } from '../components/ScoreBreakdown';
import { Button, Card, Chip, Empty, LinkButton, Loading, Muted, PageHeader, ScoreRing } from '../components/ui';
import { api } from '../services/api';
import { fmt, heat, LAYOUT_NAME, PLAT, released, verdict } from '../services/format';
import type { Clip, ClipSource } from '../types';
import { useClipQuery } from './Opportunities';

interface Group { key: string; src: ClipSource; clips: Clip[]; first: number }

/** Clips arrive sorted by stream (newest first), best clip first inside each; this just cuts them into runs. */
function groupClips(clips: Clip[]): Group[] {
  const out: Group[] = [];
  clips.forEach((c, k) => {
    const src = c.source || { key: 'p' + c.project_id, creator: c.creator || 'Unknown creator', title: c.project_title || 'Untitled video', platform: c.platform || null, released: c.created || null, estimated: true, url: null, live: false };
    const last = out[out.length - 1];
    if (last && last.key === src.key) last.clips.push(c); else out.push({ key: src.key, src, clips: [c], first: k });
  });
  return out;
}

function When({ src }: { src: ClipSource }) {
  const r = released(src.released);
  return <span className="text-zinc-400" title={src.estimated ? (src.live ? 'When ClipForge started watching it live' : 'The site gave no release date, so this is when ClipForge found or added it') : undefined}>
    <span className="font-medium text-zinc-200">{r.rel}</span>{r.date && <> · {r.date}</>}{src.estimated && !src.live && <span className="text-zinc-500"> (added)</span>}</span>;
}

type Sel = { on: boolean; ids: Set<number>; toggle: (id: number) => void; setOn: (v: boolean) => void; many: (ids: number[], v: boolean) => void };

function Streams({ groups, at, onPick, sel }: { groups: Group[]; at: number; onPick: (k: number) => void; sel: Sel }) {
  return (
    <Card className="mb-6 !p-0">
      <div className="flex flex-wrap items-center gap-2 border-b border-ink-700 px-4 py-3">
        <h3 className="font-semibold text-white">By stream</h3>
        <span className="flex-1 text-[12.5px] text-zinc-500">{groups.length} {groups.length === 1 ? 'stream or video' : 'streams and videos'}, newest first</span>
        <Button size="sm" variant={sel.on ? 'primary' : 'default'} aria-pressed={sel.on} onClick={() => sel.setOn(!sel.on)}><CalendarPlus className="size-3.5" />{sel.on ? 'Done selecting' : 'Select clips to schedule'}</Button>
      </div>
      {sel.on && <p className="border-b border-ink-700 bg-brand-500/[0.06] px-4 py-2 text-[12.5px] text-zinc-300">Tap clips to tick them, then press “Schedule to YouTube Shorts” at the bottom. Each one gets its own posting time.</p>}
      <div className="max-h-[360px] divide-y divide-ink-800 overflow-y-auto">
        {groups.map(g => {
          const here = at >= g.first && at < g.first + g.clips.length;
          return (
            <div key={g.key} className={'px-4 py-3 ' + (here ? 'bg-brand-500/[0.07]' : '')}>
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[13.5px]">
                <span className="font-semibold text-white">{g.src.creator}</span>
                {g.src.platform && PLAT[g.src.platform] && <span className="text-[12px] text-zinc-500">{PLAT[g.src.platform]}</span>}
                <span className="min-w-0 flex-1 truncate text-zinc-200" title={g.src.title}>{g.src.live && <Radio className="mr-1 inline size-3.5 text-red-400" />}{g.src.title}</span>
                <When src={g.src} />
                <Chip tone={here ? 'brand' : undefined}>{g.clips.length} {g.clips.length === 1 ? 'clip' : 'clips'}</Chip>
                {sel.on && (() => { const all = g.clips.every(c => sel.ids.has(c.id)); return <button type="button" className="text-[12px] text-brand-300 hover:underline" onClick={() => sel.many(g.clips.map(c => c.id), !all)}>{all ? 'Untick all' : 'Tick all'}</button>; })()}
              </div>
              <div className="mt-2 flex gap-2 overflow-x-auto pb-1">
                {g.clips.map((c, j) => {
                  const k = g.first + j;
                  return (
                    <button key={c.id} type="button" onClick={() => { if (sel.on) sel.toggle(c.id); onPick(k); }} title={c.title} aria-pressed={sel.on ? sel.ids.has(c.id) : undefined}
                      className={'relative aspect-[9/16] w-[54px] shrink-0 overflow-hidden rounded-md border bg-ink-800 bg-cover bg-center transition ' + (sel.on && sel.ids.has(c.id) ? 'border-brand-400 ring-2 ring-brand-400' : k === at ? 'border-brand-400 ring-2 ring-brand-400/60' : 'border-ink-700 opacity-80 hover:opacity-100')}
                      style={c.has_thumb ? { backgroundImage: `url(/media/clipthumb/${c.id}?v=${c.version})` } : undefined}>
                      {sel.on && <Tick on={sel.ids.has(c.id)} />}
                      <span className="num absolute right-0.5 bottom-0.5 rounded bg-black/75 px-1 text-[10.5px] font-bold" style={{ color: heat(c.score) }}>{c.score}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

export default function Review() {
  const q = useClipQuery({ status: 'pending', sort: 'stream', limit: '200' });
  const [i, setI] = useState(0);
  const clips = q.clips || [];
  const at = Math.min(i, clips.length - 1);
  const c = clips[at];
  const groups = useMemo(() => groupClips(clips), [clips]);
  const g = groups.find(x => at >= x.first && at < x.first + x.clips.length);
  const [trim, setTrim] = useState(() => localStorage.getItem('cf_review_trim') === '1');
  const [learned, setLearned] = useState<string>();
  const [selOn, setSelOn] = useState(false);
  const [ids, setIds] = useState<Set<number>>(new Set());
  const [refresh, setRefresh] = useState(0);
  const sel: Sel = {
    on: selOn, ids,
    setOn: v => { setSelOn(v); if (!v) setIds(new Set()); },
    toggle: id => setIds(p => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; }),
    many: (list, v) => setIds(p => { const n = new Set(p); list.forEach(id => v ? n.add(id) : n.delete(id)); return n; }),
  };
  useEffect(() => { localStorage.setItem('cf_review_trim', trim ? '1' : '0'); }, [trim]);
  useEffect(() => {
    api<{ trims?: { lines: string[] } }>('/api/learning').then(L => setLearned(L.trims?.lines.join(' '))).catch(() => {});
  }, [q.total]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,textarea,select,[role=slider]')) return;
      if (e.key === 'ArrowRight' || e.key === 'j') setI(x => Math.min(x + 1, clips.length - 1));
      if (e.key === 'ArrowLeft' || e.key === 'k') setI(x => Math.max(x - 1, 0));
    };
    document.addEventListener('keydown', k); return () => document.removeEventListener('keydown', k);
  }, [clips.length]);
  return (
    <>
      <PageHeader title="Review Queue" sub="Clips not posted yet. The AI posts the good ones, writes a new hook when the text is wrong, and deletes clips that aren’t good enough, so you only need to step in when you want to. Grouped by the stream or video they came from (newest first), best clip first in each. Every approve and reject (with its reason) teaches ClipForge what you like." right={q.clips && <Chip tone="brand">{q.total} waiting</Chip>} />
      <AutoPosted />
      <AiQueue />
      <ScheduledPosts hideEmpty refresh={refresh} />
      {!q.clips ? <Loading /> : !c ? <Empty>Nothing waiting for review. New clips appear here as soon as they pass quality control.</Empty> : (<>
        <Streams groups={groups} at={at} onPick={setI} sel={sel} />
        {trim && <Card className="mb-6">
          <div className="mb-3 flex items-center gap-3"><Scissors className="size-4 text-brand-300" /><h3 className="flex-1 font-semibold text-white">Trim: {c.title}</h3>
            <Button size="sm" variant="quiet" onClick={() => setTrim(false)}>Close trim</Button></div>
          <QuickTrim key={c.id + ':' + c.version} c={c} learned={learned} onDone={() => { setTimeout(q.reload, 300); }} />
        </Card>}
        <div className="grid gap-6 lg:grid-cols-[minmax(0,420px)_1fr]">
          <div className="flex flex-col gap-3">
            <video key={c.id + ':' + c.version} className="aspect-[9/16] w-full rounded-2xl border border-ink-700 bg-black object-contain" controls autoPlay={!trim} playsInline poster={c.has_thumb ? `/media/clipthumb/${c.id}?v=${c.version}` : undefined} src={`/media/clip/${c.id}?v=${c.version}`} />
            <div className="flex items-center gap-2">
              <Button size="sm" variant="quiet" disabled={i === 0} onClick={() => setI(i - 1)}><ChevronLeft className="size-4" />Previous</Button>
              <span className="num flex-1 text-center text-[13px] text-zinc-400">{g ? <>Clip {at - g.first + 1} of {g.clips.length} from this stream · </> : null}{at + 1} of {q.total}</span>
              <Button size="sm" variant="quiet" disabled={i >= clips.length - 1} onClick={() => { if (i >= clips.length - 2 && clips.length < q.total) q.more(); setI(i + 1); }}>Next<ChevronRight className="size-4" /></Button>
            </div>
          </div>
          <div className="flex flex-col gap-4">
            <Card>
              <div className="flex items-start gap-4">
                <div className="min-w-0 flex-1">
                  {g && <div className="mb-1.5 text-[12.5px] text-zinc-400">From <span className="text-zinc-200">{g.src.creator}</span> · <span className="text-zinc-200">{g.src.title}</span> · <When src={g.src} /></div>}
                  <h2 className="text-xl font-semibold text-white">{c.title}</h2>
                  <div className="mt-2 flex flex-wrap gap-1.5">{c.creator && <Chip>{c.creator}</Chip>}{c.campaign && <Chip tone="brand">{c.campaign}</Chip>}<Chip>{fmt(c.start)}–{fmt(c.end)} in source</Chip><Chip>{Math.round(c.duration)}s</Chip><Chip>{LAYOUT_NAME[c.used || c.layout] || c.layout}</Chip>
                    {c.qa === 'fail' && <Chip tone="bad">Breaks a campaign rule</Chip>}<QCChip qc={c.qc} /></div>
                </div>
                <div className="text-center"><ScoreRing score={c.score} /><div className="mt-1 text-[11px] text-zinc-500">{verdict(c.score)}</div></div>
              </div>
              {c.judge ? <div className="mt-4"><JudgePanel c={c} /></div> : <>
              <p className="mt-4 text-sm text-zinc-200"><span className="text-zinc-500">Opening: </span>“{hookLine(c)}”</p>
              <div className="mt-4"><ScoreBreakdown c={c} /></div></>}
              {c.reasons.length > 0 && <div className="mt-4 flex flex-wrap gap-1.5">{c.reasons.map((r, k) => <Chip key={k} tone={r.startsWith('⚠') ? 'warn' : undefined}>{r}</Chip>)}</div>}
            </Card>
            <Card><DecisionBar key={c.id} c={c} onChange={() => { setTimeout(() => { q.reload(); setRefresh(x => x + 1); }, 300); }} />
              <div className="mt-3 flex flex-wrap gap-2"><Button size="sm" variant={trim ? 'primary' : 'default'} aria-pressed={trim} onClick={() => { setTrim(!trim); if (!trim) window.scrollTo({ top: 0, behavior: 'smooth' }); }}><Scissors className="size-3.5" />{trim ? 'Trimming' : 'Trim start / end'}</Button><LinkButton size="sm" href={'#/clip/' + c.id}><Pencil className="size-3.5" />Edit, re-render or publish</LinkButton><LinkButton size="sm" variant="quiet" href={`/media/clip/${c.id}?dl=1`}><Download className="size-3.5" />Export MP4</LinkButton></div>
              <Muted className="mt-3">Keys: ← → to move between clips.{trim ? ' In the trim: space plays, I sets the start, O sets the end.' : ''}</Muted></Card>
            <Card><h3 className="mb-2 font-semibold text-white">Transcript</h3><p className="whitespace-pre-line text-[13.5px] leading-relaxed text-zinc-300">{c.transcript}</p>
              <Link to={'/clip/' + c.id} className="mt-2 inline-block text-[13px] text-brand-300 hover:underline">Edit captions and compare with the original</Link></Card>
          </div>
        </div>
      </>)}
      <SelectBar ids={[...ids]} clear={() => sel.setOn(false)} onDone={() => { setTimeout(() => { q.reload(); setRefresh(x => x + 1); }, 300); }} />
    </>
  );
}
