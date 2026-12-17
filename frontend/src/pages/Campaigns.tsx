import { useState } from 'react';
import { Link } from 'react-router-dom';
import { fmt } from '../services/format';
import { PosPicker } from '../components/clipPanels';
import { AUTO_LABEL, ProfileChip, ProfileSelect } from '../components/profiles';
import { Button, Card, Check, Chip, Collapse, ErrorText, Field, Input, Loading, Muted, PageHeader, Select, Seg, Tabs, Textarea } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api, lookups } from '../services/api';
import type { BriefAnalysis, Campaign, Creator, Lookups, Watermark } from '../types';
import { Submissions, Matches } from '../components/campaignParts';
import { ProfileLibrary } from './ClipProfiles';

const blank: Partial<Campaign> = { name: '', url: '', submit_url: '', start_date: '', end_date: '', platforms: '', min_len: 0, max_len: 0, attribution: '', hashtags: '', editing: '', restrictions: '', instructions: '', active: 1, creators: [] };

function CampaignEditor({ c, L, creators, reload }: { c: Campaign | null; L: Lookups; creators: Creator[]; reload: () => void }) {
  const toast = useToast();
  const isNew = !c;
  const [f, setF] = useState<Record<string, string>>(() => {
    const x = { ...blank, ...(c || {}) } as Record<string, unknown>;
    return Object.fromEntries(['name', 'url', 'start_date', 'end_date', 'platforms', 'min_len', 'max_len', 'attribution', 'hashtags', 'editing', 'restrictions', 'instructions', 'watermark_id', 'clip_profile',
      'payout_type', 'cpm', 'flat_fee', 'budget', 'currency', 'submit_minutes', 'brief', 'submit_url']
      .map(k => [k, x[k] == null || x[k] === 0 ? '' : String(x[k])]));
  });
  const [vid, setVid] = useState(() => ({ video_url: c?.video_url || '', video_from: c?.video_from ? fmt(c.video_from) : '', video_to: c?.video_to ? fmt(c.video_to) : '' }));
  const [oneVideo, setOneVideo] = useState(!!c?.video_url);
  const [mine, setMine] = useState<number[]>((c?.creators || []).map(x => x.id));
  const [pauseOthers, setPauseOthers] = useState(false), [err, setErr] = useState('');
  const [joined, setJoined] = useState(!!c?.joined), [autoOk, setAutoOk] = useState(!!c?.auto_publish_ok), [needsOk, setNeedsOk] = useState(c ? c.approval_required !== 0 : true);
  const [an, setAn] = useState<BriefAnalysis | null>(c?.analysis || null);
  const fill = () => {
    if (!an) return;
    const x = an.found as Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
    const n = { ...f };
    for (const k of ['min_len', 'max_len', 'cpm', 'flat_fee', 'budget', 'submit_minutes', 'payout_type', 'attribution', 'end_date']) if (x[k] != null) n[k] = String(x[k]);
    if (x.hashtags) n.hashtags = (x.hashtags as string[]).join(' ');
    if (x.platforms) n.platforms = (x.platforms as string[]).join(', ');
    if (an.donts.length && !n.restrictions) n.restrictions = an.donts.join('\n');
    if (an.dos.length && !n.editing) n.editing = an.dos.join('\n');
    setF(n); toast('Filled in from the brief. Check them, then save.');
  };
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  async function save() {
    setErr('');
    try {
      const saved = await api<Campaign>(isNew ? '/api/campaigns' : '/api/campaigns/' + c!.id, { method: isNew ? 'POST' : 'PATCH', body: { ...f, ...(oneVideo ? vid : { video_url: '', video_from: '', video_to: '' }), payout_type: f.payout_type || 'none', joined, auto_publish_ok: joined && autoOk, approval_required: needsOk } });
      if (creators.length && (mine.length || !isNew)) await api(`/api/campaigns/${saved.id}/creators`, { method: 'POST', body: { creator_ids: mine, pause_others: pauseOthers } });
      const vp = saved.video_project;
      toast(oneVideo && vp && vp.id !== c?.video_project?.id ? 'Saved. Clipping that video now: the clips land in your Review Queue.' : 'Saved'); reload();
    } catch (ex) { setErr((ex as Error).message); }
  }
  const vp = c?.video_project;
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 md:grid-cols-2"><Field label="Campaign name"><Input value={f.name} maxLength={120} onChange={set('name')} placeholder="e.g. Creator X – Content Rewards" /></Field><Field label="Campaign link"><Input type="url" value={f.url} onChange={set('url')} placeholder="Link to the campaign page" /></Field></div>
      <Field label="Submit page" hint="(where you paste your post link, e.g. the campaign on Whop. Empty = the campaign link)"><Input type="url" value={f.submit_url} onChange={set('submit_url')} placeholder="https://whop.com/… (the page with the Submit button)" /></Field>
      <div className="rounded-xl border border-ink-700 bg-ink-850/60 p-3">
        <Seg value={oneVideo ? 'one' : 'all'} onChange={v => setOneVideo(v === 'one')} options={[['all', 'Every new video from its creators'], ['one', 'One specific video']]} />
        {oneVideo ? <div className="mt-3 flex flex-col gap-3">
          <div className="grid gap-3 md:grid-cols-[1fr_140px_140px]">
            <Field label="Video link" hint="(the video the campaign wants clips from)"><Input type="url" value={vid.video_url} onChange={e => setVid({ ...vid, video_url: e.target.value })} placeholder="https://www.youtube.com/watch?v=…  or a Twitch / Kick video" /></Field>
            <Field label="From" hint="(h:mm:ss)"><Input value={vid.video_from} onChange={e => setVid({ ...vid, video_from: e.target.value })} placeholder="start" /></Field>
            <Field label="To" hint="(h:mm:ss)"><Input value={vid.video_to} onChange={e => setVid({ ...vid, video_to: e.target.value })} placeholder="end" /></Field>
          </div>
          <Muted>Only this video is clipped for the campaign, and only between From and To (leave them empty for the whole video). It's clipped as soon as you save, even if it came out before 16 December. Only that part is fetched, never the whole video, and the usual quality bar and clips-per-video limit apply. The creators below aren't auto-clipped for this campaign while it's set to one video.</Muted>
          {vp && <div className="flex flex-wrap items-center gap-2 text-[13px]"><Chip tone={vp.status === 'done' ? 'ok' : vp.status === 'error' ? 'bad' : 'warn'}>{vp.status === 'done' ? 'Clipped' : vp.status === 'error' ? 'Failed' : 'Clipping'}</Chip><span className="truncate text-zinc-400">{vp.message}</span><Link to={'/p/' + vp.id} className="text-brand-300 hover:underline">Open clips</Link></div>}
        </div> : <Muted className="mt-2">ClipForge clips every new stream or upload from the creators you tick below.</Muted>}
      </div>
      <div className="grid gap-3 md:grid-cols-4"><Field label="Starts"><Input type="date" value={f.start_date} onChange={set('start_date')} /></Field><Field label="Deadline / ends"><Input type="date" value={f.end_date} onChange={set('end_date')} /></Field>
        <Field label="Eligible platforms"><Input value={f.platforms} onChange={set('platforms')} placeholder="TikTok, YouTube Shorts (empty = any)" /></Field>
        <Field label="Clip length (s)"><div className="flex items-center gap-2"><Input type="number" min={0} max={600} value={f.min_len} onChange={set('min_len')} placeholder="min" /><Input type="number" min={0} max={600} value={f.max_len} onChange={set('max_len')} placeholder="max" /></div></Field></div>
      <div className="grid gap-3 md:grid-cols-2"><Field label="Mandatory hashtags and tags"><Input value={f.hashtags} onChange={set('hashtags')} placeholder="#creator #contentrewards" /></Field><Field label="Required caption / disclosure"><Input value={f.attribution} onChange={set('attribution')} placeholder="e.g. Credit @creator in the caption" /></Field></div>
      <div className="grid gap-3 md:grid-cols-2"><Field label="Watermark"><Select value={f.watermark_id} onChange={set('watermark_id')} options={[['', 'No watermark'], ...L.watermarks.map(x => [x.id, x.name] as [number, string])]} /></Field></div>
      <ProfileSelect value={f.clip_profile} onChange={v => setF({ ...f, clip_profile: v })} profiles={L.clipProfiles} inherit={AUTO_LABEL}
        hint="(used for this campaign's creators unless a creator has their own)" />
      <Field label="Editing requirements" hint="(listed on each clip to confirm)"><Textarea rows={2} value={f.editing} onChange={set('editing')} placeholder='e.g. "captions required, 9:16 only, no music"' /></Field>
      <Field label="Content restrictions" hint="(also steers the AI away)"><Textarea rows={2} value={f.restrictions} onChange={set('restrictions')} placeholder='e.g. "no gambling, no profanity in the first 3 seconds"' /></Field>
      <Field label="Brief / what the AI should look for"><Textarea rows={3} value={f.instructions} onChange={set('instructions')} /></Field>
      <div className="rounded-xl border border-ink-700 bg-ink-850/60 p-3">
        <Field label="Full campaign brief" hint="(paste the rules and payout text from the campaign page)"><Textarea rows={4} value={f.brief} onChange={set('brief')} /></Field>
        <div className="mt-2 flex flex-wrap gap-2"><Button size="sm" onClick={async () => { try { setAn(await api('/api/campaigns/analyse', { method: 'POST', body: { text: f.brief } })); } catch (ex) { toast((ex as Error).message, true); } }}>Read the brief</Button>
          {an && Object.keys(an.found).length > 0 && <Button size="sm" variant="primary" onClick={fill}>Fill in the fields from it</Button>}</div>
        {an && <div className="mt-3 flex flex-col gap-2 text-[13px]"><p className="text-zinc-200">{an.summary}</p>
          {Object.entries(an.found).map(([k, v]) => <div key={k} className="flex gap-2"><Chip>{k.replace(/_/g, ' ')}</Chip><span className="text-zinc-200">{Array.isArray(v) ? v.join(', ') : String(v)}</span><span className="truncate text-zinc-500">“{an.evidence[k]}”</span></div>)}
          {an.donts.length > 0 && <div className="text-zinc-400">Don’ts: {an.donts.join(' · ')}</div>}<Muted>{an.note}</Muted></div>}
      </div>
      <div className="grid gap-3 md:grid-cols-6">
        <Field label="Pays" className="md:col-span-2"><Select value={f.payout_type || 'none'} onChange={set('payout_type')} options={[['none', 'Not entered'], ['cpm', 'Per 1,000 views (CPM)'], ['flat', 'Flat fee per clip'], ['flat_plus_cpm', 'Flat fee + CPM']]} /></Field>
        <Field label="CPM"><Input type="number" min={0} step={0.01} value={f.cpm} onChange={set('cpm')} /></Field>
        <Field label="Flat fee"><Input type="number" min={0} step={0.01} value={f.flat_fee} onChange={set('flat_fee')} /></Field>
        <Field label="Budget"><Input type="number" min={0} value={f.budget} onChange={set('budget')} /></Field>
        <Field label="Currency"><Input value={f.currency || 'USD'} maxLength={3} onChange={set('currency')} /></Field>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Submit within (minutes of posting)"><Input type="number" min={5} max={1440} value={f.submit_minutes || '30'} onChange={set('submit_minutes')} /></Field>
        <div className="flex flex-col justify-end gap-2 md:col-span-2">
          <Check checked={joined} onChange={v => { setJoined(v); if (!v) setAutoOk(false); }}>I joined this campaign myself on its website and accepted its terms</Check>
          <Check checked={needsOk} onChange={setNeedsOk}>The campaign reviews each submission before paying</Check>
          <Check checked={autoOk} disabled={!joined} onChange={setAutoOk}>OK for ClipForge to post automatically for this campaign (only in Campaign automation mode)</Check>
        </div>
      </div>
      {creators.length > 0 && <Field label="Eligible creator footage"><div className="flex flex-wrap gap-4">{creators.map(cr => <Check key={cr.id} checked={mine.includes(cr.id)} onChange={v => setMine(v ? [...mine, cr.id] : mine.filter(x => x !== cr.id))}>{cr.name || cr.handle}</Check>)}</div>
        <div className="mt-2"><Check checked={pauseOthers} onChange={setPauseOthers}>Pause every other creator (switch to this campaign)</Check></div></Field>}
      <ErrorText>{err}</ErrorText>
      <div className="flex gap-2"><Button variant="primary" onClick={save}>{isNew ? 'Create campaign' : 'Save campaign'}</Button>
        {!isNew && <Button variant="quiet" onClick={async () => { await api('/api/campaigns/' + c!.id, { method: 'PATCH', body: { active: !c!.active } }); reload(); }}>{c!.active ? 'Mark inactive' : 'Mark active'}</Button>}
        {!isNew && <Button variant="danger" onClick={async () => { if (!confirm('Delete this campaign? Clips already made are kept.')) return; await api('/api/campaigns/' + c!.id, { method: 'DELETE' }); reload(); }}>Delete</Button>}</div>
    </div>
  );
}

