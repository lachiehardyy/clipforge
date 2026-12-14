import { ChevronRight, Loader2, X } from 'lucide-react';
import { forwardRef, useEffect, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react';
import { heat } from '../services/format';

const cx = (...a: (string | false | null | undefined)[]) => a.filter(Boolean).join(' ');
export { cx };

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'default' | 'quiet' | 'danger'; size?: 'sm' | 'md'; busy?: boolean };
export function Button({ variant = 'default', size = 'md', busy, className, children, disabled, ...rest }: BtnProps) {
  return (
    <button type="button" disabled={disabled || busy} {...rest}
      className={cx('inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500',
        size === 'sm' ? 'h-8 px-3 text-[13px]' : 'h-10 px-4 text-sm',
        variant === 'primary' && 'bg-brand-500 text-ink-950 hover:bg-brand-400',
        variant === 'default' && 'border border-ink-600 bg-ink-800 text-zinc-100 hover:bg-ink-700',
        variant === 'quiet' && 'text-zinc-300 hover:bg-ink-800 hover:text-white',
        variant === 'danger' && 'border border-red-500/40 bg-red-500/10 text-red-300 hover:bg-red-500/20',
        className)}>
      {busy && <Loader2 className="size-4 animate-spin" />}{children}
    </button>
  );
}
export function LinkButton({ href, variant = 'default', size = 'md', className, children, ...rest }: { href: string; variant?: BtnProps['variant']; size?: 'sm' | 'md'; className?: string; children: ReactNode; target?: string; rel?: string; download?: boolean }) {
  return (
    <a href={href} {...rest} className={cx('inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors',
      size === 'sm' ? 'h-8 px-3 text-[13px]' : 'h-10 px-4 text-sm',
      variant === 'primary' && 'bg-brand-500 text-ink-950 hover:bg-brand-400',
      variant === 'default' && 'border border-ink-600 bg-ink-800 text-zinc-100 hover:bg-ink-700',
      variant === 'quiet' && 'text-zinc-300 hover:bg-ink-800',
      variant === 'danger' && 'border border-red-500/40 bg-red-500/10 text-red-300', className)}>{children}</a>
  );
}

export function Card({ className, children, ...rest }: { className?: string; children: ReactNode; id?: string }) {
  return <section {...rest} className={cx('rounded-2xl border border-ink-700 bg-ink-900/80 p-5', className)}>{children}</section>;
}

type Tone = 'ok' | 'warn' | 'bad' | 'info' | 'brand' | undefined;
export function Chip({ tone, title, children, className, style }: { tone?: Tone; title?: string; children: ReactNode; className?: string; style?: React.CSSProperties }) {
  return (
    <span title={title} style={style} className={cx('inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11.5px] font-medium',
      !tone && 'border-ink-600 bg-ink-800 text-zinc-300',
      tone === 'ok' && 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
      tone === 'warn' && 'border-amber-500/30 bg-amber-500/10 text-amber-300',
      tone === 'bad' && 'border-red-500/30 bg-red-500/10 text-red-300',
      tone === 'info' && 'border-sky-500/30 bg-sky-500/10 text-sky-300',
      tone === 'brand' && 'border-brand-500/30 bg-brand-500/10 text-brand-300', className)}>{children}</span>
  );
}

export function Field({ label, hint, children, className }: { label: ReactNode; hint?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={cx('flex min-w-0 flex-col gap-1.5 text-[13px] text-zinc-300', className)}>
      <span className="font-medium">{label}{hint && <span className="ml-1 font-normal text-zinc-500">{hint}</span>}</span>
      {children}
    </label>
  );
}
const inputCls = 'rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-brand-500 focus:outline-none disabled:opacity-50';
// default to full width and 40px tall unless the caller sets its own width or height (Tailwind can't override by order)
const sized = (className = '', h = 'h-10') => cx(inputCls, !/(^|\s)(w-|min-w-|flex-1)/.test(className) && 'w-full', h && !/(^|\s)h-/.test(className) && h, className);
export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(({ className, ...p }, ref) => <input ref={ref} {...p} className={sized(className)} />);
export function Select({ className, options, ...p }: SelectHTMLAttributes<HTMLSelectElement> & { options: [string | number, string][] }) {
  return <select {...p} className={cx(sized(className), 'pr-8')}>{options.map(([v, l]) => <option key={String(v)} value={String(v)}>{l}</option>)}</select>;
}
export function Textarea({ className, ...p }: TextareaHTMLAttributes<HTMLTextAreaElement>) { return <textarea {...p} className={cx(sized(className, ''), 'min-h-[72px]')} />; }
export function Check({ checked, onChange, children, disabled, title }: { checked: boolean; onChange: (v: boolean) => void; children: ReactNode; disabled?: boolean; title?: string }) {
  return (
    <label title={title} className={cx('flex cursor-pointer items-start gap-2.5 text-sm text-zinc-200', disabled && 'cursor-not-allowed opacity-50')}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={e => onChange(e.target.checked)} className="mt-0.5 size-4 shrink-0 accent-brand-500" />
      <span>{children}</span>
    </label>
  );
}
export function Seg<T extends string | number>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div role="group" className="inline-flex rounded-lg border border-ink-600 bg-ink-850 p-0.5">
      {options.map(([v, l]) => (
        <button key={String(v)} type="button" aria-pressed={v === value} onClick={() => onChange(v)}
          className={cx('rounded-md px-3 py-1.5 text-[13px] font-medium transition-colors', v === value ? 'bg-ink-700 text-white' : 'text-zinc-400 hover:text-zinc-200')}>{l}</button>
      ))}
    </div>
  );
}

