import { Cpu, Download, HardDrive, MemoryStick, Sparkles } from 'lucide-react';
import { useEffect, useState } from 'react';
import { applyUpdate, type UpdateInfo } from '../components/UpdateBanner';
import { CAPTION_STYLES } from '../components/clipPanels';
import { Button, Card, Check, Chip, Collapse, Field, Input, Loading, Muted, PageHeader, Progress, Select, Tabs } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import type { Settings } from '../types';

/* eslint-disable @typescript-eslint/no-explicit-any */
function useForm(s: Settings, keys: string[], defaults: Record<string, string> = {}) {
  const [f, setF] = useState<Record<string, string>>(Object.fromEntries(keys.map(k => [k, s[k] || defaults[k] || ''])));
  return { f, set: (k: string) => (e: any) => setF({ ...f, [k]: typeof e === 'string' ? e : e.target.type === 'checkbox' ? (e.target.checked ? '1' : '0') : e.target.value }), setF };
}

function BuiltinAI({ b, s, reload, reloadSettings }: { b: any; s: Settings; reload: () => void; reloadSettings: () => void }) {
  const toast = useToast();
  const [test, setTest] = useState<Record<string, string>>({});
  const job = b.job || {}, running = job.state === 'running';
  const ready = b.models.text.ready && b.models.vision.ready, some = b.models.text.ready || b.models.vision.ready;
  const on = s.builtin_ai !== 'off';
  useEffect(() => { if (!running) return; const t = setInterval(reload, 2000); return () => clearInterval(t); }, [running, reload]);
  async function start() {
    try { await api('/api/ai/builtin/install', { method: 'POST' }); toast('Downloading in the background. You can keep working.'); reload(); }
    catch (ex) { toast((ex as Error).message, true); }
  }
  async function runTest(kind: 'text' | 'vision') {
    setTest(t => ({ ...t, [kind]: 'Testing… the first answer takes a little longer while the model loads.' }));
    const r = await api('/api/ai/test', { method: 'POST', body: { model: 'builtin:' + kind } });
    setTest(t => ({ ...t, [kind]: r.ok ? `Works: replied “${r.reply}” in ${r.seconds}s` : r.error }));
  }
  const chip = !b.possible ? <Chip tone="bad">Not available on this Mac</Chip> : running ? <Chip tone="warn">Downloading · {Math.round((job.progress || 0) * 100)}%</Chip>
    : ready ? <Chip tone={on ? 'ok' : undefined}>{on ? 'Ready' : 'Turned off'}</Chip> : <Chip>Not downloaded</Chip>;
  return (
    <Card className="flex flex-col gap-3 lg:col-span-2">
      <div className="flex items-center gap-2"><Sparkles className="size-4 text-violet-300" /><h2 className="flex-1 font-semibold text-white">Built-in AI</h2>{chip}</div>
      <Muted>Runs inside ClipForge on this Mac, with no other app to install. It writes titles and captions, gives a second opinion on every clip, and describes what is on screen. It is optional: without it ClipForge uses its built-in rules.</Muted>
      {!b.possible && <p className="text-[13px] text-amber-300">{b.reason}</p>}
      <div className="grid gap-2 md:grid-cols-2">{(['text', 'vision'] as const).map(k => {
        const m = b.models[k];
        return <div key={k} className="rounded-xl border border-ink-700 bg-ink-850 p-3 text-[13px]">
          <div className="flex items-center gap-2"><span className="flex-1 text-white">{m.label}</span><Chip tone={k === 'vision' ? 'info' : undefined}>{k}</Chip>{m.ready && <Chip tone="ok">downloaded</Chip>}</div>
          <div className="mt-1 text-zinc-400">{m.does[0].toUpperCase() + m.does.slice(1)}.</div>
          <div className="mt-1 text-zinc-500">{m.size_gb} GB download · about {m.ram_gb} GB memory while it works</div>
          {test[k] && <p className="mt-2 text-zinc-300">{test[k]}</p>}
        </div>;
      })}</div>
      {(running || job.state === 'error' || job.state === 'done') && <div className="flex flex-col gap-2 rounded-xl border border-ink-700 bg-ink-850 p-3 text-[13px]">
        {running && <Progress value={job.progress || 0} />}
        <span className={job.state === 'error' ? 'text-red-300' : 'text-zinc-300'}>{job.message}</span>
      </div>}
      <div className="flex flex-wrap items-center gap-2">
        {b.possible && !ready && !running && <Button variant="primary" onClick={start}><Download className="size-4" />{job.state === 'error' || some || b.engine ? 'Finish downloading' : `Download AI model (${b.download_gb} GB)`}</Button>}
        {b.models.text.ready && <Button onClick={() => runTest('text')}>Test text model</Button>}
        {b.models.vision.ready && <Button onClick={() => runTest('vision')}>Test vision model</Button>}
        {ready && <Button variant="quiet" onClick={async () => { await api('/api/settings', { method: 'PUT', body: { builtin_ai: on ? 'off' : '' } }); toast(on ? 'Built-in AI turned off' : 'Built-in AI turned on'); reloadSettings(); }}>{on ? 'Turn off' : 'Turn on'}</Button>}
        <span className="flex-1" />
        {(b.engine || some) && !running && <Button variant="quiet" onClick={async () => {
          try { await api('/api/ai/builtin/remove', { method: 'POST' }); toast('Removed'); setTest({}); reload(); } catch (ex) { toast((ex as Error).message, true); }
        }}>Remove{b.disk_gb ? ` (frees ${b.disk_gb} GB)` : ''}</Button>}
      </div>
      {b.possible && !ready && !running && <Muted>One-time download of about {b.download_gb} GB (the AI engine, then the two models). It runs in the background, and if it is interrupted pressing the button again carries on where it stopped. About {Math.ceil(b.download_gb + 1)} GB of free disk space is needed.</Muted>}
    </Card>
  );
}