function WatermarkTargets({ L, creators, w, cr, setCr, ca, setCa }: { L: Lookups; creators: Creator[]; w: Watermark | null; cr: number[]; setCr: (v: number[]) => void; ca: number[]; setCa: (v: number[]) => void }) {
  const other = (id: number | null | undefined) => id && id !== w?.id ? L.watermarks.find(x => x.id === id)?.name : undefined;
  const flip = (list: number[], set: (v: number[]) => void, id: number) => (on: boolean) => set(on ? [...list, id] : list.filter(x => x !== id));
  const swap = (n?: string) => n ? <span className="text-zinc-500"> (has "{n}" now, ticking swaps it)</span> : null;
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-ink-700 p-3">
      <div className="text-[13px] font-medium text-white">Apply to</div>
      <Muted>Only clips from the creators and campaigns ticked here get this watermark. Everything else stays clean. Leave all unticked to keep it switched off until you choose.</Muted>
      <div className="grid gap-4 md:grid-cols-2">
        <div className="flex flex-col gap-1.5"><div className="text-[12px] uppercase tracking-wide text-zinc-500">Creators</div>
          {creators.length ? creators.map(c => <Check key={c.id} checked={cr.includes(c.id)} onChange={flip(cr, setCr, c.id)}>{c.name}{swap(other(c.watermark_id))}</Check>) : <Muted>No creators yet.</Muted>}</div>
        <div className="flex flex-col gap-1.5"><div className="text-[12px] uppercase tracking-wide text-zinc-500">Campaigns (every creator and video in it)</div>
          {L.campaigns.length ? L.campaigns.map(c => <Check key={c.id} checked={ca.includes(c.id)} onChange={flip(ca, setCa, c.id)}>{c.name}{swap(other(c.watermark_id))}</Check>) : <Muted>No campaigns yet.</Muted>}</div>
      </div>
      <Muted>A single clip can still switch its watermark on or off in the Clip Editor.</Muted>
    </div>
  );
}

