import { ArrowRight, Bot, Clock, FlaskConical, Info, Megaphone, MoveRight, NotebookPen, Sparkles, Star, TrendingUp, Users } from 'lucide-react';
import { useState } from 'react';
import { pad2, ProfileIcon } from '../components/profiles';
import { Button, Card, Chip, ErrorText, Field, Loading, Modal, Muted, PageHeader, Select, Textarea, cx } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { heat, PLAT } from '../services/format';
import type { Campaign, ClipProfile, Creator, LegacyProfile, ProfileTry } from '../types';

type Lib = { profiles: ClipProfile[]; default: string; note: string; legacy: LegacyProfile[]; priority_keys: Record<string, string> };
const JUDGE: [string, string][] = [['hook', 'Hook'], ['engagement', 'Engagement'], ['viral', 'Viral'], ['trend', 'Trend']];
const FINDER: [string, string][] = [['hook', 'Hook'], ['flow', 'Flow'], ['value', 'Value'], ['trend', 'Trend']];
const STYLE: Record<string, string> = { laugh: 'Laughter', react: 'Big reactions', conflict: 'Conflict and drama', money: 'Money and stakes', genz: 'Gen Z slang', loud: 'Shouting and volume' };
const SUB: Record<string, string> = { hook: 'hook', flow: 'flow', value: 'value', trend: 'trend' };
const CAPTION: Record<string, string> = { bold: 'Bold', gaming: 'Gaming', minimal: 'Minimal', emphasis: 'Word pop', punch: 'Streamer punch', clean: 'Podcast clean' };
const REC: Record<string, ['ok' | 'warn' | 'bad', string]> = { publish: ['ok', 'Publish'], review: ['warn', 'Review'], reject: ['bad', 'Reject'] };
const EXAMPLES: [string, string][] = [
  ['Gaming clutch', 'Okay last one alive. Bro this is a one v three clutch. Headshot! Headshot! No way we won! GG!'],
  ['Surprising fact', 'Did you know octopuses have three hearts? The reason is their blood is copper based, which means it carries less oxygen.'],
  ['Hot take', 'I disagree, that’s not true. With all due respect you’re wrong. Hot take: college is overrated. How can you say that?'],
  ['Storytime', 'So one time when I was a kid, my dad took me fishing. And then out of nowhere a bear showed up. Turns out it was our neighbour in a costume. To this day he denies it.'],
];

/** Weights as one stacked bar, so you can see at a glance what a profile cares about. */
function WeightStrip({ w, keys, color }: { w: Record<string, number>; keys: [string, string][]; color: string }) {
  const op = [1, 0.7, 0.45, 0.25];
  return (
    <div>
      <div className="flex h-2 overflow-hidden rounded-full bg-ink-700">
        {keys.map(([k], i) => <i key={k} className="block h-full" title={`${k}: ${Math.round((w[k] || 0) * 100)}%`} style={{ width: `${(w[k] || 0) * 100}%`, background: color, opacity: op[i] }} />)}
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-zinc-500">
        {keys.map(([k, l], i) => <span key={k} className="inline-flex items-center gap-1"><i className="inline-block size-2 rounded-full" style={{ background: color, opacity: op[i] }} />{l} <b className="num font-medium text-zinc-300">{Math.round((w[k] || 0) * 100)}%</b></span>)}
      </div>
    </div>
  );
}

