import { RefreshCw, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Bar, Button, Card, Chip, Field, Input, Loading, Muted, PageHeader, Progress, Select } from '../components/ui';
import { when } from '../services/format';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';

type Trend = { id: number; term: string; category: string; source: string; evidence: string; region: string | null; added: number; expires: number | null; state: string };
type Version = { id: number; name: string; weights: Record<string, number>; trained_on: number; metrics: { auc_learned?: number; auc_spec?: number; held_out?: number }; active: boolean; created: number };
type Intel = { humour: { key: string; label: string; about: string; clips: number; approved: number; rejected: number }[]; weights: Record<string, number>; version: string; spec_weights: Record<string, number>;
  outcomes: number; needed: number; auto_train: boolean; versions: Version[]; compare: { version: string; clips: number; approved: number; rejected: number; with_views: number; rank_corr: number | null }[] };
const SRC: Record<string, string> = { google_trends: 'Google Trends', manual: 'Added by you' };
const W = ['hook', 'engagement', 'viral', 'trend'];

function Trends() {
  const toast = useToast();
  const T = useData(() => api<Trend[]>('/api/trends'));
  const [term, setTerm] = useState(''), [cat, setCat] = useState('slang'), [days, setDays] = useState('30'), [busy, setBusy] = useState(false);
  const rows = T.data || [];
  const live = rows.filter(r => r.state === 'active');
  return (
    <Card className="flex flex-col gap-3 lg:col-span-2">
      <div className="flex flex-wrap items-center gap-2"><h2 className="flex-1 font-semibold text-white">Trends the scoring uses</h2><Chip tone="brand">{live.length} active</Chip>
        <Button size="sm" variant="quiet" busy={busy} onClick={async () => { setBusy(true); try { const r = await api('/api/trends/refresh', { method: 'POST' }); toast(r.message); T.reload(); } catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); } }}><RefreshCw className="size-3.5" />Fetch today’s Google Trends</Button></div>
      <Muted>Every trend has a source and an expiry date, and stops counting once it expires. Google Trends searches expire after 2 days. Add slang, topics, formats or sounds you have seen trending yourself.</Muted>
      <form className="flex flex-wrap items-end gap-2" onSubmit={async e => { e.preventDefault(); try { await api('/api/trends', { method: 'POST', body: { term, category: cat, days: +days } }); setTerm(''); T.reload(); } catch (ex) { toast((ex as Error).message, true); } }}>
        <Field label="Trend" className="min-w-[200px] flex-1"><Input value={term} onChange={e => setTerm(e.target.value)} placeholder="e.g. aura farming" /></Field>
        <Field label="Kind"><Select className="w-36" value={cat} onChange={e => setCat(e.target.value)} options={[['slang', 'Slang'], ['topic', 'Topic'], ['humour', 'Humour'], ['format', 'Format'], ['sound', 'Sound'], ['creator', 'Creator']]} /></Field>
        <Field label="Counts for"><Select className="w-32" value={days} onChange={e => setDays(e.target.value)} options={[['7', '7 days'], ['14', '14 days'], ['30', '30 days'], ['90', '90 days']]} /></Field>
        <Button type="submit" variant="primary">Add</Button>
      </form>
      {!T.data ? <Loading /> : !rows.length ? <Muted>No dated trends yet.</Muted> : (
        <div className="max-h-80 overflow-auto"><table className="w-full text-[13px]"><thead className="sticky top-0 bg-ink-900 text-left text-zinc-500"><tr><th className="py-1.5 font-medium">Trend</th><th className="font-medium">Kind</th><th className="font-medium">Source</th><th className="font-medium">Counts until</th><th /></tr></thead>
          <tbody>{rows.map(r => <tr key={r.id} className={`border-t border-ink-700 ${r.state !== 'active' ? 'opacity-50' : ''}`} title={r.evidence}>
            <td className="py-1.5 text-zinc-100">{r.term}</td><td><Chip>{r.category}</Chip></td><td className="text-zinc-400">{SRC[r.source] || r.source}</td>
            <td className="text-zinc-400">{r.state === 'expired' ? 'Expired' : r.state === 'off' ? 'Switched off' : r.expires ? when(r.expires) : 'No expiry'}</td>
            <td className="text-right"><button type="button" aria-label="Delete trend" className="p-1 text-zinc-500 hover:text-red-300" onClick={async () => { await api('/api/trends/' + r.id, { method: 'DELETE' }); T.reload(); }}><Trash2 className="size-3.5" /></button></td></tr>)}</tbody></table></div>)}
    </Card>
  );
}

