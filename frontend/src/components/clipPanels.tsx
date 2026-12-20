import { useEffect, useRef, useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import { copyText, fmt, when } from '../services/format';
import type { Caption, CaptionOption, Clip, TextCard, Watermark } from '../types';
import { STYLE_LABEL } from './JudgePanel';
import { Button, Check, Chip, Field, Input, Muted, Select, Textarea } from './ui';

export const CAPTION_STYLES: [string, string, { text: string; style: React.CSSProperties }][] = [
  ['bold', 'Bold', { text: 'NO WAY BRO', style: { color: '#fff', textShadow: '0 0 3px #000, 2px 2px 0 #000' } }],
  ['gaming', 'Gaming', { text: 'CLUTCH!', style: { color: '#ffe500', textShadow: '0 0 4px #000, 3px 3px 0 #000', fontSize: 17 } }],
  ['minimal', 'Minimal', { text: 'no way bro', style: { color: '#f4f4f5', fontWeight: 600, textShadow: '0 1px 2px #000' } }],
  ['emphasis', 'Word pop', { text: 'INSANE', style: { color: '#33ff66', textShadow: '0 0 3px #000, 2px 2px 0 #000', fontSize: 18 } }],
  ['punch', 'Streamer punch', { text: 'NO WAY', style: { color: '#fff', fontFamily: 'Impact, "Arial Narrow", sans-serif', letterSpacing: 0.5, textShadow: '0 0 3px #000, 2px 2px 0 #000', fontSize: 19 } }],
  ['clean', 'Podcast clean', { text: 'he really said that', style: { color: '#fff', fontWeight: 800, textShadow: '0 0 3px #000, 1px 1px 0 #000' } }],
];

export function CaptionPanel({ c, onCap }: { c: Clip; onCap?: (cap: Caption) => void }) {
  const toast = useToast();
  const cap0 = c.cap || { main: '', alts: ['', ''], tags: [], title: '' };
  const [texts, setTexts] = useState([cap0.main || '', cap0.alts?.[0] || '', cap0.alts?.[1] || '']);
  const [pick, setPick] = useState(0);
  const [tags, setTags] = useState((cap0.tags || []).join(' ')), [title, setTitle] = useState(cap0.title || '');
  const [busy, setBusy] = useState(false);
  const t = useRef<number>(undefined);
  const [options, setOptions] = useState<CaptionOption[]>(cap0.options || []);
  const current = (tx = texts, tg = tags, ti = title): Caption => ({ main: tx[0], alts: [tx[1], tx[2]], tags: tg.split(/\s+/).filter(Boolean), title: ti, attribution: cap0.attribution });
  const putOnScreen = async (text: string) => {
    setTitle(text); save(current(texts, tags, text));
    const cards = (c.cards || []).map(x => ({ ...x }));
    if (cards.length) cards[0].text = text; else cards.push({ text, start: 0.3, end: 4 });
    try { await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: c.start, end: c.end, layout: c.layout, captions: c.captions, cards } }); toast('Re-rendering with the new text on screen.'); }
    catch (ex) { toast((ex as Error).message, true); }
  };
  const save = (cap: Caption) => { onCap?.(cap); window.clearTimeout(t.current); t.current = window.setTimeout(() => api(`/api/clips/${c.id}`, { method: 'PATCH', body: { cap } }).catch(e => toast(e.message, true)), 400); };
  const tagText = () => current().tags.map(x => (x.startsWith('#') ? x : '#' + x)).join(' ');
  const labels = ['Main caption (recommended)', 'Funny option', 'Curiosity option'];
  return (
    <div className="flex flex-col gap-3">
      {texts.map((tx, i) => (
        <div key={i} className="flex flex-col gap-1.5">
          <label className="flex items-center gap-2 text-[13px] font-medium text-zinc-300"><input type="radio" name={'cap' + c.id} checked={pick === i} onChange={() => setPick(i)} className="accent-brand-500" />{labels[i]}</label>
          <Textarea rows={2} value={tx} onChange={e => { const n = [...texts]; n[i] = e.target.value; setTexts(n); save(current(n)); }} />
        </div>
      ))}
      {options.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <div className="text-[13px] font-medium text-zinc-300">AI caption options <span className="font-normal text-zinc-500">(best first, then its top 3)</span></div>
          {options.map((o, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2 rounded-md bg-ink-800 px-2.5 py-1.5">
              <span className="min-w-[160px] flex-1 text-[13px] text-zinc-100">{o.text}</span>
              {o.best ? <Chip tone="brand">Best</Chip> : o.top ? <Chip tone="ok">Top 3</Chip> : null}
              {o.kind && <Chip>{o.kind}</Chip>}
              <Button size="sm" variant="quiet" onClick={() => { const n = [o.text, texts[1], texts[2]]; setTexts(n); save(current(n)); toast('Caption swapped'); }}>Use as caption</Button>
              <Button size="sm" variant="quiet" disabled={title === o.text} onClick={() => putOnScreen(o.text)}>Put on screen</Button>
            </div>
          ))}
        </div>
      )}
      <Field label="Hashtags"><Input value={tags} onChange={e => { setTags(e.target.value); save(current(texts, e.target.value)); }} /></Field>
      <Field label="On-screen title"><Input value={title} maxLength={120} onChange={e => { setTitle(e.target.value); save(current(texts, tags, e.target.value)); }} /></Field>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={async () => toast((await copyText(texts[pick])) ? 'Caption copied' : 'Could not copy', false)}>Copy caption</Button>
        <Button size="sm" onClick={async () => toast((await copyText(tagText())) ? 'Hashtags copied' : 'Could not copy')}>Copy hashtags</Button>
        <Button size="sm" variant="primary" onClick={async () => toast((await copyText((texts[pick] + '\n\n' + tagText()).trim())) ? 'Caption and hashtags copied' : 'Could not copy')}>Copy everything</Button>
        <Button size="sm" variant="quiet" busy={busy} onClick={async () => {
          setBusy(true);
          try { const r = await api(`/api/clips/${c.id}/captions`, { method: 'POST' }); if (r.cap) { setTexts([r.cap.main, r.cap.alts[0], r.cap.alts[1]]); setTags(r.cap.tags.join(' ')); setTitle(r.cap.title); setOptions(r.cap.options || []); onCap?.(r.cap); } }
          catch (ex) { toast((ex as Error).message, true); } finally { setBusy(false); }
        }}>Write new ones</Button>
      </div>
    </div>
  );
}