export function Collapse({ title, children, open, className, right, onToggle }: { title: ReactNode; children: ReactNode; open?: boolean; className?: string; right?: ReactNode; onToggle?: (open: boolean) => void }) {
  return (
    <details open={open} className={cx('group', className)} onToggle={e => onToggle?.((e.target as HTMLDetailsElement).open)}>
      <summary className="flex items-center gap-2 py-1.5 text-[13px] font-semibold text-zinc-200 hover:text-white">
        <ChevronRight className="chev size-4 text-zinc-500" />{title}<span className="flex-1" />{right}
      </summary>
      <div className="pt-2 pb-1 pl-6">{children}</div>
    </details>
  );
}

export function PageHeader({ title, sub, right }: { title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end gap-4">
      <div className="min-w-0 flex-1">
        <h1 className="text-[26px] font-semibold tracking-tight text-white">{title}</h1>
        {sub && <p className="mt-1 max-w-3xl text-sm text-zinc-400">{sub}</p>}
      </div>
      {right}
    </div>
  );
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-2xl border border-dashed border-ink-600 p-8 text-center text-sm text-zinc-400">{children}</div>;
}
export function Loading({ label = 'Loading…' }: { label?: string }) {
  return <div className="flex items-center gap-2 p-6 text-sm text-zinc-400"><Loader2 className="size-4 animate-spin" />{label}</div>;
}
export function ErrorText({ children }: { children: ReactNode }) {
  return children ? <p role="alert" className="text-sm text-red-300">{children}</p> : null;
}
export function Muted({ children, className }: { children: ReactNode; className?: string }) { return <p className={cx('text-[13px] text-zinc-400', className)}>{children}</p>; }

export function ScoreRing({ score, size = 72 }: { score: number; size?: number }) {
  const r = 40, c = 2 * Math.PI * r;
  return (
    <div role="img" aria-label={`Viral score ${score} out of 100`} className="relative shrink-0" style={{ width: size, height: size }}>
      <svg viewBox="0 0 100 100" className="-rotate-90">
        <circle cx="50" cy="50" r={r} fill="none" stroke="var(--color-ink-700)" strokeWidth="9" />
        <circle cx="50" cy="50" r={r} fill="none" stroke={heat(score)} strokeWidth="9" strokeLinecap="round" strokeDasharray={`${(c * score) / 100} ${c}`} />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="num text-lg font-bold leading-none" style={{ color: heat(score) }}>{score}</span>
        <span className="text-[9px] text-zinc-500">of 100</span>
      </div>
    </div>
  );
}
export function Bar({ value, max = 100, label, right }: { value: number | null | undefined; max?: number; label: ReactNode; right?: ReactNode }) {
  const pct = value == null ? 0 : Math.max(0, Math.min(100, (value / max) * 100));
  return (
    <div className="grid grid-cols-[minmax(90px,140px)_1fr_auto] items-center gap-3 text-[13px]">
      <span className="truncate text-zinc-400">{label}</span>
      <span className="h-1.5 overflow-hidden rounded-full bg-ink-700"><i className="block h-full rounded-full" style={{ width: pct + '%', background: heat((value ?? 0) / max * 100) }} /></span>
      <span className="num w-14 text-right text-zinc-200">{right ?? (value ?? '–')}</span>
    </div>
  );
}
export function Progress({ value }: { value: number }) {
  return <div className="h-1.5 overflow-hidden rounded-full bg-ink-700"><i className="block h-full rounded-full bg-brand-500 transition-all" style={{ width: Math.max(2, value * 100) + '%' }} /></div>;
}
export function Stat({ label, value, sub, icon, tone }: { label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode; tone?: string }) {
  return (
    <div className="rounded-2xl border border-ink-700 bg-ink-900/80 p-4">
      <div className="flex items-center gap-2 text-[12px] font-medium text-zinc-400">{icon}{label}</div>
      <div className="num mt-2 text-2xl font-semibold text-white" style={tone ? { color: tone } : undefined}>{value}</div>
      {sub && <div className="mt-1 text-[12px] text-zinc-500">{sub}</div>}
    </div>
  );
}
export function Modal({ title, onClose, children, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', k); return () => document.removeEventListener('keydown', k);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-black/70 p-4 backdrop-blur-sm sm:p-10" onClick={e => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" className={cx('w-full rounded-2xl border border-ink-600 bg-ink-900 p-6 shadow-2xl', wide ? 'max-w-4xl' : 'max-w-xl')}>
        <div className="mb-4 flex items-center gap-3"><h2 className="flex-1 text-lg font-semibold text-white">{title}</h2>
          <button type="button" aria-label="Close" onClick={onClose} className="rounded-md p-1 text-zinc-400 hover:bg-ink-800 hover:text-white"><X className="size-5" /></button></div>
        {children}
      </div>
    </div>
  );
}
export function Tabs<T extends string>({ value, items, onChange }: { value: T; items: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div role="tablist" className="mb-5 flex gap-1 border-b border-ink-700">
      {items.map(([k, l]) => (
        <button key={k} role="tab" type="button" aria-selected={k === value} onClick={() => onChange(k)}
          className={cx('-mb-px border-b-2 px-3 py-2 text-sm font-medium', k === value ? 'border-brand-500 text-white' : 'border-transparent text-zinc-400 hover:text-zinc-200')}>{l}</button>
      ))}
    </div>
  );
}
