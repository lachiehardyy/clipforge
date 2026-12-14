import { Link } from 'react-router-dom';
import LiveClipping from '../components/LiveClipping';
import { creatorStatus, permissionChip, streamStatus } from '../components/creators';
import { Chip, Empty, Loading, PageHeader } from '../components/ui';
import { useData } from '../hooks/useData';
import { api } from '../services/api';
import { ago, lenText, PLAT, when } from '../services/format';
import type { Creator } from '../types';

const PLAT_COLOR: Record<string, string> = { kick: '#53fc18', twitch: '#9146ff', youtube: '#ff0033' };

export default function LiveCreators() {
  const { data, loading } = useData(() => api<Creator[]>('/api/creators'));
  if (loading && !data) return <Loading />;
  const cs = [...(data || [])].sort((a, b) => Number(b.last_status === 'live') - Number(a.last_status === 'live') || (b.last_check || 0) - (a.last_check || 0));
  return (
    <>
      <PageHeader title="Live Creators" sub="Live and offline status for everyone you monitor, their latest detected content and permission status. Status comes from each platform’s checks; it can only update while ClipForge is open." />
      <LiveClipping creators={cs} />
      {!cs.length && <Empty>No creators yet. <Link className="text-brand-300" to="/creators">Add one in Creator Management</Link>.</Empty>}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {cs.map(c => (
          <div key={c.id} className={`rounded-2xl border bg-ink-900/80 p-4 ${c.last_status === 'live' ? 'border-red-500/50 shadow-[0_0_30px_-12px] shadow-red-500/60' : 'border-ink-700'}`}>
            <div className="flex items-center gap-3">
              <div className="grid size-11 shrink-0 place-items-center rounded-full text-lg font-bold text-ink-950" style={{ background: PLAT_COLOR[c.platform] }} aria-hidden>
                {(c.name || c.handle).slice(0, 1).toUpperCase()}
              </div>
              <div className="min-w-0 flex-1">
                <div className="truncate font-semibold text-white">{c.name || c.handle}</div>
                <div className="text-[12px] text-zinc-500">{PLAT[c.platform]} · {c.handle}</div>
              </div>
              {creatorStatus(c)}
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5">{permissionChip(c)}{c.status === 'paused' && <Chip>Monitoring paused</Chip>}{c.link_import && <Chip tone="info">Link import on</Chip>}</div>
            <div className="mt-3 rounded-xl bg-ink-850 p-3 text-[13px]">
              <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-zinc-500">Latest detected</div>
              {c.latest ? (
                <>
                  <a href={c.latest.url} target="_blank" rel="noopener" className="line-clamp-2 font-medium text-zinc-100 hover:text-brand-300">{c.latest.title}</a>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-zinc-500">{[when(c.latest.started), lenText(c.latest.duration)].filter(Boolean).join(' · ')} {streamStatus(c.latest)}
                    {c.latest.project_id && <Link className="text-brand-300 hover:underline" to={'/p/' + c.latest.project_id}>Clips</Link>}</div>
                </>
              ) : <span className="text-zinc-500">Nothing detected yet</span>}
            </div>
            <div className="mt-3 text-[12px] text-zinc-500">Last scanned {ago(c.last_check)}{c.last_status === 'error' && c.last_error ? ` · ${c.last_error}` : ''}</div>
          </div>
        ))}
      </div>
    </>
  );
}
