export class ApiError extends Error { status: number; constructor(msg: string, status: number) { super(msg); this.status = status; } }

let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: () => void) { onUnauthorized = fn; }

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const init: RequestInit = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
  if (opts.body !== undefined) { (init.headers as Record<string, string>)['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
  let r: Response;
  try { r = await fetch(path, init); } catch { throw new ApiError('ClipForge isn’t responding. Is it still running?', 0); }
  let data: any = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (r.status === 401 && !path.startsWith('/api/login') && !path.startsWith('/api/me')) { onUnauthorized?.(); throw new ApiError('Please log in.', 401); }
  if (!r.ok) throw new ApiError(data && typeof data.detail === 'string' ? data.detail : 'Something went wrong. Try again.', r.status);
  return data as T;
}

export function upload<T = any>(path: string, fd: FormData, onProgress: (f: number) => void, signal?: { abort?: () => void }): Promise<T> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    if (signal) signal.abort = () => x.abort();
    x.onabort = () => reject(new Error('Upload cancelled.'));
    x.open('POST', path);
    x.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      let d: any = {}; try { d = JSON.parse(x.responseText); } catch { /* ignore */ }
      x.status < 300 ? resolve(d) : reject(new Error(typeof d.detail === 'string' ? d.detail : 'Upload failed.'));
    };
    x.onerror = () => reject(new Error('Upload failed. Is ClipForge still running?'));
    x.send(fd);
  });
}

export async function lookups() {
  const [campaigns, prof, watermarks, cp] = await Promise.all([api('/api/campaigns'), api('/api/profiles'), api('/api/watermarks'), api('/api/clip-profiles')]);
  return { campaigns, profiles: prof.profiles, priorityKeys: prof.priority_keys, watermarks, clipProfiles: cp.profiles };
}
