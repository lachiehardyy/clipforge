import { useCallback, useEffect, useRef, useState } from 'react';
import { useLive } from './live';

/** Fetch data, and fetch it again whenever the server says something changed (live=true) or deps change.
 *  Refetches keep the old data on screen, so nothing flickers. */
export function useData<T>(fn: () => Promise<T>, deps: unknown[] = [], live = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const { tick } = useLive();
  const fnRef = useRef(fn); fnRef.current = fn;
  const seq = useRef(0);
  const reload = useCallback(async () => {
    const n = ++seq.current;
    try { const d = await fnRef.current(); if (n === seq.current) { setData(d); setError(null); } }
    catch (e) { if (n === seq.current) setError((e as Error).message); }
    finally { if (n === seq.current) setLoading(false); }
  }, []);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { setLoading(true); reload(); }, deps);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (live && tick) reload(); }, [tick]);
  return { data, error, loading, reload, setData };
}