function ProfileCard({ p, onOpen }: { p: ClipProfile; onOpen: () => void }) {
  const used = p.creators.length + p.campaigns.length;
  return (
    <button type="button" onClick={onOpen}
      className="group relative flex flex-col overflow-hidden rounded-2xl border border-ink-700 bg-ink-900/80 p-5 text-left transition hover:-translate-y-0.5 hover:border-ink-600 hover:bg-ink-850 focus-visible:outline-2 focus-visible:outline-brand-500"
      style={{ boxShadow: `inset 0 1px 0 0 ${p.color}30` }}>
      <span aria-hidden className="pointer-events-none absolute -top-16 -right-16 size-40 rounded-full opacity-20 blur-3xl transition group-hover:opacity-35" style={{ background: p.color }} />
      <span aria-hidden className="absolute inset-x-0 top-0 h-[3px]" style={{ background: `linear-gradient(90deg, ${p.color}, ${p.color}00)` }} />
      <div className="relative flex items-start gap-3">
        <ProfileIcon icon={p.icon} color={p.color} />
        <div className="min-w-0 flex-1">
          <div className="num text-[11px] font-semibold tracking-widest" style={{ color: p.color }}>{pad2(p.number)}</div>
          <h3 className="text-[15.5px] leading-snug font-semibold text-white">{p.name}</h3>
        </div>
        {p.standard && <Chip tone="brand" title="ClipForge’s original behaviour, unchanged"><Star className="size-3" />Original</Chip>}
        {p.uses === 'campaign' && <Chip tone="ok" title="Uses the campaign’s brief and rules"><Megaphone className="size-3" />Campaigns</Chip>}
        {p.uses === 'trends' && <Chip tone="info" title="Uses the trends in Social Intelligence"><TrendingUp className="size-3" />Trends</Chip>}
        {p.has_notes && <Chip tone="brand" title="You added your own instructions to this profile"><NotebookPen className="size-3" />Yours</Chip>}
      </div>
      <p className="relative mt-3 text-[13px] leading-relaxed text-zinc-400">{p.summary}</p>
      <div className="relative mt-3 flex flex-wrap gap-1.5">
        {p.looks_for.slice(0, 5).map(x => <span key={x} className="rounded-md px-1.5 py-0.5 text-[11.5px]" style={{ color: p.color, background: p.color + '14' }}>{x}</span>)}
      </div>
      <div className="relative mt-auto pt-4"><WeightStrip w={p.judge} keys={JUDGE} color={p.color} /></div>
      <div className="relative mt-3 flex items-center gap-3 border-t border-ink-700 pt-3 text-[12px] text-zinc-500">
        <span className="inline-flex items-center gap-1"><Clock className="size-3.5" />{p.length[0]}–{p.length[1]} s</span>
        <span className="inline-flex items-center gap-1" title="Clips this profile fits best"><Sparkles className="size-3.5" />{p.best_fit_clips || 0} best fit</span>
        {used > 0 && <span className="inline-flex items-center gap-1" title="Creators and campaigns that picked it"><Users className="size-3.5" />{used} picked</span>}
        <span className="ml-auto inline-flex items-center gap-1 text-zinc-400 group-hover:text-white">Details<ArrowRight className="size-3.5" /></span>
      </div>
    </button>
  );
}

