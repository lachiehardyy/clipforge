import { Copy } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Button, Card, Chip, Collapse, Field, Input, LinkButton, Loading, Muted, PageHeader, Select } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, copyText, PLAT } from '../services/format';
import type { Connection, Settings } from '../types';

type Job = { id: number; clip_id: number; platform: string; status: string; url: string | null; message: string; created: number; attempts: number | null; max_attempts: number | null; next_try: number | null; stage: string | null; mode: string | null; title: string | null };
type PubState = { mode: string; gates: { label: string; ok: boolean; detail: string }[]; would_post: { clip_id: number; title: string; platform: string }[]; jobs: Job[]; settings: Record<string, string> };
const MODES: [string, string, string][] = [
  ['manual_review', 'Manual review', 'ClipForge uploads only clips you approved, and only when you press Publish. Recommended.'],
  ['campaign_auto', 'Campaign automation', 'ClipForge may post clips by itself for campaigns you joined and marked OK for automatic posting, but only when every check below passes.'],
  ['full_manual', 'Full manual', 'ClipForge never uploads. Export each clip and post it yourself, then mark it as posted.'],
];

function ModeCard({ st, reload }: { st: PubState; reload: () => void }) {
  const toast = useToast();
  const [f, setF] = useState({ auto_min_outcomes: st.settings.auto_min_outcomes || '30', auto_min_score: st.settings.auto_min_score || '80', max_daily_posts: st.settings.max_daily_posts || '3', auto_yt_privacy: st.settings.auto_yt_privacy || 'private', auto_tt_privacy: st.settings.auto_tt_privacy || 'SELF_ONLY' });
  const save = async (body: Record<string, string>) => { try { await api('/api/settings', { method: 'PUT', body }); toast('Saved'); reload(); } catch (ex) { toast((ex as Error).message, true); } };
  return (
    <Card className="flex flex-col gap-4">
      <h2 className="text-lg font-semibold text-white">Mode</h2>
      <div className="grid gap-2 md:grid-cols-3">{MODES.map(([k, label, about]) => (
        <button key={k} type="button" aria-pressed={st.mode === k} onClick={() => { if (k === 'campaign_auto' && !confirm('Allow ClipForge to post by itself when every check passes? It stays off until all of them do.')) return; save({ publish_mode: k }); }}
          className={`rounded-xl border p-3 text-left transition-colors ${st.mode === k ? 'border-brand-500 bg-brand-500/10' : 'border-ink-600 bg-ink-850 hover:border-ink-500'}`}>
          <div className="flex items-center gap-2 text-[14px] font-semibold text-white">{label}{k === 'manual_review' && <Chip>default</Chip>}</div><p className="mt-1 text-[12.5px] text-zinc-400">{about}</p></button>))}</div>
      {st.mode === 'campaign_auto' && <>
        <ul className="flex flex-col gap-1.5 text-[13px]">{st.gates.map(g => <li key={g.label} className="flex gap-2"><span className={g.ok ? 'text-emerald-400' : 'text-red-400'}>{g.ok ? '✓' : '✗'}</span><span><strong className="text-zinc-200">{g.label}</strong> <span className="text-zinc-400">{g.detail}</span></span></li>)}</ul>
        <Muted>Each clip must also: belong to a campaign you joined and marked “OK to post automatically”, have creator permission for that platform, pass the quality check, get a Viral Judge “publish” verdict at or above the minimum, and not be posted there already.</Muted>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Decisions needed first (30+)"><Input type="number" min={30} value={f.auto_min_outcomes} onChange={e => setF({ ...f, auto_min_outcomes: e.target.value })} /></Field>
          <Field label="Lowest Viral Judge score (70+)"><Input type="number" min={70} max={100} value={f.auto_min_score} onChange={e => setF({ ...f, auto_min_score: e.target.value })} /></Field>
          <Field label="Most automatic posts a day"><Input type="number" min={1} max={50} value={f.max_daily_posts} onChange={e => setF({ ...f, max_daily_posts: e.target.value })} /></Field>
          <Field label="YouTube visibility"><Select value={f.auto_yt_privacy} onChange={e => setF({ ...f, auto_yt_privacy: e.target.value })} options={[['private', 'Private'], ['unlisted', 'Unlisted'], ['public', 'Public']]} /></Field>
          <Field label="TikTok audience"><Select value={f.auto_tt_privacy} onChange={e => setF({ ...f, auto_tt_privacy: e.target.value })} options={[['SELF_ONLY', 'Only me'], ['MUTUAL_FOLLOW_FRIENDS', 'Friends'], ['PUBLIC_TO_EVERYONE', 'Everyone']]} /></Field>
        </div>
        <div><Button variant="primary" onClick={() => { if (+f.auto_min_outcomes < 30 || +f.auto_min_score < 70) { toast('Use at least 30 decisions and a minimum score of 70.', true); return; } save(f); }}>Save automation settings</Button></div>
        {st.would_post.length > 0 && <div><h3 className="mb-1 text-[13px] font-semibold text-white">Would post on the next check (within a minute)</h3>{st.would_post.map(w => <div key={w.clip_id + w.platform} className="text-[13px] text-zinc-300">• {w.title} → {PLAT[w.platform]}</div>)}</div>}
      </>}
    </Card>
  );
}

