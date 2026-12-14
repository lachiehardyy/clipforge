import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';

/** One WebSocket per tab. The server sends {type:'changed'} whenever projects, clips, streams, creators,
 *  notifications or publishes change; every page that uses useData() refetches. Falls back to polling if the
 *  socket can't connect. */
const LiveCtx = createContext<{ tick: number; connected: boolean }>({ tick: 0, connected: false });

export function LiveProvider({ children }: { children: ReactNode }) {
  const [tick, setTick] = useState(0);
  const [connected, setConnected] = useState(false);
  const retry = useRef(0);
  useEffect(() => {
    let ws: WebSocket | null = null, closed = false, poll: number | undefined, ping: number | undefined, timer: number | undefined;
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => { setConnected(true); retry.current = 0; window.clearInterval(poll); poll = undefined;
        ping = window.setInterval(() => ws?.readyState === 1 && ws.send('ping'), 20000); };
      ws.onmessage = ev => { try { if (JSON.parse(ev.data).type === 'changed') setTick(t => t + 1); } catch { /* ignore */ } };
      ws.onclose = () => {
        setConnected(false); window.clearInterval(ping);
        if (closed) return;
        if (!poll) poll = window.setInterval(() => setTick(t => t + 1), 5000);
        timer = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** retry.current++));
      };
    };
    connect();
    return () => { closed = true; ws?.close(); window.clearInterval(poll); window.clearInterval(ping); window.clearTimeout(timer); };
  }, []);
  return <LiveCtx.Provider value={{ tick, connected }}>{children}</LiveCtx.Provider>;
}
export const useLive = () => useContext(LiveCtx);
