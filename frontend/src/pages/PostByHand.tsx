import { Check as CheckIcon, Copy, Download, ExternalLink, Smartphone, Undo2 } from 'lucide-react';
import { useState } from 'react';
import { Button, Card, Check, Chip, Empty, Input, LinkButton, Loading, Muted, PageHeader } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, copyText } from '../services/format';
import { SubmitToRewards } from '../components/campaignParts';
import type { Submission } from '../types';

type Plat = { label: string; upload_url: string; state: 'todo' | 'done' | 'skipped'; url: string | null; at: number | null; caption: string; paid: string | null };
type Item = { clip_id: number; title: string; has_thumb: boolean; youtube_url: string | null; youtube_at: number; caption: string; tags: string; caption_full: string; platforms: Record<string, Plat>; todo: boolean; download: string | null; on_youtube: boolean; to_submit: Submission[] };

function PlatRow({ it, k, p, reload, copy }: { it: Item; k: string; p: Plat; reload: () => void; copy: (t: string, what: string) => void }) {
  const toast = useToast();
  const [link, setLink] = useState('');
  const send = async (action: string) => { try { await api(`/api/handpost/${it.clip_id}`, { method: 'POST', body: { platform: k, action, url: link } }); setLink(''); reload(); } catch (ex) { toast((ex as Error).message, true); } };
  if (p.state !== 'todo') return (
    <div className="flex flex-wrap items-center gap-2 text-[13px]">
      <Chip tone={p.state === 'done' ? 'ok' : undefined}>{p.label}</Chip>
      <span className="text-zinc-400">{p.state === 'done' ? `Posted ${ago(p.at)}` : 'Skipped'}</span>
      {p.url && <a className="text-brand-300" href={p.url} target="_blank" rel="noopener">Open post</a>}
      <Button size="sm" variant="quiet" onClick={() => send('undo')}><Undo2 className="size-3.5" />Undo</Button>
    </div>
  );
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Chip tone="warn">{p.label}</Chip>
      <Button size="sm" onClick={() => copy(p.caption, `${p.label} caption`)} title={p.caption}><Copy className="size-3.5" />Copy {p.label} caption</Button>
      <LinkButton size="sm" variant="quiet" href={p.upload_url} target="_blank" rel="noopener"><ExternalLink className="size-3.5" />Open {p.label}</LinkButton>
      <Input className="h-8 min-w-0 flex-1 text-[13px]" placeholder="Post link (optional)" value={link} onChange={e => setLink(e.target.value)} />
      <Button size="sm" variant="primary" onClick={() => send('posted')}><CheckIcon className="size-3.5" />I posted it</Button>
      <Button size="sm" variant="quiet" onClick={() => send('skip')}>Skip</Button>
      {p.paid && <Muted className="w-full text-amber-300">{p.paid}</Muted>}
    </div>
  );
}

export default function PostByHand() {
  const toast = useToast();
  const [showDone, setShowDone] = useState(false);
  const d = useData(() => api<{ items: Item[] }>('/api/handpost' + (showDone ? '?done=1' : '')), [showDone]);
  const copy = async (t: string, what: string) => toast((await copyText(t)) ? `${what} copied` : 'Could not copy', false);
  return (
    <>
      <PageHeader title="Post by hand" sub="Clips that are up on YouTube wait here for TikTok and Instagram while their video is on your Mac. Download it, copy the caption for that app (it has the 5 hashtags TikTok and Instagram allow), post it, then tick it off. With TikTok connected on the Publishing page, ClipForge does the TikTok part for you. Campaign clips also wait here to be submitted: “Submit to Content Rewards” copies the post link and opens the campaign’s submit page." />
      <div className="mb-4 flex flex-wrap items-center gap-4">
        <Check checked={showDone} onChange={setShowDone}>Show finished ones too</Check>
        <Muted className="flex items-center gap-1.5"><Smartphone className="size-4" />Posting from your phone? AirDrop the downloaded file to it (it lands in Photos), and copy the caption into Notes or a message to yourself.</Muted>
      </div>
      {!d.data ? <Loading /> : !d.data.items.length ? <Empty>{showDone ? 'Nothing posted to YouTube yet.' : 'All caught up. Clips appear here as soon as they’re posted to YouTube.'}</Empty> : (
        <div className="flex flex-col gap-3">{d.data.items.map(it => (
          <Card key={it.clip_id} className="flex gap-4 max-md:flex-col">
            {it.has_thumb && <img src={`/media/clipthumb/${it.clip_id}`} alt="" className="h-44 w-[99px] shrink-0 rounded-lg bg-ink-850 object-cover" />}
            <div className="flex min-w-0 flex-1 flex-col gap-3">
              <div className="flex flex-wrap items-center gap-2">
                <a href={'#/clip/' + it.clip_id} className="min-w-0 flex-1 truncate text-[15px] font-semibold text-white hover:text-brand-300">{it.title || 'Clip ' + it.clip_id}</a>
                <span className="text-[12.5px] text-zinc-500">{it.on_youtube ? 'on YouTube' : 'posted'} {ago(it.youtube_at)}</span>
                {it.youtube_url && <a className="text-[12.5px] text-brand-300" href={it.youtube_url} target="_blank" rel="noopener">View</a>}
              </div>
              {it.to_submit.map(sub => <SubmitToRewards key={sub.id} s={sub} onDone={d.reload} />)}
              <div className="flex flex-wrap gap-2">
                {it.download ? <LinkButton size="sm" variant="primary" href={it.download} download><Download className="size-3.5" />Download video</LinkButton> : <Muted>Posted everywhere, so its video has left your Mac.</Muted>}
              </div>
              <button type="button" onClick={() => copy(it.caption, 'Caption without hashtags')} title="Click to copy" className="whitespace-pre-wrap rounded-lg bg-ink-850 px-3 py-2 text-left text-[13px] text-zinc-300 hover:bg-ink-800">{it.caption || <span className="text-zinc-500">No caption yet. Write one in the clip editor.</span>}</button>
              <div className="flex flex-col gap-2">{Object.entries(it.platforms).map(([k, p]) => <PlatRow key={k} it={it} k={k} p={p} reload={d.reload} copy={copy} />)}</div>
            </div>
          </Card>))}</div>
      )}
    </>
  );
}
