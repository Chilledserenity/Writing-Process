/** Thin client for the local API. All state-changing calls carry the local session token. */
let token = "";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public extra: Record<string, unknown> = {}) {
    super(message);
  }
}

async function req<T>(method: string, url: string, body?: unknown, opts: { signal?: AbortSignal; raw?: BodyInit; type?: string; keepalive?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-ISRE-Token"] = token;
  let payload: BodyInit | undefined;
  if (opts.raw !== undefined) { payload = opts.raw; headers["Content-Type"] = opts.type ?? "application/octet-stream"; }
  else if (body !== undefined) { payload = JSON.stringify(body); headers["Content-Type"] = "application/json"; }
  let res: Response;
  try {
    res = await fetch(url, { method, headers, body: payload, signal: opts.signal, keepalive: opts.keepalive });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "offline", "The local ISRE service is not reachable.");
  }
  if (!res.ok) {
    let code = "http_" + res.status, message = res.statusText, extra = {};
    try { const j = await res.json(); if (j.error) ({ code, message, ...extra } = j.error); else if (j.detail) message = JSON.stringify(j.detail); } catch { /* not JSON */ }
    throw new ApiError(res.status, code, message, extra);
  }
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export const api = {
  async init() { const s = await req<any>("GET", "/api/session"); token = s.token; return s; },
  get: <T = any>(url: string, signal?: AbortSignal) => req<T>("GET", url, undefined, { signal }),
  post: <T = any>(url: string, body: unknown = {}, signal?: AbortSignal) => req<T>("POST", url, body, { signal }),
  put: <T = any>(url: string, body: unknown = {}, keepalive = false) => req<T>("PUT", url, body, { keepalive }),
  del: <T = any>(url: string) => req<T>("DELETE", url),
  upload: <T = any>(url: string, blob: Blob) => req<T>("POST", url, undefined, { raw: blob, type: blob.type || "audio/webm" }),
};

export interface Cue {
  seq: number; sentence_seq: number; tok_start: number; tok_end: number; start_ms: number; end_ms: number;
  confidence: number; status: "matched" | "uncertain" | "manual"; granularity: string;
  page_index: number | null; page_label: string | null; text: string;
  rects: { page_index: number; rects: number[][] }[];
}
export interface Gap { seq: number; kind: "skipped_text" | "audio_only" | "uncertain"; start_ms: number; end_ms: number; text: string; page_index?: number; sentence_seq?: number; tok_start: number | null; tok_end: number | null }
export interface Selection { tok_start: number; tok_end: number; sentence_seq: number; page_index: number; text: string }

export function fmtTime(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : String(m)) + ":" + String(r).padStart(2, "0");
}

export function download(filename: string, content: string, type: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

/** How much of what is SPOKEN was found on the page. A chapter's narration covers only part of the PDF, so the
 *  share of the PDF's words it matches ("coverage") says little about how well that chapter follows. */
export const spokenMatch = (stats: any): string =>
  stats?.spoken_units ? `${Math.round((100 * stats.spoken_units_matched) / stats.spoken_units)}% of spoken words`
    : `${Math.round((stats?.coverage ?? 0) * 100)}% of the text`;