function LocalAI({ s, reloadSettings }: { s: Settings; reloadSettings: () => void }) {
  const toast = useToast();
  const ai = useData<any>(() => api('/api/ai/status'), [], false);
  const [text, setText] = useState(s.ollama_model || ''), [vision, setVision] = useState(s.vision_model || ''), [whisper, setWhisper] = useState(s.whisper_model || '');
  const [test, setTest] = useState<Record<string, string>>({});
  if (!ai.data) return <Loading label="Checking the local AI…" />;
  const o = ai.data.ollama, sys = ai.data.system, b = ai.data.builtin;
  const builtinOn = b.models.text.ready && b.models.vision.ready && s.builtin_ai !== 'off';
  const names: [string, string][] = [['', 'None (rules only)'], ...o.models.map((m: any) => [m.name, `${m.name}${m.params ? ' · ' + m.params : ''} · ${m.size_gb} GB`])];
  async function runTest(model: string) {
    setTest({ ...test, [model]: 'Testing…' });
    const r = await api('/api/ai/test', { method: 'POST', body: { model } });
    setTest(t => ({ ...t, [model]: r.ok ? `Works: replied “${r.reply}” in ${r.seconds}s` : r.error }));
  }
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <BuiltinAI b={b} s={s} reload={ai.reload} reloadSettings={reloadSettings} />
      <Card className="flex flex-col gap-3">
        <h2 className="font-semibold text-white">This Mac</h2>
        <div className="grid grid-cols-3 gap-3 text-[13px]">
          <div className="rounded-xl bg-ink-850 p-3"><Cpu className="mb-1 size-4 text-zinc-500" /><div className="text-white">{sys.apple_silicon ? 'Apple Silicon' : sys.machine}</div><div className="text-zinc-500">{sys.cpus} cores</div></div>
          <div className="rounded-xl bg-ink-850 p-3"><MemoryStick className="mb-1 size-4 text-zinc-500" /><div className="text-white">{sys.ram_gb ? sys.ram_gb + ' GB' : '–'}</div><div className="text-zinc-500">memory</div></div>
          <div className="rounded-xl bg-ink-850 p-3"><HardDrive className="mb-1 size-4 text-zinc-500" /><div className="text-white">{sys.disk_free_gb} GB</div><div className="text-zinc-500">free</div></div>
        </div>
        <Field label="Speech-to-text model (local Whisper)"><Select value={whisper} onChange={e => setWhisper(e.target.value)} options={ai.data.whisper.models.map(([v, l]: [string, string]) => [v, v ? l : `Automatic (${ai.data.whisper.default}, ${ai.data.whisper.device})`])} /></Field>
        <Muted>{ai.data.whisper.mlx_available ? 'MLX Whisper is installed, so transcription runs on the Apple chip (faster-whisper is the backup).' : 'Uses faster-whisper on the CPU. Larger models are more accurate and slower.'}</Muted>
        {!ai.data.whisper.mlx_available && ai.data.whisper.mlx_possible && <div className="flex flex-wrap items-center gap-2 rounded-xl border border-ink-700 bg-ink-850 p-3 text-[13px]">
          <span className="flex-1 text-zinc-300">{ai.data.whisper.mlx_install?.message || 'MLX Whisper transcribes on the Apple chip, usually several times faster. It is about a 1 GB install, and the first video then downloads the speech model once.'}</span>
          {ai.data.whisper.mlx_install?.state !== 'running' && ai.data.whisper.mlx_install?.state !== 'done' && <Button size="sm" onClick={async () => { try { await api('/api/ai/install-mlx', { method: 'POST' }); toast('Installing in the background'); ai.reload(); } catch (ex) { toast((ex as Error).message, true); } }}>Install MLX Whisper</Button>}</div>}
        <div><Button onClick={async () => { await api('/api/settings', { method: 'PUT', body: { whisper_model: whisper } }); toast('Saved'); }}>Save speech model</Button></div>
        {ai.data.jobs.length > 0 && <Collapse title="AI job status"><div className="flex flex-wrap gap-1.5">{ai.data.jobs.map((j: any, i: number) => <Chip key={i} tone={j.status === 'done' ? 'ok' : j.status === 'error' ? 'bad' : 'warn'}>{j.kind}: {j.status} × {j.n}</Chip>)}</div></Collapse>}
      </Card>
      <Card className="flex flex-col gap-2">
        <Collapse title="Advanced: use Ollama instead" right={o.running ? <Chip tone="ok">Ollama running</Chip> : undefined}>
          <div className="flex flex-col gap-3">
            <Muted>{builtinOn ? 'The built-in AI is on, so Ollama is not used. Turn the built-in AI off to use Ollama models instead.' : 'Only needed if you already use the Ollama app, or the built-in AI does not suit you. ClipForge uses Ollama when the built-in AI is not downloaded or is turned off.'}</Muted>
            <div className="flex items-center gap-2 text-[13px]"><span className="flex-1 text-zinc-300">Ollama</span>
              <Chip tone={o.running ? 'ok' : o.installed ? 'warn' : undefined}>{o.running ? `Running${o.version ? ' · v' + o.version : ''}` : o.installed ? 'Installed, not running' : 'Not installed'}</Chip></div>
            <Field label="Text model" hint="(second opinion on clips, captions, briefs)"><Select value={text} onChange={e => setText(e.target.value)} options={o.models.length || !text ? names : [...names, [text, text + ' (not found)']]} /></Field>
            <Field label="Vision model" hint="(describes what is on screen)"><Select value={vision} onChange={e => setVision(e.target.value)} options={o.models.length || !vision ? names : [...names, [vision, vision + ' (not found)']]} /></Field>
            <div className="flex flex-wrap gap-2">
              <Button onClick={async () => { await api('/api/settings', { method: 'PUT', body: { ollama_model: text, vision_model: vision } }); toast('Saved'); reloadSettings(); }}>Save Ollama models</Button>
              {text && <Button onClick={() => runTest(text)} disabled={!o.running}>Test text model</Button>}
              {vision && <Button onClick={() => runTest(vision)} disabled={!o.running}>Test vision model</Button>}
              <Button variant="quiet" onClick={ai.reload}>Check again</Button>
            </div>
            {Object.entries(test).map(([m, r]) => <p key={m} className="text-[13px] text-zinc-300"><strong>{m}:</strong> {r}</p>)}
            <div className="text-[13px] text-zinc-400">Models that suit an 8 GB Mac in Ollama:</div>
            <div className="grid gap-2">{ai.data.recommended.map((m: any) => {
              const have = o.models.some((x: any) => x.name === m.name || x.name === m.name + ':latest');
              return <div key={m.name} className="rounded-xl border border-ink-700 bg-ink-850 p-3 text-[13px]"><div className="flex items-center gap-2"><code className="flex-1 text-white">{m.name}</code><Chip tone={m.kind === 'vision' ? 'info' : undefined}>{m.kind}</Chip>{have && <Chip tone="ok">installed</Chip>}</div>
                <div className="mt-1 text-zinc-500">{m.size_gb} GB download · about {m.ram_gb} GB memory</div><div className="mt-1 text-zinc-400">{m.note}</div></div>;
            })}</div>
          </div>
        </Collapse>
      </Card>
    </div>
  );
}

