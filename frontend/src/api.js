const RAW_BASE = import.meta.env.VITE_API_URL || '';
const BASE = RAW_BASE.replace(/\/$/, '');

/** Normalise any thrown payload into a human readable message. */
function messageFrom(res, data) {
  const detail = data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length) return detail.map(String).join('; ');
  if (data?.message) return data.message;
  if (data?.error) return data.error;
  return `${res.status}: ${res.statusText || 'request failed'}`;
}

export async function get(path, { signal } = {}) {
  let res;
  try {
    res = await fetch(`${BASE}${path}`, { signal });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new Error('Backend unreachable — check that the SENSE-X API is running.');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(messageFrom(res, data));
  return data;
}

export async function post(path, body, { signal } = {}) {
  let res;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
      signal,
    });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new Error('Backend unreachable — the action was not sent. Retrying automatically.');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(messageFrom(res, data));
  return data;
}

export function wsUrl() {
  if (RAW_BASE) return RAW_BASE.replace(/^http/, 'ws') + '/ws';
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
  const host = window.location.hostname || 'localhost';
  // dev server (vite on 5173) talks straight to the API port
  const port = window.location.port === '5173' ? '8000' : window.location.port;
  return `${proto}://${host}${port ? `:${port}` : ''}/ws`;
}

export const apiBase = BASE;