export function CardsPanel({ c, getTime, onDone }: { c: Clip; getTime: () => number; onDone: () => void }) {
  const toast = useToast();
  const [cards, setCards] = useState<TextCard[]>((c.cards || []).map(x => ({ ...x })));
  const [dirty, setDirty] = useState(false);
  const upd = (i: number, k: keyof TextCard, v: string | number) => { const n = [...cards]; (n[i] as unknown as Record<string, unknown>)[k] = v; setCards(n); setDirty(true); };
  return (
    <div className="flex flex-col gap-2">
      <Muted>Times are seconds into the clip. Pause the clip where you want a card, then press Add.</Muted>
      {cards.length ? cards.map((cd, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2">
          <Input className="h-8 min-w-[180px] flex-1" value={cd.text} maxLength={90} placeholder="Text on screen" onChange={e => upd(i, 'text', e.target.value)} />
          <Input className="h-8 w-20" type="number" min={0} step={0.1} value={cd.start} onChange={e => upd(i, 'start', parseFloat(e.target.value) || 0)} aria-label="From (s)" />
          <Input className="h-8 w-20" type="number" min={0} step={0.1} value={cd.end} onChange={e => upd(i, 'end', parseFloat(e.target.value) || 0)} aria-label="To (s)" />
          <Button size="sm" variant="quiet" onClick={() => { setCards(cards.filter((_, j) => j !== i)); setDirty(true); }}>Remove</Button>
        </div>
      )) : <Muted>No text cards on this clip.</Muted>}
      <div className="flex gap-2">
        <Button size="sm" onClick={() => { const t = Math.round(getTime() * 10) / 10; setCards([...cards, { text: '', start: t, end: Math.round((t + 3) * 10) / 10 }]); setDirty(true); }}>Add a text card</Button>
        <Button size="sm" variant="primary" disabled={!dirty} onClick={async () => {
          try { await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: c.start, end: c.end, layout: c.layout, captions: c.captions, cards: cards.filter(x => x.text.trim() && x.end > x.start) } }); toast('Re-rendering with your text.'); setDirty(false); onDone(); }
          catch (ex) { toast((ex as Error).message, true); }
        }}>Apply and re-render</Button>
      </div>
    </div>
  );
}

