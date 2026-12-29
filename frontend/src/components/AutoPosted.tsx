import { ExternalLink, Pencil, Pin, PinOff, Rocket, Smartphone, Sparkles, Zap } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Button, Card, Check, Chip, Field, Input, LinkButton, Muted, Select } from './ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, heat } from '../services/format';

export type AutoRecent = { id: number; title: string; score: number; version: number; has_thumb: boolean; posted: number; status: string | null; url: string | null; message: string | null; goes: boolean; kept: boolean; after: string; confidence: number | null };
type Check_ = { clip_id: number; title: string; score: number; ok: boolean; confidence: number | null; problems: string[]; screen: string | null; checked: number | null; posted: boolean };
export type AutoState = { settings: Record<string, string>; on: boolean; needs: string[]; youtube: boolean; checks: Check_[]; recent: AutoRecent[]; triage: Triage };
type Triage = { on: boolean; posting: number; checking: number; fixing: number; deleted_today: number };


/** Above the Review Queue: clips that went up on YouTube Shorts by themselves, while they're still in ClipForge. */
export function AutoPosted() {
  const toast = useToast();
  const a = useData(() => api<AutoState>('/api/autopost'), [], false);
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => { tick(x => x + 1); }, 30000); const r = setInterval(() => a.reload(), 60000); return () => { clearInterval(t); clearInterval(r); }; }, [a.reload]);
  const items = a.data?.recent || [];
  if (!items.length) return null;
  const keep = async (id: number, k: boolean) => { await api(`/api/clips/${id}/autopost-keep`, { method: 'POST', body: { keep: k } }); toast(k ? 'Kept in ClipForge' : 'Its video goes once it’s posted everywhere'); a.reload(); };
  return (
    <Card className="mb-6 !p-0">
      <div className="flex flex-wrap items-center gap-2 border-b border-ink-700 px-4 py-3">
        <Rocket className="size-4 text-brand-300" /><h3 className="flex-1 font-semibold text-white">Posted to YouTube Shorts by itself</h3>
        <span className="text-[12.5px] text-zinc-500">Don’t like one? Delete it on YouTube. Press “Keep in ClipForge” first if you want to fix it and post it yourself.</span>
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
              {c.kept ? <Chip tone="brand">Kept in ClipForge</Chip> : c.goes ? <span>Its video leaves your Mac once it’s posted everywhere</span> : null}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {c.url && <LinkButton size="sm" variant="primary" href={c.url} target="_blank" rel="noopener"><ExternalLink className="size-3.5" />Open on YouTube</LinkButton>}
            <LinkButton size="sm" href={'#/clip/' + c.id}><Pencil className="size-3.5" />Fix and post myself</LinkButton>
            <LinkButton size="sm" variant="quiet" href="#/handpost"><Smartphone className="size-3.5" />TikTok / Instagram</LinkButton>
            {c.kept ? <Button size="sm" variant="quiet" onClick={() => keep(c.id, false)}><PinOff className="size-3.5" />Don’t keep</Button>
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
        {s.on ? <Chip tone="ok">On</Chip> : <Chip>Off</Chip>}</div>
      <Check checked={s.on} onChange={v => { setF({ ...f, top_auto: v ? '1' : '0' }); save({ top_auto: v ? '1' : '0' }); }}>Post a clip by itself when it scores {f.campaign_score}+ from a campaign, or {f.top_auto_score}+ without one, and the AI is sure its hook and caption are engaging and match what’s said and what’s on screen</Check>
      {s.on && <Check checked={f.queue_auto !== '0'} onChange={v => { setF({ ...f, queue_auto: v ? '1' : '0' }); save({ queue_auto: v ? '1' : '0' }); }}>Keep the Review Queue clear: write a new hook when one fails the check, and delete clips that still can’t post</Check>}
      {s.on && s.needs.length > 0 && <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-[13px] text-amber-200">Nothing can be posted until: {s.needs.join(' ')}</div>}
      <Muted>Campaign clips always go first: those from a campaign about one video, then the other campaigns. Clips without a campaign only go up when no campaign clip is left, or once an app has taken more than 10 posts in a day.</Muted>
      <Muted>Only clips made after you switched this on. You get a phone alert with the link for every post. Once a clip is up everywhere it goes, its video is deleted from your Mac (Settings &gt; Storage &amp; speed). With TikTok connected above, each post goes to TikTok too. Instagram stays in Post by hand.</Muted>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Lowest score, campaign clips (78+)"><Input type="number" min={78} max={100} value={f.campaign_score} onChange={e => setF({ ...f, campaign_score: e.target.value })} /></Field>
        <Field label="Lowest score, other clips (85+)"><Input type="number" min={85} max={100} value={f.top_auto_score} onChange={e => setF({ ...f, top_auto_score: e.target.value })} /></Field>
        <Field label="How sure the AI must be (70+ %)"><Input type="number" min={70} max={100} value={f.top_auto_confidence} onChange={e => setF({ ...f, top_auto_confidence: e.target.value })} /></Field>
        <Field label="YouTube visibility"><Select value={f.top_yt_privacy} onChange={e => setF({ ...f, top_yt_privacy: e.target.value })} options={[['public', 'Public'], ['unlisted', 'Unlisted'], ['private', 'Private']]} /></Field>
      </div>
      <div className="flex flex-col gap-3 rounded-xl border border-ink-700 bg-ink-850 p-4">
        <Field label="YouTube is only about (names, with commas between them)"><Input value={f.yt_only} placeholder="Everyone" onChange={e => setF({ ...f, yt_only: e.target.value })} /></Field>
        <Muted>Channels about one streamer or group tend to get more views. Clips whose streamer or campaign has one of these names go to YouTube and TikTok. All other clips go to TikTok only. Leave it empty to post every clip to YouTube.</Muted>
      </div>
      <div className="flex flex-col gap-3 rounded-xl border border-ink-700 bg-ink-850 p-4">
        <Check checked={f.instant !== '0'} onChange={v => { setF({ ...f, instant: v ? '1' : '0' }); save({ instant: v ? '1' : '0' }); }}>Post standout live moments straight away</Check>
        <Muted>A clip from a stream that is live now goes up as soon as it’s ready and checked, outside your posting times too, when it’s rated {f.instant_score} or more. The rating is the clip’s score plus up to 15 points for how hard live chat reacted. The moment has to be under 2 hours old, and no more than 5 can skip the line before midnight. They count as part of your videos for the day.</Muted>
        {f.instant !== '0' && <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Lowest rating (85+)"><Input type="number" min={85} max={100} value={f.instant_score} onChange={e => setF({ ...f, instant_score: e.target.value })} /></Field>
        </div>}
      </div>
      <div className="flex flex-col gap-3 rounded-xl border border-ink-700 bg-ink-850 p-4">
        <Check checked={f.video_more !== '0'} onChange={v => { setF({ ...f, video_more: v ? '1' : '0' }); save({ video_more: v ? '1' : '0' }); }}>Make more clips from campaigns about one video or stream</Check>
        <Muted>That one video is all there is to clip, so ClipForge takes every good moment from it and posts those clips before all others. They can wait three weeks for their turn instead of one. The campaign’s own rules still apply.</Muted>
        {f.video_more !== '0' && <div className="grid gap-3 sm:grid-cols-2">
          <Field label="How sure the AI must be (60+ %)"><Input type="number" min={60} max={100} value={f.video_confidence} onChange={e => setF({ ...f, video_confidence: e.target.value })} /></Field>
          <Field label="Most clips from the video"><Input type="number" min={1} max={40} value={f.video_max} onChange={e => setF({ ...f, video_max: e.target.value })} /></Field>
        </div>}
      </div>
      <div><Button variant="primary" onClick={() => { if (+f.instant_score < 85) { toast('For live moments, use a rating of at least 85.', true); return; } if (+f.video_confidence < 60) { toast('For one-video campaigns, use at least 60% sure.', true); return; } if (+f.campaign_score < 78 || +f.top_auto_score < 85 || +f.top_auto_confidence < 70) { toast('Use a score of at least 78 for campaign clips and 85 for other clips, and at least 70% sure.', true); return; } const { top_auto: _t, top_auto_since: _s, ...rest } = f; save(rest); }}>Save</Button></div>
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
