import { useState } from 'react';
import { PosPicker } from '../components/clipPanels';
import { ProfileChip, ProfileSelect } from '../components/profiles';
import { Button, Card, Check, Chip, Collapse, ErrorText, Field, Input, Loading, Muted, PageHeader, Select, Seg, Tabs, Textarea } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api, lookups } from '../services/api';
import type { BriefAnalysis, Campaign, Creator, Lookups, Profile, Watermark } from '../types';
import { Submissions, Matches } from '../components/campaignParts';

const blank: Partial<Campaign> = { name: '', url: '', start_date: '', end_date: '', platforms: '', min_len: 0, max_len: 0, attribution: '', hashtags: '', editing: '', restrictions: '', instructions: '', active: 1, creators: [] };

function CampaignEditor({ c, L, creators, reload }: { c: Campaign | null; L: Lookups; creators: Creator[]; reload: () => void }) {
  const toast = useToast();
  const isNew = !c;
  const [f, setF] = useState<Record<string, string>>(() => {
    const x = { ...blank, ...(c || {}) } as Record<string, unknown>;
    return Object.fromEntries(['name', 'url', 'start_date', 'end_date', 'platforms', 'min_len', 'max_len', 'attribution', 'hashtags', 'editing', 'restrictions', 'instructions', 'watermark_id', 'profile_id', 'clip_profile',
      'payout_type', 'cpm', 'flat_fee', 'budget', 'currency', 'submit_minutes', 'brief']
      .map(k => [k, x[k] == null || x[k] === 0 ? '' : String(x[k])]));
  });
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
      const saved = await api<Campaign>(isNew ? '/api/campaigns' : '/api/campaigns/' + c!.id, { method: isNew ? 'POST' : 'PATCH', body: { ...f, payout_type: f.payout_type || 'none', joined, auto_publish_ok: joined && autoOk, approval_required: needsOk } });
      if (creators.length && (mine.length || !isNew)) await api(`/api/campaigns/${saved.id}/creators`, { method: 'POST', body: { creator_ids: mine, pause_others: pauseOthers } });
      toast('Saved'); reload();
    } catch (ex) { setErr((ex as Error).message); }
  }
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 md:grid-cols-2"><Field label="Campaign name"><Input value={f.name} maxLength={120} onChange={set('name')} placeholder="e.g. Creator X – Content Rewards" /></Field><Field label="Campaign link"><Input type="url" value={f.url} onChange={set('url')} placeholder="Link to the campaign page" /></Field></div>
      <div className="grid gap-3 md:grid-cols-4"><Field label="Starts"><Input type="date" value={f.start_date} onChange={set('start_date')} /></Field><Field label="Deadline / ends"><Input type="date" value={f.end_date} onChange={set('end_date')} /></Field>
        <Field label="Eligible platforms"><Input value={f.platforms} onChange={set('platforms')} placeholder="TikTok, YouTube Shorts (empty = any)" /></Field>
        <Field label="Clip length (s)"><div className="flex items-center gap-2"><Input type="number" min={0} max={600} value={f.min_len} onChange={set('min_len')} placeholder="min" /><Input type="number" min={0} max={600} value={f.max_len} onChange={set('max_len')} placeholder="max" /></div></Field></div>
      <div className="grid gap-3 md:grid-cols-2"><Field label="Mandatory hashtags and tags"><Input value={f.hashtags} onChange={set('hashtags')} placeholder="#creator #contentrewards" /></Field><Field label="Required caption / disclosure"><Input value={f.attribution} onChange={set('attribution')} placeholder="e.g. Credit @creator in the caption" /></Field></div>
      <div className="grid gap-3 md:grid-cols-2"><Field label="Watermark"><Select value={f.watermark_id} onChange={set('watermark_id')} options={[['', 'No watermark'], ...L.watermarks.map(x => [x.id, x.name] as [number, string])]} /></Field>
        <Field label="Instruction profile"><Select value={f.profile_id} onChange={set('profile_id')} options={[['', 'No saved instructions'], ...L.profiles.map(x => [x.id, x.name] as [number, string])]} /></Field></div>
      <ProfileSelect value={f.clip_profile} onChange={v => setF({ ...f, clip_profile: v })} profiles={L.clipProfiles} inherit="Viral Moments (the default)"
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
      <Muted>Listing a creator here is not permission to use their footage. Record a campaign authorisation for each creator in Creator Management.</Muted>
      <ErrorText>{err}</ErrorText>
      <div className="flex gap-2"><Button variant="primary" onClick={save}>{isNew ? 'Create campaign' : 'Save campaign'}</Button>
        {!isNew && <Button variant="quiet" onClick={async () => { await api('/api/campaigns/' + c!.id, { method: 'PATCH', body: { active: !c!.active } }); reload(); }}>{c!.active ? 'Mark inactive' : 'Mark active'}</Button>}
        {!isNew && <Button variant="danger" onClick={async () => { if (!confirm('Delete this campaign? Clips already made are kept.')) return; await api('/api/campaigns/' + c!.id, { method: 'DELETE' }); reload(); }}>Delete</Button>}</div>
    </div>
  );
}