const CELLS = ['tl', 'tc', 'tr', 'ml', 'mc', 'mr', 'bl', 'bc', 'br'];
export function PosPicker({ value, onPick }: { value: string; onPick: (p: string) => void }) {
  return <div role="group" aria-label="Position" className="grid w-24 grid-cols-3 gap-1">{CELLS.map(p => <button key={p} type="button" aria-label={p} aria-pressed={p === value} onClick={() => onPick(p)} className={`aspect-square rounded ${p === value ? 'bg-brand-500' : 'bg-ink-700 hover:bg-ink-600'}`} />)}</div>;
}

export function FinishPanel({ c, onDone }: { c: Clip; onDone: () => void }) {
  const toast = useToast();
  const [wms, setWms] = useState<Watermark[] | null>(null);
  const cur = (c.wm || null) as Record<string, any> | null; // eslint-disable-line @typescript-eslint/no-explicit-any
  const [mode, setMode] = useState(!cur ? 'inherit' : cur.mode === 'off' ? 'off' : String(cur.id));
  const [st, setSt] = useState({ size: cur?.size ?? 0.25, opacity: cur?.opacity ?? 0.8, pos: cur?.pos ?? 'tr', start: cur?.start ?? 0, duration: cur?.duration ?? 0 });
  const [capAuto, setCapAuto] = useState(c.cap_pos == null), [capPos, setCapPos] = useState(c.cap_pos ?? 22);
  const [style, setStyle] = useState(c.cap_style || 'bold'), [size, setSize] = useState(c.cap_size ?? 100);
  useEffect(() => { api<Watermark[]>('/api/watermarks').then(setWms).catch(() => setWms([])); }, []);
  if (!wms) return <Muted>Loading…</Muted>;
  const custom = mode !== 'inherit' && mode !== 'off';
  return (
    <div className="flex flex-col gap-3">
      <Field label="Watermark" hint={wms.length ? '' : '(add one under Campaign Manager → Watermarks)'}>
        <Select value={mode} onChange={e => { setMode(e.target.value); const w = wms.find(x => String(x.id) === e.target.value); if (w) setSt({ size: w.size, opacity: w.opacity, pos: w.pos, start: w.start, duration: w.duration }); }}
          options={[['inherit', 'Use the creator or campaign default'], ['off', 'No watermark'], ...wms.map(w => [w.id, w.name + (w.enabled ? '' : ' (disabled)')] as [number, string])]} /></Field>
      {custom && (
        <div className="flex flex-wrap gap-6">
          <Field label="Position"><PosPicker value={st.pos} onPick={pos => setSt({ ...st, pos })} /></Field>
          <div className="flex min-w-[200px] flex-1 flex-col gap-3">
            <Field label={`Size ${Math.round(st.size * 100)}%`}><input type="range" min={5} max={60} value={Math.round(st.size * 100)} onChange={e => setSt({ ...st, size: +e.target.value / 100 })} className="accent-brand-500" /></Field>
            <Field label={`Opacity ${Math.round(st.opacity * 100)}%`}><input type="range" min={10} max={100} step={5} value={Math.round(st.opacity * 100)} onChange={e => setSt({ ...st, opacity: +e.target.value / 100 })} className="accent-brand-500" /></Field>
          </div>
        </div>
      )}
      {c.captions && <>
        <Field label="Caption style" hint={c.judge?.caption_style ? `(the Viral Judge suggests ${STYLE_LABEL[c.judge.caption_style] || c.judge.caption_style})` : ''}>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">{CAPTION_STYLES.map(([k, label, demo]) => (
            <button key={k} type="button" aria-pressed={style === k} onClick={() => setStyle(k)}
              className={`rounded-xl border p-3 text-left transition-colors ${style === k ? 'border-brand-500 bg-brand-500/10' : 'border-ink-600 bg-ink-850 hover:border-ink-500'}`}>
              <div className="text-[12px] text-zinc-400">{label}</div><div className="mt-1 truncate text-[15px] font-extrabold" style={demo.style}>{demo.text}</div></button>))}</div>
        </Field>
        <Field label={`Caption size ${size}%`}><input type="range" min={60} max={150} step={5} value={size} onChange={e => setSize(+e.target.value)} className="accent-brand-500" /></Field>
      </>}
      <Check checked={capAuto} onChange={setCapAuto}>Place captions automatically (middle / lower-middle, inside the safe area)</Check>
      {!capAuto && <Field label={`Caption height: ${capPos}% from the bottom`}><input type="range" min={5} max={70} value={capPos} onChange={e => setCapPos(+e.target.value)} className="accent-brand-500" /></Field>}
      <div><Button size="sm" variant="primary" onClick={async () => {
        const wm = mode === 'off' ? { mode: 'off' } : custom ? { mode: 'on', id: +mode, ...st } : null;
        try { await api(`/api/clips/${c.id}/render`, { method: 'POST', body: { start: c.start, end: c.end, layout: c.layout, captions: c.captions, wm, cap_pos: capAuto ? null : capPos, cap_style: style, cap_size: size === 100 ? null : size } }); toast('Re-rendering from the saved footage.'); onDone(); }
        catch (ex) { toast((ex as Error).message, true); }
      }}>Apply and re-render</Button></div>
    </div>
  );
}