function ConnCard({ c, s, reload }: { c: Connection; s: Settings; reload: () => void }) {
  const toast = useToast();
  const yt = c.platform === 'youtube';
  const idKey = yt ? 'yt_client_id' : 'tt_client_key', secKey = yt ? 'yt_client_secret' : 'tt_client_secret';
  const [id, setId] = useState(s[idKey] || ''), [sec, setSec] = useState('');
  const steps = yt ? ['Open console.cloud.google.com and create a project.', 'Enable YouTube Data API v3.', 'Set up the OAuth consent screen (External) and add your Google account as a test user.', 'Create Credentials → OAuth client ID → Web application, and add the redirect address below.', 'Paste the client ID and secret here, save, then Connect.']
    : ['Open developers.tiktok.com and create an app.', 'Add Login Kit and Content Posting API with scopes user.info.basic, video.publish, video.upload.', 'TikTok needs an https redirect: put a tunnel address in Settings → Public address, then register the redirect below.', 'Paste the client key and secret here, save, then Connect.', 'Direct posting stays “Only me” until TikTok reviews your app. Posting by hand from any clip works without any of this.'];
  return (
    <Card className="flex flex-col gap-3">
      <div className="flex items-center gap-2"><h2 className="flex-1 text-lg font-semibold text-white">{c.label}</h2>{c.connected ? <Chip tone="ok">Connected as {c.account}</Chip> : <Chip>Not connected</Chip>}</div>
      <Field label={yt ? 'Client ID' : 'Client key'}><Input value={id} autoComplete="off" onChange={e => setId(e.target.value)} /></Field>
      <Field label="Client secret"><Input type="password" value={sec} autoComplete="off" placeholder={s.secrets_set[secKey] ? 'Saved and encrypted. Type to replace.' : ''} onChange={e => setSec(e.target.value)} /></Field>
      <Field label="Redirect address to register"><button type="button" onClick={async () => toast((await copyText(s.redirects[c.platform])) ? 'Copied' : 'Could not copy')} className="flex items-center gap-2 rounded-lg bg-ink-850 px-3 py-2 text-left font-mono text-[12.5px] text-zinc-200 hover:bg-ink-800"><Copy className="size-3.5 shrink-0" />{s.redirects[c.platform]}</button></Field>
      <div className="flex flex-wrap gap-2">
        <Button onClick={async () => { await api('/api/settings', { method: 'PUT', body: { [idKey]: id, [secKey]: sec } }); setSec(''); toast('Saved'); reload(); }}>Save credentials</Button>
        {(c.configured || (id && s.secrets_set[secKey])) && <LinkButton variant="primary" href={`/oauth/${c.platform}/start`}>{c.connected ? 'Reconnect' : 'Connect ' + c.label}</LinkButton>}
        {c.connected && <Button variant="danger" onClick={async () => { if (!confirm('Disconnect ' + c.label + '?')) return; await api('/api/connections/' + c.platform, { method: 'DELETE' }); reload(); }}>Disconnect</Button>}
      </div>
      <Collapse title="How to get these credentials"><ol className="flex list-decimal flex-col gap-1.5 pl-5 text-[13px] text-zinc-300">{steps.map((x, i) => <li key={i}>{x}</li>)}</ol></Collapse>
    </Card>
  );
}

