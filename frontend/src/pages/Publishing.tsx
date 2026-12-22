import { BellRing, CalendarClock, Copy, Send, Smartphone } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { AutoPostCard } from '../components/AutoPosted';
import { PostTimesCard } from '../components/PostTimes';
import { ScheduledPosts } from '../components/Scheduled';
import { Button, Card, Check, Chip, Collapse, Field, Input, LinkButton, Loading, Muted, PageHeader, Select } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { ago, copyText, PLAT } from '../services/format';
import type { Connection, Settings } from '../types';

type Job = { id: number; clip_id: number; platform: string; status: string; url: string | null; message: string; created: number; attempts: number | null; max_attempts: number | null; next_try: number | null; stage: string | null; mode: string | null; title: string | null };
type Schedule = { target: number; post_times: boolean; window: [number, number]; slots: number[]; posted_today: number; ready_now: number; next_post: number | null; note: string };
type Alerts = { enabled: boolean; all: boolean; topic: string; server: string; web_url: string; ios_app: string; android_app: string; app: 'bark' | 'ntfy'; bark_connected: boolean; bark_app: string; bark_hint: string };
type PubState = { schedule: Schedule; mode: string; gates: { label: string; ok: boolean; detail: string }[]; would_post: { clip_id: number; title: string; platform: string }[]; jobs: Job[]; settings: Record<string, string> };
const MODES: [string, string, string][] = [
  ['manual_review', 'Manual review', 'ClipForge uploads only clips you approved, and only when you press Publish. Recommended.'],
  ['campaign_auto', 'Campaign automation', 'ClipForge may post clips by itself for campaigns you joined and marked OK for automatic posting, but only when every check below passes.'],
  ['full_manual', 'Full manual', 'ClipForge never uploads. Export each clip and post it yourself, then mark it as posted.'],
];

const hourLabel = (h: number) => h === 0 || h === 24 ? 'midnight' : h === 12 ? 'noon' : h < 12 ? `${h} am` : `${h - 12} pm`;
const HOURS: [string, string][] = Array.from({ length: 25 }, (_, h) => [String(h), hourLabel(h)]);
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

function ScheduleBox({ s }: { s: Schedule }) {
  const now = Date.now() / 1000;
  return (
    <div className="rounded-xl border border-ink-600 bg-ink-850 p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2"><CalendarClock className="size-4 text-brand-300" /><h3 className="flex-1 text-[14px] font-semibold text-white">Today’s plan</h3>
        <Chip tone={s.posted_today >= s.target ? 'ok' : undefined}>{s.posted_today} of {s.target} posted</Chip>
        {s.next_post && <Chip tone="brand">next {s.next_post <= now + 60 ? 'within a minute' : 'at ' + clock(s.next_post)}</Chip>}</div>
      <div className="mb-3 flex flex-wrap gap-1.5">{s.slots.map((t, i) => (
        <span key={t} title={clock(t)} className={`rounded-md px-2 py-0.5 text-[11.5px] ${i < s.posted_today ? 'bg-emerald-500/15 text-emerald-300' : t <= now ? 'bg-amber-500/10 text-amber-300' : 'bg-ink-800 text-zinc-400'}`}>{clock(t)}</span>))}</div>
      <Muted>{s.note}</Muted>
      <Muted className="mt-1">One clip goes out per time, to every platform it’s allowed on. Your Mac has to be on and ClipForge open for a post to go out; a missed time is caught up later the same day, at least 15 minutes apart.</Muted>
    </div>
  );
}

type CrAuto = { url: string; token_set: boolean; on: boolean; ready: boolean; handed_over: number };

