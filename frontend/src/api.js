const BASE = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000/api").replace(/\/$/, "");
const TOKEN_KEY = "sg_token";

let token = localStorage.getItem(TOKEN_KEY);
let onExpired = () => {};

export const setOnExpired = (fn) => { onExpired = fn; };
export const hasToken = () => !!token;
export function setToken(t) {
  token = t || null;
  if (t) localStorage.setItem(TOKEN_KEY, t);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  constructor(message, status = 0, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function failFrom(res) {
  let data = null;
  try { data = await res.json(); } catch { /* non-JSON body */ }
  const msg = data && typeof data.detail === "string" ? data.detail : `Something went wrong (${res.status}).`;
  const code = (data && data.code) || "error";
  // Only a real "session expired" answer signs the user out - never a network error or a 5xx.
  if (res.status === 401 && code === "session_expired") onExpired();
  return new ApiError(msg, res.status, code);
}

const authHeaders = () => (token ? { Authorization: `Bearer ${token}` } : {});
const netError = (e) => (e && e.name === "AbortError"
  ? new ApiError("The request took too long. Please try again.", 0, "timeout")
  : new ApiError("Can't reach the server. Make sure the backend is running, then try again.", 0, "network"));

/** Every request has a timeout, so the UI can never wait forever. */
export async function api(path, { method = "GET", body, form, timeout = 30000 } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  const headers = authHeaders();
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  let res;
  try {
    res = await fetch(BASE + path, { method, headers, body: payload, signal: ctrl.signal });
  } catch (e) { throw netError(e); } finally { clearTimeout(timer); }
  if (!res.ok) throw await failFrom(res);
  try { return await res.json(); } catch { return null; }
}

/**
 * POST that answers with server-sent events. onEvent receives each parsed event.
 * Resolves after a 'done' event; rejects with ApiError on an 'error' event, a dropped connection,
 * a stalled stream (no data for idleMs) or abort. Errors belong ONLY to this request.
 */
export async function streamPost(path, body, onEvent, { signal, idleMs = 90000 } = {}) {
  const ctrl = new AbortController();
  if (signal) signal.addEventListener("abort", () => ctrl.abort());
  let timer = setTimeout(() => ctrl.abort(), idleMs);
  const poke = () => { clearTimeout(timer); timer = setTimeout(() => ctrl.abort(), idleMs); };
  try {
    let res;
    try {
      res = await fetch(BASE + path, {
        method: "POST", headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify(body), signal: ctrl.signal,
      });
    } catch (e) { throw netError(e); }
    if (!res.ok) throw await failFrom(res);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let finished = false;
    for (;;) {
      let chunk;
      try { chunk = await reader.read(); } catch (e) { throw netError(e); }
      if (chunk.done) break;
      poke();
      buf += dec.decode(chunk.value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) !== -1) {
        const block = buf.slice(0, i);
        buf = buf.slice(i + 2);
        const line = block.split("\n").find((l) => l.startsWith("data:"));
        if (!line) continue;
        let ev;
        try { ev = JSON.parse(line.slice(5).trim()); } catch { continue; }
        if (ev.type === "error") throw new ApiError(ev.message || "The answer could not be completed.", 0, ev.code || "error");
        onEvent(ev);
        if (ev.type === "done") finished = true;
      }
    }
    if (!finished) throw new ApiError("The connection closed before the answer finished. Please retry.", 0, "network");
  } finally {
    clearTimeout(timer);
  }
}

export const fmtBytes = (n) => {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
};

export function fmtDuration(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}