function General({ s, reload }: { s: Settings; reload: () => void }) {
  const toast = useToast();
  const { f, set } = useForm(s, ['trends_geo', 'public_url', 'scan_hour', 'scan_every', 'keep_awake', 'min_stream_minutes', 'twitch_client_id', 'twitch_client_secret', 'kick_client_id', 'kick_client_secret', 'yt_api_key'], { trends_geo: 'US', scan_hour: '6', scan_every: '30', keep_awake: '1', min_stream_minutes: '20' });
  const save = async (keys: string[]) => { await api('/api/settings', { method: 'PUT', body: Object.fromEntries(keys.map(k => [k, f[k]])) }); toast('Saved'); reload(); };
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Monitoring</h2>
        <Field label="Check creators for new streams"><Select value={f.scan_every} onChange={set('scan_every')} options={[['10', 'Every 10 minutes'], ['15', 'Every 15 minutes'], ['30', 'Every 30 minutes (recommended)'], ['60', 'Every hour'], ['120', 'Every 2 hours'], ['240', 'Every 4 hours'], ['0', 'Once a day only']]} /></Field>
        <Muted>While a creator is live, and for 3 hours after, ClipForge checks them every 10 minutes so their replay is clipped soon after the stream ends.</Muted>
        <Check checked={f.keep_awake !== '0'} onChange={v => set('keep_awake')(v ? '1' : '0')}>Stay awake on the charger so creators are clipped overnight</Check>
        <Muted>Only while your Mac is plugged in: on battery it sleeps as normal. The screen still turns off. Leave the lid open, because closing it always puts a MacBook to sleep. If the Mac does sleep, ClipForge clips every stream it missed as soon as it wakes.</Muted>
        <Field label="Daily check time (Perth)"><Select value={f.scan_hour} onChange={set('scan_hour')} options={Array.from({ length: 24 }, (_, i) => [String(i), `${i % 12 || 12}:00 ${i < 12 ? 'am' : 'pm'}`] as [string, string])} /></Field>
        <Field label="Ignore videos shorter than (minutes)"><Input type="number" min={1} max={600} value={f.min_stream_minutes} onChange={set('min_stream_minutes')} /></Field>
        <Muted>Twitch’s official Helix API lists broadcasts reliably. Make a free app at dev.twitch.tv/console and paste its Client ID and Secret.</Muted>
        <Field label="Twitch Client ID"><Input value={f.twitch_client_id} onChange={set('twitch_client_id')} autoComplete="off" /></Field>
        <Field label="Twitch Client Secret"><Input type="password" value={f.twitch_client_secret} onChange={set('twitch_client_secret')} placeholder={s.secrets_set.twitch_client_secret ? 'Saved and encrypted. Type to replace.' : ''} autoComplete="off" /></Field>
        <div><Button variant="primary" onClick={() => save(['scan_hour', 'scan_every', 'keep_awake', 'min_stream_minutes', 'twitch_client_id', 'twitch_client_secret'])}>Save</Button></div></Card>
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Official APIs for YouTube and Kick</h2>
        <Muted>YouTube: if you connected YouTube on the Publishing page, ClipForge already uses the official YouTube Data API to find streams (about 3 of your 10,000 free daily quota units per check). Or paste a YouTube Data API key from console.cloud.google.com.</Muted>
        <Field label="YouTube Data API key" hint="(optional)"><Input type="password" value={f.yt_api_key} onChange={set('yt_api_key')} placeholder={s.secrets_set.yt_api_key ? 'Saved and encrypted. Type to replace.' : ''} autoComplete="off" /></Field>
        <Muted>Kick: make an app at kick.com → Settings → Developer, then paste its Client ID and Secret. Kick’s official API tells ClipForge when a creator is live. It has no list of past broadcasts, so replays still come from the channel page, and only for creators with link import switched on.</Muted>
        <Field label="Kick Client ID"><Input value={f.kick_client_id} onChange={set('kick_client_id')} autoComplete="off" /></Field>
        <Field label="Kick Client Secret"><Input type="password" value={f.kick_client_secret} onChange={set('kick_client_secret')} placeholder={s.secrets_set.kick_client_secret ? 'Saved and encrypted. Type to replace.' : ''} autoComplete="off" /></Field>
        <div><Button variant="primary" onClick={() => save(['yt_api_key', 'kick_client_id', 'kick_client_secret'])}>Save</Button></div></Card>
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Trends and sign-in</h2>
        <Field label="Trend region" hint="(two-letter code)"><Input value={f.trends_geo} maxLength={2} onChange={set('trends_geo')} /></Field>
        <Field label="Public address" hint="(only for TikTok sign-in)"><Input value={f.public_url} onChange={set('public_url')} placeholder="https://…" /></Field>
        <div><Button variant="primary" onClick={() => save(['trends_geo', 'public_url'])}>Save</Button></div></Card>
    </div>
  );
}