function Detail({ p, creators, campaigns, keys, onClose, reload }: { p: ClipProfile; creators: Creator[]; campaigns: Campaign[]; keys: Record<string, string>; onClose: () => void; reload: () => void }) {
  const toast = useToast();
  const [who, setWho] = useState('');
  const assign = async () => {
    if (!who) return;
    const [kind, id] = who.split(':');
    try {
      await api(`/api/${kind === 'c' ? 'creators' : 'campaigns'}/${id}`, { method: 'PATCH', body: { clip_profile: p.key } });
      toast(`Now using ${p.name}`); setWho(''); reload();
    } catch (ex) { toast((ex as Error).message, true); }
  };
  const unassign = async (kind: 'creators' | 'campaigns', id: number) => {
    await api(`/api/${kind}/${id}`, { method: 'PATCH', body: { clip_profile: '' } }); toast('Back to the default'); reload();
  };
  const style = Object.entries(p.style);
  return (
    <Modal wide onClose={onClose} title={<span className="flex items-center gap-3"><ProfileIcon icon={p.icon} color={p.color} size="lg" />
      <span><span className="num block text-[11px] font-semibold tracking-widest" style={{ color: p.color }}>PROFILE {pad2(p.number)}</span>{p.name}</span></span>}>
      <div className="flex flex-col gap-5">
        <p className="text-[14px] leading-relaxed text-zinc-300">{p.summary}</p>
        {p.standard && <Note>ClipForge’s original clip finder, exactly as it was. Pick it for a creator, campaign or video to score everything the old way.</Note>}
        {p.uses === 'campaign' && <Note>Reads the campaign attached to the video (its brief, instructions, length limits and restrictions). The brief’s topics are added to what the finder looks for, restricted topics are avoided, and 40% of the final score is how well the clip fits the campaign, including whether the creator is eligible. With no campaign attached it works like Viral Moments.</Note>}
        {p.uses === 'trends' && <Note>Uses the trends in Social Intelligence (today’s Google Trends plus the ones you add). Each trending term in a clip counts for much more than usual, and current formats and meme patterns are picked up too.</Note>}

        <div className="grid gap-5 md:grid-cols-2">
          <section className="flex flex-col gap-2">
            <H>What it looks for</H>
            {!p.signals.length ? <Muted>{p.standard ? 'Big reactions, laughter, conflict, money on the line, Gen Z slang, quotable lines and how loud it gets: the standard signals every profile starts from.' : 'The standard signals, with the campaign’s own brief on top.'}</Muted> :
              p.signals.map(s => (
                <div key={s.key} className={cx('rounded-xl border p-3', s.penalty ? 'border-red-500/25 bg-red-500/5' : 'border-ink-700 bg-ink-850')}>
                  <div className="flex items-center gap-2 text-[13px] font-medium text-zinc-100">{s.label}
                    <span className="ml-auto text-[11px] font-normal text-zinc-500">{s.penalty ? 'lowers the score' : `adds to ${SUB[s.sub]}`}</span></div>
                  <div className="mt-1.5 flex flex-wrap gap-1">{s.examples.map(e => <span key={e} className="rounded bg-ink-700 px-1.5 py-0.5 font-mono text-[11px] text-zinc-300">“{e}”</span>)}</div>
                </div>))}
          </section>
          <section className="flex flex-col gap-4">
            <div><H>Viral Judge weights</H><WeightStrip w={p.judge} keys={JUDGE} color={p.color} /></div>
            <div><H>Clip finder weights</H><WeightStrip w={p.finder} keys={FINDER} color={p.color} /></div>
            {style.length > 0 && <div><H>How much each kind of moment counts</H>
              <div className="flex flex-col gap-1.5">{style.map(([k, v]) => (
                <div key={k} className="grid grid-cols-[150px_1fr_44px] items-center gap-2 text-[12.5px]">
                  <span className="text-zinc-400">{STYLE[k] || k}</span>
                  <span className="relative h-1.5 rounded-full bg-ink-700"><i className="absolute top-0 left-0 h-full rounded-full" style={{ width: `${Math.min(100, (v / 2) * 100)}%`, background: v >= 1 ? p.color : '#71717a' }} /><i className="absolute top-[-3px] left-1/2 h-3 w-px bg-zinc-500" /></span>
                  <span className={cx('num text-right', v > 1 ? 'text-zinc-100' : 'text-zinc-500')}>×{v.toFixed(1)}</span>
                </div>))}</div>
              <p className="mt-1 text-[11px] text-zinc-500">The line in the middle is normal (×1).</p></div>}
            <div className="grid grid-cols-2 gap-2 text-[12.5px]">
              <Fact label="Best length" value={`${p.length[0]}–${p.length[1]} s`} />
              <Fact label="Caption style" value={p.caption ? CAPTION[p.caption] : 'Viral Judge picks'} />
              <Fact label="Payoff" value={p.late_payoff ? 'Can land at the very end' : 'Partway in, then a quick finish'} />
              <Fact label="Volume" value={p.calm ? 'Words matter more than shouting' : 'Loud moments help'} />
            </div>
            <div className="rounded-xl border border-ink-700 bg-ink-850 p-3 text-[12.5px] text-zinc-400"><span className="mb-1 flex items-center gap-1.5 font-medium text-zinc-200"><Bot className="size-3.5" />Local AI</span>
              Works without it: the rules above are the profile. If the built-in AI (or Ollama) is set up, it gets this profile’s own instructions and its opinion is blended in. Made for: {p.audience.toLowerCase()}.</div>
          </section>
        </div>

        <NotesEditor key={p.key + (p.notes?.updated || '')} p={p} keys={keys} reload={reload} />
        <section className="flex flex-col gap-2 border-t border-ink-700 pt-4">
          <H>Who uses it</H>
          {!p.creators.length && !p.campaigns.length && <Muted>No creator or campaign has picked this profile. It still scores every clip, and is used for any clip it fits best.</Muted>}
          <div className="flex flex-wrap gap-1.5">
            {p.creators.map(c => <Chip key={'c' + c.id}>{c.name} · {PLAT[c.platform] || c.platform}<button type="button" aria-label={`Stop using for ${c.name}`} className="ml-1 text-zinc-500 hover:text-red-300" onClick={() => unassign('creators', c.id)}>×</button></Chip>)}
            {p.campaigns.map(c => <Chip key={'k' + c.id} tone="ok"><Megaphone className="size-3" />{c.name}<button type="button" aria-label={`Stop using for ${c.name}`} className="ml-1 text-emerald-500 hover:text-red-300" onClick={() => unassign('campaigns', c.id)}>×</button></Chip>)}
          </div>
          {(creators.length > 0 || campaigns.length > 0) && <div className="flex flex-wrap items-center gap-2">
            <Select className="max-w-xs" value={who} onChange={e => setWho(e.target.value)} options={[['', 'Use it for a creator or campaign…'],
              ...creators.filter(c => c.clip_profile !== p.key).map(c => ['c:' + c.id, `Creator: ${c.name || c.handle}`] as [string, string]),
              ...campaigns.filter(c => c.clip_profile !== p.key).map(c => ['k:' + c.id, `Campaign: ${c.name}`] as [string, string])]} />
            <Button size="sm" variant="primary" disabled={!who} onClick={assign}>Use {p.name}</Button></div>}
        </section>
      </div>
    </Modal>
  );
}