function ContentRewardsCard() {
  const toast = useToast();
  const c = useData(() => api<CrAuto>('/api/cr-autosubmit'), [], false);
  const [url, setUrl] = useState<string | null>(null);
  const [tok, setTok] = useState('');
  const [busy, setBusy] = useState(false);
  if (!c.data) return <Card><Loading /></Card>;
  const d = c.data;
  const save = async (body: Record<string, string>, done = 'Saved') => { try { await api('/api/settings', { method: 'PUT', body }); toast(done); setTok(''); setUrl(null); c.reload(); } catch (ex) { toast((ex as Error).message, true); } };
  const test = async () => { setBusy(true); try { await api('/api/cr-autosubmit/test', { method: 'POST' }); toast('Sent. Claude will say the test arrived in its thread.'); } catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); } };
  return (
    <Card className="mb-8 flex flex-col gap-4">
      <div className="flex items-center gap-2"><Send className="size-5 text-brand-300" /><h2 className="flex-1 text-lg font-semibold text-white">Claude submits to Content Rewards</h2>
        <Chip tone={d.ready ? 'ok' : undefined}>{d.ready ? 'On' : d.url && d.token_set && !d.on ? 'Off' : 'Not set up'}</Chip></div>
      <Muted>Content Rewards only takes a clip in the first 30 minutes after it’s posted. When a clip for a Content Rewards campaign goes up, ClipForge tells Claude straight away, and Claude submits it for you in your Chrome (where you’re signed in). Keep your Mac on with Chrome open and the Claude in Chrome extension connected. Reach campaigns (reachclipping.com) aren’t included.</Muted>
      {!d.ready && <ol className="ml-5 list-decimal space-y-1 text-[13px] text-zinc-300">
        <li>Open <a className="font-semibold text-brand-300" href="https://claude.ai/code/routines" target="_blank" rel="noopener">claude.ai/code/routines</a> and open <strong className="text-white">Submit new posts to Content Rewards (new)</strong>.</li>
        <li>Press <strong className="text-white">Add another trigger</strong>, pick <strong className="text-white">API</strong>, then <strong className="text-white">Generate token</strong>.</li>
        <li>Copy the address and the token (the token is only shown once) and paste them here.</li>
      </ol>}
      <Field label="Address" hint="starts with https://api.anthropic.com/v1/claude_code/"><Input value={url ?? d.url} onChange={e => setUrl(e.target.value)} placeholder="https://api.anthropic.com/v1/claude_code/routines/…/fire" /></Field>
      <Field label="Token" hint={d.token_set ? '(saved, paste a new one to replace it)' : undefined}><Input type="password" value={tok} onChange={e => setTok(e.target.value)} placeholder={d.token_set ? '••••••••' : 'sk-ant-oat01-…'} /></Field>
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" onClick={() => save({ cr_fire_url: (url ?? d.url).trim(), cr_fire_token: tok.trim(), cr_auto_submit: '' }, 'Saved. New Content Rewards posts go to Claude.')}>Save</Button>
        {d.ready && <Button disabled={busy} onClick={test}>Send a test</Button>}
        {d.url && d.token_set && <Button variant="quiet" onClick={() => save({ cr_auto_submit: d.on ? 'off' : '' }, d.on ? 'Turned off' : 'Turned on')}>{d.on ? 'Turn off' : 'Turn on'}</Button>}
      </div>
      {d.handed_over > 0 && <Muted>{d.handed_over} clip{d.handed_over === 1 ? '' : 's'} handed to Claude so far.</Muted>}
      <Collapse title="Is this private?"><Muted>The token works like a password for that one Claude task, so keep it to yourself. ClipForge only ever sends it to api.anthropic.com, with the post link and campaign. Claude never sees your Content Rewards password: it uses the sign-in already in your Chrome.</Muted></Collapse>
    </Card>
  );
}

