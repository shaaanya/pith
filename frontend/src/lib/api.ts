/**
 * The only module that talks to the network. Same-origin; auth is the HttpOnly cookie the server
 * sets when the page is opened with ?token=… (no token handling in JS).
 */
import type { z } from "zod";

/** True while responses come from the browser's saved copy (the service worker marks them). */
let offline = false;
const listeners = new Set<() => void>();
export const offlineStore = {
  get: () => offline,
  subscribe: (fn: () => void) => {
    listeners.add(fn);
    return () => void listeners.delete(fn);
  },
};
function setOffline(v: boolean) {
  if (v === offline) return;
  offline = v;
  listeners.forEach((fn) => fn());
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function request<S extends z.ZodType>(
  schema: S,
  method: "GET" | "POST" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<z.infer<S>> {
  const init: RequestInit = { method, signal, credentials: "same-origin" };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const res = await send(path, init);
  const data = parse(await res.text());
  if (!res.ok) throw failure(res.status, data, res.headers.get("X-Request-Id"));
  return check(schema, data, path);
}

async function send(path: string, init: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    setOffline(false); // nothing saved to show for this request; the error says so
    throw new ApiError(0, "Pith is not responding. Is it still running?");
  }
  setOffline(res.headers.get("X-Pith-Offline") === "1");
  return res;
}

/** The body as JSON, or null when it is empty or not JSON. */
function parse(text: string): unknown {
  try {
    return text ? (JSON.parse(text) as unknown) : null;
  } catch {
    return null;
  }
}

function failure(status: number, data: unknown, ref: string | null): ApiError {
  const msg = (data as { error?: string } | null)?.error;
  if (status === 401) return new ApiError(401, "Not signed in. Open the address printed by `pith run` again.");
  const text = msg ?? `Request failed (${status})`;
  return new ApiError(status, ref && status >= 500 ? `${text} (ref ${ref})` : text);
}

function check<S extends z.ZodType>(schema: S, data: unknown, path: string): z.infer<S> {
  const parsed = schema.safeParse(data);
  if (!parsed.success) {
    console.error("API contract mismatch", path, parsed.error.issues);
    throw new ApiError(500, "Pith sent a response this page does not understand.");
  }
  return parsed.data;
}

/** POST `body` as JSON and read the NDJSON reply line by line, checking each event against `schema`.
 * Resolves when the server closes the stream; a plain JSON error reply rejects like `request`. */
export async function stream<S extends z.ZodType>(
  schema: S,
  path: string,
  body: unknown,
  onEvent: (e: z.infer<S>) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await send(path, {
    method: "POST",
    signal,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
    body: JSON.stringify(body),
  });
  if (!res.ok || !res.body) throw failure(res.status, parse(await res.text()), res.headers.get("X-Request-Id"));
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  const emit = (line: string) => {
    if (!line.trim()) return;
    onEvent(check(schema, parse(line), path));
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    lines.forEach(emit);
  }
  emit(buf);
}

export const qs = (params: Record<string, string | number | null | undefined>) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") u.set(k, String(v));
  const s = u.toString();
  return s ? `?${s}` : "";
};

export const blobUrl = (sha: string) => `/api/blob/${encodeURIComponent(sha)}`;
