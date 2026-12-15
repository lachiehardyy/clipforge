import { BadgeCheck, BookOpen, Flame, Gamepad2, Heart, Lightbulb, Mic, Smile, Swords, TrendingUp, Trophy, Wrench, Zap } from 'lucide-react';
import type { ClipProfile } from '../types';
import { Field, Muted, Select, cx } from './ui';

export const PROFILE_ICON: Record<string, typeof Flame> = {
  flame: Flame, laugh: Smile, gamepad: Gamepad2, zap: Zap, mic: Mic, swords: Swords, book: BookOpen, lightbulb: Lightbulb,
  wrench: Wrench, heart: Heart, trophy: Trophy, trending: TrendingUp, badge: BadgeCheck,
};

export const pad2 = (n: number) => String(n).padStart(2, '0');

/** A small coloured icon tile for a profile. */
export function ProfileIcon({ icon, color, size = 'md' }: { icon: string; color: string; size?: 'sm' | 'md' | 'lg' }) {
  const Icon = PROFILE_ICON[icon] || Flame;
  return (
    <span className={cx('inline-flex shrink-0 items-center justify-center rounded-xl border',
      size === 'sm' ? 'size-6 rounded-md' : size === 'lg' ? 'size-12' : 'size-9')}
      style={{ color, background: color + '1f', borderColor: color + '45' }}>
      <Icon className={size === 'sm' ? 'size-3.5' : size === 'lg' ? 'size-6' : 'size-[18px]'} />
    </span>
  );
}

/** A chip naming the profile a clip was judged with. */
export function ProfileChip({ name, color, icon }: { name: string; color?: string; icon?: string }) {
  const c = color || '#a1a1aa';
  const Icon = (icon && PROFILE_ICON[icon]) || null;
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11.5px] font-medium"
      style={{ color: c, background: c + '14', borderColor: c + '40' }}>{Icon && <Icon className="size-3" />}{name}</span>
  );
}

/** Pick a clip profile. `inherit` is what an empty choice means here (e.g. "Use the creator's or campaign's"). */
export function ProfileSelect({ value, onChange, profiles, inherit, label = 'Clip profile', hint }: {
  value: string; onChange: (v: string) => void; profiles: ClipProfile[]; inherit: string; label?: string; hint?: string;
}) {
  const p = profiles.find(x => x.key === value);
  return (
    <Field label={label} hint={hint}>
      <Select value={value} onChange={e => onChange(e.target.value)}
        options={[['', inherit], ['auto', 'All profiles: each clip’s best fit'], ...profiles.map(x => [x.key, `${pad2(x.number)} · ${x.name}`] as [string, string])]} />
      {(value === 'auto' || (!value && inherit.startsWith('All'))) && <span className="text-[12px] font-normal text-zinc-500">Every clip is scored by all 13 profiles and uses the one it fits best.</span>}
      {p && <span className="flex items-start gap-2 text-[12px] font-normal text-zinc-500"><ProfileIcon icon={p.icon} color={p.color} size="sm" />{p.summary}</span>}
    </Field>
  );
}

export const AUTO_LABEL = 'All profiles: each clip’s best fit (default)';

export function ProfileHowPicked() {
  return <Muted>Every clip is scored by all 13 profiles. The score that counts is from the profile picked for the video, then the creator’s, then the campaign’s; with no pick, each clip’s best fit.</Muted>;
}