export default function Publishing() {
  const toast = useToast();
  const loc = useLocation();
  const conns = useData(() => api<Connection[]>('/api/connections'), [], false);
  const s = useData(() => api<Settings>('/api/settings'), [], false);
  const pubs = useData(() => api<PubState>('/api/publishing'));
  useEffect(() => {
    const q = new URLSearchParams(loc.search);
    if (q.get('connected')) toast('Connected ' + (PLAT[q.get('connected')!] || q.get('connected')));
    if (q.get('error')) toast(q.get('error')!, true);
  }, [loc.search, toast]);
  if (!conns.data || !s.data || !pubs.data) return <Loading />;
  const reload = () => { conns.reload(); s.reload(); };
  return (
    <>
      <PageHeader title="Publishing" sub="Connect your own accounts through each platform’s official API, and see everything ClipForge has published. Nothing is posted without your approval. Your keys and sign-ins stay on this Mac, encrypted." />
      <div className="mb-8 grid gap-4 lg:grid-cols-2">{conns.data.map(c => <ConnCard key={c.platform} c={c} s={s.data!} reload={reload} />)}
        <Card className="flex flex-col gap-2"><div className="flex items-center gap-2"><h2 className="flex-1 text-lg font-semibold text-white">Instagram Reels</h2><Chip>Post by hand</Chip></div>
          <Muted>Instagram’s official Content Publishing API needs a Business or Creator account linked to a Facebook Page, a Meta app, and the video at a public web address, which an app running on your Mac doesn’t have. So ClipForge doesn’t upload to Instagram: export the clip, post it in Instagram, then press “I posted it” in the Publish window to keep track.</Muted></Card>
      </div>
      <div className="mb-8"><ModeCard st={pubs.data} reload={pubs.reload} /></div>
      <h2 className="mb-3 text-lg font-semibold text-white">Publishing jobs</h2>
      <Card>
        {!pubs.data.jobs.length ? <Muted>Nothing published yet.</Muted> : <div className="flex flex-col divide-y divide-ink-700">{pubs.data.jobs.map(p => (
          <div key={p.id} className="flex flex-wrap items-center gap-3 py-2.5 text-[13px]">
            <Chip tone={p.status === 'done' ? 'ok' : p.status === 'error' ? 'bad' : p.status === 'cancelled' ? undefined : 'warn'}>{PLAT[p.platform] || p.platform}</Chip>
            <a href={'#/clip/' + p.clip_id} className="min-w-0 flex-1 truncate text-zinc-100 hover:text-brand-300">{p.title || 'Clip ' + p.clip_id}</a>
            {p.mode === 'auto' && <Chip tone="brand">automatic</Chip>}{p.mode === 'by_hand' && <Chip>by hand</Chip>}
            <span className={p.status === 'error' ? 'text-red-300' : 'text-zinc-400'}>{p.message}</span>
            {(p.attempts ?? 0) > 1 && <span className="text-zinc-500">try {p.attempts} of {p.max_attempts}</span>}
            {p.url && <a className="text-brand-300" href={p.url} target="_blank" rel="noopener">Open post</a>}
            {(p.status === 'error' || p.status === 'retrying') && p.mode !== 'by_hand' && <Button size="sm" variant="quiet" onClick={async () => { if (p.status === 'error' && /may or may not/.test(p.message) && !confirm('Check your account first: this upload may already be there. Try again anyway?')) return; try { await api(`/api/publishes/${p.id}/retry`, { method: 'POST' }); toast('Trying again'); pubs.reload(); } catch (ex) { toast((ex as Error).message, true); } }}>Try again now</Button>}
            {p.status === 'retrying' && <Button size="sm" variant="quiet" onClick={async () => { await api(`/api/publishes/${p.id}/cancel`, { method: 'POST' }); pubs.reload(); }}>Cancel</Button>}
            <span className="text-zinc-500">{ago(p.created)}</span>
          </div>))}</div>}
      </Card>
    </>
  );
}
