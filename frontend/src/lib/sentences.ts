import type { SentenceCheck } from "@/lib/schemas";

/** A stretch of the answer. `note` is the one muted line shown after it, when its last sentence needs a second look. */
export type Block = { text: string; note: string | null };

const SPLIT = /((?<=[.!?])\s+|\n+)/;
const MARK = /\s*\[\d+(?:, \d+)*\]/g;
const UNVERIFIED = "unverified";

/** "check this against [2]" for a cited sentence, "No source is cited for this." for a bare one. */
export function checkNote(cites: number[]): string {
  return cites.length > 0 ? `check this against ${cites.map((n) => `[${n}]`).join(", ")}` : "No source is cited for this.";
}

/** Same wording for a run: "check these against [2]". */
const runNote = (cites: number[], size: number) =>
  size > 1 && cites.length > 0 ? checkNote(cites).replace("this", "these") : checkNote(cites);

/**
 * Cut the answer into blocks and attach each unverified sentence's note after it. Neighbouring sentences with
 * the same issue and the same sources share one note after the last of them. A matched sentence gets nothing.
 * A check that carries its offsets in the answer is matched by where the sentence starts. An older server
 * sends no offsets: sentences are then found by their text, in order. If one cannot be found the result is
 * null and the caller lists the notes instead.
 */
export function placeChecks(text: string, checks: SentenceCheck[]): Block[] | null {
  const parts = text.split(SPLIT);
  const sentences: Array<{ raw: string; check?: SentenceCheck }> = [];
  const byStart = checks.length > 0 && checks.every((c) => typeof c.start === "number");
  let next = 0;
  let placed = 0;
  let pos = 0;
  for (let i = 0; i < parts.length; i += 2) {
    const part = parts[i] ?? "";
    const raw = part + (parts[i + 1] ?? "");
    const at = pos + part.length - part.trimStart().length;
    pos += raw.length;
    const hit = byStart ? checks.find((c) => c.start === at) : checks[next];
    const claim = part.replace(MARK, "").trim();
    if (hit && (byStart || claim === hit.text)) {
      sentences.push({ raw, check: hit });
      next++;
      placed++;
    } else sentences.push({ raw });
  }
  if (placed < checks.length) return null;

  const key = (c?: SentenceCheck) => (c && c.status === UNVERIFIED ? c.cites.join(",") || "-" : null);
  const blocks: Block[] = [];
  let open = "";
  let run = 0;
  sentences.forEach((s, i) => {
    open += s.raw;
    const k = key(s.check);
    const following = key(sentences[i + 1]?.check);
    if (k === null) {
      run = 0;
      return;
    }
    run++;
    if (following === k) return;
    blocks.push({ text: open.trimEnd(), note: runNote(s.check!.cites, run) });
    open = "";
    run = 0;
  });
  if (open.trim()) blocks.push({ text: open.trimEnd(), note: null });
  return blocks;
}

/** Unverified sentences as quoted lead-ins, for when their place in the text cannot be found. */
export function listChecks(checks: SentenceCheck[]): string[] {
  return checks
    .filter((c) => c.status === UNVERIFIED)
    .map((c) => `“${c.text.length > 60 ? `${c.text.slice(0, 57)}…` : c.text}”: ${checkNote(c.cites)}`);
}
