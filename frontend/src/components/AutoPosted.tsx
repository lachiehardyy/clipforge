import { ExternalLink, Pencil, Pin, PinOff, Rocket, Smartphone, Sparkles, Zap } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Button, Card, Check, Chip, Field, Input, LinkButton, Muted, Select } from './ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, heat } from '../services/format';

export type AutoRecent = { id: number; title: string; score: number; version: number; has_thumb: boolean; posted: number; status: string | null; url: string | null; message: string | null; delete_at: number | null; kept: boolean; after: string; confidence: number | null };
type Check_ = { clip_id: number; title: string; score: number; ok: boolean; confidence: number | null; problems: string[]; screen: string | null; checked: number | null; posted: boolean };
export type AutoState = { settings: Record<string, string>; on: boolean; needs: string[]; youtube: boolean; posted_today: number; checks: Check_[]; recent: AutoRecent[]; triage: Triage };
type Triage = { on: boolean; posting: number; checking: number; fixing: number; deleted_today: number };

const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const left = (t: number) => { const m = Math.max(0, Math.round((t - Date.now() / 1000) / 60)); return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`; };

/** Above the Review Queue: clips that went up on YouTube Shorts by themselves, while they're still in ClipForge. */
export function AutoPosted() {
  const toast = useToast();
  const a = useData(() => api<AutoState>('/api/autopost'), [], false);
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => { tick(x => x + 1); }, 30000); const r = setInterval(() => a.reload(), 60000); return () => { clearInterval(t); clearInterval(r); }; }, [a.reload]);
  const items = a.data?.recent || [];
  if (!items.length) return null;
  const keep = async (id: number, k: boolean) => { await api(`/api/clips/${id}/autopost-keep`, { method: 'POST', body: { keep: k } }); toast(k ? 'Kept in ClipForge' : 'It will be deleted after 2 hours'); a.reload(); };
  return (
    <Card className="mb-6 !p-0">
      <div className="flex flex-wrap items-center gap-2 border-b border-ink-700 px-4 py-3">
        <Rocket className="size-4 text-brand-300" /><h3 className="flex-1 font-semibold text-white">Posted to YouTube Shorts by itself</h3>
        <span className="text-[12.5px] text-zinc-500">Don’t like one? Delete it on YouTube, then fix it here and post it yourself before it’s deleted.</span>
      </div>
      <div className="divide-y divide-ink-800">{items.map(c => (
        <div key={c.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
          <div className="aspect-[9/16] w-[46px] shrink-0 rounded-md border border-ink-700 bg-ink-800 bg-cover bg-center" style={c.has_thumb ? { backgroundImage: `url(/media/clipthumb/${c.id}?v=${c.version})` } : undefined} />
          <div className="min-w-0 flex-1">
            <div className="truncate text-[14px] font-semibold text-white" title={c.title}>{c.title}</div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[12.5px] text-zinc-400">
              <span className="num font-bold" style={{ color: heat(c.score) }}>{c.score}</span>
              {c.confidence != null && <Chip title="How sure the AI was that the hook and caption are engaging and match the clip"><Sparkles className="mr-1 inline size-3" />{c.confidence}% sure</Chip>}
              {c.status === 'done' ? <Chip tone="ok">Posted {ago(c.posted)}</Chip> : <Chip tone="warn">{c.message || 'Uploading…'}</Chip>}
              {c.after && <Chip tone="brand" title="A standout live moment: it didn’t wait for a posting time"><Zap className="mr-1 inline size-3" />{c.after} after it happened</Chip>}
              {c.kept ? <Chip tone="brand">Kept in ClipForge</Chip> : c.delete_at ? <span>Deleted from ClipForge at <strong className="text-zinc-200">{clock(c.delete_at)}</strong> ({left(c.delete_at)} left)</span> : null}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {c.url && <LinkButton size="sm" variant="primary" href={c.url} target="_blank" rel="noopener"><ExternalLink className="size-3.5" />Open on YouTube</LinkButton>}
            <LinkButton size="sm" href={'#/clip/' + c.id}><Pencil className="size-3.5" />Fix and post myself</LinkButton>
            <LinkButton size="sm" variant="quiet" href="#/handpost"><Smartphone className="size-3.5" />TikTok / Instagram</LinkButton>
            {c.kept ? <Button size="sm" variant="quiet" onClick={() => keep(c.id, false)}><PinOff className="size-3.5" />Delete after 2 hours</Button>
              : <Button size="sm" variant="quiet" onClick={() => keep(c.id, true)}><Pin className="size-3.5" />Keep in ClipForge</Button>}
          </div>
        </div>))}</div>
    </Card>
  );
}

/** Above the Review Queue: what the AI is doing with the clips in it. */
export function AiQueue() {
  const a = useData(() => api<AutoState>('/api/autopost'), [], false);
  useEffect(() => { const r = setInterval(() => a.reload(), 60000); return () => clearInterval(r); }, [a.reload]);
  const t = a.data?.triage;
  if (!t?.on) return null;
  const doing = [t.posting && `${t.posting} waiting to post`, t.checking && `${t.checking} being checked`, t.fixing && `${t.fixing} getting a new hook`, t.deleted_today && `${t.deleted_today} deleted in the last day`].filter(Boolean).join(' · ');
  return (
    <Card className="mb-6 flex flex-wrap items-center gap-2 !py-3">
      <Sparkles className="size-4 text-brand-300" /><h3 className="font-semibold text-white">The AI is running this queue</h3>
      <span className="flex-1 text-[12.5px] text-zinc-400">{doing || 'Nothing for it to do right now'}</span>
    </Card>
  );
}

/** Publishing page: the switch and settings for posting top clips by themselves, and the latest caption checks. */
export function AutoPostCard() {
  const toast = useToast();
  const a = useData(() => api<AutoState>('/api/autopost'), [], false);
  const [f, setF] = useState<Record<string, string> | null>(null);
  useEffect(() => { if (a.data && !f) setF(a.data.settings); }, [a.data, f]);
  if (!a.data || !f) return null;
  const s = a.data;
  const save = async (body: Record<string, string>) => { try { await api('/api/settings', { method: 'PUT', body }); toast('Saved'); a.reload(); } catch (ex) { toast((ex as Error).message, true); } };
  return (
    <Card className="mb-8 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2"><Rocket className="size-5 text-brand-300" /><h2 className="flex-1 text-lg font-semibold text-white">Post top clips to YouTube Shorts by themselves</h2>
        {s.on ? <Chip tone="ok">On · {s.posted_today} today</Chip> : <Chip>Off</Chip>}</div>
      <Check checked={s.on} onChange={v => { setF({ ...f, top_auto: v ? '1' : '0' }); save({ top_auto: v ? '1' : '0' }); }}>Post a clip by itself when it scores {f.top_auto_score}+ and the AI is sure its hook and caption are engaging and match what’s said and what’s on screen</Check>
      {s.on && <Check checked={f.queue_auto !== '0'} onChange={v => { setF({ ...f, queue_auto: v ? '1' : '0' }); save({ queue_auto: v ? '1' : '0' }); }}>Keep the Review Queue clear: write a new hook when one fails the check, and delete clips that still can’t post</Check>}
      {s.on && s.needs.length > 0 && <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-[13px] text-amber-200">Nothing can be posted until: {s.needs.join(' ')}</div>}
      <Muted>Only clips made after you switched this on. You get a phone alert with the link for every post. The clip stays in ClipForge for {Math.round(+f.top_keep_minutes / 60 * 10) / 10} hours (on top of the Review Queue) so you can delete the post, fix the clip and post it yourself, then it’s deleted. With TikTok connected above, each post goes to TikTok too. Instagram stays in Post by hand.</Muted>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Lowest score (80+)"><Input type="number" min={80} max={100} value={f.top_auto_score} onChange={e => setF({ ...f, top_auto_score: e.target.value })} /></Field>
        <Field label="How sure the AI must be (70+ %)"><Input type="number" min={70} max={100} value={f.top_auto_confidence} onChange={e => setF({ ...f, top_auto_confidence: e.target.value })} /></Field>
        <Field label="Keep in ClipForge after posting"><Select value={f.top_keep_minutes} onChange={e => setF({ ...f, top_keep_minutes: e.target.value })} options={[['60', '1 hour'], ['90', '1.5 hours'], ['120', '2 hours'], ['180', '3 hours']]} /></Field>
        <Field label="YouTube visibility"><Select value={f.top_yt_privacy} onChange={e => setF({ ...f, top_yt_privacy: e.target.value })} options={[['public', 'Public'], ['unlisted', 'Unlisted'], ['private', 'Private']]} /></Field>
        <Field label="Most a day"><Input type="number" min={1} max={50} value={f.top_daily_max} onChange={e => setF({ ...f, top_daily_max: e.target.value })} /></Field>
      </div>
      <div className="flex flex-col gap-3 rounded-xl border border-ink-700 bg-ink-850 p-4">
        <Check checked={f.instant !== '0'} onChange={v => { setF({ ...f, instant: v ? '1' : '0' }); save({ instant: v ? '1' : '0' }); }}>Post standout live moments straight away</Check>
        <Muted>A clip from a stream that is live now goes up as soon as it’s ready and checked, outside your posting times too, when it’s rated {f.instant_score} or more. The rating is the clip’s score plus up to 15 points for how hard live chat reacted. The moment has to be under 2 hours old, and at most 5 a day skip the line.</Muted>
        {f.instant !== '0' && <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Lowest rating (85+)"><Input type="number" min={85} max={100} value={f.instant_score} onChange={e => setF({ ...f, instant_score: e.target.value })} /></Field>
        </div>}
      </div>
      <div className="flex flex-col gap-3 rounded-xl border border-ink-700 bg-ink-850 p-4">
        <Check checked={f.video_more !== '0'} onChange={v => { setF({ ...f, video_more: v ? '1' : '0' }); save({ video_more: v ? '1' : '0' }); }}>Make more clips from campaigns about one video or stream</Check>
        <Muted>That one video is all there is to clip, so ClipForge takes every good moment from it, with a lower score than usual, and posts those clips first. The campaign’s own rules still apply. Campaigns that follow a creator’s streams keep the normal bar.</Muted>
        {f.video_more !== '0' && <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Lowest score (50+)"><Input type="number" min={50} max={100} value={f.video_score} onChange={e => setF({ ...f, video_score: e.target.value })} /></Field>
          <Field label="How sure the AI must be (60+ %)"><Input type="number" min={60} max={100} value={f.video_confidence} onChange={e => setF({ ...f, video_confidence: e.target.value })} /></Field>
          <Field label="Most clips from the video"><Input type="number" min={1} max={40} value={f.video_max} onChange={e => setF({ ...f, video_max: e.target.value })} /></Field>
        </div>}
      </div>
      <div><Button variant="primary" onClick={() => { if (+f.instant_score < 85) { toast('For live moments, use a rating of at least 85.', true); return; } if (+f.video_score < 50 || +f.video_confidence < 60) { toast('For one-video campaigns, use a score of at least 50 and at least 60% sure.', true); return; } if (+f.top_auto_score < 80 || +f.top_auto_confidence < 70) { toast('Use a score of at least 80 and at least 70% sure.', true); return; } const { top_auto: _t, top_auto_since: _s, ...rest } = f; save(rest); }}>Save</Button></div>
      {s.checks.length > 0 && <div>
        <h3 className="mb-2 text-[13px] font-semibold text-white">Latest caption checks</h3>
        <div className="flex flex-col divide-y divide-ink-800 text-[13px]">{s.checks.map(k => (
          <div key={k.clip_id} className="py-2">
            <div className="flex flex-wrap items-center gap-2"><span className={k.ok ? 'text-emerald-400' : 'text-red-400'}>{k.ok ? '✓' : '✗'}</span>
              <a href={'#/clip/' + k.clip_id} className="min-w-0 flex-1 truncate text-zinc-100 hover:text-brand-300">{k.title}</a>
              <span className="num" style={{ color: heat(k.score) }}>{k.score}</span>{k.confidence != null && k.confidence > 0 && <Chip>{k.confidence}% sure</Chip>}{k.posted && <Chip tone="ok">posted</Chip>}</div>
            {!k.ok && k.problems.length > 0 && <div className="mt-0.5 pl-5 text-zinc-400">Not posted: {k.problems.join('; ')}.</div>}
            {k.screen && <div className="mt-0.5 pl-5 text-zinc-500">On screen: {k.screen}</div>}
          </div>))}</div>
      </div>}
    </Card>
  );
}
