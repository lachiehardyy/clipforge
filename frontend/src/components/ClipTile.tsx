import { Play } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ago, fmt, heat, LAYOUT_NAME, PLAT } from '../services/format';
import type { Clip } from '../types';
import DecisionBar from './DecisionBar';
import { ProfileChip } from './profiles';
import { Chip } from './ui';

/** A clip in a grid: thumbnail/inline player, score, key facts, approve/reject, link to the editor. */
export default function ClipTile({ c, onChange, showSource }: { c: Clip; onChange?: () => void; showSource?: boolean }) {
  const [playing, setPlaying] = useState(false);
  const ready = c.status === 'ready' && !c.cleared;
  return (
    <article className="flex flex-col overflow-hidden rounded-2xl border border-ink-700 bg-ink-900/80">
      <div className="relative aspect-[9/16] max-h-[420px] bg-ink-800 bg-cover bg-center" style={c.has_thumb && !playing ? { backgroundImage: `url(/media/clipthumb/${c.id}?v=${c.version})` } : undefined}>
        {playing ? <video className="h-full w-full bg-black object-contain" controls autoPlay playsInline src={`/media/clip/${c.id}?v=${c.version}`} />
          : ready ? <button type="button" aria-label="Play clip" onClick={() => setPlaying(true)} className="absolute inset-0 grid place-items-center bg-gradient-to-t from-black/60 to-transparent opacity-90 hover:opacity-100"><span className="grid size-14 place-items-center rounded-full bg-white/15 backdrop-blur"><Play className="size-6 fill-white text-white" /></span></button>
            : c.cleared ? <span className="absolute inset-0 grid place-items-center bg-black/55 p-4 text-center text-sm text-zinc-300">Video removed to save space. Open the clip and re-render to get it back.</span>
            : <span className="absolute inset-0 grid place-items-center text-sm text-zinc-400">{c.status === 'error' ? 'Render failed' : c.status === 'rendering' ? 'Rendering…' : 'Waiting in line…'}</span>}
        <span className="num absolute top-2 right-2 rounded-full bg-black/70 px-2.5 py-1 text-sm font-bold backdrop-blur" style={{ color: heat(c.score) }}>{c.score}</span>
      </div>
      <div className="flex flex-1 flex-col gap-2 p-3.5">
        <Link to={'/clip/' + c.id} className="line-clamp-2 text-sm font-medium text-white hover:text-brand-300">{c.title || 'Untitled clip'}</Link>
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          {showSource && c.creator && <Chip>{c.creator}</Chip>}
          {showSource && c.platform && <Chip>{PLAT[c.platform] || c.platform}</Chip>}
          {c.campaign && <Chip tone="brand">{c.campaign}</Chip>}
          <Chip>{Math.round(c.jumpcut ? c.jumpcut.length : c.duration)}s</Chip>
          {c.jumpcut && c.jumpcut.cuts > 0 && <Chip title="Pauses where nobody was talking were cut out">{c.jumpcut.cuts} jump cut{c.jumpcut.cuts === 1 ? '' : 's'}</Chip>}
          {c.used && <Chip>{LAYOUT_NAME[c.used] || c.used}</Chip>}
          {c.qa === 'fail' && <Chip tone="bad">Needs fixes</Chip>}
          {c.qc?.ok === false && <Chip tone="bad">Failed quality check</Chip>}
          {c.judge && <Chip tone={c.judge.recommendation === 'publish' ? 'ok' : c.judge.recommendation === 'reject' ? 'bad' : undefined} title="Viral Judge score">Judge {c.judge.total}</Chip>}
          {c.judge?.profile && c.judge.fits && <span title={c.judge.picked ? 'Scored with the profile you picked' : 'The clip profile this clip fits best'}><ProfileChip name={c.judge.profile.name} color={c.judge.profile.color} icon={c.judge.profile.icon} /></span>}
        </div>
        <div className="text-[11.5px] text-zinc-500">{fmt(c.start)}–{fmt(c.end)} in source{c.created ? ' · ' + ago(c.created) : ''}</div>
        <div className="mt-auto pt-1">{(ready || c.cleared) && <DecisionBar c={c} onChange={onChange} compact />}</div>
      </div>
    </article>
  );
}
