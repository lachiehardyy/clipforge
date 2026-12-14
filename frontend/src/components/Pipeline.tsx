import { useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { heat, mb } from '../services/format';
import { Bar, Button, Card, Chip, Collapse, Muted, Progress } from './ui';

/* eslint-disable @typescript-eslint/no-explicit-any */
const ORDER = ['probe', 'stage1', 'stage2', 'final', 'done'];
const CRIT: Record<string, string> = { hook: 'Opening hook', entertainment: 'Entertainment', retention: 'Retention', engagement: 'Engagement', context: 'Context & clarity', payoff: 'Payoff', shortform: 'Short-form fit', campaign: 'Campaign fit' };
const AGENT: Record<string, string> = { conversation: 'Conversation & Humour', audio: 'Audio & Reaction', visual: 'Visual', selector: 'Viral Clip Selection' };
const hms = (t: number) => { t = Math.max(0, Math.round(t || 0)); const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0'); };

function stageState(st: any, name: string) {
  const cur = ORDER.indexOf(st.stage || (st.status === 'done' ? 'done' : 'probe')), mine = ORDER.indexOf(name);
  if (st.status === 'error' && cur === mine) return 'bad';
  return cur > mine ? 'ok' : cur === mine ? 'warn' : '';
}
function StateChip({ s }: { s: string }) {
  return <Chip tone={(s || undefined) as any}>{s === 'ok' ? 'Done' : s === 'warn' ? 'Running' : s === 'bad' ? 'Stopped' : 'Waiting'}</Chip>;
}
function KV({ k, v }: { k: string; v: React.ReactNode }) { return <div><div className="text-[11px] text-zinc-500">{k}</div><div className="num font-semibold text-white">{v}</div></div>; }

export default function Pipeline({ st, onChange }: { st: any; onChange: () => void }) {
  const toast = useToast();
  const [open, setOpen] = useState<Set<number>>(new Set());
  if (!st?.mode) return null;
  if (st.mode === 'full_download' && !st.fallback && !(st.stage1 && st.stage1.sections_total)) {
    return <Muted className="mb-4">Analysed the standard way: the whole video, then the strongest moments.</Muted>;
  }
  const s1 = st.stage1, s2 = st.stage2, f = st.final;
  return (
    <Collapse open={['probe', 'stage1', 'stage2', 'final'].includes(st.stage) || st.status === 'error'} className="mb-6" title="How ClipForge analysed this video (three stages)">
      <div className="mb-3 flex flex-wrap gap-2">
        <Chip tone={st.mode === 'stream_first' ? 'ok' : 'warn'}>{st.mode === 'stream_first' ? st.label || 'Part-by-part analysis' : 'Full video, then analysis'}</Chip>
        {st.verified && <Chip tone="ok">Verified: heard {st.verified.seconds}s from {hms(st.verified.at)}</Chip>}
      </div>
      {st.fallback && <p className="mb-2 text-[13px] text-amber-300">Fell back to a full download. Why: {st.fallback.reason}</p>}
      {st.mode === 'stream_first' && st.data && <Muted className="mb-3">Data retrieved: {mb(st.data.bytes)}{st.data.full_download_estimate_mb ? ` of roughly ${st.data.full_download_estimate_mb} MB for the whole video` : ''}. Kept on disk: {mb(st.data.cache_bytes)}.</Muted>}
      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="p-4">
          <div className="mb-3 flex items-center"><h3 className="flex-1 font-semibold text-white">1 · Discovery scan</h3><StateChip s={stageState(st, 'stage1')} /></div>
          <div className="mb-3 grid grid-cols-2 gap-3"><KV k="Length" v={st.duration ? hms(st.duration) : '–'} /><KV k="Sections" v={`${s1.sections_done}/${s1.sections_total}`} /><KV k="Spots found" v={s1.moments} /><KV k="Shortlisted" v={s1.shortlist ?? '–'} /></div>
          <Progress value={s1.progress || 0} />
          {s1.coverage?.length > 0 && <div className="mt-3 flex flex-wrap gap-0.5">{s1.coverage.map((c: any, i: number) => <i key={i} title={`${c.label} · ${c.status}`} className={`h-3 w-2.5 rounded-sm ${c.status === 'done' ? 'bg-emerald-500/70' : c.status === 'running' ? 'bg-amber-400' : c.status === 'failed' ? 'bg-red-500' : 'bg-ink-600'}`} />)}</div>}
          {s1.failed > 0 && <p className="mt-2 text-[12px] text-red-300">{s1.failed} section(s) couldn’t be read and are marked as gaps.</p>}
        </Card>
        <Card className="p-4">
          <div className="mb-3 flex items-center"><h3 className="flex-1 font-semibold text-white">2 · Deep analysis</h3><StateChip s={stageState(st, 'stage2')} /></div>
          <div className="mb-3 grid grid-cols-4 gap-3"><KV k="Moments" v={s2.total} /><KV k="Reviewed" v={s2.reviewed} /><KV k="Accepted" v={s2.accepted} /><KV k="Rejected" v={s2.rejected} /></div>
          <Muted>Quality bar {s2.threshold ?? '–'}/100. {s2.agents_running?.length ? 'Working now: ' + s2.agents_running.map((a: any) => a.label).join(', ') : `${s2.agents_done || 0} analyst reports filed.`}</Muted>
          <div className="mt-3 flex max-h-80 flex-col gap-1 overflow-y-auto">
            {s2.candidates.map((c: any) => (
              <details key={c.id} open={open.has(c.id)} onToggle={e => { const n = new Set(open); (e.target as HTMLDetailsElement).open ? n.add(c.id) : n.delete(c.id); setOpen(n); }} className="rounded-lg bg-ink-850 px-2.5 py-1.5 text-[12.5px]">
                <summary className="flex items-center gap-2"><span className="num text-zinc-400">{hms(c.t0)}</span><span className="num w-7 font-bold" style={{ color: heat(c.score ?? c.initial) }}>{c.score ?? '~' + c.initial}</span>
                  <Chip tone={c.status === 'accepted' ? 'ok' : c.status === 'rejected' || c.status === 'failed' ? 'bad' : c.status === 'reviewing' ? 'warn' : undefined}>{c.status}</Chip><span className="truncate text-zinc-400">{c.description}</span></summary>
                <div className="flex flex-col gap-1.5 py-2 text-zinc-300">
                  {c.transcript && <p className="italic">“{c.transcript}”</p>}
                  <p className="text-zinc-400">Why: {c.why || '–'}</p>
                  {c.criteria && <div className="flex flex-col gap-1">{Object.keys(CRIT).filter(k => c.criteria[k] != null).map(k => <Bar key={k} label={CRIT[k]} value={c.criteria[k]} />)}</div>}
                  {Object.entries(c.agents || {}).map(([k, a]: [string, any]) => <p key={k}><strong className="text-zinc-200">{AGENT[k] || k}:</strong> {(a.notes || []).join('; ') || a.error || '–'}</p>)}
                  {c.status === 'rejected' && !c.clip_id && <div><Button size="sm" onClick={async () => { try { await api(`/api/candidates/${c.id}/produce`, { method: 'POST' }); toast('Making this clip (no analysis repeated)…'); onChange(); } catch (ex) { toast((ex as Error).message, true); } }}>Make this clip anyway</Button></div>}
                </div>
              </details>
            ))}
          </div>
        </Card>
        <Card className="p-4">
          <div className="mb-3 flex items-center"><h3 className="flex-1 font-semibold text-white">3 · Clip production</h3><StateChip s={stageState(st, 'final')} /></div>
          <div className="mb-3 grid grid-cols-4 gap-3"><KV k="Selected" v={f.total} /><KV k="Ready" v={f.ready} /><KV k="Rendering" v={f.rendering + f.waiting} /><KV k="Failed" v={f.failed} /></div>
          <div className="flex flex-col gap-1 text-[12.5px]">{f.clips.map((c: any, i: number) => <div key={i} className="flex items-center gap-2"><span className="num text-zinc-400">{hms(c.t0)}</span><span className="flex-1 truncate">{c.title}</span><Chip tone={c.status === 'ready' ? 'ok' : c.status === 'error' ? 'bad' : 'warn'}>{c.status}</Chip></div>)}</div>
          {!f.clips.length && <Muted>Only moments that clear the bar are fetched and rendered.</Muted>}
        </Card>
      </div>
    </Collapse>
  );
}