const H = ({ children }: { children: React.ReactNode }) => <h4 className="mb-2 text-[12px] font-semibold tracking-wide text-zinc-400 uppercase">{children}</h4>;
const Note = ({ children }: { children: React.ReactNode }) => <div className="flex gap-2 rounded-xl border border-sky-500/20 bg-sky-500/5 p-3 text-[13px] text-sky-100/90"><Info className="mt-0.5 size-4 shrink-0 text-sky-300" /><span>{children}</span></div>;
const Fact = ({ label, value }: { label: string; value: string }) => <div className="rounded-lg border border-ink-700 bg-ink-850 px-3 py-2"><div className="text-[11px] text-zinc-500">{label}</div><div className="text-zinc-100">{value}</div></div>;

function TryIt({ className }: { className?: string }) {
  const [text, setText] = useState(''), [busy, setBusy] = useState(false), [err, setErr] = useState('');
  const [res, setRes] = useState<ProfileTry[] | null>(null);
  const run = async (t = text) => {
    setErr(''); setBusy(true);
    try { setRes((await api<{ results: ProfileTry[] }>('/api/clip-profiles/try', { method: 'POST', body: { text: t } })).results); }
    catch (ex) { setErr((ex as Error).message); } finally { setBusy(false); }
  };
  return (
    <Card className={cx('flex flex-col gap-3', className)}>
      <div className="flex items-center gap-2"><FlaskConical className="size-4 text-brand-300" /><h2 className="font-semibold text-white">Test a moment</h2></div>
      <Muted>Paste a few lines of what is said and see how each profile scores it. Same clip finder and Viral Judge as a real video, without the audio, and no AI.</Muted>
      <Textarea rows={3} maxLength={2000} value={text} onChange={e => setText(e.target.value)} placeholder="e.g. Did you know octopuses have three hearts? The reason is…" />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="primary" busy={busy} disabled={text.trim().split(/\s+/).length < 3} onClick={() => run()}><Sparkles className="size-3.5" />Score it</Button>
        <span className="text-[12px] text-zinc-500">or try:</span>
        {EXAMPLES.map(([l, t]) => <Button key={l} size="sm" variant="quiet" onClick={() => { setText(t); run(t); }}>{l}</Button>)}
      </div>
      <ErrorText>{err}</ErrorText>
      {res && <ol className="flex flex-col gap-1.5">{res.map((r, i) => (
        <li key={r.key} className={cx('grid grid-cols-[28px_minmax(150px,220px)_1fr_auto] items-center gap-3 rounded-lg px-2 py-1.5 text-[13px]', i === 0 && 'bg-ink-850')}>
          <ProfileIcon icon={r.icon} color={r.color} size="sm" />
          <span className="truncate text-zinc-200" title={r.name}>{r.name}</span>
          <span className="flex min-w-0 items-center gap-2"><span className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-700"><i className="block h-full rounded-full" style={{ width: r.score + '%', background: r.color }} /></span>
            <span className="hidden truncate text-[11.5px] text-zinc-500 md:block md:max-w-[45%]">{(r.looks_for.length ? r.looks_for : r.reasons).slice(0, 2).join(' · ')}</span></span>
          <span className="flex items-center gap-2"><span className="num w-7 text-right font-semibold" style={{ color: heat(r.score) }}>{r.score}</span><Chip tone={REC[r.recommendation][0]}>{REC[r.recommendation][1]}</Chip></span>
        </li>))}</ol>}
    </Card>
  );
}

