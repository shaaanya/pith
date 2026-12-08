/** Where an Ask looks. The URL holds it (never the question), the request body carries it, a sentence names it. */

export type Scope = { shelf: string; group: string; topic: string; kind: string; since: string; ids: string[] };

export const SCOPE_KEYS = ["shelf", "group", "topic", "kind", "since", "ids"] as const;

/** Notes only: Ask reads notes, so a source-passage filter from Search cannot narrow it. */
export const ASK_KINDS = ["note"] as const;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The scope held in the address bar. A leftover value is read as it is, never dropped. */
export function scopeFromParams(p: URLSearchParams): Scope {
  return {
    shelf: p.get("shelf") ?? "",
    group: p.get("group") ?? "",
    topic: p.get("topic") ?? "",
    kind: p.get("kind") ?? "",
    since: p.get("since") ?? "",
    ids: (p.get("ids") ?? "").split(",").filter(Boolean),
  };
}

export const isEverything = (s: Scope) => !s.shelf && !s.group && !s.topic && !s.kind && !s.since && s.ids.length === 0;

/** The `scope` field of the Ask request, or undefined when nothing is narrowed. */
export function scopeBody(s: Scope): Record<string, unknown> | undefined {
  if (isEverything(s)) return undefined;
  return {
    ...(s.shelf && { shelves: [s.shelf] }),
    ...(s.group && { group: s.group }),
    ...(s.topic && { topic: s.topic }),
    ...(s.kind && { kind: s.kind }),
    ...(s.since && { since: s.since }),
    ...(s.ids.length > 0 && { item_ids: s.ids }),
  };
}

/** A copy of `p` with every scope parameter removed (the one way to widen). */
export function withoutScope(p: URLSearchParams): URLSearchParams {
  const n = new URLSearchParams(p);
  SCOPE_KEYS.forEach((k) => n.delete(k));
  return n;
}

/** `2025-11-01` as "1 Nov 2025", or null when it is not a real calendar date. */
export function sinceLabel(iso: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return null;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const real = new Date(Date.UTC(y, mo - 1, d));
  if (real.getUTCFullYear() !== y || real.getUTCMonth() !== mo - 1 || real.getUTCDate() !== d) return null;
  return `${d} ${MONTHS[mo - 1]} ${y}`;
}

/** What the scope names, resolved against what exists. `undefined` means "not loaded yet", null "does not exist". */
export type Names = {
  shelf?: string | null;
  group?: string | null;
  topic?: boolean | null;
  note?: string | null;
};

/** One plain sentence naming where Ask looks, in the order: where, kind, date. */
export function scopeSentence(s: Scope, names: Names = {}): string {
  if (isEverything(s)) return "Looking in: Everything.";
  const parts: string[] = [];
  if (s.ids.length === 1)
    parts.push(names.note === null ? "a note that is not available" : names.note ? `this note, “${names.note}”` : "this note");
  else if (s.ids.length > 1) parts.push(`${s.ids.length} notes you chose`);
  if (s.shelf) parts.push(names.shelf === null ? "a shelf that is not available" : `${names.shelf ?? "that"} shelf`);
  if (s.group) parts.push(names.group === null ? "a group that is not available" : `the group “${names.group ?? "chosen"}”`);
  if (s.topic) parts.push(names.topic === null ? "a topic that is not available" : `the topic ${s.topic}`);
  if (s.kind) parts.push(ASK_KINDS.includes(s.kind as "note") ? "notes only" : "a kind that is not available");
  if (s.since) {
    const when = sinceLabel(s.since);
    parts.push(when ? `since ${when}` : "a date that is not valid");
  }
  return `Looking in: ${parts.join(", ")}.`;
}

/** The first thing wrong with the scope, in plain words, or null. Unloaded names are not a problem yet. */
export function scopeProblem(s: Scope, names: Names): string | null {
  if (s.ids.length === 1 && names.note === null) return "This note is no longer available.";
  if (s.shelf && names.shelf === null) return "That shelf no longer exists.";
  if (s.group && names.group === null) return "That group no longer exists.";
  if (s.topic && names.topic === null) return "That topic no longer exists.";
  if (s.kind && !ASK_KINDS.includes(s.kind as "note")) return "Ask reads notes, so it cannot look at only that kind.";
  if (s.since && !sinceLabel(s.since)) return "That date is not valid.";
  return null;
}
