// API client: same-origin JSON requests with the CSRF header on state-changing calls.
const CSRF = document.querySelector('meta[name="csrf-token"]')?.content || "";

export class ApiError extends Error {
  constructor(status, payload) {
    const err = (payload && payload.error) || {};
    super(err.message || `Request failed (HTTP ${status}).`);
    this.status = status;
    this.code = err.code || "http_error";
    this.fields = err.fields || null;
    this.details = err;
  }
}

function qs(params) {
  const out = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v === undefined || v === null || v === "") continue;
    out.set(k, Array.isArray(v) ? v.join(",") : String(v));
  }
  const s = out.toString();
  return s ? `?${s}` : "";
}

export async function request(method, path, { params, body, signal, raw } = {}) {
  const headers = { Accept: "application/json" };
  let payload;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  if (method !== "GET") headers["X-CSRF-Token"] = CSRF;
  let resp;
  try {
    resp = await fetch(path + qs(params), { method, headers, body: payload, signal, credentials: "same-origin" });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError(0, { error: { code: "network", message: "The application server is not responding. Is it still running?" } });
  }
  if (raw) {
    if (!resp.ok) throw new ApiError(resp.status, await resp.json().catch(() => null));
    return resp;
  }
  const data = await resp.json().catch(() => null);
  if (!resp.ok) throw new ApiError(resp.status, data);
  return data;
}

export const api = {
  get: (path, params, opts = {}) => request("GET", path, { params, ...opts }),
  post: (path, body, opts = {}) => request("POST", path, { body, ...opts }),
  put: (path, body) => request("PUT", path, { body }),
  patch: (path, body) => request("PATCH", path, { body }),
  del: (path, params) => request("DELETE", path, { params }),
  url: (path, params) => path + qs(params),
};

// Streams NDJSON events from a POST endpoint; calls onEvent for every parsed line.
export async function streamNdjson(path, body, onEvent, signal) {
  const resp = await request("POST", path, { body, signal, raw: true });
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 1);
      if (!line) continue;
      try { onEvent(JSON.parse(line)); } catch (e) { /* ignore malformed line */ }
    }
  }
  if (buffer.trim()) {
    try { onEvent(JSON.parse(buffer)); } catch (e) { /* ignore */ }
  }
}