function AlertsCard() {
  const toast = useToast();
  const a = useData(() => api<Alerts>('/api/alerts'), [], false);
  const [busy, setBusy] = useState(false);
  const [paste, setPaste] = useState('');
  const [useNtfy, setUseNtfy] = useState(false);
  if (!a.data) return <Card><Loading /></Card>;
  const d = a.data;
  const set = async (body: Record<string, string>) => { try { await api('/api/settings', { method: 'PUT', body }); a.reload(); } catch (ex) { toast((ex as Error).message, true); } };
  const test = async () => { setBusy(true); try { await api('/api/alerts/test', { method: 'POST' }); toast('Test alert sent. Check your phone.'); } catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); } };
  const connect = async () => {
    setBusy(true);
    try { await api('/api/alerts/bark', { method: 'POST', body: { url: paste } }); setPaste(''); a.reload(); toast('Connected. A test notification is on its way to your iPhone.'); }
    catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); }
  };
  const bark = d.app === 'bark';
  const showNtfy = useNtfy || (!bark && d.enabled && !d.bark_connected);
  const toggles = (
    <div className="flex flex-col gap-2">
      <Check checked={d.enabled} onChange={v => set({ phone_alerts: v ? '1' : '0' })}>Send me a phone alert when a clip is posted to YouTube or submitted to Content Rewards</Check>
      <Check checked={d.all} disabled={!d.enabled} onChange={v => set({ phone_alerts_all: v ? '1' : '0' })}>Also send everything else, on the phone and the Mac (failed posts, clips ready to review, campaign reminders)</Check>
    </div>
  );
  return (
    <Card className="flex flex-col gap-4">
      <div className="flex items-center gap-2"><BellRing className="size-5 text-brand-300" /><h2 className="flex-1 text-lg font-semibold text-white">Phone alerts</h2>{d.enabled ? <Chip tone="ok">On{bark ? ' · iPhone' : ''}</Chip> : <Chip>Off</Chip>}</div>
      {bark ? <>
        <Muted>Alerts arrive as normal iPhone notifications on your lock screen, through the free Bark app. You don’t need to open it.</Muted>
        {toggles}
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" busy={busy} onClick={test}><Smartphone className="size-4" />Send a test alert</Button>
          <Button variant="quiet" onClick={async () => { if (!confirm('Stop sending alerts to this iPhone?')) return; await api('/api/alerts/bark', { method: 'DELETE' }); a.reload(); }}>Disconnect iPhone</Button>
        </div>
        <Collapse title="Not getting them?"><Muted>On the iPhone open Settings, then Notifications, then Bark, and make sure Allow Notifications, Lock Screen and Banners are on. If Bark was reinstalled, its address changes: press Disconnect iPhone and paste the new one. Your Mac has to be on with ClipForge open for alerts to go out.</Muted></Collapse>
      </> : <>
        <Muted>Get a normal iPhone notification for new clips to review, every post and anything that fails. Free, no account, takes a minute.</Muted>
        <ol className="flex list-decimal flex-col gap-2 pl-5 text-[13.5px] text-zinc-300">
          <li>On your iPhone, install the free <a className="font-semibold text-brand-300" href={d.bark_app} target="_blank" rel="noopener">Bark</a> app and open it. Tap <strong className="text-white">Allow</strong> when it asks about notifications.</li>
          <li>Bark shows a web address starting with <span className="font-mono text-zinc-100">https://api.day.app/</span>. Tap the copy button next to it. Your Mac can paste what your iPhone copied, or send it to yourself.</li>
          <li>Paste it here and press <strong className="text-white">Connect</strong>. Your iPhone gets a test notification straight away.</li>
        </ol>
        <div className="flex gap-2">
          <Input className="flex-1" placeholder="https://api.day.app/…" value={paste} onChange={e => setPaste(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && paste.trim()) connect(); }} />
          <Button variant="primary" busy={busy} disabled={!paste.trim()} onClick={connect}><Smartphone className="size-4" />Connect</Button>
        </div>
        <Collapse title="On Android, or want to keep using ntfy?" open={showNtfy} onToggle={setUseNtfy}>
          <div className="flex flex-col gap-3">
            <Muted>On iPhone the ntfy app often only shows alerts once you open it, which is why Bark is recommended there. On Android ntfy works well.</Muted>
            <ol className="flex list-decimal flex-col gap-2 pl-5 text-[13.5px] text-zinc-300">
              <li>Install the free <strong className="text-white">ntfy</strong> app (<a className="text-brand-300" href={d.android_app} target="_blank" rel="noopener">Android</a>, <a className="text-brand-300" href={d.ios_app} target="_blank" rel="noopener">iPhone</a>) and allow notifications.</li>
              <li>Tap <strong className="text-white">+</strong> and subscribe to this name. Tap it to copy.
                <button type="button" onClick={async () => toast((await copyText(d.topic)) ? 'Copied' : 'Could not copy')} className="mt-1.5 flex w-full items-center gap-2 rounded-lg bg-ink-850 px-3 py-2 text-left font-mono text-[13px] text-zinc-100 hover:bg-ink-800"><Copy className="size-3.5 shrink-0" />{d.topic}</button></li>
              <li>Switch alerts on below and press <strong className="text-white">Send a test alert</strong>.</li>
            </ol>
            {toggles}
            <div className="flex flex-wrap gap-2">
              <Button busy={busy} onClick={test}><Smartphone className="size-4" />Send a test alert</Button>
              <Button variant="quiet" onClick={async () => { if (!confirm('Make a new topic name? Your phone will stop getting alerts until you subscribe to the new name.')) return; await api('/api/alerts/new-topic', { method: 'POST' }); a.reload(); toast('New name made. Subscribe to it in the ntfy app.'); }}>Make a new name</Button>
            </div>
          </div>
        </Collapse>
      </>}
      <Collapse title="Is this private?"><Muted>Your Bark address and ntfy name work like passwords: anyone who has one could send you alerts or read ntfy ones, so keep them to yourself. Alerts only say which clip is ready or went where, never your sign-ins.</Muted></Collapse>
    </Card>
  );
}

