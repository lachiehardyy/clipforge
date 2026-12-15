import { BarChart3, Smartphone, Brain, Film, Flag, Layers, LayoutDashboard, ListChecks, LogOut, Radio, Scissors, Send, Settings, Sparkles, Users } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { NavLink } from 'react-router-dom';
import { cx } from '../components/ui';
import UpdateBanner from '../components/UpdateBanner';
import { useLive } from '../hooks/live';
import { api } from '../services/api';
import type { Overview } from '../types';

const NAV: [string, string, typeof Film, keyof Overview | null][] = [
  ['/', 'Overview', LayoutDashboard, null],
  ['/live', 'Live Creators', Radio, 'live'],
  ['/creators', 'Creator Management', Users, 'expiring_permissions'],
  ['/videos', 'Detected Videos', Film, null],
  ['/opportunities', 'Clip Opportunities', Sparkles, null],
  ['/editor', 'Clip Editor', Scissors, null],
  ['/review', 'Review Queue', ListChecks, 'awaiting_review'],
  ['/profiles', 'Clip Profiles', Layers, null],
  ['/campaigns', 'Campaign Manager', Flag, null],
  ['/intelligence', 'Social Intelligence', Brain, null],
  ['/analytics', 'Performance Analytics', BarChart3, null],
  ['/connections', 'Publishing', Send, null],
  ['/handpost', 'Post by hand', Smartphone, 'post_by_hand'],
  ['/settings', 'Settings', Settings, null],
];

export default function Shell({ username, onLogout, children }: { username: string; onLogout: () => void; children: ReactNode }) {
  const [ov, setOv] = useState<Overview | null>(null);
  const { tick, connected } = useLive();
  useEffect(() => { api<Overview>('/api/overview').then(setOv).catch(() => {}); }, [tick]);
  return (
    <div className="flex min-h-full">
      <nav aria-label="Main" className="sticky top-0 flex h-screen w-60 shrink-0 flex-col border-r border-ink-700 bg-ink-900/60 px-3 py-5 max-lg:w-16 max-lg:px-2">
        <div className="mb-6 flex items-center gap-2.5 px-2 text-[17px] font-semibold text-white">
          <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-brand-500"><svg viewBox="0 0 32 32" width="14" height="14"><path d="M11 8l12 8-12 8z" fill="#1d0a14" /></svg></span>
          <span className="max-lg:hidden">ClipForge</span>
        </div>
        <div className="flex flex-1 flex-col gap-0.5 overflow-y-auto">
          {NAV.map(([to, label, Icon, badgeKey]) => {
            const n = badgeKey && ov ? (ov[badgeKey] as number) : 0;
            return (
              <NavLink key={to} to={to} end={to === '/'} title={label}
                className={({ isActive }) => cx('flex items-center gap-3 rounded-lg px-2.5 py-2 text-[13.5px] font-medium transition-colors',
                  isActive ? 'bg-ink-700/70 text-white' : 'text-zinc-400 hover:bg-ink-800 hover:text-zinc-100')}>
                <Icon className="size-[18px] shrink-0" /><span className="flex-1 truncate max-lg:hidden">{label}</span>
                {n > 0 && <span className={cx('num rounded-full px-1.5 text-[11px] font-semibold max-lg:hidden', badgeKey === 'live' ? 'bg-red-500/20 text-red-300' : badgeKey === 'expiring_permissions' ? 'bg-amber-500/20 text-amber-300' : 'bg-brand-500/20 text-brand-300')}>{n}</span>}
              </NavLink>
            );
          })}
        </div>
        <div className="mt-4 flex items-center gap-2 border-t border-ink-700 px-2 pt-4 text-[12.5px] text-zinc-400">
          <span title={connected ? 'Live updates on' : 'Live updates reconnecting (refreshing every 5 s)'} className={cx('size-2 shrink-0 rounded-full', connected ? 'bg-emerald-400' : 'bg-amber-400')} />
          <span className="flex-1 truncate max-lg:hidden">{username}</span>
          <button type="button" title="Log out" onClick={onLogout} className="rounded-md p-1.5 hover:bg-ink-800 hover:text-white"><LogOut className="size-4" /></button>
        </div>
      </nav>
      <main className="min-w-0 flex-1 px-8 py-8 max-sm:px-4">
        <div className="mx-auto max-w-7xl"><UpdateBanner />{children}</div>
      </main>
    </div>
  );
}
