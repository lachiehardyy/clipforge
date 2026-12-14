import type { Clip } from '../types';
import { Bar } from './ui';

// Spec weighting first (hook 40, engagement 25, viral 20, trend 15); older clips scored hook/flow/value/trend.
const LABELS: Record<string, string> = { hook: 'Hook strength', engagement: 'Engagement', viral: 'Viral potential', trend: 'Trend relevance', flow: 'Flow', value: 'Value' };
const ORDER = ['hook', 'engagement', 'viral', 'trend', 'flow', 'value'];
export default function ScoreBreakdown({ c }: { c: Clip }) {
  const keys = ORDER.filter(k => c.subs && c.subs[k] != null);
  if (!keys.length) return null;
  return <div className="flex flex-col gap-1.5">{keys.map(k => <Bar key={k} label={LABELS[k]} value={c.subs[k]} />)}</div>;
}
export function hookLine(c: Clip): string {
  const j = c as unknown as { judge?: { hook?: { sentence?: string } } };
  if (j.judge?.hook?.sentence) return j.judge.hook.sentence;
  const t = (c.transcript || '').trim();
  const m = t.match(/^(.{10,140}?[.!?])(\s|$)/);
  return m ? m[1] : t.slice(0, 120) + (t.length > 120 ? '…' : '');
}