function Footage({ s, reload }: { s: Settings; reload: () => void }) {
  const toast = useToast();
  const { f, set } = useForm(s, ['link_import_adhoc', 'ingest_mode', 'allow_fallback', 'quality_threshold', 'section_len', 'ctx_before', 'ctx_after', 'frame_every', 'visual_check', 'max_height', 'project_workers', 'clip_min_sec', 'clip_max_sec', 'cap_style_default', 'cap_size_default', 'judge_min_score', 'max_daily_clips', 'ranker_min_outcomes', 'ranker_auto'],
    { ranker_min_outcomes: '30', ranker_auto: '1', clip_min_sec: '20', clip_max_sec: '60', cap_style_default: 'auto', cap_size_default: '100', judge_min_score: '0', max_daily_clips: '0', ingest_mode: 'auto', allow_fallback: '1', quality_threshold: '55', section_len: '600', ctx_before: '12', ctx_after: '10', frame_every: '60', visual_check: '1', max_height: '1080', project_workers: '2', link_import_adhoc: '0' });
  const [probe, setProbe] = useState(''), [out, setOut] = useState('');
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Where footage comes from</h2>
        <Muted>Uploading a video file always works. Fetching footage from Kick, Twitch or YouTube links is off by default: it uses yt-dlp, which those platforms don’t officially support, so use it only for footage you have permission to use. Per-creator link import is switched in Creator Management.</Muted>
        <Check checked={f.link_import_adhoc === '1'} onChange={v => set('link_import_adhoc')(v ? '1' : '0')}>Allow importing one-off videos from a link (Import a video)</Check>
        <Field label="How to read linked recordings"><Select value={f.ingest_mode} onChange={set('ingest_mode')} options={[['auto', 'Part by part, full download only if impossible'], ['stream_first', 'Part by part only'], ['full_download', 'Always download the whole video first']]} /></Field>
        <Check checked={f.allow_fallback !== '0'} onChange={v => set('allow_fallback')(v ? '1' : '0')}>Allow a full download when a recording can’t be read part by part</Check>
        <div><Button variant="primary" onClick={async () => { await api('/api/settings', { method: 'PUT', body: { link_import_adhoc: f.link_import_adhoc, ingest_mode: f.ingest_mode, allow_fallback: f.allow_fallback } }); toast('Saved'); reload(); }}>Save</Button></div>
        <Collapse title="Test a link (what can ClipForge really read from it?)"><div className="flex flex-col gap-2">
          <Input value={probe} onChange={e => setProbe(e.target.value)} placeholder="Paste a recording link" />
          <div><Button size="sm" onClick={async () => { setOut('Trying it for real…'); try { const r = await api('/api/probe', { method: 'POST', body: { url: probe.trim() } }); setOut([r.verdict, ...(r.steps || []).map((x: any) => `${x.ok ? '✓' : '✗'} ${x.step}${x.ok ? '' : ': ' + (x.error || '').slice(-200)}`), r.advice ? 'What to do: ' + r.advice : ''].filter(Boolean).join('\n')); } catch (ex) { setOut((ex as Error).message); } }}>Test</Button></div>
          {out && <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-ink-850 p-3 text-[12px] text-zinc-300">{out}</pre>}</div></Collapse>
      </Card>
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Clip defaults</h2>
        <Muted>Used for every new video. A campaign’s own length limits always win.</Muted>
        <div className="grid grid-cols-2 gap-3"><Field label="Shortest clip (s)"><Input type="number" min={5} max={120} value={f.clip_min_sec} onChange={set('clip_min_sec')} /></Field>
          <Field label="Longest clip (s)"><Input type="number" min={10} max={180} value={f.clip_max_sec} onChange={set('clip_max_sec')} /></Field></div>
        <div className="grid grid-cols-2 gap-3"><Field label="Caption style"><Select value={f.cap_style_default} onChange={set('cap_style_default')} options={[['auto', 'Let the Viral Judge pick'], ...CAPTION_STYLES.map(([k, l]) => [k, l] as [string, string])]} /></Field>
          <Field label={`Caption size ${f.cap_size_default}%`}><input type="range" min={60} max={150} step={5} value={f.cap_size_default} onChange={e => set('cap_size_default')(e.target.value)} className="accent-brand-500 mt-3" /></Field></div>
        <div className="grid grid-cols-2 gap-3"><Field label="Lowest Viral Judge score to review" hint="0 = show all"><Input type="number" min={0} max={95} value={f.judge_min_score} onChange={set('judge_min_score')} /></Field>
          <Field label="Most clips per day (automatic finds)" hint="0 = no limit"><Input type="number" min={0} max={500} value={f.max_daily_clips} onChange={set('max_daily_clips')} /></Field></div>
        <div className="grid grid-cols-2 items-end gap-3"><Field label="Decisions before the ranker learns"><Input type="number" min={10} max={1000} value={f.ranker_min_outcomes} onChange={set('ranker_min_outcomes')} /></Field>
          <Check checked={f.ranker_auto !== '0'} onChange={v => set('ranker_auto')(v ? '1' : '0')}>Retrain by itself as decisions come in</Check></div>
        <div><Button variant="primary" onClick={async () => {
          if (+f.clip_max_sec < +f.clip_min_sec + 5) { toast('The longest clip must be at least 5 s more than the shortest.', true); return; }
          await api('/api/settings', { method: 'PUT', body: { clip_min_sec: f.clip_min_sec, clip_max_sec: f.clip_max_sec, cap_style_default: f.cap_style_default === 'auto' ? '' : f.cap_style_default, cap_size_default: f.cap_size_default === '100' ? '' : f.cap_size_default, judge_min_score: f.judge_min_score, max_daily_clips: f.max_daily_clips, ranker_min_outcomes: String(Math.max(10, +f.ranker_min_outcomes || 30)), ranker_auto: f.ranker_auto } }); toast('Saved'); reload();
        }}>Save</Button></div>
      </Card>
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Clip production</h2>
        <Field label="Quality bar (0–95)" hint="Moments below this aren’t rendered. Higher = fewer, better clips."><Input type="number" min={0} max={95} value={f.quality_threshold} onChange={set('quality_threshold')} /></Field>
        <div className="grid grid-cols-2 gap-3"><Field label="Context before a clip (s)"><Input type="number" min={0} max={60} value={f.ctx_before} onChange={set('ctx_before')} /></Field><Field label="Context after a clip (s)"><Input type="number" min={0} max={60} value={f.ctx_after} onChange={set('ctx_after')} /></Field></div>
        <div className="grid grid-cols-2 gap-3"><Field label="Analysis section (min)"><Input type="number" min={2} max={30} value={String(Math.round(+f.section_len / 60))} onChange={e => set('section_len')(String(+e.target.value * 60))} /></Field>
          <Field label="Peek at the picture every"><Select value={f.frame_every} onChange={set('frame_every')} options={[['0', 'Off'], ['30', '30 s'], ['60', 'Minute'], ['120', '2 min']]} /></Field></div>
        <div className="grid grid-cols-2 gap-3"><Field label="Highest source quality"><Select value={f.max_height} onChange={set('max_height')} options={[['720', '720p'], ['1080', '1080p'], ['1440', '1440p'], ['2160', '4K']]} /></Field>
          <Field label="Videos processed at once"><Select value={f.project_workers} onChange={set('project_workers')} options={[['1', '1'], ['2', '2'], ['3', '3']]} /></Field></div>
        <Check checked={f.visual_check !== '0'} onChange={v => set('visual_check')(v ? '1' : '0')}>Let the visual analyst look at the strongest moments</Check>
        <div><Button variant="primary" onClick={async () => { await api('/api/settings', { method: 'PUT', body: { quality_threshold: f.quality_threshold, ctx_before: f.ctx_before, ctx_after: f.ctx_after, section_len: f.section_len, frame_every: f.frame_every, max_height: f.max_height, project_workers: f.project_workers, visual_check: f.visual_check } }); toast('Saved. “Videos at once” applies after a restart.'); reload(); }}>Save</Button></div>
      </Card>
    </div>
  );
}