type Version = { id: number; version: number; created: number; current: boolean; start: number | null; end: number | null; watermark: boolean; exists: boolean };
export function VersionsPanel({ c, onDone }: { c: Clip; onDone: () => void }) {
  const toast = useToast();
  const [vs, setVs] = useState<Version[] | null>(null), [play, setPlay] = useState<number | null>(null);
  useEffect(() => { api<Version[]>(`/api/clips/${c.id}/versions`).then(setVs).catch(() => setVs([])); }, [c.id, c.version]);
  if (!vs) return <Muted>Loading…</Muted>;
  if (vs.length < 2) return <Muted>Only one version so far. Each re-render keeps the previous one (the last 6).</Muted>;
  return (
    <div className="flex flex-col gap-2">
      {vs.map(v => (
        <div key={v.id} className="flex flex-wrap items-center gap-2 text-[13px]">
          <strong className="text-white">v{v.version}</strong><span className="text-zinc-500">{when(v.created)}</span>
          {v.start != null && <span className="num text-zinc-500">{fmt(v.start)}–{fmt(v.end)}</span>}{v.watermark && <Chip>watermark</Chip>}{v.current && <Chip tone="ok">current</Chip>}
          <span className="flex-1" />
          {v.exists && <Button size="sm" variant="quiet" onClick={() => setPlay(v.id)}>Preview</Button>}
          {!v.current && v.exists && <Button size="sm" onClick={async () => { try { await api(`/api/clips/${c.id}/revert`, { method: 'POST', body: { version_id: v.id } }); toast('Restored v' + v.version); onDone(); } catch (ex) { toast((ex as Error).message, true); } }}>Restore</Button>}
        </div>
      ))}
      {play && <video key={play} className="max-h-96 rounded-lg" controls autoPlay playsInline src={`/media/clipversion/${play}`} />}
    </div>
  );
}

