import { ArrowLeft } from 'lucide-react';
import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import ClipTile from '../components/ClipTile';
import Pipeline from '../components/Pipeline';
import { projectChip } from '../components/ProjectCard';
import { Button, Card, Collapse, Empty, ErrorText, Loading, Muted, Progress, Textarea } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { durText, fmt, heat } from '../services/format';
import type { Project } from '../types';

export default function ProjectPage() {
  const id = Number(useParams().id);
  const nav = useNavigate();
  const toast = useToast();
  const { data: p, error, reload } = useData(() => api<Project>('/api/projects/' + id), [id]);
  const pipe = useData(() => api('/api/projects/' + id + '/pipeline'), [id]);
  const [brief, setBrief] = useState<string | null>(null);
  if (error) return <ErrorText>{error}</ErrorText>;
  if (!p) return <Loading />;
  const working = !['done', 'error'].includes(p.status);
  const t = p.timings;
  return (
    <>
      <Link to="/videos" className="mb-4 inline-flex items-center gap-1 text-[13px] text-zinc-400 hover:text-white"><ArrowLeft className="size-4" />Detected videos</Link>
      <div className="mb-6 flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2"><h1 className="break-words text-2xl font-semibold text-white">{p.title || 'Untitled'}</h1>{projectChip(p)}</div>
          <Muted className="mt-1">{[p.creator_name, p.duration ? fmt(p.duration) + ' source' : null, p.kind === 'url' ? p.source : 'Imported file'].filter(Boolean).join(' · ')}</Muted>
          {p.status === 'done' && t?.total ? <Muted className="mt-1">Finished in {durText(t.total)}{t.transcribe != null ? ` · transcription ${durText(t.transcribe)}` : ''}{t.render != null ? ` · rendering ${durText(t.render)}` : ''}</Muted> : null}
        </div>
        <Button size="sm" variant="danger" disabled={p.status === 'cancelling'} onClick={async () => {
          if (!confirm(working ? 'Cancel this and throw it away?' : 'Delete this video and its clips?')) return;
          try { await api('/api/projects/' + id, { method: 'DELETE' }); toast(working ? 'Cancelled' : 'Deleted'); nav('/videos'); } catch (ex) { toast((ex as Error).message, true); }
        }}>{working ? (p.status === 'cancelling' ? 'Cancelling…' : 'Cancel') : 'Delete'}</Button>
      </div>
      {working && <Card className="mb-6"><div className="mb-2 flex items-center gap-3"><strong className="flex-1 text-white">{p.message}</strong><span className="num text-zinc-400">{Math.round(p.progress * 100)}%</span></div><Progress value={p.progress} /><Muted className="mt-2">You can leave this page. It keeps working in the background.</Muted></Card>}
      {p.status === 'error' && <Card className="mb-6 border-red-500/40"><strong className="text-white">This video failed</strong><p className="mt-1 text-sm text-red-300">{p.error || 'Unknown error'}</p>
        <Button className="mt-3" variant="primary" onClick={async () => { try { await api(`/api/projects/${id}/retry`, { method: 'POST' }); reload(); } catch (ex) { toast((ex as Error).message, true); } }}>Try again</Button></Card>}
      <Pipeline st={pipe.data} onChange={() => { reload(); pipe.reload(); }} />
      {!working && (p.clips?.length || p.status === 'done') ? (
        <Card className="mb-6 py-3">
          <Collapse title="Find more clips in this video">
            <div className="flex flex-col gap-3">
              <Muted>Describe the moments you want (or don’t want). ClipForge looks through the same transcript again with no new download, and adds clips that don’t overlap the ones you have.</Muted>
              <Textarea rows={3} maxLength={1500} value={brief ?? String(p.opts?.brief || '')} onChange={e => setBrief(e.target.value)} placeholder='e.g. "more big reactions, anything where he loses money"' />
              <div><Button size="sm" variant="primary" onClick={async () => { try { await api(`/api/projects/${id}/refind`, { method: 'POST', body: { brief: (brief ?? '').trim() } }); toast('Looking again…'); reload(); } catch (ex) { toast((ex as Error).message, true); } }}>Find more clips like this</Button></div>
            </div>
          </Collapse>
        </Card>
      ) : null}
      {p.clips && p.clips.length > 0 && p.duration ? (
        <div className="mb-6">
          <div className="mb-2 flex text-[13px]"><span className="flex-1 font-semibold text-white">Where the best moments are</span><span className="text-zinc-500">hotter = higher score</span></div>
          <div className="relative h-10 rounded-lg bg-ink-850">{p.clips.map(c => <Link key={c.id} to={'/clip/' + c.id} title={`${c.title} · ${c.score}`} className="absolute top-2 bottom-2 rounded" style={{ left: (c.start / p.duration!) * 100 + '%', width: `max(6px, ${((c.end - c.start) / p.duration!) * 100}%)`, background: heat(c.score) }} />)}</div>
          <div className="num mt-1 flex justify-between text-[11px] text-zinc-500"><span>0:00</span><span>{fmt(p.duration / 2)}</span><span>{fmt(p.duration)}</span></div>
        </div>
      ) : null}
      {p.clips && p.clips.length > 0 ? <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">{p.clips.map(c => <ClipTile key={c.id + ':' + c.version + c.status} c={c} onChange={reload} />)}</div>
        : !working && <Empty>No clips cleared the quality bar in this video. Open the analysis above to make a rejected moment anyway.</Empty>}
    </>
  );
}
