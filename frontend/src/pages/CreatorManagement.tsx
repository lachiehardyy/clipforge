import { Plus, RefreshCw } from 'lucide-react';
import { useState } from 'react';
import { creatorStatus, permissionChip, PermissionsPanel, StreamsList } from '../components/creators';
import { ProfileChip, ProfileSelect } from '../components/profiles';
import { Button, Card, Check, Chip, Collapse, Empty, ErrorText, Field, Input, Loading, Muted, PageHeader, Select, Textarea } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api, lookups } from '../services/api';
import { ago, PLAT, when } from '../services/format';
import type { Creator, Lookups } from '../types';

function CreatorCard({ c, L, reload }: { c: Creator; L: Lookups; reload: () => void }) {
  const toast = useToast();
  const [name, setName] = useState(c.name || '');
  const [auto, setAuto] = useState(!!c.auto);
  const [camp, setCamp] = useState(String(c.campaign_id ?? '')), [prof, setProf] = useState(String(c.profile_id ?? '')), [wm, setWm] = useState(String(c.watermark_id ?? ''));
  const [instr, setInstr] = useState(c.instructions || '');
  const [cp, setCp] = useState(c.clip_profile || '');
  const campCp = L.campaigns.find(x => x.id === c.campaign_id)?.clip_profile;
  const usedCp = L.clipProfiles.find(x => x.key === (c.clip_profile || campCp));
  const [busy, setBusy] = useState(false);
  const patch = async (body: Record<string, unknown>, msg = 'Saved') => {
    try { await api('/api/creators/' + c.id, { method: 'PATCH', body }); toast(msg); reload(); } catch (ex) { toast((ex as Error).message, true); }
  };
  return (
    <Card>
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2"><h3 className="text-lg font-semibold text-white">{c.name || c.handle}</h3><Chip>{PLAT[c.platform]}</Chip>{creatorStatus(c)}{permissionChip(c)}{usedCp && <ProfileChip name={usedCp.name} color={usedCp.color} icon={usedCp.icon} />}</div>
          <a href={c.url} target="_blank" rel="noopener" className="text-[13px] text-zinc-500 hover:text-zinc-300">{c.url}</a>
          <Muted className="mt-1">Checked {ago(c.last_check)}{c.status === 'active' && c.next_scan ? ` · next ${when(c.next_scan)} Perth time` : ''}{c.processed ? ` · ${c.processed} processed` : ''}</Muted>
          {c.last_status === 'error' && <p className="mt-1 text-[13px] text-red-300">{c.last_error || 'The last check failed.'}{c.fails ? ` Retrying automatically (attempt ${c.fails}).` : ''}</p>}
          <p className="mt-1 text-[12px] text-zinc-500" title={c.automation.how}>{c.automation.label}: {c.automation.how}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" busy={busy} onClick={async () => { setBusy(true); await api(`/api/creators/${c.id}/scan`, { method: 'POST' }); toast('Checking now…'); setTimeout(() => { setBusy(false); reload(); }, 1500); }}><RefreshCw className="size-3.5" />Check now</Button>
          <Button size="sm" onClick={() => patch({ status: c.status === 'active' ? 'paused' : 'active' }, c.status === 'active' ? 'Monitoring paused' : 'Monitoring resumed')}>{c.status === 'active' ? 'Disable monitoring' : 'Enable monitoring'}</Button>
          <Button size="sm" variant="danger" onClick={async () => { if (!confirm(`Remove ${c.name || c.handle}? Clips already made are kept.`)) return; await api('/api/creators/' + c.id, { method: 'DELETE' }); toast('Removed'); reload(); }}>Remove</Button>
        </div>
      </div>
      <div className="mt-4 flex flex-col gap-1 border-t border-ink-700 pt-3">
        <PermissionsPanel c={c} L={L} reload={reload} />
        <Collapse title="Latest uploads and streams"><StreamsList c={c} onAction={reload} /></Collapse>
        <Collapse title="Edit details and clipping settings">
          <div className="flex flex-col gap-3">
            <Field label="Display name"><Input value={name} maxLength={80} onChange={e => setName(e.target.value)} /></Field>
            <Check checked={auto} onChange={setAuto}>Start clipping new videos automatically (only with permission and link import on)</Check>
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Campaign"><Select value={camp} onChange={e => setCamp(e.target.value)} options={[['', 'No campaign'], ...L.campaigns.map(x => [x.id, x.name] as [number, string])]} /></Field>
              <Field label="Instruction profile"><Select value={prof} onChange={e => setProf(e.target.value)} options={[['', 'No saved instructions'], ...L.profiles.map(x => [x.id, x.name] as [number, string])]} /></Field>
              <Field label="Watermark"><Select value={wm} onChange={e => setWm(e.target.value)} options={[['', 'No watermark'], ...L.watermarks.map(x => [x.id, x.name] as [number, string])]} /></Field>
            </div>
            <ProfileSelect value={cp} onChange={setCp} profiles={L.clipProfiles} hint="(what kind of clips this creator makes)"
              inherit={campCp ? `Same as the campaign (${L.clipProfiles.find(x => x.key === campCp)?.name})` : 'All profiles: each clip’s best fit (default)'} />
            <Field label="Extra instructions for this creator"><Textarea rows={3} maxLength={2000} value={instr} onChange={e => setInstr(e.target.value)} placeholder='What to look for, e.g. "chat arguments, rage moments. Skip long donation reading."' /></Field>
            <div><Button size="sm" variant="primary" onClick={() => patch({ name, auto, campaign_id: camp, profile_id: prof, watermark_id: wm, instructions: instr, clip_profile: cp })}>Save</Button></div>
          </div>
        </Collapse>
        <Collapse title={<>Footage from platform links <Chip tone={c.link_import ? 'info' : undefined}>{c.link_import ? 'On' : 'Off'}</Chip></>}>
          <div className="flex flex-col gap-2">
            <Muted>Off by default. When on, ClipForge fetches this creator’s past broadcasts from their platform link (with yt-dlp or part-by-part reading) so it can clip them. Only for creators whose footage you have permission to use (direct or through a campaign). Platforms can block this at any time; uploading the file always works.</Muted>
            <Check checked={c.link_import} onChange={v => patch({ link_import: v }, v ? 'Link import on' : 'Link import off')}>Fetch this creator’s footage from platform links</Check>
          </div>
        </Collapse>
      </div>
    </Card>
  );
}

