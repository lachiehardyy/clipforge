import { CalendarClock } from 'lucide-react';
import { useState } from 'react';
import { Button, Card, Check, Chip, Muted } from './ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { when } from './Scheduled';

type Hours = Record<string, number[]>;
type State = { on: boolean; hours: Hours; recommended: Hours; open: boolean; next: number | null };

const DAYS: [string, string][] = [['mon', 'Mon'], ['tue', 'Tue'], ['wed', 'Wed'], ['thu', 'Thu'], ['fri', 'Fri'], ['sat', 'Sat'], ['sun', 'Sun']];
const short = (h: number) => `${h % 12 || 12}${h < 12 ? 'a' : 'p'}`;
const long = (h: number) => `${h % 24 % 12 || 12}:00 ${h % 24 < 12 ? 'AM' : 'PM'}`;
const same = (a: Hours, b: Hours) => DAYS.every(([d]) => (a[d] || []).join() === (b[d] || []).join());

/** Publishing page: the hours of the week when ClipForge may post by itself. */
export function PostTimesCard({ onChange }: { onChange: () => void }) {
  const toast = useToast();
  const s = useData(() => api<State>('/api/post-times'), [], false);
  const [edit, setEdit] = useState<Hours | null>(null);
  if (!s.data) return null;
  const d = s.data, hours = edit || d.hours;
  const dirty = !!edit && !same(edit, d.hours);
  const save = async (body: { hours?: Hours; on?: boolean }) => {
    try { await api('/api/post-times', { method: 'PUT', body }); if (body.hours) setEdit(null); toast('Saved'); s.reload(); onChange(); }
    catch (e) { toast((e as Error).message, true); }
  };
  const flip = (day: string, h: number) => {
    const v = hours[day] || [];
    setEdit({ ...hours, [day]: v.includes(h) ? v.filter(x => x !== h) : [...v, h].sort((a, b) => a - b) });
  };
  return (
    <Card className="mb-6 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2"><CalendarClock className="size-5 text-brand-300" /><h2 className="flex-1 text-lg font-semibold text-white">Posting times</h2>
        {!d.on ? <Chip>Off</Chip> : d.open ? <Chip tone="ok">Posting time now</Chip> : d.next ? <Chip tone="brand">Next: {when(d.next)}</Chip> : null}</div>
      <Check checked={d.on} onChange={v => save({ on: v })}>Only post during these times, on YouTube and TikTok</Check>
      <Muted>Each lit box is one hour, in your Mac’s time. Clips that are ready wait for the next one, at least 15 minutes apart, and the day’s posts are shared over the day’s times. “Post now”, “Publish” and a time you set yourself on a clip still go up when you say. Your Mac has to be awake with ClipForge open.</Muted>
      <div className={'overflow-x-auto ' + (d.on ? '' : 'opacity-50')}>
        <div className="grid min-w-[760px] grid-cols-[44px_repeat(24,minmax(0,1fr))] gap-1">
          <span />{Array.from({ length: 24 }, (_, h) => <span key={h} className="text-center text-[11px] text-zinc-500">{short(h)}</span>)}
          {DAYS.map(([k, name]) => [
            <span key={k} className="self-center text-[13px] font-semibold text-zinc-300">{name}</span>,
            ...Array.from({ length: 24 }, (_, h) => {
              const lit = (hours[k] || []).includes(h);
              const label = `${name} ${long(h)} to ${long(h + 1)}`;
              return <button key={k + h} type="button" aria-pressed={lit} aria-label={label} title={label} onClick={() => flip(k, h)}
                className={'h-7 rounded-md border transition-colors ' + (lit ? 'border-brand-400 bg-brand-500 hover:bg-brand-400' : 'border-ink-700 bg-ink-850 hover:border-ink-500')} />;
            }),
          ])}
        </div>
      </div>
      {(dirty || !same(hours, d.recommended)) && <div className="flex flex-wrap gap-2">
        {dirty && <Button variant="primary" onClick={() => save({ hours })}>Save times</Button>}
        {dirty && <Button variant="quiet" onClick={() => setEdit(null)}>Undo changes</Button>}
        {!same(hours, d.recommended) && <Button variant="quiet" onClick={() => setEdit(d.recommended)}>Back to the recommended times</Button>}
      </div>}
    </Card>
  );
}
