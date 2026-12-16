import { Copy, Radio, Square } from 'lucide-react';
import { useState } from 'react';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, copyText } from '../services/format';
import type { Creator } from '../types';
import { Button, Card, Chip, ErrorText, Field, Input, Muted, Select, Seg } from './ui';

type Sess = { id: number; kind: string; source: string; creator_id: number | null; creator?: string; threshold: number; state: string; message: string; clips: number; cuts?: number; created: number; running: boolean };
const KINDS: [string, string][] = [['creator', 'Watch a creator'], ['rtmp_listen', 'OBS → ClipForge'], ['file', 'Recording file'], ['url', 'Stream address']];

export default function LiveClipping({ creators }: { creators: Creator[] }) {
  const toast = useToast();
  const S = useData(() => api<Sess[]>('/api/live'));
  const [kind, setKind] = useState('creator'), [source, setSource] = useState(''), [who, setWho] = useState('own');
  const [thr, setThr] = useState(65), [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  async function go() {
    setErr(''); setBusy(true);
    try {
      if (kind === 'creator' && who === 'own') throw new Error('Pick whose stream to watch.');
      await api('/api/live', { method: 'POST', body: { kind, source, threshold: thr, own: who === 'own', creator_id: who === 'own' ? null : +who } });
      toast(kind === 'creator' ? 'Watching live' : 'Live clipping started'); S.reload();
    } catch (ex) { setErr((ex as Error).message); } finally { setBusy(false); }
  }
  const active = (S.data || []).filter(s => s.running);
  return (
    <Card className="mb-6 flex flex-col gap-4">
      <div className="flex items-center gap-2"><Radio className="size-5 text-red-400" /><h2 className="flex-1 text-lg font-semibold text-white">Live clipping</h2>{active.length > 0 && <Chip tone="bad">{active.length} running</Chip>}</div>
      <Muted>When a creator you follow goes live, ClipForge starts watching by itself (within about 3 minutes). It keeps only the last few minutes, listens to every 30 seconds and reads chat. When something stands out, it cuts just that part and the Viral Judge decides: only clips scoring 72 or more reach your Review Queue, at most 3 per stream. The full stream is never saved, and the replay isn’t clipped again afterwards. You can also start watching by hand here, or clip your own stream from OBS.</Muted>
      <div className="flex flex-wrap items-end gap-4">
        <Field label="Feed"><Seg value={kind} onChange={setKind} options={KINDS} /></Field>
        <Field label="Whose stream"><Select className="w-56" value={who} onChange={e => setWho(e.target.value)} options={[...(kind === 'creator' ? [['own', 'Pick a creator…'] as [string, string]] : [['own', 'My own stream'] as [string, string]]), ...creators.map(c => [String(c.id), c.name || c.handle] as [string, string])]} /></Field>
        {kind !== 'creator' && <Field label={`Clip when the score reaches ${thr}`}><input type="range" min={40} max={95} value={thr} onChange={e => setThr(+e.target.value)} className="accent-brand-500 mt-3 w-48" /></Field>}
      </div>
      {kind === 'file' && <Field label="Recording file" hint="(the full path of the file OBS is recording to, e.g. /Users/you/Movies/stream.mkv)"><Input value={source} onChange={e => setSource(e.target.value)} placeholder="/Users/…/Movies/2026-12-14 20-00-00.mkv" /></Field>}
      {kind === 'url' && <Field label="Stream address" hint="(an HLS .m3u8, RTMP or SRT address you control)"><Input value={source} onChange={e => setSource(e.target.value)} placeholder="https://…/index.m3u8" /></Field>}
      {kind === 'rtmp_listen' && <Muted>Press Start, then in OBS → Settings → Stream choose “Custom…” and paste the server address shown below. OBS can stream to ClipForge and your platform at the same time with the free “Multiple RTMP outputs” plugin.</Muted>}
      <ErrorText>{err}</ErrorText>
      <div><Button variant="primary" busy={busy} onClick={go}><Radio className="size-4" />{kind === 'creator' ? 'Watch now' : 'Start live clipping'}</Button></div>
      {(S.data || []).length > 0 && <div className="flex flex-col divide-y divide-ink-700">{S.data!.slice(0, 6).map(s => (
        <div key={s.id} className="flex flex-wrap items-center gap-2 py-2.5 text-[13px]">
          <Chip tone={s.running ? 'bad' : s.state === 'error' ? 'warn' : undefined}>{s.running ? 'LIVE' : s.state}</Chip>
          <span className="text-zinc-300">{s.kind === 'creator' ? `Watching ${s.creator || 'creator'}` : KINDS.find(k => k[0] === s.kind)?.[1]}</span>
          {s.kind === 'rtmp_listen' && s.running && <button type="button" onClick={async () => toast((await copyText(s.source.replace(/\/[^/]+$/, ''))) ? 'Server copied' : 'Could not copy')} className="inline-flex items-center gap-1 rounded bg-ink-850 px-2 py-1 font-mono text-[12px] text-zinc-200"><Copy className="size-3" />Server {s.source.replace(/\/[^/]+$/, '')} · key {s.source.split('/').pop()}</button>}
          <span className="flex-1 text-zinc-400">{s.message}</span><span className="text-zinc-500">{ago(s.created)}</span>
          {s.running && <Button size="sm" variant="danger" onClick={async () => { await api(`/api/live/${s.id}/stop`, { method: 'POST' }); S.reload(); }}><Square className="size-3" />Stop</Button>}
        </div>))}</div>}
    </Card>
  );
}