const LEVELS: [number, string][] = [[0, 'Ignore'], [1, 'Normal'], [2, 'High'], [3, 'Top priority']];
function ProfileEditor({ p, keys, reload }: { p: Profile | null; keys: Record<string, string>; reload: () => void }) {
  const toast = useToast();
  const [name, setName] = useState(p?.name || ''), [ins, setIns] = useState(p?.instructions || ''), [avoid, setAvoid] = useState(p?.avoid || '');
  const [pri, setPri] = useState<Record<string, number>>(Object.fromEntries(Object.keys(keys).map(k => [k, p?.priorities?.[k] ?? 1])));
  const [err, setErr] = useState('');
  return (
    <div className="flex flex-col gap-3">
      <Field label="Profile name"><Input value={name} maxLength={80} onChange={e => setName(e.target.value)} placeholder="e.g. Chaos and funny reactions" /></Field>
      <Field label="What to look for" hint="(plain English)"><Textarea rows={4} maxLength={3000} value={ins} onChange={e => setIns(e.target.value)} placeholder="Unexpected, funny moments; strong openings; clear payoff." /></Field>
      <Field label="What to avoid" hint="(one per line)"><Textarea rows={3} maxLength={1500} value={avoid} onChange={e => setAvoid(e.target.value)} placeholder={'long introductions\ndonation reading'} /></Field>
      <div className="grid gap-3 sm:grid-cols-4">{Object.entries(keys).map(([k, label]) => <Field key={k} label={label}><Select value={pri[k]} onChange={e => setPri({ ...pri, [k]: +e.target.value })} options={LEVELS} /></Field>)}</div>
      <ErrorText>{err}</ErrorText>
      <div className="flex gap-2"><Button variant="primary" onClick={async () => { setErr(''); try { await api(p ? '/api/profiles/' + p.id : '/api/profiles', { method: p ? 'PATCH' : 'POST', body: { name, instructions: ins, avoid, priorities: pri } }); toast('Saved'); reload(); } catch (ex) { setErr((ex as Error).message); } }}>{p ? 'Save profile' : 'Create profile'}</Button>
        {p && <Button variant="danger" onClick={async () => { if (!confirm('Delete this profile?')) return; await api('/api/profiles/' + p.id, { method: 'DELETE' }); reload(); }}>Delete</Button>}</div>
    </div>
  );
}

function WatermarkEditor({ w, reload }: { w: Watermark | null; reload: () => void }) {
  const toast = useToast();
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
      {w && <Check checked={enabled} onChange={setEnabled}>Enabled (switch off to stop it appearing on new renders)</Check>}
      <ErrorText>{err}</ErrorText>
      <div className="flex gap-2"><Button variant="primary" onClick={async () => {
        setErr('');
        try {
          if (!w) {
            const fd = new FormData(); fd.append('name', name); fd.append('kind', kind); fd.append('text', text);
            Object.entries(st).forEach(([k, v]) => fd.append(k, String(v)));
            if (kind === 'image') { if (!file) throw new Error('Choose a PNG file.'); fd.append('file', file); }
            const r = await fetch('/api/watermarks', { method: 'POST', body: fd }); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not save.');
          } else await api('/api/watermarks/' + w.id, { method: 'PATCH', body: { name, text, ...st, enabled } });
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
      <Tabs value={tab} onChange={setTab} items={[['campaigns', 'Campaigns'], ['submissions', 'Submissions & earnings'], ['instructions', 'AI instructions'], ['watermarks', 'Watermarks']]} />
      {tab === 'submissions' && <Submissions campaigns={L.data.campaigns} />}
      {tab === 'campaigns' && <div className="flex flex-col gap-3">
        <Card><Collapse open={!L.data.campaigns.length} title="New campaign"><CampaignEditor c={null} L={L.data} creators={creators.data} reload={reload} /></Collapse></Card>
        {L.data.campaigns.map(c => <Card key={c.id}><Collapse title={<span className="flex flex-wrap items-center gap-2"><span className="text-[15px] text-white">{c.name}</span>{!c.active && <Chip>inactive</Chip>}{c.end_date && <Chip tone="warn">ends {c.end_date}</Chip>}{(c.min_len || c.max_len) ? <Chip>{c.min_len || 0}–{c.max_len || 'any'} s</Chip> : null}<Chip>{c.creators.length} creators</Chip><Chip>{c.clips} clips</Chip>{c.money?.can_estimate && <Chip tone="ok">{c.money.text}</Chip>}{c.joined ? <Chip tone="brand">joined</Chip> : null}{(() => { const p = L.data!.clipProfiles.find(x => x.key === c.clip_profile); return p ? <ProfileChip name={p.name} color={p.color} icon={p.icon} /> : null; })()}</span>}>
          <CampaignEditor c={c} L={L.data!} creators={creators.data!} reload={reload} />
          <div className="mt-5 border-t border-ink-700 pt-4"><Matches campaign={c} /></div></Collapse></Card>)}
      </div>}
      {tab === 'instructions' && <div className="flex flex-col gap-3">
        <Muted>An instruction profile tells the AI what “good” means. Instructions stack: profile → campaign → creator → the note you type for one video.</Muted>
        <Card><Collapse open={!L.data.profiles.length} title="New profile"><ProfileEditor p={null} keys={L.data.priorityKeys} reload={reload} /></Collapse></Card>
        {L.data.profiles.map(p => <Card key={p.id}><Collapse title={<span className="flex items-center gap-2"><span className="text-[15px] text-white">{p.name}</span>{p.used_by > 0 && <Chip>used by {p.used_by}</Chip>}</span>}><ProfileEditor p={p} keys={L.data!.priorityKeys} reload={reload} /></Collapse></Card>)}
      </div>}
      {tab === 'watermarks' && <div className="flex flex-col gap-3">
        <Card><Collapse open={!L.data.watermarks.length} title="New watermark"><WatermarkEditor w={null} reload={reload} /></Collapse></Card>
        {L.data.watermarks.map(w => <Card key={w.id}><Collapse title={<span className="flex items-center gap-2"><span className="text-[15px] text-white">{w.name}</span><Chip>{w.kind === 'text' ? 'Text' : 'Image'}</Chip>{!w.enabled && <Chip tone="warn">disabled</Chip>}</span>}><WatermarkEditor w={w} reload={reload} /></Collapse></Card>)}
      </div>}
    </>
  );
}