function WatermarkEditor({ w, L, creators, reload }: { w: Watermark | null; L: Lookups; creators: Creator[]; reload: () => void }) {
  const toast = useToast();
  const [cr, setCr] = useState<number[]>(w?.creator_ids || []), [ca, setCa] = useState<number[]>(w?.campaign_ids || []);
  const [kind, setKind] = useState<'image' | 'text'>(w?.kind || 'image');
  const [name, setName] = useState(w?.name || ''), [text, setText] = useState(w?.text || ''), [file, setFile] = useState<File | null>(null);
  const [st, setSt] = useState({ size: w?.size ?? 0.25, opacity: w?.opacity ?? 0.8, pos: w?.pos ?? 'tr', start: w?.start ?? 0, duration: w?.duration ?? 0 });
  const [enabled, setEnabled] = useState(w ? !!w.enabled : true), [err, setErr] = useState('');
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-6">
        <div className="flex min-w-[260px] flex-1 flex-col gap-3">
          <Field label="Name"><Input value={name} maxLength={80} onChange={e => setName(e.target.value)} placeholder="e.g. Campaign logo" /></Field>
          {!w && <Seg value={kind} onChange={setKind} options={[['image', 'Image (PNG)'], ['text', 'Text']]} />}
          {kind === 'text' ? <Field label="Text"><Input value={text} maxLength={60} onChange={e => setText(e.target.value)} placeholder="@yourhandle" /></Field>
            : !w && <Field label="PNG image (transparent background works best)"><input type="file" accept="image/png" onChange={e => setFile(e.target.files?.[0] || null)} className="text-sm text-zinc-300" /></Field>}
          <Field label={`Size ${Math.round(st.size * 100)}%`}><input type="range" min={5} max={60} value={Math.round(st.size * 100)} onChange={e => setSt({ ...st, size: +e.target.value / 100 })} className="accent-brand-500" /></Field>
          <Field label={`Opacity ${Math.round(st.opacity * 100)}%`}><input type="range" min={10} max={100} step={5} value={Math.round(st.opacity * 100)} onChange={e => setSt({ ...st, opacity: +e.target.value / 100 })} className="accent-brand-500" /></Field>
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-zinc-400">Show from <Input className="h-8 w-20" type="number" min={0} step={0.5} value={st.start} onChange={e => setSt({ ...st, start: +e.target.value })} />s for <Input className="h-8 w-20" type="number" min={0} step={0.5} value={st.duration} onChange={e => setSt({ ...st, duration: +e.target.value })} />s (0 = whole clip)</div>
        </div>
        <div className="flex flex-col gap-3"><Field label="Position"><PosPicker value={st.pos} onPick={pos => setSt({ ...st, pos })} /></Field>{w && <img src={`/media/watermark/${w.id}?v=${w.size}${w.pos}`} alt="Watermark preview" className="max-h-24 max-w-48 rounded bg-[repeating-conic-gradient(#333_0_25%,#222_0_50%)] bg-[length:16px_16px] p-2" />}</div>
      </div>
      <WatermarkTargets L={L} creators={creators} w={w} cr={cr} setCr={setCr} ca={ca} setCa={setCa} />
      {w && <Check checked={enabled} onChange={setEnabled}>Enabled (switch off to stop it appearing on new renders)</Check>}
      <ErrorText>{err}</ErrorText>
      <div className="flex gap-2"><Button variant="primary" onClick={async () => {
        setErr('');
        try {
          if (!w) {
            const fd = new FormData(); fd.append('name', name); fd.append('kind', kind); fd.append('text', text);
            Object.entries(st).forEach(([k, v]) => fd.append(k, String(v)));
            fd.append('creator_ids', cr.join(',')); fd.append('campaign_ids', ca.join(','));
            if (kind === 'image') { if (!file) throw new Error('Choose a PNG file.'); fd.append('file', file); }
            const r = await fetch('/api/watermarks', { method: 'POST', body: fd }); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not save.');
          } else await api('/api/watermarks/' + w.id, { method: 'PATCH', body: { name, text, ...st, enabled, creator_ids: cr, campaign_ids: ca } });
          toast('Saved'); reload();
        } catch (ex) { setErr((ex as Error).message); }
      }}>{w ? 'Save watermark' : 'Add watermark'}</Button>
        {w && <Button variant="danger" onClick={async () => { if (!confirm('Delete this watermark?')) return; await api('/api/watermarks/' + w.id, { method: 'DELETE' }); reload(); }}>Delete</Button>}</div>
    </div>
  );
}

