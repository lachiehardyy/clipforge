import { CheckCircle2, CircleAlert, Gavel, Layers, Quote, ShieldCheck, XCircle } from 'lucide-react';
import { fmt } from '../services/format';
import type { Clip, ClipEdit, Judge, ProfileFit, QC, Quality } from '../types';
import { useState } from 'react';
import { ProfileChip, ProfileIcon } from './profiles';
import { Bar, Chip, Muted } from './ui';

const CAT: [keyof Judge['scores'], string, number][] = [['hook', 'Hook strength', 40], ['engagement', 'Engagement', 25], ['viral', 'Viral potential', 20], ['trend', 'Trend fit', 15]];
const REC = {
  publish: { tone: 'ok' as const, label: 'Recommend: publish', Icon: CheckCircle2 },
  review: { tone: 'warn' as const, label: 'Recommend: review first', Icon: CircleAlert },
  reject: { tone: 'bad' as const, label: 'Recommend: skip', Icon: XCircle },
};
export const LAYOUT_LABEL: Record<string, string> = { face: 'Face cam', screen: 'Screen / gameplay', split: 'Split (game + face)' };
export const STYLE_LABEL: Record<string, string> = { bold: 'Bold', gaming: 'Gaming', minimal: 'Minimal', emphasis: 'Word pop', punch: 'Streamer punch', clean: 'Podcast clean' };

export function RecChip({ j }: { j?: Judge | null }) {
  if (!j) return null;
  const r = REC[j.recommendation];
  return <Chip tone={r.tone}><r.Icon className="size-3" />{r.label}</Chip>;
}

export default function JudgePanel({ c, compact }: { c: Clip; compact?: boolean }) {
  const j = c.judge;
  if (!j) return <Muted>This clip was made before the Viral Judge existed. It will be judged the next time ClipForge starts.</Muted>;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Gavel className="size-4 text-brand-300" /><span className="text-[13px] font-semibold text-white">Viral Judge</span>
        <span className="num text-[13px] text-zinc-400">{j.total}/100</span><RecChip j={j} />
        {j.profile && <ProfileChip name={j.profile.name} color={j.profile.color} icon={j.profile.icon} />}
        {j.fits && <span className="text-[12px] text-zinc-500">{j.picked ? 'your pick' : 'best fit of all profiles'}</span>}
      </div>
      {!compact && j.explain.profile && <p className="-mt-2 text-[12.5px] text-zinc-400">{j.explain.profile}</p>}
      <div className="flex flex-col gap-2.5">
        {CAT.map(([k, label, w]) => (
          <div key={k}>
            <Bar label={<>{label} <span className="text-zinc-600">· {j.weights?.[k] != null ? Math.round(j.weights[k] * 100) : w}%</span></>} value={j.scores[k]} />
            {!compact && <p className="mt-0.5 pl-0 text-[12px] text-zinc-500 sm:pl-[152px]">{j.explain[k]}</p>}
          </div>
        ))}
      </div>
      {j.hook && (
        <div className="rounded-xl border border-ink-700 bg-ink-850 p-3">
          <div className="mb-1 flex items-center gap-2 text-[12px] text-zinc-400"><Quote className="size-3.5" />Strongest hook at <span className="num text-zinc-200">{fmt(j.hook.t)}</span>
            {j.hook.early ? <Chip tone="ok">in the first 3 s</Chip> : <Chip tone="warn">arrives late</Chip>}</div>
          <p className="text-[14px] text-zinc-100">“{j.hook.sentence}”</p>
          <p className="mt-1 text-[12px] text-zinc-500">{j.hook.why} {j.hook.payoff}</p>
        </div>
      )}
      {j.quality && <QualityList q={j.quality} compact={compact} />}
      {!compact && c.edit && <EditLine e={c.edit} />}
      {!compact && (
        <div className="grid gap-3 text-[12.5px] sm:grid-cols-3">
          <div><div className="text-zinc-500">Best length</div><div className="num text-zinc-100">{j.duration} s <span className="text-zinc-500">(now {Math.round(c.duration)} s)</span></div></div>
          <div><div className="text-zinc-500">Best layout</div><div className="text-zinc-100">{LAYOUT_LABEL[j.layout] || j.layout}</div></div>
          <div><div className="text-zinc-500">Best caption style</div><div className="text-zinc-100">{STYLE_LABEL[j.caption_style] || j.caption_style}</div></div>
        </div>
      )}
      {!compact && j.campaign_fit && (
        <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-3">
          <div className="mb-2 flex items-center gap-2 text-[12.5px] font-medium text-emerald-200">Campaign fit <span className="num">{j.campaign_fit.score}/100</span>
            {!j.campaign_fit.eligible && <Chip tone="bad">not eligible</Chip>}</div>
          <div className="flex flex-col gap-1.5">{j.campaign_fit.items.map(i => <Bar key={i.label} label={i.label} value={i.got} max={i.max} right={`${i.got}/${i.max}`} />)}</div>
          <ul className="mt-2 flex flex-col gap-0.5 text-[11.5px] text-zinc-500">{j.campaign_fit.items.map(i => <li key={i.label}>{i.label}: {i.detail}</li>)}</ul>
        </div>
      )}
      {j.fits && j.fits.length > 1 && <ProfileFits fits={j.fits} used={j.profile?.key} best={j.best_fit} compact={compact} />}
      <div className="flex flex-wrap gap-1.5">{j.audience.map(a => <Chip key={a} tone="info">{a}</Chip>)}</div>
      {j.weaknesses.length > 0 && <ul className="flex flex-col gap-1 text-[12.5px] text-amber-200/90">{j.weaknesses.map(w => <li key={w} className="flex gap-1.5"><CircleAlert className="mt-0.5 size-3.5 shrink-0" />{w}</li>)}</ul>}
      <Muted>{j.note}</Muted>
    </div>
  );
}