function Ranker() {
  const toast = useToast();
  const I = useData(() => api<Intel>('/api/intel'));
  const [busy, setBusy] = useState(false);
  if (!I.data) return <Card><Loading /></Card>;
  const d = I.data;
  return (
    <>
      <Card className="flex flex-col gap-3">
        <h2 className="font-semibold text-white">Learned ranker</h2>
        <Muted>The Viral Judge starts with fixed weights (hook 40%, engagement 25%, viral 20%, trend 15%). After {d.needed} approve or reject decisions, ClipForge can learn your own weights. A learned version is only switched on if it ranks your past decisions better than the standard weights.</Muted>
        <Progress value={Math.min(1, d.outcomes / d.needed)} />
        <div className="text-[13px] text-zinc-300">{d.outcomes} of {d.needed} decisions{d.outcomes >= d.needed ? ' · enough to train' : ''}</div>
        <div className="flex flex-col gap-1.5">{W.map(k => <Bar key={k} label={k[0].toUpperCase() + k.slice(1)} value={Math.round((d.weights[k] || 0) * 100)} right={`${Math.round((d.weights[k] || 0) * 100)}%`} />)}</div>
        <div className="text-[12.5px] text-zinc-400">In use now: <strong className="text-zinc-200">{d.version === 'judge-1' ? 'standard weights' : d.version}</strong></div>
        <div className="flex flex-wrap gap-2"><Button size="sm" variant="primary" busy={busy} disabled={d.outcomes < d.needed} onClick={async () => { setBusy(true); try { const r = await api('/api/intel/train', { method: 'POST' }); toast(r.message, !r.trained); I.reload(); } finally { setBusy(false); } }}>Train now</Button>
          {d.version !== 'judge-1' && <Button size="sm" variant="quiet" onClick={async () => { await api('/api/score_versions/0/activate', { method: 'POST' }); I.reload(); }}>Go back to standard weights</Button>}</div>
      </Card>
      <Card className="flex flex-col gap-3">
        <h2 className="font-semibold text-white">Scoring versions</h2>
        {!d.versions.length ? <Muted>No learned versions yet. Every version is kept, so you can compare and switch.</Muted> : <table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-1.5 font-medium">Version</th><th className="font-medium">Learned from</th><th className="font-medium" title="How often it ranked an approved clip above a rejected one, on decisions it didn't learn from">Ranking accuracy</th><th /></tr></thead>
          <tbody>{d.versions.map(v => <tr key={v.id} className="border-t border-ink-700"><td className="py-1.5 text-zinc-100">{v.name}{v.active && <Chip tone="ok" className="ml-2">in use</Chip>}</td><td className="num text-zinc-400">{v.trained_on}</td>
            <td className="num text-zinc-300">{v.metrics.auc_learned != null ? `${Math.round(v.metrics.auc_learned * 100)}% vs ${Math.round((v.metrics.auc_spec || 0) * 100)}% standard` : '–'}</td>
            <td className="text-right">{!v.active && <Button size="sm" variant="quiet" onClick={async () => { await api(`/api/score_versions/${v.id}/activate`, { method: 'POST' }); I.reload(); }}>Use</Button>}</td></tr>)}</tbody></table>}
        <h3 className="mt-2 text-[13px] font-semibold text-white">How each version’s verdicts turned out</h3>
        {!d.compare.length ? <Muted>No judged clips yet.</Muted> : <table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-1.5 font-medium">Version</th><th className="font-medium">Clips</th><th className="font-medium">Approved / rejected</th><th className="font-medium" title="Rank correlation between the judge score and recorded views (needs 5 clips with views)">Score vs views</th></tr></thead>
          <tbody>{d.compare.map(c => <tr key={c.version} className="border-t border-ink-700"><td className="py-1.5 text-zinc-100">{c.version === 'judge-1' ? 'standard' : c.version}</td><td className="num">{c.clips}</td><td className="num">{c.approved} / {c.rejected}</td><td className="num text-zinc-300">{c.rank_corr != null ? c.rank_corr.toFixed(2) : `needs views on 5 clips (${c.with_views})`}</td></tr>)}</tbody></table>}
      </Card>
      <Card className="flex flex-col gap-3 lg:col-span-2">
        <h2 className="font-semibold text-white">Humour that shows up in your clips</h2>
        <Muted>Gen Z and streamer humour types, spotted from the words in each judged clip. Your approval rate per type shows what you actually keep.</Muted>
        <div className="grid gap-x-8 gap-y-2.5 md:grid-cols-2">{d.humour.map(h => { const dec = h.approved + h.rejected; return (
          <div key={h.key} title={h.about}><Bar label={h.label} value={h.clips} max={Math.max(1, ...d.humour.map(x => x.clips))} right={`${h.clips} clips${dec ? ` · ${Math.round((h.approved / dec) * 100)}% kept` : ''}`} /></div>); })}</div>
      </Card>
    </>
  );
}