const LEVELS: [number, string][] = [[0, 'Ignore'], [1, 'Normal'], [2, 'High'], [3, 'Top priority']];

/** Your own instructions for one profile: they only apply when a clip is scored as this profile. */
function NotesEditor({ p, keys, reload }: { p: ClipProfile; keys: Record<string, string>; reload: () => void }) {
  const toast = useToast();
  const n = p.notes || { instructions: '', avoid: '', priorities: {} };
  const [ins, setIns] = useState(n.instructions), [avoid, setAvoid] = useState(n.avoid), [busy, setBusy] = useState(false);
  const [pri, setPri] = useState<Record<string, number>>(Object.fromEntries(Object.keys(keys).map(k => [k, n.priorities?.[k] ?? 1])));
  return (
    <section className="flex flex-col gap-3 rounded-xl border p-4" style={{ borderColor: p.color + '40', background: p.color + '0a' }}>
      <div><H>Your instructions for {p.name}</H>
        <Muted className="-mt-1">Used whenever a clip is scored as {p.name}, on top of what the profile already looks for. The local AI reads them too.</Muted></div>
      <Field label="What to look for" hint="(plain English)"><Textarea rows={3} maxLength={3000} value={ins} onChange={e => setIns(e.target.value)} placeholder="e.g. rage at the game, chat roasting him, anything with a big win" /></Field>
      <Field label="What to avoid" hint="(one per line)"><Textarea rows={2} maxLength={1500} value={avoid} onChange={e => setAvoid(e.target.value)} placeholder={'menus and loading screens\ndonation reading'} /></Field>
      <div className="grid gap-3 sm:grid-cols-4">{Object.entries(keys).map(([k, label]) => <Field key={k} label={label}><Select value={pri[k]} onChange={e => setPri({ ...pri, [k]: +e.target.value })} options={LEVELS} /></Field>)}</div>
      <div><Button size="sm" variant="primary" busy={busy} onClick={async () => {
        setBusy(true);
        try { await api(`/api/clip-profiles/${p.key}/notes`, { method: 'PUT', body: { instructions: ins, avoid, priorities: pri } }); toast('Saved'); reload(); }
        catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); }
      }}>Save instructions</Button></div>
    </section>
  );
}

