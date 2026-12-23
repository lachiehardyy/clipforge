import { useEffect, useState } from 'react';
import { api } from '../services/api';
import { useToast } from '../hooks/toast';
import { Button } from './ui';

export interface UpdateInfo { available: boolean; can_apply: boolean; notes?: string; current: number; current_pretty?: string; latest_pretty?: string; configured?: boolean; error?: string;
  auto?: { on: boolean; waiting: string; installing: boolean; skipped: number | null } }

export async function applyUpdate(current: number) {
  await api('/api/update/apply', { method: 'POST' });
  const started = Date.now();
  document.body.innerHTML = '<div style="min-height:100vh;display:grid;place-items:center;background:#07070b;color:#e4e4e7;font:15px -apple-system,sans-serif"><div style="max-width:380px"><h2 style="font-size:20px;color:#fff;margin-bottom:8px">Updating ClipForge…</h2><p id="upmsg" style="color:#a1a1aa">This takes about 30 seconds. This page reloads by itself when it is ready.</p></div></div>';
  const t = setInterval(async () => {
    try { const j = await (await fetch('/api/me', { cache: 'no-store' })).json(); if (j.version > current) { clearInterval(t); location.reload(); return; } } catch { /* restarting */ }
    if (Date.now() - started > 240000) { clearInterval(t); const m = document.getElementById('upmsg'); if (m) m.textContent = 'This is taking longer than expected. Open ClipForge again from Spotlight (Cmd + Space, type ClipForge). If it still does not open, send data/update.log and data/server.log from your ClipForge folder.'; }
  }, 1500);
}

let cache: { at: number; info: UpdateInfo } | null = null;
export default function UpdateBanner() {
  const [u, setU] = useState<UpdateInfo | null>(cache?.info ?? null);
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (cache && Date.now() - cache.at < 600000) return;
    api<UpdateInfo>('/api/update/check').then(info => { cache = { at: Date.now(), info }; setU(info); }).catch(() => {});
  }, []);
  if (!u || !u.available) return null;
  return (
    <div className="mb-6 flex flex-wrap items-center gap-4 rounded-2xl border border-brand-500/40 bg-brand-500/10 p-4">
      <div className="min-w-0 flex-1"><strong className="text-white">A new version of ClipForge is ready</strong>
        {u.auto?.on && <p className="mt-1 text-[13px] text-zinc-300">It installs by itself at a quiet moment, or press Update now{u.auto.waiting ? `. Waiting now: ${u.auto.waiting}` : ''}.</p>}
        {u.notes && <p className="mt-1 whitespace-pre-line text-[13px] text-zinc-300">{u.notes}</p>}</div>
      {u.can_apply ? <Button variant="primary" busy={busy} onClick={async () => { setBusy(true); try { await applyUpdate(u.current); } catch (ex) { setBusy(false); toast((ex as Error).message, true); } }}>Update now</Button>
        : <span className="text-[13px] text-zinc-400">Automatic updates need macOS or Linux.</span>}
    </div>
  );
}