export function ChecksList({ c }: { c: Clip }) {
  if (!c.checks?.length) return <Muted>No campaign rules apply to this clip.</Muted>;
  return (
    <ul className="flex flex-col gap-1.5 text-[13px]">
      {c.checks.map((k, i) => (
        <li key={i} className="flex gap-2"><span className={k.kind === 'manual' ? 'text-zinc-400' : k.ok ? 'text-emerald-400' : 'text-red-400'}>{k.kind === 'manual' ? '•' : k.ok ? '✓' : '✗'}</span>
          <span><strong className="text-zinc-200">{k.label}</strong> <span className="text-zinc-400">{k.detail}</span>{k.kind === 'manual' && <span className="text-zinc-500"> (check by eye)</span>}</span></li>
      ))}
    </ul>
  );
}

type Perf = { id: number; platform: string; url: string; views: number | null; likes: number | null; comments: number | null; shares: number | null; watch_pct: number | null; earnings: number | null; currency: string; recorded: number; judge_total: number | null };
export function ResultsPanel({ c }: { c: Clip }) {
  const toast = useToast();
  const [rows, setRows] = useState<Perf[] | null>(null);
  const [f, setF] = useState<Record<string, string>>({ platform: 'tiktok', url: '', views: '', likes: '', comments: '', shares: '', watch_pct: '', earnings: '' });
  const load = () => api<Perf[]>(`/api/clips/${c.id}/performance`).then(setRows).catch(() => setRows([]));
  useEffect(() => { load(); }, [c.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const inp = (k: string, label: string, step = '1') => <Field label={label}><Input type="number" min={0} step={step} value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></Field>;
  return (
    <div className="flex flex-col gap-4">
      <Muted>Record how the clip did after posting. These real numbers are what Social Intelligence compares against the Viral Judge’s score. Nothing here is filled in for you.</Muted>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Field label="Platform"><Select value={f.platform} onChange={e => setF({ ...f, platform: e.target.value })} options={[['tiktok', 'TikTok'], ['youtube', 'YouTube'], ['instagram', 'Instagram'], ['other', 'Other']]} /></Field>
        {inp('views', 'Views')}{inp('likes', 'Likes')}{inp('comments', 'Comments')}{inp('shares', 'Shares')}{inp('watch_pct', 'Average watched %', '0.1')}{inp('earnings', 'Earned', '0.01')}
        <Field label="Post link"><Input value={f.url} onChange={e => setF({ ...f, url: e.target.value })} placeholder="https://" /></Field>
      </div>
      <div><Button size="sm" variant="primary" onClick={async () => { try { await api(`/api/clips/${c.id}/performance`, { method: 'POST', body: f }); toast('Recorded'); setF({ ...f, views: '', likes: '', comments: '', shares: '', watch_pct: '', earnings: '' }); load(); } catch (ex) { toast((ex as Error).message, true); } }}>Record results</Button></div>
      {rows && rows.length > 0 && <table className="w-full text-[13px]"><thead className="text-left text-zinc-500"><tr><th className="pb-1.5 font-medium">When</th><th className="font-medium">Where</th><th className="text-right font-medium">Views</th><th className="text-right font-medium">Likes</th><th className="text-right font-medium">Watched</th><th className="text-right font-medium">Earned</th><th /></tr></thead>
        <tbody>{rows.map(r => <tr key={r.id} className="border-t border-ink-700"><td className="py-1.5 text-zinc-400">{when(r.recorded)}</td><td>{r.url ? <a className="text-brand-300" href={r.url} target="_blank" rel="noopener">{r.platform}</a> : r.platform}</td>
          <td className="num text-right">{r.views?.toLocaleString() ?? '–'}</td><td className="num text-right">{r.likes?.toLocaleString() ?? '–'}</td><td className="num text-right">{r.watch_pct != null ? r.watch_pct + '%' : '–'}</td><td className="num text-right">{r.earnings != null ? r.currency + ' ' + r.earnings : '–'}</td>
          <td className="text-right"><button type="button" className="text-[12px] text-zinc-500 hover:text-red-300" onClick={async () => { await api('/api/performance/' + r.id, { method: 'DELETE' }); load(); }}>Remove</button></td></tr>)}</tbody></table>}
    </div>
  );
}
