import { Upload } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api, lookups, upload } from '../services/api';
import { LAYOUTS, parseTime } from '../services/format';
import type { Lookups } from '../types';
import { ProfileSelect } from './profiles';
import { Button, Card, Check, ErrorText, Field, Input, Muted, Progress, Seg, Select, Textarea } from './ui';

/** Import a video file (or a link) and start the clip finder. */
export default function Importer({ compact }: { compact?: boolean }) {
  const nav = useNavigate();
  const [L, setL] = useState<Lookups | null>(null);
  const [deadAirFeature, setDeadAirFeature] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState('');
  const [target, setTarget] = useState(30);
  const [layout, setLayout] = useState('auto');
  const [count, setCount] = useState('0');
  const [captions, setCaptions] = useState(true);
  const [capStyle, setCapStyle] = useState('auto');
  const [cards, setCards] = useState(true);
  const [deadAir, setDeadAir] = useState(true);
  const [brief, setBrief] = useState('');
  const [from, setFrom] = useState(''), [to, setTo] = useState('');
  const [campaign, setCampaign] = useState(''), [profile, setProfile] = useState(''), [clipProfile, setClipProfile] = useState('');
  const [rights, setRights] = useState(false);
  const [err, setErr] = useState('');
  const [prog, setProg] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const ctl = useRef<{ abort?: () => void }>({});
  useEffect(() => {
    lookups().then(setL).catch(() => {});
    api('/api/features').then(f => setDeadAirFeature(!!f.dead_air)).catch(() => {});
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setErr('');
    const o: Record<string, unknown> = { target, count: +count, layout, captions, cards, brief: brief.trim(), range_start: parseTime(from), range_end: parseTime(to) };
    if (deadAirFeature) o.dead_air = deadAir;
    if (captions && capStyle !== 'auto') o.cap_style = capStyle;
    if (clipProfile) o.clip_profile = clipProfile;
    if (Number.isNaN(o.range_start) || Number.isNaN(o.range_end)) return setErr('Enter times like 12:30 or 1:05:00.');
    if (!rights) return setErr('Confirm you have the right to clip this video.');
    if (!file && !url.trim()) return setErr('Choose a video file or paste a link.');
    setBusy(true);
    try {
      let r: { id: number };
      if (file) {
        const fd = new FormData(); fd.append('file', file); fd.append('options', JSON.stringify(o)); fd.append('rights', '1');
        fd.append('campaign_id', campaign); fd.append('profile_id', profile);
        setProg(0);
        r = await upload('/api/projects/upload', fd, setProg, ctl.current);
      } else {
        r = await api('/api/projects/url', { method: 'POST', body: { url: url.trim(), options: o, rights: true, campaign_id: campaign, profile_id: profile } });
      }
      nav('/p/' + r.id);
    } catch (ex) { setErr((ex as Error).message); setProg(null); } finally { setBusy(false); }
  }

  return (
    <Card>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={e => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) { setFile(f); setUrl(''); } }}
          className={`flex flex-wrap items-center gap-3 rounded-xl border-2 border-dashed p-5 transition-colors ${over ? 'border-brand-500 bg-brand-500/5' : 'border-ink-600'}`}>
          <Upload className="size-5 text-zinc-500" />
          <span className="flex-1 text-sm text-zinc-300">{file ? <><strong className="text-white">{file.name}</strong> <span className="text-zinc-500">({(file.size / 1e9).toFixed(2)} GB)</span></> : 'Drop a video file here (MP4, MOV, MKV, TS)'}</span>
          <Button size="sm" onClick={() => fileRef.current?.click()}>{file ? 'Change' : 'Choose file'}</Button>
          {file && <Button size="sm" variant="quiet" onClick={() => { setFile(null); if (fileRef.current) fileRef.current.value = ''; }}>Clear</Button>}
          <input ref={fileRef} type="file" accept="video/*,.mkv,.ts" className="hidden" onChange={e => { const f = e.target.files?.[0] || null; setFile(f); if (f) setUrl(''); }} />
        </div>
        <div className="flex gap-3">
          <Input type="url" value={url} disabled={!!file} onChange={e => setUrl(e.target.value)} placeholder="…or paste a link to a video you have permission to use" aria-label="Video link" />
          <Button type="submit" variant="primary" busy={busy} className="shrink-0">{prog != null ? `Uploading ${Math.round(prog * 100)}%` : 'Find clips'}</Button>
        </div>
        {prog != null && <div className="flex items-center gap-3"><div className="flex-1"><Progress value={prog} /></div><Button size="sm" variant="quiet" onClick={() => ctl.current.abort?.()}>Cancel upload</Button></div>}
        {!compact && L && L.clipProfiles.length > 0 && (() => {
          const campCp = L.campaigns.find(x => String(x.id) === campaign)?.clip_profile;
          const inh = L.clipProfiles.find(x => x.key === campCp);
          return <ProfileSelect value={clipProfile} onChange={setClipProfile} profiles={L.clipProfiles} hint="(what kind of video this is)"
            inherit={inh ? `Same as the campaign (${inh.name})` : 'All profiles: each clip’s best fit (default)'} />;
        })()}
        {!compact && L && (L.campaigns.length > 0 || L.profiles.length > 0) && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Campaign"><Select value={campaign} onChange={e => { setCampaign(e.target.value); const k = L.campaigns.find(x => String(x.id) === e.target.value); if (k?.profile_id && !profile) setProfile(String(k.profile_id)); }} options={[['', 'No campaign'], ...L.campaigns.filter(x => x.active).map(x => [x.id, x.name] as [number, string])]} /></Field>
            <Field label="Instruction profile"><Select value={profile} onChange={e => setProfile(e.target.value)} options={[['', 'No saved instructions'], ...L.profiles.map(x => [x.id, x.name] as [number, string])]} /></Field>
          </div>
        )}
        {!compact && <Field label="What are you looking for?" hint="(optional)"><Textarea rows={2} maxLength={1500} value={brief} onChange={e => setBrief(e.target.value)} placeholder='e.g. "reactions to fans, loud funny moments, anything with money or a big loss. Skip donation reading."' /></Field>}
        <div className="flex flex-wrap items-end gap-x-6 gap-y-4">
          <Field label="Clip length"><Seg value={target} onChange={setTarget} options={[[20, '20s'], [30, '30s'], [45, '45s'], [60, '60s']]} /></Field>
          <Field label="Layout"><Seg value={layout} onChange={setLayout} options={LAYOUTS as [string, string][]} /></Field>
          {!compact && captions && <Field label="Caption style"><Select value={capStyle} onChange={e => setCapStyle(e.target.value)} options={[['auto', 'Viral Judge picks'], ['bold', 'Bold'], ['gaming', 'Gaming'], ['minimal', 'Minimal'], ['emphasis', 'Word pop']]} /></Field>}
          {!compact && <Field label="How many"><Select value={count} onChange={e => setCount(e.target.value)} options={[['0', 'Auto: only the best'], ['3', 'Up to 3'], ['5', 'Up to 5'], ['8', 'Up to 8'], ['12', 'Up to 12']]} /></Field>}
          {!compact && <Field label="Analyse only part" hint="(optional)"><div className="flex items-center gap-2"><Input className="w-24" value={from} onChange={e => setFrom(e.target.value)} placeholder="0:00" /><span className="text-zinc-500">to</span><Input className="w-24" value={to} onChange={e => setTo(e.target.value)} placeholder="End" /></div></Field>}
        </div>
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          <Check checked={captions} onChange={setCaptions}>Burn in captions</Check>
          <Check checked={cards} onChange={setCards}>Add a text card</Check>
          {deadAirFeature && <Check checked={deadAir} onChange={setDeadAir} title="Cuts out pauses where nobody is talking. Loud reactions with no words are kept.">Remove dead air (jump cuts)</Check>}
        </div>
        <Muted>Every clip is rendered 1080×1920 (9:16) H.264/AAC MP4, ready for TikTok, Shorts and Reels.</Muted>
        <Check checked={rights} onChange={setRights}>I own this video or have permission to clip and post it.</Check>
        <ErrorText>{err}</ErrorText>
      </form>
    </Card>
  );
}