export default function Campaigns() {
  const [tab, setTab] = useState<'campaigns' | 'submissions' | 'instructions' | 'watermarks'>('campaigns');
  const L = useData<Lookups>(() => lookups(), [], false);
  const creators = useData(() => api<Creator[]>('/api/creators'), [], false);
  if (!L.data || !creators.data) return <Loading />;
  const reload = () => { L.reload(); creators.reload(); };
  return (
    <>
      <PageHeader title="Campaign Manager" sub="Content Rewards and other clipping campaigns: requirements, eligible creators, deadlines and the rules every clip is checked against. ClipForge never joins a campaign or accepts terms for you." />
      <Tabs value={tab} onChange={setTab} items={[['campaigns', 'Campaigns'], ['submissions', 'Submissions & earnings'], ['instructions', 'Clip Profiles'], ['watermarks', 'Watermarks']]} />
      {tab === 'submissions' && <Submissions campaigns={L.data.campaigns} />}
      {tab === 'campaigns' && <div className="flex flex-col gap-3">
        <Card><Collapse open={!L.data.campaigns.length} title="New campaign"><CampaignEditor c={null} L={L.data} creators={creators.data} reload={reload} /></Collapse></Card>
        {L.data.campaigns.map(c => <Card key={c.id}><Collapse title={<span className="flex flex-wrap items-center gap-2"><span className="text-[15px] text-white">{c.name}</span>{!c.active && <Chip>inactive</Chip>}{c.end_date && <Chip tone="warn">ends {c.end_date}</Chip>}{c.video_url ? <Chip tone="brand">one video{c.video_from || c.video_to ? ` · ${fmt(c.video_from || 0)}–${c.video_to ? fmt(c.video_to) : 'end'}` : ''}</Chip> : null}{(c.min_len || c.max_len) ? <Chip>{c.min_len || 0}–{c.max_len || 'any'} s</Chip> : null}<Chip>{c.creators.length} creators</Chip><Chip>{c.clips} clips</Chip>{c.money?.can_estimate && <Chip tone="ok">{c.money.text}</Chip>}{c.joined ? <Chip tone="brand">joined</Chip> : null}{(() => { const p = L.data!.clipProfiles.find(x => x.key === c.clip_profile); return p ? <ProfileChip name={p.name} color={p.color} icon={p.icon} /> : null; })()}</span>}>
          <CampaignEditor c={c} L={L.data!} creators={creators.data!} reload={reload} />
          <div className="mt-5 border-t border-ink-700 pt-4"><Matches campaign={c} /></div></Collapse></Card>)}
      </div>}
      {tab === 'instructions' && <div className="flex flex-col gap-3">
        <Muted>Every clip is scored by all of these profiles and uses its best fit, unless a video, creator or campaign picks one. Open a profile to add your own instructions, things to avoid and priorities: they shape every clip judged with it.</Muted>
        <ProfileLibrary embedded />
      </div>}
      {tab === 'watermarks' && <div className="flex flex-col gap-3">
        <Card><Collapse open={!L.data.watermarks.length} title="New watermark"><WatermarkEditor w={null} L={L.data} creators={creators.data} reload={reload} /></Collapse></Card>
        {L.data.watermarks.map(w => <Card key={w.id}><Collapse title={<span className="flex items-center gap-2"><span className="text-[15px] text-white">{w.name}</span><Chip>{w.kind === 'text' ? 'Text' : 'Image'}</Chip>{!w.enabled && <Chip tone="warn">disabled</Chip>}<Chip tone={w.used_by ? 'brand' : undefined}>{w.used_by ? [...w.creator_ids.map(i => creators.data!.find(c => c.id === i)?.name), ...w.campaign_ids.map(i => L.data!.campaigns.find(c => c.id === i)?.name)].filter(Boolean).join(', ') : 'not applied to anyone'}</Chip></span>}><WatermarkEditor w={w} L={L.data!} creators={creators.data!} reload={reload} /></Collapse></Card>)}
      </div>}
    </>
  );
}