const EDIT_LABEL: Record<string, string> = { streamer: 'Streamer', podcast: 'Podcast', irl: 'IRL', other: 'Other creators' };

/** The clip-quality standard: entertaining, grabs attention, easy to follow, keeps moving, payoff, shareable. */
function QualityList({ q, compact }: { q: Quality; compact?: boolean }) {
  return (
    <div className="rounded-xl border border-ink-700 bg-ink-850 p-3">
      <div className="mb-2 flex items-center gap-2 text-[12px] text-zinc-400"><ShieldCheck className="size-3.5" />Quality standard
        <span className="num text-zinc-200">{q.passed}/{q.of}</span>{q.pass ? <Chip tone="ok">meets it</Chip> : <Chip tone="bad">misses it</Chip>}</div>
      <ul className={'grid gap-1 text-[12.5px] ' + (compact ? '' : 'sm:grid-cols-2')}>
        {q.checks.map(i => (
          <li key={i.key} className="flex gap-1.5" title={i.detail}>
            {i.ok === false ? <XCircle className="mt-0.5 size-3.5 shrink-0 text-rose-400" /> : i.ok ? <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-emerald-400" /> : <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-zinc-500" />}
            <span className={i.ok === false ? 'text-rose-200' : 'text-zinc-300'}>{i.label}{!compact && i.ok === false && <span className="text-zinc-500"> · {i.detail}</span>}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** How the clip was edited: its editing style and what it put in. */
function EditLine({ e }: { e: ClipEdit }) {
  const bits = [e.zooms ? `${e.zooms} zoom${e.zooms > 1 ? 's' : ''} on reactions` : 'no zooms',
    e.sfx && e.sfx.length ? `${e.sfx.length} sound effect${e.sfx.length > 1 ? 's' : ''}` : 'no sound effects',
    e.emph ? `${e.emph} highlighted word${e.emph > 1 ? 's' : ''}` : '', e.speakers === 2 ? 'a colour per speaker' : ''].filter(Boolean);
  return <p className="text-[12.5px] text-zinc-400"><span className="text-zinc-200">Edited in {EDIT_LABEL[e.category || ''] || 'the standard'} style:</span> {bits.join(', ')}.</p>;
}

/** How the clip scores under every clip profile, best first. */
export function ProfileFits({ fits, used, best, compact }: { fits: ProfileFit[]; used?: string; best?: string; compact?: boolean }) {
  const [all, setAll] = useState(false);
  const shown = all ? fits : fits.slice(0, compact ? 3 : 5);
  return (
    <div className="rounded-xl border border-ink-700 bg-ink-850 p-3">
      <div className="mb-2 flex items-center gap-2 text-[12px] text-zinc-400"><Layers className="size-3.5" />Scored by all {fits.length} clip profiles</div>
      <ol className="flex flex-col gap-1">{shown.map(f => (
        <li key={f.key} className="grid grid-cols-[20px_minmax(120px,190px)_1fr_auto] items-center gap-2 text-[12.5px]">
          <ProfileIcon icon={f.icon} color={f.color} size="sm" />
          <span className={f.key === used ? 'truncate font-medium text-white' : 'truncate text-zinc-300'}>{f.name}{f.key === best && <span className="ml-1 text-[11px] text-zinc-500">best fit</span>}</span>
          <span className="h-1.5 overflow-hidden rounded-full bg-ink-700"><i className="block h-full rounded-full" style={{ width: f.score + '%', background: f.color, opacity: f.key === used ? 1 : 0.55 }} /></span>
          <span className="num w-7 text-right text-zinc-200">{f.score}</span>
        </li>))}</ol>
      {fits.length > shown.length && <button type="button" className="mt-1.5 text-[12px] text-zinc-400 hover:text-white" onClick={() => setAll(true)}>Show all {fits.length}</button>}
    </div>
  );
}

export function QCChip({ qc }: { qc?: QC | null }) {
  if (!qc || qc.ok == null) return null;
  const warns = qc.checks.filter(k => !k.ok && k.level === 'warn').length;
  if (!qc.ok) return <Chip tone="bad"><XCircle className="size-3" />Failed quality check</Chip>;
  return <Chip tone={warns ? 'warn' : 'ok'}><ShieldCheck className="size-3" />Quality check passed{warns ? ` · ${warns} note${warns > 1 ? 's' : ''}` : ''}</Chip>;
}

export function QCList({ qc }: { qc?: QC | null }) {
  if (!qc) return <Muted>Not checked yet. The quality check runs after every render.</Muted>;
  if (qc.ok == null) return <Muted>The quality check could not run: {qc.error}</Muted>;
  return (
    <div className="flex flex-col gap-2">
      <ul className="flex flex-col gap-1.5 text-[13px]">
        {qc.checks.map(k => (
          <li key={k.key} className="flex gap-2"><span className={k.ok ? 'text-emerald-400' : k.level === 'fail' ? 'text-red-400' : 'text-amber-400'}>{k.ok ? '✓' : k.level === 'fail' ? '✗' : '!'}</span>
            <span><strong className="text-zinc-200">{k.label}</strong> <span className="text-zinc-400">{k.detail}</span></span></li>
        ))}
      </ul>
      {qc.rerendered && <Muted>A first render had a technical fault, so ClipForge rendered it again automatically.</Muted>}
      {!qc.ok && <Muted>Clips that fail stay out of the Review Queue. Fix it with a trim or re-render, or find it under Opportunities → Needs fixes.</Muted>}
    </div>
  );
}
