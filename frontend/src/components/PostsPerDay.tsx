import { Send } from 'lucide-react';
import { useState } from 'react';
import { Button, Card, Chip, Input, Muted } from './ui';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';

export type Daily = { per_day: number; max: number; posted: number; failed: number; fits: [number, number, number] | null };
const PICKS = [5, 10, 15, 20, 30];

/** Publishing page: the one number for how many videos ClipForge posts by itself in a day. */
export function PostsPerDayCard({ d, onChange }: { d: Daily; onChange: () => void }) {
  const toast = useToast();
  const [typed, setTyped] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const text = typed ?? String(d.per_day);
  const save = async (n: number) => {
    if (!Number.isInteger(n) || n < 1 || n > d.max) { toast(`Type a whole number from 1 to ${d.max}.`, true); return; }
    setBusy(true);
    try { await api('/api/settings', { method: 'PUT', body: { daily_posts: String(n) } }); setTyped(null); toast(`Saved: up to ${n} video${n === 1 ? '' : 's'} a day`); onChange(); }
    catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const [today, low, high] = d.fits || [0, 0, 0];
  return (
    <Card className="mb-6 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2"><Send className="size-5 text-brand-300" /><h2 className="flex-1 text-lg font-semibold text-white">Videos to post a day</h2>
        <Chip tone={d.posted >= d.per_day ? 'ok' : 'brand'}>{d.posted} of {d.per_day} posted today</Chip>{d.failed > 0 && <Chip tone="bad">{d.failed} failed</Chip>}</div>
      <div className="flex flex-wrap items-center gap-2">
        {PICKS.map(n => <button key={n} type="button" disabled={busy} aria-pressed={n === d.per_day} onClick={() => save(n)}
          className={`num h-11 min-w-14 rounded-xl border px-4 text-[16px] font-semibold transition-colors ${n === d.per_day ? 'border-brand-400 bg-brand-500 text-ink-950' : 'border-ink-600 bg-ink-850 text-zinc-200 hover:border-ink-500'}`}>{n}</button>)}
        <span className="mx-1 text-[13px] text-zinc-500">or type it</span>
        <Input type="number" min={1} max={d.max} aria-label="Videos to post a day" className="!h-11 w-[84px] text-center text-[16px]" value={text}
          onChange={e => setTyped(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') save(Number(text)); }} />
        {typed !== null && typed !== String(d.per_day) && <Button variant="primary" busy={busy} onClick={() => save(Number(text))}>Save</Button>}
      </div>
      {d.fits && d.per_day > low && <p className="text-[13px] text-amber-300">Your posting times below only fit {low === high ? low : `${low} to ${high}`} videos a day (today: {today}), so fewer than {d.per_day} can go up{d.per_day > high ? '' : ' on some days'}. Light up more hours to reach {d.per_day}.</p>}
      <Muted>This is the most ClipForge posts by itself in a day, everything together. A video that goes to both YouTube and TikTok counts once. Fewer go up when there aren’t enough good clips. Videos you post yourself aren’t limited.</Muted>
    </Card>
  );
}
