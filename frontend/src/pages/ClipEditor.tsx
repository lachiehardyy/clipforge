import { ArrowLeft, Download, Send } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import ClipTile from '../components/ClipTile';
import { CaptionPanel, CardsPanel, ChecksList, FinishPanel, ResultsPanel, VersionsPanel } from '../components/clipPanels';
import DecisionBar from '../components/DecisionBar';
import JudgePanel, { QCChip, QCList } from '../components/JudgePanel';
import PublishModal from '../components/PublishModal';
import ScoreBreakdown, { hookLine } from '../components/ScoreBreakdown';
import TrimEditor from '../components/TrimEditor';
import { Button, Card, Chip, Empty, ErrorText, Input, LinkButton, Loading, Muted, PageHeader, ScoreRing, Tabs } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { fmt, LAYOUT_NAME, PLAT, verdict } from '../services/format';
import type { Caption, Clip, Publish } from '../types';
import { useClipQuery } from './Opportunities';

export function EditorPicker() {
  const q = useClipQuery({ sort: 'newest' });
  return (
    <>
      <PageHeader title="Clip Editor" sub="Pick a clip to trim, change the layout or crop, edit captions and text, change the watermark, compare with the original and publish." />
      {!q.clips ? <Loading /> : !q.clips.length ? <Empty>No clips yet.</Empty> : <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">{q.clips.map(c => <ClipTile key={c.id} c={c} showSource onChange={q.reload} />)}</div>}
      {q.clips && q.clips.length < q.total && <div className="mt-6 flex justify-center"><Button onClick={q.more}>Show more</Button></div>}
    </>
  );
}

type Tab = 'trim' | 'captions' | 'text' | 'finish' | 'checks' | 'versions' | 'results' | 'transcript';

export default function ClipEditor() {
  const id = Number(useParams().id);
  const toast = useToast();
  const { data: c, error, reload } = useData(() => api<Clip>('/api/clips/' + id), [id]);
  const pubs = useData(() => api<Publish[]>(`/api/clips/${id}/publishes`), [id]);
  const [tab, setTab] = useState<Tab>('trim');
  const [deadAir, setDeadAir] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [cap, setCap] = useState<Caption | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  const vid = useRef<HTMLVideoElement>(null);
  useEffect(() => { api('/api/features').then(f => setDeadAir(!!f.dead_air)).catch(() => {}); }, []);
  if (error) return <ErrorText>{error}</ErrorText>;
  if (!c) return <Loading />;
  const ready = c.status === 'ready' && !c.cleared;
  const p = c.project;
  async function bringBack() {
    try { await api(`/api/clips/${c!.id}/render`, { method: 'POST', body: { start: c!.start, end: c!.end, layout: c!.layout, captions: c!.captions } }); toast('Making the video again. It takes a minute or two.'); reload(); }
    catch (ex) { toast((ex as Error).message, true); }
  }
  return (
    <>
      <Link to={p ? '/p/' + p.id : '/editor'} className="mb-4 inline-flex items-center gap-1 text-[13px] text-zinc-400 hover:text-white"><ArrowLeft className="size-4" />{p?.title || 'Back'}</Link>
      <div className="grid gap-6 xl:grid-cols-[400px_1fr]">
        <div className="flex flex-col gap-4">
          <div className="relative overflow-hidden rounded-2xl border border-ink-700 bg-black">
            {ready ? <video ref={vid} key={c.version} className="aspect-[9/16] w-full object-contain" controls playsInline poster={c.has_thumb ? `/media/clipthumb/${c.id}?v=${c.version}` : undefined} src={`/media/clip/${c.id}?v=${c.version}`} />
              : c.cleared ? <div className="grid aspect-[9/16] place-items-center p-6 text-center text-sm text-zinc-300"><div className="flex flex-col items-center gap-3"><span>This clip’s video was removed to save space ({c.cleared_why === 'posted' || c.cleared_why === 'auto_posted' ? 'it has been posted' : c.cleared_why === 'let_go' ? 'the AI decided it wasn’t good enough to post' : 'you rejected it'}). Its details are all still here.</span><Button variant="primary" onClick={bringBack}>Make the video again</Button></div></div>
              : <div className="grid aspect-[9/16] place-items-center p-6 text-center text-sm text-zinc-400">{c.status === 'error' ? <span className="text-red-300">Render failed: {c.error}</span> : c.status === 'rendering' ? 'Rendering… this page updates by itself.' : 'Waiting in line to render…'}</div>}
          </div>
          {ready && <div className="flex flex-wrap gap-2">
            <Button variant="primary" className="flex-1" onClick={() => setPublishing(true)}><Send className="size-4" />Publish</Button>
            <LinkButton className="flex-1" href={`/media/clip/${c.id}?dl=1`}><Download className="size-4" />Export MP4</LinkButton>
          </div>}
          {ready && <Card className="p-4"><DecisionBar key={c.id + ':' + c.decision} c={c} onChange={reload} /></Card>}
          {pubs.data && pubs.data.length > 0 && <Card className="p-4"><h3 className="mb-2 text-[13px] font-semibold text-white">Publishing history</h3>
            {pubs.data.slice(0, 6).map(x => <div key={x.id} className="flex items-center gap-2 py-1 text-[12.5px]"><Chip tone={x.status === 'done' ? 'ok' : x.status === 'error' ? 'bad' : 'warn'}>{PLAT[x.platform] || x.platform}</Chip><span className="flex-1 truncate text-zinc-400">{x.message}</span>{x.url && <a className="text-brand-300" href={x.url} target="_blank" rel="noopener">Open</a>}</div>)}</Card>}
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <div className="flex items-start gap-4">
              <div className="min-w-0 flex-1">
                <Input className="h-11 border-transparent bg-transparent px-0 text-xl font-semibold text-white hover:border-ink-600 focus:px-3" value={title ?? c.title ?? ''} maxLength={200} aria-label="Clip title"
                  onChange={e => setTitle(e.target.value)} onBlur={() => title != null && api(`/api/clips/${c.id}`, { method: 'PATCH', body: { title } }).then(() => toast('Title saved')).catch(ex => toast(ex.message, true))} />
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Chip>{fmt(c.start)}–{fmt(c.end)} in source</Chip><Chip>{Math.round(c.jumpcut ? c.jumpcut.length : c.duration)}s</Chip>
                  {c.w && <Chip tone={c.w === 1080 && c.h === 1920 ? 'ok' : 'bad'}>{c.w}×{c.h}{c.w === 1080 && c.h === 1920 ? ' · 9:16' : ''}</Chip>}
                  {c.used && <Chip>{c.layout === 'auto' ? 'Auto → ' : ''}{LAYOUT_NAME[c.used] || c.used}</Chip>}
                  {c.jumpcut && <Chip>{c.jumpcut.cuts} jump cut{c.jumpcut.cuts === 1 ? '' : 's'} · {(+c.jumpcut.removed).toFixed(1)}s removed</Chip>}
                  {c.qa === 'pass' && <Chip tone="ok">Meets campaign rules</Chip>}{c.qa === 'fail' && <Chip tone="bad">Needs fixes</Chip>}
                  <QCChip qc={c.qc} />
                </div>
              </div>
              <div className="text-center"><ScoreRing score={c.score} /><div className="mt-1 text-[11px] text-zinc-500">{verdict(c.score)}</div></div>
            </div>
            {c.judge ? <div className="mt-4 grid gap-6 lg:grid-cols-[1.3fr_1fr]"><JudgePanel c={c} />
              <div className="flex flex-col gap-3"><h3 className="text-[13px] font-semibold text-white">How the clip finder rated it{c.judge.finder_score != null && <span className="num ml-2 text-zinc-400">{Math.round(c.judge.finder_score)}/100</span>}</h3><ScoreBreakdown c={c} />
                {c.reasons.length > 0 && <div className="flex flex-wrap content-start gap-1.5">{c.reasons.map((r, k) => <Chip key={k} tone={r.startsWith('⚠') ? 'warn' : undefined}>{r}</Chip>)}</div>}</div></div> : <>
            <p className="mt-4 text-sm text-zinc-200"><span className="text-zinc-500">Opening hook: </span>“{hookLine(c)}”</p>
            <div className="mt-4 grid gap-6 md:grid-cols-2"><ScoreBreakdown c={c} />
              {c.reasons.length > 0 && <div className="flex flex-wrap content-start gap-1.5">{c.reasons.map((r, k) => <Chip key={k} tone={r.startsWith('⚠') ? 'warn' : undefined}>{r}</Chip>)}</div>}</div>
            <Muted className="mt-3">Scores are an estimate of clip strength from the transcript, audio and picture. They are not a guarantee of views.</Muted></>}
          </Card>
          <Card>
            <Tabs value={tab} onChange={setTab} items={[['trim', 'Trim & layout'], ['captions', 'Caption & hashtags'], ['text', 'Text on screen'], ['finish', 'Caption style & watermark'], ['checks', `Checks${c.qa === 'fail' || c.qc?.ok === false ? ' ⚠' : ''}`], ['versions', 'Versions'], ['results', 'Results'], ['transcript', 'Transcript']]} />
            {!ready && tab !== 'transcript' && tab !== 'captions' ? <Muted>Available once the clip has finished rendering.</Muted> : (
              <>
                {tab === 'trim' && <TrimEditor key={c.version} c={c} deadAirFeature={deadAir} onDone={reload} />}
                {tab === 'captions' && (c.cap ? <CaptionPanel c={c} onCap={setCap} /> : <Muted>No caption has been written for this clip yet.</Muted>)}
                {tab === 'text' && <CardsPanel key={c.version} c={c} getTime={() => vid.current?.currentTime || 0.5} onDone={reload} />}
                {tab === 'finish' && <FinishPanel key={c.version} c={c} onDone={reload} />}
                {tab === 'checks' && <div className="flex flex-col gap-5"><div><h3 className="mb-2 text-[13px] font-semibold text-white">Quality check (the finished file)</h3><QCList qc={c.qc} /></div>
                  <div><h3 className="mb-2 text-[13px] font-semibold text-white">Campaign rules</h3><ChecksList c={c} /></div></div>}
                {tab === 'versions' && <VersionsPanel c={c} onDone={reload} />}
                {tab === 'results' && <ResultsPanel c={c} />}
                {tab === 'transcript' && <p className="whitespace-pre-line text-[14px] leading-relaxed text-zinc-300">{c.transcript}</p>}
              </>
            )}
          </Card>
        </div>
      </div>
      {publishing && <PublishModal clip={c} cap={cap || c.cap} onClose={() => { setPublishing(false); pubs.reload(); }} />}
    </>
  );
}
