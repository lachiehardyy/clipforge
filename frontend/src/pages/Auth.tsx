import { useState } from 'react';
import { Button, ErrorText, Field, Input } from '../components/ui';
import { api } from '../services/api';
import { heat } from '../services/format';

export default function Auth({ first, onDone }: { first: boolean; onDone: () => void }) {
  const [u, setU] = useState(''), [p, setP] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  const bars = [38, 52, 30, 71, 44, 90, 66, 35, 58, 84, 41, 28, 62, 47];
  return (
    <div className="grid min-h-full lg:grid-cols-2">
      <section className="relative hidden flex-col justify-between overflow-hidden border-r border-ink-700 bg-ink-900 p-12 lg:flex">
        <div className="absolute -top-40 -left-40 size-[520px] rounded-full bg-brand-500/15 blur-3xl" />
        <div className="relative flex items-center gap-2.5 text-lg font-semibold text-white">
          <span className="grid size-8 place-items-center rounded-lg bg-brand-500"><svg viewBox="0 0 32 32" width="16" height="16"><path d="M11 8l12 8-12 8z" fill="#1d0a14" /></svg></span>ClipForge</div>
        <div className="relative">
          <h1 className="max-w-md text-5xl font-semibold leading-[1.05] tracking-tight text-white">Turn long streams into clips worth posting.</h1>
          <p className="mt-4 max-w-md text-zinc-400">Finds the strongest moments, edits them vertical with captions, scores each out of 100 and learns what you approve. All on your Mac.</p>
          <div aria-hidden className="mt-8 flex h-16 items-end gap-1.5">{bars.map((v, i) => <i key={i} className="w-6 rounded-t" style={{ height: v + '%', background: heat(v) }} />)}</div>
        </div>
      </section>
      <section className="flex items-center justify-center p-8">
        <form className="flex w-full max-w-sm flex-col gap-4" onSubmit={async e => {
          e.preventDefault(); setErr(''); setBusy(true);
          try { await api(first ? '/api/signup' : '/api/login', { method: 'POST', body: { username: u, password: p } }); onDone(); }
          catch (ex) { setErr((ex as Error).message); } finally { setBusy(false); }
        }}>
          <h2 className="text-2xl font-semibold text-white">{first ? 'Create your account' : 'Log in'}</h2>
          {first && <p className="text-[13px] text-zinc-400">This account lives on your computer only. Nothing is sent anywhere.</p>}
          <Field label="Username"><Input autoFocus autoComplete="username" required value={u} onChange={e => setU(e.target.value)} placeholder={first ? 'Pick a username' : ''} /></Field>
          <Field label="Password"><Input type="password" autoComplete={first ? 'new-password' : 'current-password'} required value={p} onChange={e => setP(e.target.value)} placeholder={first ? 'At least 8 characters' : ''} /></Field>
          <ErrorText>{err}</ErrorText>
          <Button type="submit" variant="primary" busy={busy}>{first ? 'Create account' : 'Log in'}</Button>
        </form>
      </section>
    </div>
  );
}
