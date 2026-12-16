import { Check as CheckIcon, Pause, Play, RotateCcw, Scissors } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { fmt } from '../services/format';
import type { Clip } from '../types';
import { Button, Muted } from './ui';

type Ctx = { window: [number, number]; words: [string, number, number][]; analyzed: [number, number]; stream?: boolean; min_len?: number };
type Src = { url: string; offset: number; window?: [number, number] };
const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), b);
const sec = (v: number) => Math.abs(v) < 0.05 ? 'same' : (v > 0 ? '+' : '−') + Math.abs(v).toFixed(1) + ' s';

/** Trim a clip in the Review Queue against the footage around it. Nothing is rendered while you trim: the wide preview
 *  just plays from wherever the start and end are. The clip is rendered once, when you approve (or save) the new cut. */
export default function QuickTrim({ c, onDone, learned }: { c: Clip; onDone: () => void; learned?: string }) {
  const toast = useToast();
  const [ctx, setCtx] = useState<Ctx | null>(null), [src, setSrc] = useState<Src | null>(null), [err, setErr] = useState('');
  const [s, setS] = useState(c.start), [e, setE] = useState(c.end);
  const [t, setT] = useState(c.start), [playing, setPlaying] = useState(false), [busy, setBusy] = useState<'' | 'approve' | 'save'>('');
  const vid = useRef<HTMLVideoElement>(null), track = useRef<HTMLDivElement>(null), stopAt = useRef<number | null>(null);
  const words = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let live = true;
    setCtx(null); setSrc(null); setErr('');
    api<Ctx>(`/api/clips/${c.id}/context?before=45&after=45`).then(d => live && setCtx(d)).catch(x => live && setErr(x.message));
    api<Src>(`/api/clips/${c.id}/preview?before=45&after=45`).then(d => live && setSrc(d)).catch(x => live && setErr(x.message));
    return () => { live = false; };
  }, [c.id, c.version]);

  const off = src?.offset || 0;
  const lo = ctx ? Math.max(ctx.window[0], src?.window ? src.window[0] : -Infinity) : c.start - 45;
  const hi = ctx ? Math.min(ctx.window[1], src?.window ? src.window[1] : Infinity) : c.end + 45;
  const span = Math.max(hi - lo, 1), pct = (x: number) => ((clamp(x, lo, hi) - lo) / span) * 100 + '%';
  const minLen = Math.max(5, ctx?.min_len || 20);
  const setStart = (x: number) => setS(clamp(x, lo, e - 5));
  const setEnd = (x: number) => setE(clamp(x, s + 5, hi));

  function seek(x: number) { const v = vid.current; if (v) { v.currentTime = Math.max(0, x - off); setT(x); } }
  function play(a: number, b: number) {
    const v = vid.current; if (!v) return;
    v.currentTime = Math.max(0, a - off); stopAt.current = b; v.play().catch(() => {});
  }
  function toggle() { const v = vid.current; if (!v) return; if (v.paused) play(t >= e - 0.2 || t < s ? s : t, e); else v.pause(); }

  useEffect(() => {
    const k = (ev: KeyboardEvent) => {
      if ((ev.target as HTMLElement).closest('input,textarea,select,button')) return;
      if (ev.key === ' ') { ev.preventDefault(); toggle(); }
      if (ev.key === 'i' || ev.key === '[') setStart(t);
      if (ev.key === 'o' || ev.key === ']') setEnd(t);
    };
    document.addEventListener('keydown', k); return () => document.removeEventListener('keydown', k);
  });

  const tOf = (x: number) => { const r = track.current!.getBoundingClientRect(); return lo + clamp((x - r.left) / r.width, 0, 1) * span; };
  const drag = (which: 'start' | 'end') => (ev: React.PointerEvent) => {
    ev.stopPropagation();
    const el = ev.currentTarget as HTMLElement; el.setPointerCapture(ev.pointerId);
    vid.current?.pause();
    let last = which === 'start' ? s : e;
    const move = (m: PointerEvent) => { last = tOf(m.clientX); if (which === 'start') setStart(last); else setEnd(last); seek(last); };
    const up = () => {
      el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up);
      if (which === 'start') play(clamp(last, lo, e - 5), Math.min(clamp(last, lo, e - 5) + 4, e)); else { const b = clamp(last, s + 5, hi); play(Math.max(s, b - 4), b); }
    };
    el.addEventListener('pointermove', move); el.addEventListener('pointerup', up);
  };

  const len = e - s, changed = Math.abs(s - c.start) > 0.05 || Math.abs(e - c.end) > 0.05, short = len < minLen - 0.3;
  async function commit(approve: boolean) {
    setBusy(approve ? 'approve' : 'save');
    try {
      if (changed) await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: s, end: e, layout: c.layout, captions: c.captions } });
      if (approve) await api(`/api/clips/${c.id}/decision`, { method: 'POST', body: { verdict: 'approved' } });
      toast(approve ? (changed ? 'Approved with your cut. It renders once now, and ClipForge learns from the trim.' : 'Approved.')
        : 'Saved your cut. It renders once now and comes back to the queue in a moment.');
      onDone();
    } catch (x) { toast((x as Error).message, true); } finally { setBusy(''); }
  }

  if (err) return <p className="text-sm text-red-300">{err}</p>;
  const inSel = (ws: number, we: number) => ws >= s - 0.05 && we <= e + 0.1;
  return (
    <div className="flex flex-col gap-3">
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <div className="flex flex-col gap-2">
          {src ? <video ref={vid} key={src.url} src={src.url} preload="auto" playsInline className="aspect-video w-full rounded-xl bg-black"
            onLoadedMetadata={() => seek(s)} onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
            onTimeUpdate={ev => { const x = ev.currentTarget.currentTime + off; setT(x); if (stopAt.current != null && x >= stopAt.current) { ev.currentTarget.pause(); stopAt.current = null; } }}
            onClick={toggle} />
            : <div className="grid aspect-video place-items-center rounded-xl bg-ink-850 px-6 text-center text-[13px] text-zinc-400">Getting the footage around this clip (about 90 seconds, small). Next time it is ready instantly.</div>}
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="primary" disabled={!src} onClick={() => play(s, e)}><Play className="size-3.5" />Play my cut</Button>
            <Button size="sm" disabled={!src} onClick={toggle}>{playing ? <><Pause className="size-3.5" />Pause</> : <><Play className="size-3.5" />Play from here</>}</Button>
            <Button size="sm" disabled={!src} onClick={() => play(Math.max(lo, s - 8), s + 3)}>Lead-in</Button>
            <Button size="sm" disabled={!src} onClick={() => play(Math.max(s, e - 5), Math.min(hi, e + 8))}>Ending + after</Button>
            <span className="num ml-auto text-[12.5px] text-zinc-400">{fmt(t, true)}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={!src || t >= e - 5} onClick={() => setStart(t)}><Scissors className="size-3.5" />Start here <kbd className="ml-1 text-[10px] text-zinc-500">I</kbd></Button>
            <Button size="sm" disabled={!src || t <= s + 5} onClick={() => setEnd(t)}><Scissors className="size-3.5" />End here <kbd className="ml-1 text-[10px] text-zinc-500">O</kbd></Button>
            <Button size="sm" variant="quiet" disabled={!changed} onClick={() => { setS(c.start); setE(c.end); seek(c.start); }}><RotateCcw className="size-3.5" />ClipForge's cut</Button>
          </div>
        </div>
        <div className="flex min-h-0 flex-col gap-2">
          <div className="flex items-baseline justify-between text-[13px]"><strong className="text-zinc-200">What's said</strong><span className="text-zinc-500">click a word to play from it</span></div>
          <div ref={words} className="max-h-[300px] min-h-[160px] overflow-y-auto rounded-lg bg-ink-850 p-3 text-[13.5px] leading-relaxed">
            {!ctx ? <span className="text-zinc-500">Loading the words…</span> : ctx.words.length ? ctx.words.filter(([, ws]) => ws >= lo - 0.5 && ws <= hi).map(([w, ws, we], k) => (
              <span key={k} onClick={() => play(ws, e > ws ? e : hi)} title={fmt(ws, true)}
                className={'cursor-pointer rounded px-0.5 hover:bg-brand-500/30 ' + (t >= ws && t < we + 0.15 && src ? 'bg-brand-500/40 text-white ' : '') + (inSel(ws, we) ? 'text-white' : 'text-zinc-600')}>{w} </span>
            )) : <span className="text-zinc-500">No transcript around this clip.</span>}
          </div>
        </div>
      </div>
      <div>
        <div ref={track} className="relative h-14 cursor-pointer rounded-lg bg-ink-850" onPointerDown={ev => { if (src) seek(tOf(ev.clientX)); }}>
          {ctx?.words.map(([, ws, we], k) => <div key={k} className="absolute top-[38%] h-[24%] bg-zinc-600/50" style={{ left: pct(ws), width: Math.max(0.15, ((we - ws) / span) * 100) + '%' }} />)}
          <div className="absolute top-1 bottom-1 rounded border border-dashed border-zinc-400/60" title="ClipForge's cut" style={{ left: pct(c.start), width: ((clamp(c.end, lo, hi) - clamp(c.start, lo, hi)) / span) * 100 + '%' }} />
          <div className={'absolute top-0 bottom-0 rounded ring-1 ' + (short ? 'bg-amber-500/20 ring-amber-400' : 'bg-brand-500/25 ring-brand-500')} style={{ left: pct(s), width: (len / span) * 100 + '%' }} />
          {src && <div className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-white" style={{ left: pct(t) }} />}
          {(['start', 'end'] as const).map(which => {
            const v = which === 'start' ? s : e, set = which === 'start' ? setStart : setEnd;
            return <div key={which} role="slider" tabIndex={0} aria-label={which === 'start' ? 'Start of clip' : 'End of clip'} aria-valuenow={+v.toFixed(1)} aria-valuetext={fmt(v, true)}
              onPointerDown={drag(which)} onKeyDown={ev => { const st = ev.shiftKey ? 2 : 0.5; if (ev.key === 'ArrowLeft') { ev.preventDefault(); ev.stopPropagation(); set(v - st); } if (ev.key === 'ArrowRight') { ev.preventDefault(); ev.stopPropagation(); set(v + st); } }}
              className="absolute top-[-5px] bottom-[-5px] w-3.5 -translate-x-1/2 cursor-ew-resize rounded bg-brand-500 shadow focus:outline-2 focus:outline-white" style={{ left: pct(v) }} />;
          })}
        </div>
        <div className="num mt-1 flex justify-between text-[11px] text-zinc-500"><span>{fmt(lo)}</span><span>drag the handles · dashed box = ClipForge's cut · space plays</span><span>{fmt(hi)}</span></div>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="text-[13.5px]">
          <span className={'num font-semibold ' + (short ? 'text-amber-300' : 'text-white')}>{len.toFixed(1)} s</span>
          {changed && <span className="text-zinc-400"> · start {sec(s - c.start)}, end {sec(e - c.end)}</span>}
          {short && <span className="text-amber-300"> · clips must be at least {Math.round(minLen)} s</span>}
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" variant="quiet" busy={busy === 'save'} disabled={!changed || short || !!busy} onClick={() => commit(false)}>Save cut, decide later</Button>
          <Button variant="primary" busy={busy === 'approve'} disabled={short || !!busy} onClick={() => commit(true)}><CheckIcon className="size-4" />{changed ? 'Approve with this cut' : 'Approve'}</Button>
        </div>
      </div>
      {learned && <Muted>{learned}</Muted>}
    </div>
  );
}
