import { Link } from 'react-router-dom';
import { fmt, heat } from '../services/format';
import type { Project } from '../types';
import { Chip } from './ui';

export function projectChip(p: Project) {
  if (p.status === 'done') return <Chip tone="ok">{p.clip_count} clips</Chip>;
  if (p.status === 'error') return <Chip tone="bad">Failed</Chip>;
  const st = ({ probe: 'Checking', stage1: 'Stage 1', stage2: 'Stage 2', final: 'Final' } as Record<string, string>)[p.stage || ''];
  return <Chip tone="warn">{(st ? st + ' · ' : '') + Math.round((p.progress || 0) * 100) + '%'}</Chip>;
}

export default function ProjectCard({ p }: { p: Project }) {
  return (
    <Link to={'/p/' + p.id} className="group overflow-hidden rounded-2xl border border-ink-700 bg-ink-900/80 transition-colors hover:border-ink-600">
      <div className="relative aspect-video bg-ink-800 bg-cover bg-center" style={p.has_thumb ? { backgroundImage: `url(/media/project/${p.id})` } : undefined}>
        <span className="absolute top-2 left-2 rounded-full bg-black/75 backdrop-blur">{projectChip(p)}</span>
      </div>
      <div className="p-3.5">
        <div className="truncate text-sm font-medium text-white group-hover:text-brand-300">{p.title || p.source}</div>
        <div className="mt-1 flex items-center gap-2 text-[12px] text-zinc-500">
          <span className="truncate">{p.creator_name || (p.kind === 'file' ? 'Imported file' : 'Link')}{p.duration ? ' · ' + fmt(p.duration) : ''}</span>
          <span className="flex-1" />
          {p.top_score != null && <span className="num font-semibold" style={{ color: heat(p.top_score) }}>Top {p.top_score}</span>}
        </div>
      </div>
    </Link>
  );
}
