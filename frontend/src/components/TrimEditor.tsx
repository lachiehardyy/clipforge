import { Play } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { fmt, LAYOUTS, parseTime } from '../services/format';
import type { Clip } from '../types';
import { Button, Check, Input, Muted, Select } from './ui';

type Ctx = { window: [number, number]; words: [string, number, number][]; analyzed: [number, number]; stream?: boolean };
const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), b);

/** Adjust start/end, layout, captions and dead air, preview against the original footage, then re-render. */
export default function TrimEditor({ c, deadAirFeature, onDone }: { c: Clip; deadAirFeature: boolean; onDone: () => void }) {
  const toast = useToast();
  const [ctx, setCtx] = useState<Ctx | null>(null), [wide, setWide] = useState(false), [err, setErr] = useState('');
  const [s, setS] = useState(c.start), [e, setE] = useState(c.end);
  const lay0 = LAYOUTS.some(([k]) => k === c.layout) ? c.layout : 'auto';
  const [layout, setLayout] = useState(lay0), [caps, setCaps] = useState(c.captions), [air, setAir] = useState(!!c.dead_air);
  const [busy, setBusy] = useState(false);
  const track = useRef<HTMLDivElement>(null), vid = useRef<HTMLVideoElement>(null);
  const [src, setSrc] = useState<{ url: string; off: number } | null>(null);
  const stopAt = useRef<number | null>(null);
  useEffect(() => {
    const span = wide ? 180 : 60;
    api<Ctx>(`/api/clips/${c.id}/context?before=${span}&after=${span}`).then(d => { setCtx(d); if (!d.stream) setSrc({ url: `/media/source/${c.project_id}`, off: 0 }); }).catch(x => setErr(x.message));
  }, [c.id, wide, c.project_id]);
  if (err) return <p className="text-sm text-red-300">{err}</p>;
  if (!ctx) return <Muted>Loading the words around this clip…</Muted>;
  const [lo, hi] = ctx.window, span = Math.max(hi - lo, 1), pct = (t: number) => ((t - lo) / span) * 100 + '%';
  const setStart = (t: number) => setS(clamp(t, Math.max(lo, e - 180), e - 5));
  const setEnd = (t: number) => setE(clamp(t, s + 5, Math.min(hi, s + 180)));
  const tOf = (x: number) => { const r = track.current!.getBoundingClientRect(); return lo + clamp((x - r.left) / r.width, 0, 1) * span; };
  const drag = (set: (t: number) => void) => (ev: React.PointerEvent) => {
    const el = ev.currentTarget as HTMLElement; el.setPointerCapture(ev.pointerId);
    const move = (m: PointerEvent) => set(tOf(m.clientX));
    const up = () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); };
    el.addEventListener('pointermove', move); el.addEventListener('pointerup', up);
  };
  async function play(a: number, b: number) {
    let cur = src;
    if (!cur) {
      try { const r = await api(`/api/clips/${c.id}/preview?before=45&after=45`); cur = { url: r.url, off: r.offset }; setSrc(cur); } catch (x) { toast((x as Error).message, true); return; }
      await new Promise(r => setTimeout(r, 50));
    }
    const v = vid.current!; if (v.readyState < 1) await new Promise(r => v.addEventListener('loadedmetadata', r, { once: true }));
    v.currentTime = Math.max(0, a - cur.off); stopAt.current = b - cur.off; v.play().catch(() => {});
  }
  const d = (e - s) - (c.end - c.start);
  const changed = Math.abs(s - c.start) > 0.05 || Math.abs(e - c.end) > 0.05 || layout !== lay0 || caps !== c.captions || (deadAirFeature && air !== !!c.dead_air);
  const nb = (label: string, fn: () => void) => <Button size="sm" onClick={fn}>{label}</Button>;
  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-3 text-sm"><span className="flex-1 text-zinc-400">Drag the handles, nudge, or click a word to cut there. The faint outline is where the clip started.</span>
          <span className="num font-semibold text-white">{Math.round(e - s)} s{Math.abs(d) >= 0.5 ? ` (${d > 0 ? '+' : '−'}${Math.round(Math.abs(d))} s)` : ''}</span></div>
        <div ref={track} className="relative h-12 rounded-lg bg-ink-850">
          <div className="absolute top-1 bottom-1 rounded border border-dashed border-zinc-500/50" style={{ left: pct(clamp(c.start, lo, hi)), width: ((clamp(c.end, lo, hi) - clamp(c.start, lo, hi)) / span) * 100 + '%' }} />
          <div className="absolute top-0 bottom-0 rounded bg-brand-500/25 ring-1 ring-brand-500" style={{ left: pct(s), width: ((e - s) / span) * 100 + '%' }} />
          {[[s, setStart, 'Start of clip'], [e, setEnd, 'End of clip']].map(([t, set, label]) => (
            <div key={label as string} role="slider" tabIndex={0} aria-label={label as string} aria-valuenow={+(t as number).toFixed(1)} aria-valuetext={fmt(t as number, true)}
              onPointerDown={drag(set as (t: number) => void)} onKeyDown={ev => { const st = ev.shiftKey ? 5 : 0.5; if (ev.key === 'ArrowLeft') (set as (t: number) => void)((t as number) - st); if (ev.key === 'ArrowRight') (set as (t: number) => void)((t as number) + st); }}
              className="absolute top-[-4px] bottom-[-4px] w-3 -translate-x-1/2 cursor-ew-resize rounded bg-brand-500 focus:outline-2 focus:outline-white" style={{ left: pct(t as number) }} />
          ))}
        </div>
        <div className="num flex justify-between text-[11px] text-zinc-500"><span>{fmt(lo)}</span><span>in the source video</span><span>{fmt(hi)}</span></div>
        <div className="flex flex-wrap items-center gap-2"><span className="w-10 text-[13px] text-zinc-400">Start</span>{nb('−10s', () => setStart(s - 10))}{nb('−5s', () => setStart(s - 5))}{nb('+5s', () => setStart(s + 5))}
          <Input className="h-8 w-24" key={'s' + s} defaultValue={fmt(s, true)} onBlur={ev => { const v = parseTime(ev.target.value); if (!isNaN(v)) setStart(v); }} aria-label="Start time" /></div>
        <div className="flex flex-wrap items-center gap-2"><span className="w-10 text-[13px] text-zinc-400">End</span>{nb('−5s', () => setEnd(e - 5))}{nb('+5s', () => setEnd(e + 5))}{nb('+10s', () => setEnd(e + 10))}{nb('+20s', () => setEnd(e + 20))}
          <Input className="h-8 w-24" key={'e' + e} defaultValue={fmt(e, true)} onBlur={ev => { const v = parseTime(ev.target.value); if (!isNaN(v)) setEnd(v); }} aria-label="End time" /></div>
        <div className="max-h-44 overflow-y-auto rounded-lg bg-ink-850 p-3 text-[13.5px] leading-relaxed">
          {ctx.words.length ? ctx.words.map(([w, ws, we], k) => (
            <span key={k} onClick={() => (ws < (s + e) / 2 ? setStart(ws) : setEnd(we))} title="Click to cut here"
              className={`cursor-pointer rounded px-0.5 hover:bg-brand-500/30 ${ws >= s - 0.05 && we <= e + 0.1 ? 'text-white' : 'text-zinc-600'}`}>{w} </span>
          )) : <span className="text-zinc-500">No transcript around this clip.</span>}
        </div>
        {e >= hi - 0.05 && (hi < (ctx.analyzed[1] || 0) - 0.5 ? <Muted>Use “Show more of the video” to go further.</Muted> : <Muted>That is the end of the analysed part of the video.</Muted>)}
        <div className="flex flex-wrap items-center gap-4">
          <label className="flex items-center gap-2 text-[13px] text-zinc-300">Layout<Select className="h-8 w-40" value={layout} onChange={ev => setLayout(ev.target.value)} options={LAYOUTS} /></label>
          <Check checked={caps} onChange={setCaps}>Captions</Check>
          {deadAirFeature && <Check checked={air} onChange={setAir}>Remove dead air</Check>}
          {!wide && <Button size="sm" variant="quiet" onClick={() => setWide(true)}>Show more of the video</Button>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" busy={busy} disabled={!changed} onClick={async () => {
            setBusy(true);
            try { await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: s, end: e, layout, captions: caps, ...(deadAirFeature ? { dead_air: air } : {}) } }); toast('Re-rendering. It will be ready in a moment.'); onDone(); }
            catch (x) { toast((x as Error).message, true); } finally { setBusy(false); }
          }}>Apply and re-render</Button>
          <Button variant="quiet" onClick={() => { setS(c.start); setE(c.end); setLayout(lay0); setCaps(c.captions); setAir(!!c.dead_air); }}>Reset</Button>
        </div>
      </div>
      <div className="flex flex-col gap-2">
        <strong className="text-[13px] text-zinc-300">Original footage</strong>
        {src ? <video ref={vid} className="w-full rounded-lg bg-black" controls preload="metadata" playsInline src={src.url}
          onTimeUpdate={ev => { if (stopAt.current != null && ev.currentTarget.currentTime >= stopAt.current) { ev.currentTarget.pause(); stopAt.current = null; } }} />
          : <div className="grid aspect-video place-items-center rounded-lg bg-ink-850 text-[13px] text-zinc-500">Press play to fetch a short preview</div>}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => play(s, e)}><Play className="size-3" />Selection</Button>
          <Button size="sm" onClick={() => play(s, s + 5)}>First 5s</Button>
          <Button size="sm" onClick={() => play(Math.max(s, e - 5), e)}>Last 5s</Button>
        </div>
      </div>
    </div>
  );
}
