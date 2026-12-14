import { ChevronLeft, ChevronRight, Download, Pencil } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import DecisionBar from '../components/DecisionBar';
import JudgePanel, { QCChip } from '../components/JudgePanel';
import ScoreBreakdown, { hookLine } from '../components/ScoreBreakdown';
import { Button, Card, Chip, Empty, LinkButton, Loading, Muted, PageHeader, ScoreRing } from '../components/ui';
import { fmt, LAYOUT_NAME, verdict } from '../services/format';
import { useClipQuery } from './Opportunities';

export default function Review() {
  const q = useClipQuery({ status: 'pending', sort: 'score' });
  const [i, setI] = useState(0);
  const clips = q.clips || [];
  const c = clips[Math.min(i, clips.length - 1)];
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,textarea,select')) return;
      if (e.key === 'ArrowRight' || e.key === 'j') setI(x => Math.min(x + 1, clips.length - 1));
      if (e.key === 'ArrowLeft' || e.key === 'k') setI(x => Math.max(x - 1, 0));
    };
    document.addEventListener('keydown', k); return () => document.removeEventListener('keydown', k);
  }, [clips.length]);
  return (
    <>
      <PageHeader title="Review Queue" sub="Clips waiting for your decision, best first. Every approve and reject (with its reason) teaches ClipForge what you like." right={q.clips && <Chip tone="brand">{q.total} waiting</Chip>} />
      {!q.clips ? <Loading /> : !c ? <Empty>Nothing waiting for review. New clips appear here as soon as they pass quality control.</Empty> : (
        <div className="grid gap-6 lg:grid-cols-[minmax(0,420px)_1fr]">
          <div className="flex flex-col gap-3">
            <video key={c.id + ':' + c.version} className="aspect-[9/16] w-full rounded-2xl border border-ink-700 bg-black object-contain" controls autoPlay playsInline poster={c.has_thumb ? `/media/clipthumb/${c.id}?v=${c.version}` : undefined} src={`/media/clip/${c.id}?v=${c.version}`} />
            <div className="flex items-center gap-2">
              <Button size="sm" variant="quiet" disabled={i === 0} onClick={() => setI(i - 1)}><ChevronLeft className="size-4" />Previous</Button>
              <span className="num flex-1 text-center text-[13px] text-zinc-400">{Math.min(i, clips.length - 1) + 1} of {q.total}</span>
              <Button size="sm" variant="quiet" disabled={i >= clips.length - 1} onClick={() => { if (i >= clips.length - 2 && clips.length < q.total) q.more(); setI(i + 1); }}>Next<ChevronRight className="size-4" /></Button>
            </div>
          </div>
          <div className="flex flex-col gap-4">
            <Card>
              <div className="flex items-start gap-4">
                <div className="min-w-0 flex-1">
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
            <Card><DecisionBar key={c.id} c={c} onChange={() => { setTimeout(q.reload, 300); }} />
              <div className="mt-3 flex flex-wrap gap-2"><LinkButton size="sm" href={'#/clip/' + c.id}><Pencil className="size-3.5" />Edit, re-render or publish</LinkButton><LinkButton size="sm" variant="quiet" href={`/media/clip/${c.id}?dl=1`}><Download className="size-3.5" />Export MP4</LinkButton></div>
              <Muted className="mt-3">Keys: ← → to move between clips.</Muted></Card>
            <Card><h3 className="mb-2 font-semibold text-white">Transcript</h3><p className="whitespace-pre-line text-[13.5px] leading-relaxed text-zinc-300">{c.transcript}</p>
              <Link to={'/clip/' + c.id} className="mt-2 inline-block text-[13px] text-brand-300 hover:underline">Edit captions and compare with the original</Link></Card>
          </div>
        </div>
      )}
    </>
  );
}
