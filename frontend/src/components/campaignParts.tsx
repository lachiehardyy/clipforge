import { Clock, ExternalLink } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, heat, PLAT } from '../services/format';
import type { Campaign, Submission } from '../types';
import { Button, Card, Chip, Empty, Input, Loading, Muted, Select, Stat } from './ui';

type Match = { clip_id: number; title: string; score: number; duration: number; has_thumb: boolean; version: number;
  match: { score: number; items: { label: string; max: number; got: number; detail: string }[]; note: string } };
type Earn = { campaign_id: number; name: string; currency: string; submissions: number; approved: number; paid: number; recorded: number; estimated_unrecorded: number | null; views: number; budget: number | null };

const STATUS_TONE: Record<string, 'ok' | 'warn' | 'bad' | 'brand' | undefined> = { planned: undefined, posted: 'warn', submitted: 'brand', approved: 'ok', rejected: 'bad', paid: 'ok' };
const STATUS_LABEL: Record<string, string> = { planned: 'Planned', posted: 'Posted – submit now', submitted: 'Submitted', approved: 'Approved', rejected: 'Rejected', paid: 'Paid' };

export function Matches({ campaign }: { campaign: Campaign }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const M = useData(() => (open ? api<Match[]>(`/api/campaigns/${campaign.id}/matches?limit=8`) : Promise.resolve(null)), [open, campaign.id], false);
  if (!open) return <Button size="sm" onClick={() => setOpen(true)}>Find the clips that best fit this campaign</Button>;
  if (!M.data) return <Loading />;
  if (!M.data.length) return <Muted>No ready clips to compare yet.</Muted>;
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-[13px] font-semibold text-white">Best fits</h3>
      {M.data.map(m => (
        <details key={m.clip_id} className="rounded-xl border border-ink-700 bg-ink-850/60 p-3">
          <summary className="flex cursor-pointer list-none flex-wrap items-center gap-3">
            <span className="num w-12 text-lg font-bold" style={{ color: heat(m.match.score) }}>{m.match.score}</span>
            <a href={'#/clip/' + m.clip_id} className="min-w-0 flex-1 truncate text-[13.5px] text-zinc-100 hover:text-brand-300">{m.title}</a>
            <Chip>{Math.round(m.duration)}s</Chip>
            <Button size="sm" variant="quiet" onClick={async e => { e.preventDefault(); try { await api(`/api/campaigns/${campaign.id}/submissions`, { method: 'POST', body: { clip_id: m.clip_id } }); toast('Added to Submissions'); } catch (ex) { toast((ex as Error).message, true); } }}>Track for this campaign</Button>
          </summary>
          <ul className="mt-2 flex flex-col gap-1 text-[12.5px]">{m.match.items.map(i => <li key={i.label} className="flex gap-2"><span className="num w-12 text-zinc-300">{i.got}/{i.max}</span><span className="text-zinc-200">{i.label}</span><span className="text-zinc-500">{i.detail}</span></li>)}</ul>
          <Muted className="mt-1">{m.match.note}</Muted>
        </details>))}
    </div>
  );
}

function Countdown({ s }: { s: Submission }) {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => { const t = window.setInterval(() => setNow(Date.now() / 1000), 1000); return () => window.clearInterval(t); }, []);
  if (s.status !== 'posted' || !s.submit_by) return null;
  const left = s.submit_by - now;
  const m = Math.floor(Math.abs(left) / 60), sec = Math.floor(Math.abs(left) % 60);
  return <Chip tone={left < 0 ? 'bad' : left < 600 ? 'warn' : 'ok'}><Clock className="size-3" />{left < 0 ? `overdue by ${m}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')} left to submit`}</Chip>;
}

