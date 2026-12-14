import { Button, Card, Chip, Loading, Muted, PageHeader } from '../components/ui';
import { useData } from '../hooks/useData';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';

type Learned = { approved: number; rejected: number; want: string[]; avoid: string[]; notes: string[]; reasons: Record<string, number> };

export default function Intelligence() {
  const toast = useToast();
  const L = useData(() => api<Learned>('/api/learning'));
  if (!L.data) return <Loading />;
  const d = L.data;
  const reasons = Object.entries(d.reasons || {}).sort((a, b) => b[1] - a[1]);
  const maxR = Math.max(1, ...reasons.map(r => r[1]));
  return (
    <>
      <PageHeader title="Social Intelligence" sub="What ClipForge has learned from your decisions, and the trends and humour signals it scores against. It only learns from real data: nothing here is guessed or made up." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <h2 className="mb-1 font-semibold text-white">Learned from your approvals</h2>
          <Muted>{d.approved} approved · {d.rejected} rejected. Learning nudges which moments are picked; it never edits your saved instructions.</Muted>
          <ul className="mt-3 flex flex-col gap-1.5 text-[13.5px] text-zinc-300">{d.notes.map((n, i) => <li key={i}>• {n}</li>)}</ul>
          {(d.want?.length > 0 || d.avoid?.length > 0) && <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <div><div className="mb-1.5 text-[12px] font-semibold text-zinc-400">More of</div><div className="flex flex-wrap gap-1.5">{d.want.map((w, i) => <Chip key={i} tone="ok">{String(w)}</Chip>)}</div></div>
            <div><div className="mb-1.5 text-[12px] font-semibold text-zinc-400">Less of</div><div className="flex flex-wrap gap-1.5">{d.avoid.map((w, i) => <Chip key={i} tone="bad">{String(w)}</Chip>)}</div></div>
          </div>}
          {(d.approved > 0 || d.rejected > 0) && <Button className="mt-4" size="sm" variant="danger" onClick={async () => { if (!confirm('Forget everything learned from your approvals and rejections?')) return; await api('/api/learning', { method: 'DELETE' }); toast('Forgotten'); L.reload(); }}>Reset what it learned</Button>}
        </Card>
        <Card>
          <h2 className="mb-3 font-semibold text-white">Why you reject clips</h2>
          {reasons.length ? <div className="flex flex-col gap-2">{reasons.map(([r, n]) => (
            <div key={r} className="grid grid-cols-[1fr_auto] items-center gap-3 text-[13px]"><div><div className="text-zinc-300">{r}</div><div className="mt-1 h-1.5 rounded-full bg-ink-700"><i className="block h-full rounded-full bg-brand-500" style={{ width: (n / maxR) * 100 + '%' }} /></div></div><span className="num text-zinc-400">{n}</span></div>
          ))}</div> : <Muted>No rejections yet. Each rejection reason you record shows up here and steers future picks.</Muted>}
        </Card>
      </div>
    </>
  );
}
