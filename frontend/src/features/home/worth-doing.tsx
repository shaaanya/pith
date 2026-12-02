import { plainMd } from "@/lib/format";
import type { ShelfData } from "@/lib/shelf-data";
import type { Placed } from "@/lib/shelves";

/** The part of the lead that is not just the (truncated) title repeated. */
export function leadOf(p: Placed): string {
  const { title, lead } = p.item;
  const stem = plainMd(title ?? "")
    .replace(/[….]+$/, "")
    .trim();
  if (lead && stem.length > 12 && lead.trim().replace(/[….]+$/, "") === stem) return "";
  // Only drop the repeated title when it ends on a word: a title cut mid-word must not start the lead mid-word.
  if (lead && stem.length > 12 && lead.startsWith(stem) && !/\w/.test(lead.charAt(stem.length)))
    return lead.slice(stem.length).replace(/^[\s….,:;·-]+/, "");
  return lead ?? "";
}

/** Drop a preview that only repeats the title being shown. */
export const unlessTitle = (lead: string, title: string) => {
  const n = (x: string) =>
    x
      .trim()
      .replace(/[….]+$/, "")
      .toLowerCase();
  return n(lead) === n(title) || n(title).startsWith(n(lead)) ? "" : lead;
};

/** Notes saved with a stated reason come first (that is what you meant to act on), then newest. */
function rank(a: Placed, b: Placed) {
  const ia = a.item.intent ? 1 : 0;
  const ib = b.item.intent ? 1 : 0;
  return stub(a) - stub(b) || ib - ia || b.item.created_at.localeCompare(a.item.created_at);
}
/** A fragment with no source and no body ("Name of the package") is a message about another save: last in line, never hidden. */
const stub = (p: Placed) => (p.item.url || p.item.host || (p.item.lead ?? "").length >= 40 ? 0 : 1);

/** Open to-do notes by shelf, most relevant first. Shared so Home can avoid repeating what Up next already shows. */
export function groupOpen(data: ShelfData) {
  const now = new Date().toISOString();
  return data.shelves
    .filter((s) => s.todo)
    .map((s) => ({ s, rows: data.open.filter((p) => p.placement.shelf === s.id && !(p.state.snooze && p.state.snooze > now)).sort(rank) }))
    .filter((g) => g.rows.length > 0)
    .sort((a, b) => rank(a.rows[0]!, b.rows[0]!));
}