/** Saved instructions from before Clip Profiles, with a one-click move into a profile. */
function LegacyMove({ legacy, profiles, reload }: { legacy: LegacyProfile[]; profiles: ClipProfile[]; reload: () => void }) {
  const toast = useToast();
  const [pick, setPick] = useState<Record<number, string>>(Object.fromEntries(legacy.map(l => [l.id, l.suggested])));
  if (!legacy.length) return null;
  return (
    <Card className="mb-5 flex flex-col gap-3 border-amber-500/30 bg-amber-500/5">
      <div className="flex items-center gap-2"><MoveRight className="size-4 text-amber-300" /><h2 className="font-semibold text-white">Move your saved instructions into a clip profile</h2></div>
      <Muted>AI instructions now live inside the clip profiles. Pick the profile each one belongs to: its text, things to avoid and priorities join that profile and count whenever it judges a clip. Every profile still runs on every clip. Nothing you wrote is lost.</Muted>
      {legacy.map(l => {
        const to = profiles.find(x => x.key === pick[l.id]);
        return (
          <div key={l.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-ink-700 bg-ink-900/70 p-3">
            <div className="min-w-0 flex-1">
              <div className="text-[14px] font-medium text-white">{l.name}</div>
              <div className="truncate text-[12.5px] text-zinc-400" title={l.instructions}>{l.instructions || 'No written instructions'}</div>
              {(l.creators.length + l.campaigns.length > 0) && <div className="mt-1 text-[11.5px] text-zinc-500">Used by {[...l.creators, ...l.campaigns].join(', ')}</div>}
            </div>
            <Select className="w-80" value={pick[l.id]} onChange={e => setPick({ ...pick, [l.id]: e.target.value })}
              options={profiles.map(x => [x.key, `${pad2(x.number)} · ${x.name}${x.key === l.suggested ? ' (suggested)' : ''}`] as [string, string])} />
            <Button size="sm" variant="primary" onClick={async () => {
              try { await api(`/api/profiles/${l.id}/merge`, { method: 'POST', body: { key: pick[l.id] } }); toast(`Moved into ${to?.name}`); reload(); }
              catch (ex) { toast((ex as Error).message, true); }
            }}>Move into {to?.name}</Button>
          </div>);
      })}
    </Card>
  );
}

/** The whole library: on its own page, and as the Clip Profiles tab of Campaign Manager. */
export function ProfileLibrary({ embedded }: { embedded?: boolean }) {
  const L = useData(() => api<Lib>('/api/clip-profiles'), [], false);
  const C = useData(() => api<Creator[]>('/api/creators'), [], false);
  const K = useData(() => api<Campaign[]>('/api/campaigns'), [], false);
  const [open, setOpen] = useState<string | null>(null);
  if (!L.data) return <Loading />;
  const reload = () => { L.reload(); C.reload(); K.reload(); };
  const p = L.data.profiles.find(x => x.key === open);
  const inUse = L.data.profiles.filter(x => x.creators.length + x.campaigns.length > 0).length;
  return (
    <>
      {!embedded && <PageHeader title="Clip Profiles" sub="A library of specialised clipping profiles. Each one judges moments by what makes that kind of content work: a gaming clutch, a streamer’s reaction and a podcast quote are good for different reasons."
        right={<div className="flex gap-2"><Chip tone="brand">{L.data.profiles.length} profiles</Chip><Chip title="Creators and campaigns on Auto have every clip scored under all the profiles, and the best fit counts. Pinning a profile to a creator or campaign uses only that one.">{inUse ? `${inUse} pinned · the rest on Auto` : `All ${L.data.profiles.length} active (Auto)`}</Chip></div>} />}
      <LegacyMove legacy={L.data.legacy || []} profiles={L.data.profiles} reload={reload} />
      <div className="mb-5 flex flex-wrap items-center gap-2 rounded-2xl border border-ink-700 bg-ink-900/60 px-4 py-3 text-[13px] text-zinc-400">
        <span className="font-medium text-zinc-200">Every clip is scored by all {L.data.profiles.length} profiles. The score that counts:</span>
        {['Picked for the video', 'The creator’s', 'The campaign’s', 'The clip’s best fit'].map((s, i) => <span key={s} className="inline-flex items-center gap-2">{i > 0 && <ArrowRight className="size-3.5 text-zinc-600" />}<span className="rounded-md bg-ink-800 px-2 py-0.5 text-zinc-200">{s}</span></span>)}
        <span className="text-zinc-500">First match wins. Open a profile to add your own instructions for it.</span>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {L.data.profiles.map(x => <ProfileCard key={x.key} p={x} onOpen={() => setOpen(x.key)} />)}
        <TryIt className="sm:col-span-2" />
      </div>
      {p && <Detail p={p} creators={C.data || []} campaigns={K.data || []} keys={L.data.priority_keys} onClose={() => setOpen(null)} reload={reload} />}
    </>
  );
}

export default function ClipProfiles() { return <ProfileLibrary />; }
