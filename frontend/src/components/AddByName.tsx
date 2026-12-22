import { Check as Tick, Loader2, Search } from 'lucide-react';
import { useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { compact, PLAT } from '../services/format';
import type { Creator, FoundChannel, FoundCreator } from '../types';
import { Button, Card, Chip, ErrorText, Muted, Textarea } from './ui';

type Row = { name: string; state: 'waiting' | 'looking' | 'done' | 'error'; error?: string; found?: FoundCreator };

const splitNames = (t: string) => {
  const seen = new Set<string>();
  return t.split(/[,;\n]+/).map(s => s.trim()).filter(s => s && !seen.has(s.toLowerCase()) && !!seen.add(s.toLowerCase()));
};
const plats = (l: string[]) => l.map(p => PLAT[p]).join(' and ');

function Channel({ a, children }: { a: FoundChannel; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-[13px]">
      <Chip>{PLAT[a.platform]}</Chip>
      <div className="min-w-0 flex-1">
        <a href={a.url} target="_blank" rel="noopener" className="font-medium text-zinc-100 hover:text-brand-300">{a.name}</a>
        <span className="text-zinc-500">{[' ' + a.handle, a.followers != null ? `${compact(a.followers)} followers` : null, a.verified ? 'verified' : null].filter(Boolean).join(' · ')}</span>
        <div className="text-[12px] text-zinc-500">{a.why}</div>
      </div>
      {children}
    </div>
  );
}

function Maybe({ a, person, onAdded }: { a: FoundChannel; person: string; onAdded: () => void }) {
  const toast = useToast();
  const [state, setState] = useState<'' | 'busy' | 'added'>('');
  return (
    <Channel a={a}>
      {state === 'added' ? <Chip tone="ok">Added</Chip> : (
        <Button size="sm" busy={state === 'busy'} aria-label={`Add ${a.name} on ${PLAT[a.platform]}`} onClick={async () => {
          setState('busy');
          try { await api<Creator>('/api/creators', { method: 'POST', body: { name: a.url, person } }); setState('added'); onAdded(); }
          catch (ex) { toast((ex as Error).message, true); setState(''); }
        }}>Yes, add this one</Button>
      )}
    </Channel>
  );
}

function Result({ r, reload }: { r: Row; reload: () => void }) {
  const f = r.found;
  return (
    <div className="border-t border-ink-700 py-3">
      <div className="flex items-center gap-2 text-sm font-semibold text-white">
        {r.state === 'looking' && <Loader2 className="size-4 animate-spin text-zinc-400" />}
        {f && f.added.length > 0 && <Tick className="size-4 text-emerald-400" />}
        {f?.name || r.name}
        <span className="font-normal text-zinc-400">{r.state === 'waiting' ? 'Waiting' : r.state === 'looking' ? 'Looking on Kick, Twitch and YouTube…' : ''}</span>
      </div>
      <ErrorText>{r.error}</ErrorText>
      {f && <>
        {f.added.map(a => <Channel key={a.url} a={a}><Chip tone="ok">Added</Chip></Channel>)}
        {f.already.map(a => <Channel key={a.url} a={a}><Chip>You already have this one</Chip></Channel>)}
        {f.maybe.length > 0 && <Muted className="mt-1">ClipForge isn’t sure about {f.maybe.length === 1 ? 'this one' : 'these'}. Open the link to check, then add it if it’s theirs.</Muted>}
        {f.maybe.map(a => <Maybe key={a.url} a={a} person={f.person} onAdded={reload} />)}
        {!f.added.length && !f.already.length && !f.maybe.length && f.missing.length > 0 && <Muted>No channel found with that name. Check the spelling, or paste their link below.</Muted>}
        {(f.added.length > 0 || f.already.length > 0 || f.maybe.length > 0) && f.missing.length > 0 && <Muted>Nothing found on {plats(f.missing)}.</Muted>}
        {f.failed.length > 0 && <p className="text-[13px] text-amber-300">Couldn’t reach {plats(f.failed)} just now. Search the name again later to check there too.</p>}
      </>}
    </div>
  );
}

/** Type one or more streamer names: ClipForge finds their channels and adds the ones that are surely theirs. */
export function AddByName({ reload }: { reload: () => void }) {
  const [text, setText] = useState(''), [rows, setRows] = useState<Row[]>([]), [busy, setBusy] = useState(false);
  const names = splitNames(text);
  const go = async () => {
    if (busy || !names.length) return;
    setBusy(true); setText('');
    setRows(names.map(name => ({ name, state: 'waiting' })));
    const put = (i: number, r: Partial<Row>) => setRows(l => l.map((x, j) => j === i ? { ...x, ...r } : x));
    for (let i = 0; i < names.length; i++) {
      put(i, { state: 'looking' });
      try { put(i, { state: 'done', found: await api<FoundCreator>('/api/creators/by-name', { method: 'POST', body: { name: names[i] } }) }); reload(); }
      catch (ex) { put(i, { state: 'error', error: (ex as Error).message }); }
    }
    setBusy(false);
  };
  return (
    <Card className="mb-4">
      <form className="flex flex-col gap-3" onSubmit={e => { e.preventDefault(); go(); }}>
        <h2 className="font-semibold text-white">Add streamers by name</h2>
        <Muted>Just type the name. ClipForge finds their Kick, Twitch and YouTube channels and starts watching them. For several streamers, put each name on its own line or use commas.</Muted>
        <div className="flex flex-wrap items-start gap-3">
          <Textarea className="min-w-[260px] flex-1" rows={2} value={text} maxLength={2000} onChange={e => setText(e.target.value)} placeholder={'Kai Cenat\nPlaqueboymax'} aria-label="Streamer names"
            onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); go(); } }} />
          <Button type="submit" variant="primary" busy={busy} disabled={!names.length}><Search className="size-4" />{names.length > 1 ? `Find and add ${names.length}` : 'Find and add'}</Button>
        </div>
      </form>
      {rows.length > 0 && <div className="mt-3" aria-live="polite">{rows.map((r, i) => <Result key={r.name + i} r={r} reload={reload} />)}</div>}
    </Card>
  );
}
