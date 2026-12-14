import { useState } from 'react';
import { Card, Empty, Loading, Muted, PageHeader, Seg, Stat } from '../components/ui';
import { useData } from '../hooks/useData';
import { api } from '../services/api';
import { heat, PLAT } from '../services/format';

type A = { days: number; clips: number; approved: number; rejected: number; avg_score: number | null; avg_score_approved: number | null; avg_score_rejected: number | null;
  by_day: { day: string; clips: number; approved: number; rejected: number }[]; by_creator: { creator: string; clips: number; approved: number; rejected: number; avg_score: number | null }[];
  publishing: { platform: string; done: number; error: number; other: number; by_hand: number }[]; views_tracked: boolean };

export default function Analytics() {
  const [days, setDays] = useState(8);
  const { data: a } = useData(() => api<A>('/api/analytics?days=' + days), [days]);
  const P = useData(() => api<{ records: { id: number; clip_id: number; platform: string; views: number | null; judge_total: number | null; title: string | null }[]; totals: { views: number; likes: number; earnings: number } }>('/api/performance'));
  if (!a) return <Loading />;
  const maxDay = Math.max(1, ...a.by_day.map(d => d.clips));
  const rate = a.approved + a.rejected ? Math.round((a.approved / (a.approved + a.rejected)) * 100) : null;
  return (
    <>
      <PageHeader title="Performance Analytics" sub="Clips made, your decisions and publishing results. Views, watch time and earnings appear once they are recorded for published clips." right={<Seg value={days} onChange={setDays} options={[[8, '8 days'], [30, '30 days'], [90, '90 days']]} />} />
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Clips made" value={a.clips} /><Stat label="Approved" value={a.approved} /><Stat label="Rejected" value={a.rejected} />
        <Stat label="Approval rate" value={rate != null ? rate + '%' : '–'} /><Stat label="Average score" value={a.avg_score ?? '–'} tone={a.avg_score != null ? heat(a.avg_score) : undefined} sub={a.avg_score_approved != null ? `approved ${a.avg_score_approved} · rejected ${a.avg_score_rejected ?? '–'}` : undefined} />
      </div>
      {!a.clips ? <Empty>No clips in the last {days} days.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <h2 className="mb-4 font-semibold text-white">Clips per day</h2>
            <div className="flex h-44 items-end gap-1.5">{a.by_day.map(d => (
              <div key={d.day} className="flex flex-1 flex-col items-center gap-1" title={`${d.day}: ${d.clips} clips, ${d.approved} approved, ${d.rejected} rejected`}>
                <div className="flex w-full flex-1 flex-col justify-end"><div className="w-full rounded-t bg-brand-500/80" style={{ height: (d.clips / maxDay) * 100 + '%' }} /></div>
                <span className="num text-[10px] text-zinc-500">{d.day.slice(5)}</span></div>))}</div>
          </Card>
          <Card>
            <h2 className="mb-3 font-semibold text-white">By creator</h2>
            <table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-2 font-medium">Creator</th><th className="pb-2 text-right font-medium">Clips</th><th className="pb-2 text-right font-medium">Approved</th><th className="pb-2 text-right font-medium">Avg score</th></tr></thead>
              <tbody>{a.by_creator.map(r => <tr key={r.creator} className="border-t border-ink-700"><td className="py-2 text-zinc-200">{r.creator}</td><td className="num text-right">{r.clips}</td><td className="num text-right">{r.approved}</td><td className="num text-right" style={{ color: heat(r.avg_score) }}>{r.avg_score ?? '–'}</td></tr>)}</tbody></table>
          </Card>
          <Card>
            <h2 className="mb-3 font-semibold text-white">Publishing</h2>
            {a.publishing.length ? <table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-2 font-medium">Platform</th><th className="pb-2 text-right font-medium">Posted</th><th className="pb-2 text-right font-medium">By hand</th><th className="pb-2 text-right font-medium">Failed</th></tr></thead>
              <tbody>{a.publishing.map(r => <tr key={r.platform} className="border-t border-ink-700"><td className="py-2">{PLAT[r.platform] || r.platform}</td><td className="num text-right">{r.done}</td><td className="num text-right">{r.by_hand}</td><td className="num text-right">{r.error}</td></tr>)}</tbody></table> : <Muted>Nothing published in this period.</Muted>}
          </Card>
          <Card>
            <h2 className="mb-2 font-semibold text-white">Views and earnings (recorded)</h2>
            {!P.data ? <Loading /> : !P.data.records.length ? <Muted>Nothing recorded yet. Open a published clip → Results to record views, likes and earnings, or track campaign submissions in Campaign Manager.</Muted> : <>
              <div className="mb-3 grid grid-cols-3 gap-2"><Stat label="Views" value={P.data.totals.views.toLocaleString()} /><Stat label="Likes" value={P.data.totals.likes.toLocaleString()} /><Stat label="Earned" value={P.data.totals.earnings.toFixed(2)} /></div>
              <table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-2 font-medium">Clip</th><th className="font-medium">Where</th><th className="text-right font-medium">Judge</th><th className="text-right font-medium">Views</th></tr></thead>
                <tbody>{P.data.records.slice(0, 12).map(r => <tr key={r.id} className="border-t border-ink-700"><td className="max-w-[220px] truncate py-2"><a href={'#/clip/' + r.clip_id} className="text-zinc-200 hover:text-brand-300">{r.title || 'Clip ' + r.clip_id}</a></td><td>{PLAT[r.platform] || r.platform}</td>
                  <td className="num text-right" style={{ color: heat(r.judge_total ?? 0) }}>{r.judge_total ?? '–'}</td><td className="num text-right">{r.views?.toLocaleString() ?? '–'}</td></tr>)}</tbody></table></>}
          </Card>
        </div>
      )}
    </>
  );
}
