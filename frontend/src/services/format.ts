const TZ = 'Australia/Perth';
/** 1234567 -> "1.2M" */
export const compact = (n: number) => new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n);
const pad = (n: number) => String(n).padStart(2, '0');
export function fmt(sec: number | null | undefined, precise = false) {
  const s0 = precise ? Math.round(Math.max(0, sec || 0) * 10) / 10 : Math.floor(Math.max(0, sec || 0));
  const h = Math.floor(s0 / 3600), m = Math.floor((s0 % 3600) / 60), s = s0 % 60;
  const ss = precise ? (s < 10 ? '0' : '') + s.toFixed(1) : pad(Math.floor(s));
  return h ? `${h}:${pad(m)}:${ss}` : `${m}:${ss}`;
}
export function parseTime(v: string) {
  v = String(v || '').trim();
  if (!v) return 0;
  const parts = v.split(':').map(Number);
  if (parts.some(isNaN)) return NaN;
  return parts.reduce((a, x) => a * 60 + x, 0);
}
export function when(ts: number | null | undefined) {
  if (!ts) return '–';
  return new Date(ts * 1000).toLocaleString('en-AU', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
}
export function ago(ts: number | null | undefined) {
  if (!ts) return 'never';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 90) return 'just now';
  if (s < 3600) return Math.round(s / 60) + ' min ago';
  if (s < 86400) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' d ago';
}
/** When a stream or video went out: "Today", "Yesterday", "3 days ago", with the date ("Mon 14 Dec"), in Perth time. */
export function released(ts: number | null | undefined) {
  if (!ts) return { rel: 'Date unknown', date: '' };
  const day = (t: number) => new Date(t).toLocaleDateString('en-CA', { timeZone: TZ });    // YYYY-MM-DD in Perth
  const days = Math.round((Date.parse(day(Date.now())) - Date.parse(day(ts * 1000))) / 86400000);
  const rel = days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : days < 7 ? `${days} days ago` : days < 14 ? '1 week ago'
    : days < 60 ? `${Math.floor(days / 7)} weeks ago` : `${Math.round(days / 30)} months ago`;
  const date = new Date(ts * 1000).toLocaleDateString('en-AU', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short',
    ...(new Date(ts * 1000).getFullYear() !== new Date().getFullYear() ? { year: 'numeric' } : {}) });
  return { rel, date };
}
export function lenText(sec: number | null | undefined) {
  if (!sec) return '';
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
}
export function durText(sec: number) {
  sec = Math.round(sec);
  if (sec < 60) return sec + ' sec';
  if (sec < 3600) return Math.round(sec / 60) + ' min';
  return Math.floor(sec / 3600) + ' h ' + Math.round((sec % 3600) / 60) + ' min';
}
export function mb(b: number | null | undefined) {
  if (b == null) return '–';
  const m = b / 1e6;
  return m >= 1000 ? (m / 1000).toFixed(2) + ' GB' : m >= 10 ? Math.round(m) + ' MB' : m.toFixed(1) + ' MB';
}
export const heat = (s: number | null | undefined) => (s ?? 0) >= 80 ? 'var(--color-heat-3)' : (s ?? 0) >= 65 ? 'var(--color-heat-2)' : (s ?? 0) >= 50 ? 'var(--color-heat-1)' : 'var(--color-heat-0)';
export const verdict = (s: number) => s >= 80 ? 'High potential' : s >= 65 ? 'Good potential' : s >= 50 ? 'Average' : 'Weak';
export const PLAT: Record<string, string> = { youtube: 'YouTube', twitch: 'Twitch', kick: 'Kick', tiktok: 'TikTok', instagram: 'Instagram' };
export const LAYOUTS: [string, string][] = [['auto', 'Auto'], ['split', 'Split screen'], ['crop', 'Follow face'], ['blur', 'Blur fill']];
export const LAYOUT_NAME: Record<string, string> = Object.fromEntries(LAYOUTS);
export const today = () => new Date().toISOString().slice(0, 10);
export async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return true; } catch {
    const t = document.createElement('textarea'); t.value = text; t.style.position = 'fixed'; t.style.opacity = '0';
    document.body.append(t); t.select();
    try { return document.execCommand('copy'); } finally { t.remove(); }
  }
}
