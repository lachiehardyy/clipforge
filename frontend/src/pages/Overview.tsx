import { AlertTriangle, CheckCircle2, Clapperboard, Eye, Film, Flag, Loader2, Radio, Send, Trophy, Users, Wallet } from 'lucide-react';
import { Link } from 'react-router-dom';
import Importer from '../components/Importer';
import ProjectCard from '../components/ProjectCard';
import { Button, Card, Empty, PageHeader, Stat } from '../components/ui';
import { useData } from '../hooks/useData';
import { api } from '../services/api';
import { ago, heat } from '../services/format';
import type { Notification, Overview, Project } from '../types';

export default function OverviewPage() {
  const ov = useData(() => api<Overview>('/api/overview'));
  const projects = useData(() => api<Project[]>('/api/projects'));
  const notes = useData(() => api<Notification[]>('/api/notifications'));
  const o = ov.data;
  const unseen = (notes.data || []).filter(n => !n.seen);
  return (
    <>
      <PageHeader title="Overview" sub="What ClipForge is monitoring, making and waiting on. Numbers update live." />
      {o && (
        <div className="mb-8 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Stat icon={<Users className="size-4" />} label="Monitored creators" value={o.monitored} sub={`${o.creators} added`} />
          <Stat icon={<Radio className="size-4" />} label="Live now" value={o.live} tone={o.live ? 'var(--color-heat-3)' : undefined} />
          <Stat icon={<Film className="size-4" />} label="New videos (24 h)" value={o.new_videos} />
          <Stat icon={<Loader2 className="size-4" />} label="Processing" value={o.processing_projects + o.processing_clips} sub={`${o.processing_projects} videos · ${o.processing_clips} clips`} />
          <Stat icon={<Clapperboard className="size-4" />} label="Awaiting approval" value={o.awaiting_review} tone={o.awaiting_review ? 'var(--color-brand-400)' : undefined} />
          <Stat icon={<CheckCircle2 className="size-4" />} label="Finished clips" value={o.finished} />
          <Stat icon={<Trophy className="size-4" />} label="Top score today" value={o.top_score_today ?? '–'} tone={o.top_score_today != null ? heat(o.top_score_today) : undefined} sub="An estimate, not a promise of views" />
          <Stat icon={<Flag className="size-4" />} label="Active campaigns" value={o.active_campaigns} />
          <Stat icon={<Send className="size-4" />} label="Published clips" value={o.published} />
          <Stat icon={<Eye className="size-4" />} label="Recorded views" value={o.views != null ? o.views.toLocaleString() : '–'} sub={o.views == null ? 'Record them on a clip → Results' : 'from your recorded results'} />
          <Stat icon={<Wallet className="size-4" />} label="Recorded earnings" value={o.earnings != null ? o.earnings.toFixed(2) : '–'} sub={o.earnings == null ? 'None recorded' : undefined} />
          <Stat icon={<AlertTriangle className="size-4" />} label="Permissions expiring" value={o.expiring_permissions} tone={o.expiring_permissions ? 'var(--color-heat-1)' : undefined} sub="Within 7 days" />
        </div>
      )}
      {unseen.length > 0 && (
        <Card className="mb-8 border-brand-500/30">
          <div className="mb-3 flex items-center gap-3"><h2 className="flex-1 font-semibold text-white">Notifications</h2>
            <Button size="sm" variant="quiet" onClick={async () => { await api('/api/notifications/seen', { method: 'POST' }); notes.reload(); ov.reload(); }}>Mark all as seen</Button></div>
          <ul className="flex flex-col gap-2 text-sm">
            {unseen.slice(0, 8).map(n => <li key={n.id} className="flex gap-3"><span className="w-20 shrink-0 text-[12px] text-zinc-500">{ago(n.created)}</span>
              {n.link ? <a className="text-zinc-200 hover:text-brand-300" href={n.link}>{n.text}</a> : <span className="text-zinc-200">{n.text}</span>}</li>)}
          </ul>
        </Card>
      )}
      <h2 className="mb-3 text-lg font-semibold text-white">Import a video</h2>
      <div className="mb-10"><Importer compact /></div>
      <div className="mb-3 flex items-center"><h2 className="flex-1 text-lg font-semibold text-white">Recent videos</h2><Link to="/videos" className="text-[13px] text-brand-300 hover:underline">All detected videos</Link></div>
      {projects.data && projects.data.length === 0 && <Empty>Nothing processed yet. Import a video above, or add a creator to start monitoring.</Empty>}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">{(projects.data || []).slice(0, 8).map(p => <ProjectCard key={p.id} p={p} />)}</div>
    </>
  );
}
