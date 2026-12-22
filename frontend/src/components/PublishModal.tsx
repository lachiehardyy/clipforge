import { useEffect, useRef, useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { copyText } from '../services/format';
import type { Caption, Clip, Connection, Publish, Submission } from '../types';
import { SubmitToRewards } from './campaignParts';
import { Button, Check, Chip, Collapse, ErrorText, Field, Input, LinkButton, Modal, Muted, Select, Textarea } from './ui';

export default function PublishModal({ clip, cap, onClose }: { clip: Clip; cap: Caption | null; onClose: () => void }) {
  const toast = useToast();
  const [conns, setConns] = useState<Record<string, Connection> | null>(null);
  const tagText = (cap?.tags || []).map(x => (x.startsWith('#') ? x : '#' + x)).join(' ');
  const [title, setTitle] = useState(cap?.title || clip.title || '');
  const [desc, setDesc] = useState([cap?.main, tagText].filter(Boolean).join('\n\n') || '#shorts #fyp');
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [ytPriv, setYtPriv] = useState('private'), [ttMode, setTtMode] = useState('direct'), [ttPriv, setTtPriv] = useState('SELF_ONLY');
  const [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  const [results, setResults] = useState<Publish[]>([]);
  const [mode, setMode] = useState('manual_review');
  const [approve, setApprove] = useState(false), [repost, setRepost] = useState(false), [dupe, setDupe] = useState(false);
  const [postUrl, setPostUrl] = useState('');
  const [toSubmit, setToSubmit] = useState<Submission[]>([]);
  const timer = useRef<number>(undefined);
  useEffect(() => {
    api('/api/publishing').then(r => setMode(r.mode)).catch(() => {});
    api<Connection[]>('/api/connections').then(cs => { const by = Object.fromEntries(cs.map(c => [c.platform, c])); setConns(by); setPicked({ youtube: !!by.youtube?.connected, tiktok: false }); });
    return () => window.clearInterval(timer.current);
  }, []);
  if (!conns) return null;
  async function go() {
    setErr('');
    const platforms = Object.keys(picked).filter(k => picked[k]);
    if (!platforms.length) return setErr('Pick at least one connected platform, or post by hand below.');
    if (needsApproval && !approve) return setErr('Approve the clip first: you are in manual review mode.');
    setBusy(true);
    const body = { platforms, title, description: desc, yt_privacy: ytPriv, tt_mode: ttMode, tt_privacy: ttPriv, approve, repost };
    try {
      try { await api(`/api/clips/${clip.id}/publish`, { method: 'POST', body }); }
      catch (ex) { const m = (ex as Error).message; if (/campaign/i.test(m) && confirm(m + '\n\nPublish anyway?')) await api(`/api/clips/${clip.id}/publish`, { method: 'POST', body: { ...body, override: true } }); else throw ex; }
      const tick = async () => {
        const rows = (await api<Publish[]>(`/api/clips/${clip.id}/publishes`)).slice(0, platforms.length);
        setResults(rows);
        if (rows.every(p => ['done', 'error', 'retrying', 'cancelled', 'processing'].includes(p.status))) { window.clearInterval(timer.current); setBusy(false); }
      };
      await tick(); timer.current = window.setInterval(() => tick().catch(() => {}), 2000);
    } catch (ex) { const m = (ex as Error).message; if (/already/.test(m)) setDupe(true); setErr(m); setBusy(false); }
  }
  const needsApproval = mode === 'manual_review' && clip.decision !== 'approved';
  const manualOnly = mode === 'full_manual';
  const plat = (key: string, label: string, extra: React.ReactNode) => {
    const c = conns[key];
    return (
      <div className={`rounded-xl border border-ink-700 p-3 ${c?.connected ? '' : 'opacity-60'}`}>
        <div className="flex items-center gap-3"><Check checked={!!picked[key]} disabled={!c?.connected} onChange={v => setPicked({ ...picked, [key]: v })}><strong>{label}</strong></Check><span className="flex-1" />
          {c?.connected ? <span className="text-[12px] text-zinc-400">{c.account}</span> : <a href="#/connections" onClick={onClose} className="text-[12px] text-brand-300">Connect {label}</a>}</div>
        {picked[key] && <div className="mt-3 flex flex-col gap-3">{extra}</div>}
      </div>
    );
  };
  const hand = (p: string, label: string, url: string, text: () => string, what: string, note: string) => (
    <Collapse open={manualOnly || !conns[p]?.connected} title={`Post to ${label} by hand (no connection needed)`}>
      <div className="flex flex-col gap-2 text-[13px]">
        <Muted>{note}</Muted>
        <ol className="flex list-decimal flex-col gap-2 pl-5">
          <li><LinkButton size="sm" href={`/media/clip/${clip.id}?dl=1`}>Download the clip</LinkButton></li>
          <li><Button size="sm" onClick={async () => toast((await copyText(text())) ? what + ' copied' : 'Could not copy')}>Copy {what.toLowerCase()}</Button></li>
          <li><Button size="sm" onClick={() => window.open(url, '_blank', 'noopener')}>Open {label} upload page</Button> then pick the downloaded file and paste.</li>
          <li><div className="flex flex-wrap items-center gap-2"><Input className="h-8 min-w-[220px] flex-1" value={postUrl} onChange={e => setPostUrl(e.target.value)} placeholder="Link to your post (optional)" />
            <Button size="sm" onClick={async () => { try { const r = await api<{ to_submit?: Submission[] }>(`/api/clips/${clip.id}/manual-publish`, { method: 'POST', body: { platform: p, url: postUrl.trim() } }); setToSubmit(prev => [...prev.filter(x => x.platform !== p), ...(r.to_submit || []).filter(x => x.platform === p)]); toast('Noted as posted by hand.'); } catch (ex) { toast((ex as Error).message, true); } }}>I posted it</Button></div></li>
          {toSubmit.filter(x => x.platform === p).map(sub => <li key={sub.id} className="list-none"><SubmitToRewards s={sub} onDone={() => setToSubmit(prev => prev.filter(x => x.id !== sub.id))} /></li>)}
        </ol>
      </div>
    </Collapse>
  );
  return (
    <Modal title="Publish clip" onClose={onClose}>
      <div className="flex flex-col gap-4">
        <Field label="Title"><Input value={title} maxLength={100} onChange={e => setTitle(e.target.value)} /></Field>
        <Field label="Description, caption and hashtags"><Textarea rows={5} value={desc} onChange={e => setDesc(e.target.value)} /></Field>
        {manualOnly && <div className="rounded-xl border border-ink-700 bg-ink-850 p-3 text-[13px] text-zinc-300">Publishing is set to <strong>full manual</strong>: ClipForge doesn’t upload anything. Post it yourself with the steps below. (Change this in Publishing → Mode.)</div>}
        {!manualOnly && <>
        {plat('youtube', 'YouTube Shorts', <><Field label="Visibility"><Select value={ytPriv} onChange={e => setYtPriv(e.target.value)} options={[['private', 'Private'], ['unlisted', 'Unlisted'], ['public', 'Public']]} /></Field><Muted>Until Google approves your API project, YouTube keeps API uploads private.</Muted></>)}
        {plat('tiktok', 'TikTok', conns.tiktok?.via_buffer ? <Muted>Goes up through Buffer, public for everyone. TikTok allows 5 hashtags, so ClipForge keeps the 5 that matter most.</Muted> : <><Field label="How"><Select value={ttMode} onChange={e => setTtMode(e.target.value)} options={[['direct', 'Post now'], ['draft', 'Send to my TikTok drafts']]} /></Field>
          <Field label="Who can watch"><Select value={ttPriv} onChange={e => setTtPriv(e.target.value)} options={[['SELF_ONLY', 'Only me'], ['MUTUAL_FOLLOW_FRIENDS', 'Friends'], ['PUBLIC_TO_EVERYONE', 'Everyone']]} /></Field><Muted>Until TikTok approves your app, direct posts are limited to “Only me”.</Muted></>)}
        {needsApproval && <Check checked={approve} onChange={setApprove}>Approve this clip (manual review: only approved clips are uploaded)</Check>}
        {dupe && <Check checked={repost} onChange={setRepost}>Post it again anyway (a second copy)</Check>}
        <ErrorText>{err}</ErrorText>
        {results.length > 0 && <div className="flex flex-col gap-1.5">{results.map(p => <div key={p.id} className="flex items-center gap-2 text-[13px]"><Chip tone={p.status === 'done' ? 'ok' : p.status === 'error' ? 'bad' : 'warn'}>{p.platform === 'youtube' ? 'YouTube' : p.platform === 'instagram' ? 'Instagram' : 'TikTok'}</Chip><span className={p.status === 'error' ? 'text-red-300' : 'text-zinc-400'}>{p.message}</span>{p.url && <a className="text-brand-300" href={p.url} target="_blank" rel="noopener">Open post</a>}</div>)}</div>}
        <Button variant="primary" busy={busy} onClick={go}>{results.length ? 'Publish again' : 'Publish'}</Button>
        </>}
        {hand('tiktok', 'TikTok', 'https://www.tiktok.com/tiktokstudio/upload', () => [desc.trim(), cap?.attribution || ''].filter(Boolean).join('\n\n'), 'Caption and hashtags', 'Works with any TikTok account signed in in this browser.')}
        {hand('instagram', 'Instagram Reels', 'https://www.instagram.com/', () => [desc.trim(), cap?.attribution || ''].filter(Boolean).join('\n\n'), 'Caption and hashtags', 'Instagram has no upload connection in ClipForge (its official API needs a Business account linked to a Facebook app). Post from the Instagram app or website.')}
        {hand('youtube', 'YouTube Shorts', 'https://www.youtube.com/upload', () => title.trim() + '\n\n' + desc.trim(), 'Title and description', 'Works with any channel signed in in this browser. Vertical clips under 3 minutes become Shorts.')}
      </div>
    </Modal>
  );
}