function AppCard() {
  const toast = useToast();
  const up = useData<UpdateInfo>(() => api('/api/update/check?force=1'), [], false);
  const s = useData<Settings>(() => api('/api/settings'), [], false);
  const launcher = useData<any>(() => api('/api/launcher'), [], false);
  const [repo, setRepo] = useState<string | null>(null), [tok, setTok] = useState('');
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Updates</h2>
        {up.data && <Muted>Installed version {up.data.current_pretty}. {up.data.error ? up.data.error : up.data.available ? `Version ${up.data.latest_pretty} is available.` : 'You have the latest version.'}</Muted>}
        <Field label="Update source (GitHub repository)"><Input value={repo ?? s.data?.update_repo ?? ''} onChange={e => setRepo(e.target.value)} placeholder="your-name/clipforge" /></Field>
        <Field label="Access token" hint="(only for a private repository)"><Input type="password" value={tok} onChange={e => setTok(e.target.value)} placeholder={s.data?.secrets_set?.update_token ? 'Saved and encrypted. Type to replace.' : ''} /></Field>
        <div className="flex gap-2"><Button onClick={async () => { await api('/api/settings', { method: 'PUT', body: { update_repo: repo ?? s.data?.update_repo ?? '', update_token: tok } }); up.reload(); toast('Saved'); }}>Save and check</Button>
          {up.data?.available && up.data.can_apply && <Button variant="primary" onClick={() => applyUpdate(up.data!.current)}>Update now</Button>}</div></Card>
      <Card className="flex flex-col gap-3"><h2 className="font-semibold text-white">Open and quit</h2>
        {launcher.data?.mac && <Muted>{launcher.data.installed ? 'The ClipForge app is installed: press Cmd + Space, type ClipForge, press Enter.' : 'The ClipForge app isn’t installed yet.'}</Muted>}
        {launcher.data?.mac && <div><Button onClick={async () => { try { const r = await fetch('/api/launcher', { method: 'POST', headers: { 'X-ClipForge': '1' } }); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Failed'); toast('ClipForge app installed'); launcher.reload(); } catch (ex) { toast((ex as Error).message, true); } }}>{launcher.data.installed ? 'Repair the ClipForge app' : 'Install the ClipForge app'}</Button></div>}
        <Muted>ClipForge keeps running quietly in the background after you close this tab, so it can keep monitoring. Quit it here to stop it fully; open it again from Spotlight.</Muted>
        <div><Button variant="danger" onClick={async () => {
          if (!confirm('Quit ClipForge? Anything still processing pauses and picks up next time.')) return;
          try { await fetch('/api/quit', { method: 'POST', headers: { 'X-ClipForge': '1' } }); } catch { /* gone */ }
          document.body.innerHTML = '<div style="min-height:100vh;display:grid;place-items:center;background:#07070b;color:#e4e4e7;font:15px -apple-system,sans-serif"><div style="max-width:380px"><h2 style="font-size:20px;color:#fff;margin-bottom:8px">ClipForge has stopped</h2><p style="color:#a1a1aa">You can close this tab. To start it again, press Cmd + Space, type ClipForge, and press Enter.</p></div></div>';
        }}>Quit ClipForge</Button></div>
        <Muted><a className="text-brand-300 hover:underline" href="/classic">Open the previous dashboard</a> (kept for now while the new one settles in).</Muted>
      </Card>
    </div>
  );
}

export default function SettingsPage() {
  const [tab, setTab] = useState<'ai' | 'general' | 'footage' | 'app'>('ai');
  const s = useData<Settings>(() => api('/api/settings'), [], false);
  if (!s.data) return <Loading />;
  return (
    <>
      <PageHeader title="Settings" sub="Local AI models, monitoring, where footage comes from, clip production and updates." />
      <Tabs value={tab} onChange={setTab} items={[['ai', 'Local AI'], ['general', 'Monitoring'], ['footage', 'Footage & production'], ['app', 'Updates & app']]} />
      {tab === 'ai' && <LocalAI s={s.data} reloadSettings={s.reload} />}
      {tab === 'general' && <General s={s.data} reload={s.reload} />}
      {tab === 'footage' && <Footage s={s.data} reload={s.reload} />}
      {tab === 'app' && <AppCard />}
    </>
  );
}
