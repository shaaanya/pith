/** Timestamps from the API are ISO-8601 UTC strings ("2026-11-17T07:09:02Z"). */
const time = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
const dayMonth = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const dayFull = new Intl.DateTimeFormat(undefined, { weekday: "long", month: "long", day: "numeric" });
const full = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

const toDate = (iso: string) => new Date(iso);
const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

export function dayKey(iso: string): string {
  const d = toDate(iso);
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}

/** "Today", "Yesterday", "Tuesday, March 4" — used for list group headings. */
export function dayLabel(iso: string, now = new Date()): string {
  const diff = Math.round((startOfDay(now) - startOfDay(toDate(iso))) / 86_400_000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  return dayFull.format(toDate(iso));
}

/** "just now", "5 min ago", "3:42 PM", "Mar 4". */
export function when(iso: string | null | undefined, now = new Date()): string {
  if (!iso) return "";
  const d = toDate(iso);
  const s = (now.getTime() - d.getTime()) / 1000;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (startOfDay(now) === startOfDay(d)) return time.format(d);
  return dayMonth.format(d);
}

export const fullDate = (iso: string) => full.format(toDate(iso));

/** Consecutive items under their month, keeping the given order: "November", or "November 2025" for another year. */
export function byMonth<T>(items: T[], dateOf: (item: T) => string, now = new Date()): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const d = toDate(dateOf(item));
    const month = d.toLocaleDateString("en-GB", { month: "long", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
    groups.set(month, [...(groups.get(month) ?? []), item]);
  }
  return [...groups];
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Poorly extracted text must not show raw Markdown: keep the words, drop the markup. Mirrors `plain` in domain/display.py. */
export const plainMd = (x: string) =>
  x
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+])\s+/, "")
    .replace(/(\*\*|__|\*|`)/g, "")
    .trim();

/** Cut at a word boundary to at most n characters, with "…" when cut. Mirrors `clip` in domain/display.py. */
export function clip(text: string, n: number): string {
  const t = text.trim();
  if (t.length <= n) return t;
  let room = t.slice(0, Math.max(n - 1, 1));
  const words = room.split(/\s+/).filter(Boolean);
  if (!/\s/.test(t.charAt(room.length)) && words.length > 1)
    room = room.slice(0, room.trimEnd().lastIndexOf(words[words.length - 1] ?? ""));
  return `${room.replace(/[\s,;:·\-–—]+$/, "")}…`;
}

/** A link as "github.com · astral-sh/uv": no scheme, www, query or fragment. Mirrors `url_label` in domain/display.py. */
export function urlLabel(url: string): string | null {
  try {
    const u = new URL(url.trim());
    const path = u.pathname.replace(/^\/+|\/+$/g, "");
    const host = u.host.replace(/^www\./, "");
    return path ? `${host} · ${path.length > 28 ? `${path.slice(0, 28)}…` : path}` : host;
  } catch {
    return null;
  }
}

/** A note title as people should read it: plain words, a bare URL as host and path, a file path as its name. */
export function cleanTitle(t: string | null | undefined, fallback?: string | null): string {
  const s = plainMd(t ?? "");
  // Link notes without a model arrive titled just "Summary": show what they are about instead.
  if (
    (!s || /^summary$/i.test(s) || /\.(jpe?g|png|heic|webp|gif)$/i.test(s) || /^(video|photo|reel|post|clip)s? by\b/i.test(s)) &&
    fallback?.trim()
  )
    return cleanTitle(clip(plainMd(fallback).replace(/\s+/g, " "), 90));
  if (!s) return "Untitled";
  if (/^https?:\/\/\S+$/i.test(s)) return urlLabel(s) ?? s;
  if (s.startsWith("/") && s.includes("/")) return s.split("/").filter(Boolean).pop() ?? s;
  // Derived titles are the first ~80 characters of the text, cut mid-word: end them at a sentence break.
  if (s.length >= 70) {
    const cut = /^(.{12,}?)[.!?:]\s/.exec(s);
    if (cut?.[1]) return cut[1];
  }
  return s;
}

/** The note's one-line takeaway, unless it only repeats the title shown above it. */
export function takeawayOf(takeaway: string | null | undefined, title: string): string {
  const t = plainMd(takeaway ?? "");
  const n = (x: string) => x.toLowerCase().replace(/[\s….]+$/, "");
  return t && n(t) !== n(title) ? t : "";
}

const STOP = new Set("to a an of in the and for at on with is are by".split(" "));
/** Cut at a word boundary near n characters, drop dangling small words, end with "…". The full title belongs in a tooltip. */
export function shortTitle(t: string, n = 25): string {
  if (t.length <= n) return t;
  const head = t.slice(0, n + 1);
  const sp = head.lastIndexOf(" ");
  const words = head
    .slice(0, sp > 8 ? sp : n)
    .replace(/[\s:,.;—|-]+$/, "")
    .split(" ");
  while (words.length > 2 && STOP.has((words[words.length - 1] ?? "").toLowerCase())) words.pop();
  return `${words.join(" ")}…`;
}

/** Search snippets mark matches as [term]; split into plain/highlight runs. */
export function snippetParts(snippet: string): { text: string; hit: boolean }[] {
  const out: { text: string; hit: boolean }[] = [];
  const re = /\[([^\]]+)\]/g;
  let last = 0;
  for (let m = re.exec(snippet); m; m = re.exec(snippet)) {
    if (m.index > last) out.push({ text: snippet.slice(last, m.index), hit: false });
    out.push({ text: m[1] ?? "", hit: true });
    last = m.index + m[0].length;
  }
  if (last < snippet.length) out.push({ text: snippet.slice(last), hit: false });
  return out;
}

/** Where a note came from, in a word: "Instagram", "github.com", "Note". */
export function sourceOf(i: { platform?: string | null; host?: string | null; type?: string | null; kind: string }): string {
  const s = i.platform || i.host || i.type || i.kind || "";
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "";
}

export const hostOf = (url: string | null | undefined) => {
  if (!url) return null;
  try {
    return new URL(url).host.replace(/^www\./, "");
  } catch {
    return null;
  }
};

/** Human wording for the stored error of a failed / waiting item. Never pipeline vocabulary. */
export function explainError(status: string, error: string | null | undefined): { title: string; detail: string; canPaste: boolean } {
  const e = error ?? "";
  if (/no (transcription|ocr|captions? and no transcri\w+) backend|no ocr/i.test(e)) {
    // Backend limit (documented by POST /api/inbox/:id/clarify): pasted text cannot replace a missing transcriber/OCR.
    return {
      title: "Pith has no way to read this yet",
      detail: `${e}. It needs transcription or OCR set up before it can be read.`,
      canPaste: false,
    };
  }
  if (/cannot fix this/i.test(e)) {
    // The backend says so itself: a missing transcriber/OCR or a size limit is not solved by pasting text.
    return { title: "Pasting text will not help", detail: e.replace(/\s*\((pasted|adding) text cannot fix this\)/i, ""), canPaste: false };
  }
  if (status === "needs_clarification") {
    return { title: "Needs a little help", detail: e || "Pith could not read this by itself.", canPaste: true };
  }
  if (/403|401|paywall|login|forbidden|blocked/i.test(e)) return { title: "The page is blocked", detail: e, canPaste: true };
  if (/refused|URLError|timed out|timeout|resolve|unreachable|connect/i.test(e))
    return { title: "Could not reach it", detail: e, canPaste: true };
  if (/too large|limit/i.test(e)) return { title: "Over the size limit", detail: e, canPaste: false };
  return { title: "Could not be read", detail: e || "No reason was recorded.", canPaste: true };
}

/** The public caption the backend found behind a login wall ("… Caption found: <text>"), to start a paste from. */
export function captionOf(error: string | null | undefined): string {
  return /\bCaption found: ([\s\S]+)$/.exec(error ?? "")?.[1]?.trim() ?? "";
}

/** True when the error is a login wall, where a browser session (cookies) is the lasting fix. */
export function needsLogin(error: string | null | undefined): boolean {
  return /\blog ?in\b|sign in|cookies/i.test(error ?? "");
}

export const COOKIE_HELP =
  "https://github.com/shaaanya/pith/blob/main/docs/configuration.md#instagram-threads-and-tiktok-login-walled-links";