type Learned = { approved: number; rejected: number; want: string[]; avoid: string[]; notes: string[]; reasons: Record<string, number>; trims?: { trims: number; lines: string[] } };

export default function Intelligence() {
  const toast = useToast();
  const L = useData(() => api<Learned>('/api/learning'));
  if (!L.data) return <Loading />;
  const d = L.data;
  const reasons = Object.entries(d.reasons || {}).sort((a, b) => b[1] - a[1]);
  const maxR = Math.max(1, ...reasons.map(r => r[1]));
  return (
    <>
      <PageHeader title="Social Intelligence" sub="What ClipForge has learned from your decisions, and the trends and humour signals it scores against. It only learns from real data: nothing here is guessed or made up." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Trends />
        <Ranker />
        <Card>
          <h2 className="mb-1 font-semibold text-white">Learned from your approvals</h2>
          <Muted>{d.approved} approved · {d.rejected} rejected. Learning nudges which moments are picked; it never edits your saved instructions.</Muted>
          <ul className="mt-3 flex flex-col gap-1.5 text-[13.5px] text-zinc-300">{d.notes.map((n, i) => <li key={i}>• {n}</li>)}</ul>
          {(d.want?.length > 0 || d.avoid?.length > 0) && <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <div><div className="mb-1.5 text-[12px] font-semibold text-zinc-400">More of</div><div className="flex flex-wrap gap-1.5">{d.want.map((w, i) => <Chip key={i} tone="ok">{String(w)}</Chip>)}</div></div>
            <div><div className="mb-1.5 text-[12px] font-semibold text-zinc-400">Less of</div><div className="flex flex-wrap gap-1.5">{d.avoid.map((w, i) => <Chip key={i} tone="bad">{String(w)}</Chip>)}</div></div>
          </div>}
          {(d.approved > 0 || d.rejected > 0) && <Button className="mt-4" size="sm" variant="danger" onClick={async () => { if (!confirm('Forget everything learned from your approvals and rejections?')) return; await api('/api/learning', { method: 'DELETE' }); toast('Forgotten'); L.reload(); }}>Reset what it learned</Button>}
        </Card>
        <Card>
          <h2 className="mb-1 font-semibold text-white">Learned from your trims</h2>
          <Muted>When you move a clip's start or end in the Review Queue, ClipForge remembers its cut and yours, and starts and ends new clips the way you do (per creator once there are a few of theirs).</Muted>
          <ul className="mt-3 flex flex-col gap-1.5 text-[13.5px] text-zinc-300">{(d.trims?.lines || []).map((n, i) => <li key={i}>• {n}</li>)}</ul>
        </Card>
        <Card>
          <h2 className="mb-3 font-semibold text-white">Why you reject clips</h2>
          {reasons.length ? <div className="flex flex-col gap-2">{reasons.map(([r, n]) => (
            <div key={r} className="grid grid-cols-[1fr_auto] items-center gap-3 text-[13px]"><div><div className="text-zinc-300">{r}</div><div className="mt-1 h-1.5 rounded-full bg-ink-700"><i className="block h-full rounded-full bg-brand-500" style={{ width: (n / maxR) * 100 + '%' }} /></div></div><span className="num text-zinc-400">{n}</span></div>
          ))}</div> : <Muted>No rejections yet. Each rejection reason you record shows up here and steers future picks.</Muted>}
        </Card>
      </div>
    </>
  );
}
