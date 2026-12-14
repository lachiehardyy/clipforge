import { createContext, useCallback, useContext, useState, type ReactNode } from 'react';

type Toast = { id: number; text: string; bad: boolean };
const Ctx = createContext<(text: string, bad?: boolean) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((text: string, bad = false) => {
    const id = Date.now() + Math.random();
    setItems(x => [...x, { id, text, bad }]);
    setTimeout(() => setItems(x => x.filter(t => t.id !== id)), bad ? 7000 : 3800);
  }, []);
  return (
    <Ctx.Provider value={push}>
      {children}
      <div aria-live="polite" className="fixed bottom-5 right-5 z-50 flex max-w-sm flex-col gap-2">
        {items.map(t => (
          <div key={t.id} className={`rounded-xl border px-4 py-3 text-sm shadow-2xl backdrop-blur ${t.bad ? 'border-red-500/40 bg-red-950/90 text-red-100' : 'border-ink-600 bg-ink-800/95 text-zinc-100'}`}>{t.text}</div>
        ))}
      </div>
    </Ctx.Provider>
  );
}
export const useToast = () => useContext(Ctx);