function SubRow({ s, onChange }: { s: Submission; onChange: () => void }) {
  const toast = useToast();
  const [url, setUrl] = useState(s.post_url || ''), [views, setViews] = useState(s.views == null ? '' : String(s.views)), [earn, setEarn] = useState(s.earnings == null ? '' : String(s.earnings));
  const patch = async (body: Record<string, unknown>) => { try { await api('/api/submissions/' + s.id, { method: 'PATCH', body }); onChange(); } catch (ex) { toast((ex as Error).message, true); } };
  return (
    <div className="flex flex-col gap-2 py-3">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <Chip tone={STATUS_TONE[s.status]}>{STATUS_LABEL[s.status] || s.status}</Chip><Countdown s={s} />
        {s.clip_id ? <a href={'#/clip/' + s.clip_id} className="min-w-0 flex-1 truncate text-zinc-100 hover:text-brand-300">{s.clip_title || 'Clip ' + s.clip_id}</a> : <span className="flex-1 text-zinc-400">No clip linked</span>}
        <span className="text-zinc-500">{s.campaign}</span>{s.platform && <Chip>{PLAT[s.platform]}</Chip>}
        {s.post_url && <a href={s.post_url} target="_blank" rel="noopener" className="text-brand-300"><ExternalLink className="size-3.5" /></a>}
        <span className="text-zinc-500">{ago(s.created)}</span>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {s.status === 'planned' && <><Select className="h-8 w-36" value={s.platform || ''} onChange={e => patch({ platform: e.target.value })} options={[['', 'Platform…'], ['tiktok', 'TikTok'], ['youtube', 'YouTube'], ['instagram', 'Instagram']]} />
          <Button size="sm" variant="primary" onClick={() => patch({ status: 'posted', post_url: url })}>I posted it: start the {`timer`}</Button></>}
        {['posted', 'submitted', 'approved', 'paid'].includes(s.status) && <Input className="h-8 min-w-[200px] flex-1" value={url} placeholder="Link to the post" onChange={e => setUrl(e.target.value)} onBlur={() => url !== (s.post_url || '') && patch({ post_url: url })} />}
        {s.status === 'posted' && <Button size="sm" variant="primary" onClick={() => patch({ status: 'submitted' })}>I submitted it on the campaign site</Button>}
        {s.status === 'submitted' && <><Button size="sm" onClick={() => patch({ status: 'approved' })}>Approved</Button><Button size="sm" variant="quiet" onClick={() => patch({ status: 'rejected' })}>Rejected</Button></>}
        {['submitted', 'approved', 'paid'].includes(s.status) && <>
          <Input className="h-8 w-28" type="number" min={0} value={views} placeholder="Views" onChange={e => setViews(e.target.value)} onBlur={() => patch({ views })} />
          <Input className="h-8 w-28" type="number" min={0} step={0.01} value={earn} placeholder="Earned" onChange={e => setEarn(e.target.value)} onBlur={() => patch({ earnings: earn })} />
          {s.estimated_earnings != null && s.earnings == null && <span className="text-[12px] text-zinc-500">≈ {s.estimated_earnings} estimated from views × CPM</span>}
          {s.status === 'approved' && <Button size="sm" onClick={() => patch({ status: 'paid' })}>Paid</Button>}</>}
        <span className="flex-1" />
        <Button size="sm" variant="quiet" onClick={async () => { if (!confirm('Stop tracking this submission?')) return; await api('/api/submissions/' + s.id, { method: 'DELETE' }); onChange(); }}>Remove</Button>
      </div>
    </div>
  );
}

export function Submissions({ campaigns }: { campaigns: Campaign[] }) {
  const [camp, setCamp] = useState('0');
  const S = useData(() => api<Submission[]>('/api/submissions' + (camp !== '0' ? '?campaign_id=' + camp : '')), [camp]);
  const E = useData(() => api<Earn[]>('/api/earnings'));
  const reload = () => { S.reload(); E.reload(); };
  const tot = (E.data || []).reduce((a, e) => ({ rec: a.rec + e.recorded, est: a.est + (e.estimated_unrecorded || 0), views: a.views + e.views, paid: a.paid + e.paid }), { rec: 0, est: 0, views: 0, paid: 0 });
  return (
    <div className="flex flex-col gap-4">
      <Muted>Track each clip you post for a campaign. When you mark it posted, a timer starts for the campaign’s submit window (30 minutes unless the campaign says otherwise) and ClipForge reminds you at 10 minutes left. ClipForge never submits for you: you submit on the campaign’s site and tick it off here.</Muted>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4"><Stat label="Earnings recorded" value={tot.rec.toFixed(2)} /><Stat label="Estimated, not yet recorded" value={tot.est ? '≈ ' + tot.est.toFixed(2) : '–'} sub="views × CPM" /><Stat label="Views recorded" value={tot.views.toLocaleString()} /><Stat label="Paid submissions" value={tot.paid} /></div>
      {E.data && E.data.length > 0 && <Card><table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-2 font-medium">Campaign</th><th className="text-right font-medium">Submissions</th><th className="text-right font-medium">Approved</th><th className="text-right font-medium">Views</th><th className="text-right font-medium">Recorded</th><th className="text-right font-medium">Budget</th></tr></thead>
        <tbody>{E.data.map(e => <tr key={e.campaign_id} className="border-t border-ink-700"><td className="py-2 text-zinc-200">{e.name}</td><td className="num text-right">{e.submissions}</td><td className="num text-right">{e.approved}</td><td className="num text-right">{e.views.toLocaleString()}</td><td className="num text-right">{e.currency} {e.recorded.toFixed(2)}</td><td className="num text-right text-zinc-400">{e.budget ? e.budget.toLocaleString() : '–'}</td></tr>)}</tbody></table></Card>}
      <div className="flex items-center gap-2"><Select className="w-64" value={camp} onChange={e => setCamp(e.target.value)} options={[['0', 'All campaigns'], ...campaigns.map(c => [String(c.id), c.name] as [string, string])]} /></div>
      <Card>{!S.data ? <Loading /> : !S.data.length ? <Empty>No submissions tracked yet. Open a campaign and use “Find the clips that best fit”, then “Track for this campaign”.</Empty>
        : <div className="flex flex-col divide-y divide-ink-700">{S.data.map(s => <SubRow key={s.id + ':' + s.status} s={s} onChange={reload} />)}</div>}</Card>
    </div>
  );
}
