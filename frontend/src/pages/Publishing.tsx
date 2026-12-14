import { Copy } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Button, Card, Chip, Collapse, Field, Input, LinkButton, Loading, Muted, PageHeader } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, copyText, PLAT } from '../services/format';
import type { Connection, Publish, Settings } from '../types';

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
  const pubs = useData(() => api<Publish[]>('/api/publishes'));
  useEffect(() => {
    const q = new URLSearchParams(loc.search);
    if (q.get('connected')) toast('Connected ' + (PLAT[q.get('connected')!] || q.get('connected')));
    if (q.get('error')) toast(q.get('error')!, true);
  }, [loc.search, toast]);
  if (!conns.data || !s.data) return <Loading />;
  const reload = () => { conns.reload(); s.reload(); };
  return (
    <>
      <PageHeader title="Publishing" sub="Connect your own accounts through each platform’s official API, and see everything ClipForge has published. Nothing is posted without your approval. Your keys and sign-ins stay on this Mac, encrypted." />
      <div className="mb-8 grid gap-4 lg:grid-cols-2">{conns.data.map(c => <ConnCard key={c.platform} c={c} s={s.data!} reload={reload} />)}
        <Card className="flex flex-col gap-2"><div className="flex items-center gap-2"><h2 className="flex-1 text-lg font-semibold text-white">Instagram Reels</h2><Chip>Not available yet</Chip></div>
          <Muted>Instagram’s official Content Publishing API needs a Business or Creator account linked to a Facebook Page and a Meta app. Until that is set up, post Reels by hand: download the clip from the editor and upload it in Instagram.</Muted></Card>
      </div>
      <h2 className="mb-3 text-lg font-semibold text-white">Publishing history</h2>
      <Card>
        {!pubs.data?.length ? <Muted>Nothing published yet.</Muted> : <div className="flex flex-col divide-y divide-ink-700">{pubs.data.map(p => (
          <div key={p.id} className="flex flex-wrap items-center gap-3 py-2.5 text-[13px]">
            <Chip tone={p.status === 'done' ? 'ok' : p.status === 'error' ? 'bad' : 'warn'}>{PLAT[p.platform] || p.platform}</Chip>
            <a href={'#/clip/' + p.clip_id} className="min-w-0 flex-1 truncate text-zinc-100 hover:text-brand-300">{p.title || 'Clip ' + p.clip_id}</a>
            <span className={p.status === 'error' ? 'text-red-300' : 'text-zinc-400'}>{p.message}</span>
            {p.url && <a className="text-brand-300" href={p.url} target="_blank" rel="noopener">Open post</a>}
            <span className="text-zinc-500">{ago(p.created)}</span>
          </div>))}</div>}
      </Card>
    </>
  );
}
