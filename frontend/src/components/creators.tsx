import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { lenText, when } from '../services/format';
import type { Creator, Stream } from '../types';
import { Button, Chip, ErrorText, Muted } from './ui';

export function creatorStatus(c: Creator) {
  if (c.status === 'paused') return <Chip>Paused</Chip>;
  if (c.busy || c.last_status === 'checking') return <Chip tone="warn">Checking…</Chip>;
  if (c.last_status === 'error') return <Chip tone="bad" title={c.last_error || ''}>Connection problem</Chip>;
  if (c.last_status === 'live') return <Chip tone="bad"><span className="size-1.5 animate-pulse rounded-full bg-red-400" />Live</Chip>;
  if (c.last_status === 'ok') return <Chip tone="ok">{c.posts === 'videos' ? 'Watching for new uploads' : 'Offline · monitoring'}</Chip>;
  return <Chip>Waiting for first check</Chip>;
}
/** What ClipForge worked out this channel posts: live streams, uploaded videos, or both. It clips whichever it is. */
export function postsChip(c: Creator) {
  const t = c.posts ? { streams: 'Live streams', videos: 'Uploads videos', both: 'Streams + videos' }[c.posts] : null;
  return t ? <Chip title="ClipForge checks both live streams and uploaded videos and clips whichever this channel posts.">{t}</Chip> : null;
}
export function streamStatus(s: Stream) {
  const m: Record<string, [string, 'ok' | 'warn' | 'bad' | undefined]> = {
    found: [s.state === 'replay' ? 'Up next' : 'Found', undefined], waiting_permission: ['Up next', undefined], import_off: ['Up next', undefined],
    live_wait: ['Live now', 'warn'], upcoming: ['Upcoming', undefined], queued: ['Queued', 'warn'], processing: ['Processing', 'warn'],
    done: ['Done', 'ok'], live_done: ['Clipped live', 'ok'], skipped: ['Clips deleted', undefined], same_stream: ['Same stream, clipped on another channel', undefined], error: [s.attempts >= 3 ? 'Failed' : 'Retrying soon', 'bad'],
  };
  const [t, k] = m[s.status] || [s.status, undefined];
  return <Chip tone={k} title={s.error || undefined}>{t}</Chip>;
}
export function StreamsList({ c, onAction }: { c: Creator; onAction: () => void }) {
  const toast = useToast();
  const [rows, setRows] = useState<Stream[] | null>(null), [err, setErr] = useState('');
  useEffect(() => { api<Stream[]>(`/api/creators/${c.id}/streams`).then(setRows).catch(e => setErr(e.message)); }, [c.id, c.last_check]);
  if (err) return <ErrorText>{err}</ErrorText>;
  if (!rows) return <Muted>Loading…</Muted>;
  if (!rows.length) return <Muted>No uploads or streams found yet. Press “Check now”.</Muted>;
  return <div className="flex flex-col divide-y divide-ink-700">{rows.map(s => <StreamRow key={s.id} s={s} onAction={() => { onAction(); toast('Done'); }} />)}</div>;
}

export function StreamRow({ s, onAction, showCreator }: { s: Stream; onAction: () => void; showCreator?: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-3 py-2.5 text-[13px]">
      <div className="min-w-0 flex-1">
        <a href={s.url} target="_blank" rel="noopener" className="block truncate font-medium text-zinc-100 hover:text-brand-300">{s.title}</a>
        <span className="text-zinc-500">{[showCreator ? s.creator : null, when(s.started), lenText(s.duration), s.state === 'live' ? 'live now' : s.state === 'upcoming' ? 'upcoming' : s.kind === 'video' ? 'uploaded video' : null].filter(Boolean).join(' · ')}</span>
      </div>
      {streamStatus(s)}
      {s.project_id && <Link to={'/p/' + s.project_id} className="text-brand-300 hover:underline">Open clips</Link>}
      {s.status === 'error' && <Button size="sm" onClick={async () => { await api(`/api/streams/${s.id}/retry`, { method: 'POST' }); onAction(); }}>Try again</Button>}
    </div>
  );
}