function ModeCard({ st, reload }: { st: PubState; reload: () => void }) {
  const toast = useToast();
  const [f, setF] = useState({ auto_min_outcomes: st.settings.auto_min_outcomes || '30', auto_min_score: st.settings.auto_min_score || '80', daily_posts: st.settings.daily_posts || String(st.schedule.target), post_from: st.settings.post_from || String(st.schedule.window[0]), post_until: st.settings.post_until || String(st.schedule.window[1]), auto_yt_privacy: st.settings.auto_yt_privacy || 'private', auto_tt_privacy: st.settings.auto_tt_privacy || 'SELF_ONLY' });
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
        <Muted>Each clip must also: belong to a campaign you joined and marked “OK to post automatically”, pass the quality check, get a Viral Judge “publish” verdict at or above the minimum, and not be posted there already.</Muted>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Decisions needed first (30+)"><Input type="number" min={30} value={f.auto_min_outcomes} onChange={e => setF({ ...f, auto_min_outcomes: e.target.value })} /></Field>
          <Field label="Lowest Viral Judge score (70+)"><Input type="number" min={70} max={100} value={f.auto_min_score} onChange={e => setF({ ...f, auto_min_score: e.target.value })} /></Field>
          <Field label="Clips to post a day"><Input type="number" min={1} max={24} value={f.daily_posts} onChange={e => setF({ ...f, daily_posts: e.target.value })} /></Field>
          {!st.schedule.post_times && <><Field label="Post from"><Select value={f.post_from} onChange={e => setF({ ...f, post_from: e.target.value })} options={HOURS.slice(0, 24)} /></Field>
          <Field label="Post until"><Select value={f.post_until} onChange={e => setF({ ...f, post_until: e.target.value })} options={HOURS.slice(1)} /></Field></>}
          <Field label="YouTube visibility"><Select value={f.auto_yt_privacy} onChange={e => setF({ ...f, auto_yt_privacy: e.target.value })} options={[['private', 'Private'], ['unlisted', 'Unlisted'], ['public', 'Public']]} /></Field>
          <Field label="TikTok audience"><Select value={f.auto_tt_privacy} onChange={e => setF({ ...f, auto_tt_privacy: e.target.value })} options={[['SELF_ONLY', 'Only me'], ['MUTUAL_FOLLOW_FRIENDS', 'Friends'], ['PUBLIC_TO_EVERYONE', 'Everyone']]} /></Field>
        </div>
        <div><Button variant="primary" onClick={() => { if (+f.auto_min_outcomes < 30 || +f.auto_min_score < 70) { toast('Use at least 30 decisions and a minimum score of 70.', true); return; } if (+f.post_until <= +f.post_from) { toast('“Post until” must be later than “Post from”.', true); return; } save(f); }}>Save automation settings</Button></div>
        <ScheduleBox s={st.schedule} />
        {st.would_post.length > 0 && <div><h3 className="mb-1 text-[13px] font-semibold text-white">Ready to post at the next time slot (best clips first)</h3>{st.would_post.map(w => <div key={w.clip_id + w.platform} className="text-[13px] text-zinc-300">• {w.title} → {PLAT[w.platform]}</div>)}</div>}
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

type Tt = { connected: boolean; account: string | null; problem: string | null; auto: boolean; last_day: number; max_day: number; key_page: string; channels_page: string; choose?: { id: string; name: string }[] };

/** TikTok through Buffer's free plan: no TikTok developer app. The old way (your own app) is tucked away below. */
function TikTokCard({ c, s, reload }: { c: Connection; s: Settings; reload: () => void }) {
  const toast = useToast();
  const d = useData(() => api<Tt>('/api/tiktok-buffer'), [], false);
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [choose, setChoose] = useState<{ id: string; name: string }[]>([]);
  if (!d.data) return <Card><Loading /></Card>;
  const t = d.data;
  const connect = async (channel?: string) => {
    setBusy(true);
    try {
      const r = await api<Tt>('/api/tiktok-buffer', { method: 'POST', body: { key: key.trim(), channel } });
      setChoose(r.choose || []);
      if (!r.choose) { setKey(''); toast('TikTok is connected'); reload(); }
      d.reload();
    } catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); }
  };
  const own = c.connected && !t.connected;
  const link = 'font-semibold text-brand-300', b = 'text-white';
  return (
    <Card className="flex flex-col gap-3">
      <div className="flex items-center gap-2"><h2 className="flex-1 text-lg font-semibold text-white">TikTok</h2>{t.problem ? <Chip tone="bad">Needs you</Chip> : c.connected ? <Chip tone="ok">Connected as {c.account}</Chip> : <Chip>Not connected</Chip>}</div>
      {t.problem && <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-[13px] text-amber-200">{t.problem} <a className={link} href={t.channels_page} target="_blank" rel="noopener">Open Buffer</a></div>}
      {t.connected && <>
        <Check checked={t.auto} onChange={async v => { try { await api('/api/settings', { method: 'PUT', body: { tt_auto: v ? '1' : '0' } }); d.reload(); } catch (ex) { toast((ex as Error).message, true); } }}>Post to TikTok by itself: every clip ClipForge puts on YouTube goes to TikTok too</Check>
        <Muted>{t.last_day} posted in the last 24 hours (TikTok allows {t.max_day}). Posts are public. Clips from a campaign get TikTok’s “Paid partnership” label, which TikTok requires for paid clips.</Muted>
      </>}
      {!t.connected && !own && <>
        <Muted>Free, and you don’t need a TikTok developer app. Buffer is a posting service TikTok has approved: it holds the TikTok sign-in, and ClipForge hands it your clips.</Muted>
        <ol className="flex list-decimal flex-col gap-2 pl-5 text-[13.5px] text-zinc-300">
          <li>Open <a className={link} href="https://buffer.com" target="_blank" rel="noopener">buffer.com</a> and sign up. Stay on the <strong className={b}>Free</strong> plan.</li>
          <li>Open <a className={link} href={t.channels_page} target="_blank" rel="noopener">Buffer’s channels page</a>, pick <strong className={b}>TikTok</strong>, sign in to your TikTok and allow it.</li>
          <li>Open <a className={link} href={t.key_page} target="_blank" rel="noopener">Buffer’s API page</a>, make a new key with <strong className={b}>every box ticked</strong>, and copy it.</li>
          <li>Paste the key here and press <strong className={b}>Connect</strong>.</li>
        </ol>
      </>}
      {(!t.connected || t.problem) && !own && <div className="flex gap-2">
        <Input className="flex-1" type="password" autoComplete="off" placeholder={t.connected ? 'Only if you made a new Buffer key' : 'Buffer key'} value={key} onChange={e => setKey(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && key.trim()) connect(); }} />
        <Button variant="primary" busy={busy} disabled={!t.connected && !key.trim()} onClick={() => connect()}>{t.connected ? 'Check again' : 'Connect'}</Button>
      </div>}
      {choose.length > 0 && <div className="flex flex-wrap items-center gap-2 text-[13px] text-zinc-300">Which TikTok account?{choose.map(x => <Button key={x.id} size="sm" disabled={busy} onClick={() => connect(x.id)}>{x.name}</Button>)}</div>}
      {t.connected && <div><Button variant="danger" onClick={async () => { if (!confirm('Disconnect TikTok?')) return; await api('/api/connections/tiktok', { method: 'DELETE' }); d.reload(); reload(); }}>Disconnect</Button></div>}
      {!t.connected && <Collapse title="Use your own TikTok developer app instead (hard)" open={own}><ConnCard c={c} s={s} reload={() => { d.reload(); reload(); }} /></Collapse>}
      <Collapse title="Is this private?"><Muted>The key is stored encrypted on this Mac and only ever sent to Buffer. Buffer gets the clips you post and their captions. You can delete the key in Buffer at any time.</Muted></Collapse>
    </Card>
  );
}