export default function CreatorManagement() {
  const toast = useToast();
  const creators = useData(() => api<Creator[]>('/api/creators'));
  const L = useData<Lookups>(() => lookups(), [], false);
  const mon = useData(() => api('/api/monitor'), [], false);
  const [name, setName] = useState(''), [plat, setPlat] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  if (!creators.data || !L.data) return <Loading />;
  const reload = () => { creators.reload(); L.reload(); };
  return (
    <>
      <PageHeader title="Creator Management" sub="Add the 5–10 creators you clip, record the permission you have for their footage, and choose how each one is monitored."
        right={<Button onClick={async () => { await api('/api/creators/scan', { method: 'POST' }); toast('Checking every active creator…'); }} disabled={!creators.data.some(c => c.status === 'active')}><RefreshCw className="size-4" />Check all now</Button>} />
      <Card className="mb-6">
        <form className="flex flex-col gap-3" onSubmit={async e => {
          e.preventDefault(); setErr(''); setBusy(true);
          try { const r = await api<Creator>('/api/creators', { method: 'POST', body: { name, platform: plat } }); setName(''); toast(r.warning ? 'Added. ' + r.warning : 'Added. Now record the permission you have for their footage.'); reload(); }
          catch (ex) { setErr((ex as Error).message); } finally { setBusy(false); }
        }}>
          <h2 className="font-semibold text-white">Add a creator</h2>
          <div className="flex flex-wrap gap-3">
            <Input className="min-w-[260px] flex-1" value={name} maxLength={200} onChange={e => setName(e.target.value)} placeholder="Channel name or link, e.g. kick.com/name, twitch.tv/name, youtube.com/@name" aria-label="Creator name or link" />
            <Select className="w-44" value={plat} onChange={e => setPlat(e.target.value)} options={[['', 'Detect from link'], ['kick', 'Kick'], ['twitch', 'Twitch'], ['youtube', 'YouTube']]} aria-label="Platform" />
            <Button type="submit" variant="primary" busy={busy}><Plus className="size-4" />Add creator</Button>
          </div>
          <ErrorText>{err}</ErrorText>
          {mon.data && <Muted>{mon.data.scan_every ? `Every active creator is checked every ${mon.data.scan_every >= 60 ? (mon.data.scan_every / 60) + ' hour' + (mon.data.scan_every > 60 ? 's' : '') : mon.data.scan_every + ' minutes'} (every 10 minutes while they’re live and for 3 hours after), plus a full check daily at ${mon.data.scan_hour}:00 Perth time` : `Every active creator is checked daily at ${mon.data.scan_hour}:00 Perth time (next: ${mon.data.next_scan_text})`}, and whenever you press Check now. Checks only run while ClipForge is open and your Mac is awake. ${mon.data.keep_awake?.supported ? (mon.data.keep_awake.enabled ? 'ClipForge keeps the Mac awake while it’s on the charger (lid open). ' : 'Staying awake on the charger is switched off in Settings. ') : ''}Every replay a creator streamed while the Mac was asleep is clipped when it wakes.</Muted>}
        </form>
      </Card>
      {!creators.data.length && <Empty>No creators yet. Add one above.</Empty>}
      <div className="flex flex-col gap-4">{creators.data.map(c => <CreatorCard key={c.id + ':' + c.permissions.length + ':' + c.link_import + ':' + c.status} c={c} L={L.data!} reload={reload} />)}</div>
    </>
  );
}