export default function Publishing() {
  const toast = useToast();
  const loc = useLocation();
  const conns = useData(() => api<Connection[]>('/api/connections'), [], false);
  const s = useData(() => api<Settings>('/api/settings'), [], false);
  const pubs = useData(() => api<PubState>('/api/publishing'));
  const [times, setTimes] = useState(0);
  useEffect(() => {
    const q = new URLSearchParams(loc.search);
    if (q.get('connected')) toast('Connected ' + (PLAT[q.get('connected')!] || q.get('connected')));
    if (q.get('error')) toast(q.get('error')!, true);
  }, [loc.search, toast]);
  if (!conns.data || !s.data || !pubs.data) return <Loading />;
  const reload = () => { conns.reload(); s.reload(); };
  return (
    <>
      <PageHeader title="Publishing" sub="Connect your own accounts, and see everything ClipForge has published. Nothing is posted without your approval, except top clips if you switch that on below. Your keys and sign-ins stay on this Mac, encrypted." />
      <div className="mb-8 grid gap-4 lg:grid-cols-2">{conns.data.filter(c => c.platform !== 'tiktok').map(c => <ConnCard key={c.platform} c={c} s={s.data!} reload={reload} />)}
        <TikTokCard c={conns.data.find(c => c.platform === 'tiktok')!} s={s.data} reload={reload} />
        <Card className="flex flex-col gap-2"><div className="flex items-center gap-2"><h2 className="flex-1 text-lg font-semibold text-white">Instagram Reels</h2><Chip>Post by hand</Chip></div>
          <Muted>Instagram’s official Content Publishing API needs a Business or Creator account linked to a Facebook Page, a Meta app, and the video at a public web address, which an app running on your Mac doesn’t have. So ClipForge doesn’t upload to Instagram: export the clip, post it in Instagram, then press “I posted it” in the Publish window to keep track.</Muted></Card>
      </div>
      <PostTimesCard onChange={() => { setTimes(n => n + 1); pubs.reload(); }} />
      <ScheduledPosts settings refresh={times} />
      <AutoPostCard />
      <ContentRewardsCard />
      <div className="mb-8 grid gap-4 xl:grid-cols-[3fr_2fr]"><ModeCard st={pubs.data} reload={pubs.reload} /><div><AlertsCard /></div></div>
      <h2 className="mb-3 text-lg font-semibold text-white">Publishing jobs</h2>
      <Card>
        {!pubs.data.jobs.length ? <Muted>Nothing published yet.</Muted> : <div className="flex flex-col divide-y divide-ink-700">{pubs.data.jobs.map(p => (
          <div key={p.id} className="flex flex-wrap items-center gap-3 py-2.5 text-[13px]">
            <Chip tone={p.status === 'done' ? 'ok' : p.status === 'error' ? 'bad' : p.status === 'cancelled' ? undefined : 'warn'}>{PLAT[p.platform] || p.platform}</Chip>
            <a href={'#/clip/' + p.clip_id} className="min-w-0 flex-1 truncate text-zinc-100 hover:text-brand-300">{p.title || 'Clip ' + p.clip_id}</a>
            {p.mode === 'auto' && <Chip tone="brand">automatic</Chip>}{p.mode === 'auto_tt' && <Chip tone="brand">automatic</Chip>}{p.mode === 'scheduled' && <Chip tone="brand">scheduled</Chip>}{p.mode === 'by_hand' && <Chip>by hand</Chip>}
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
