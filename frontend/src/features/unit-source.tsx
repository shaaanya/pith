import { Chip } from "@/components/ui";
import type { NoteUnit } from "@/lib/schemas";

/** The quiet per-unit marker: "check this" when support is weak or machine-described, plus a
 *  "show source" disclosure with the cited passage and where it came from. */
export function UnitSource({ unit }: { unit: NoteUnit }) {
  const ev = unit.evidence;
  if (!ev) {
    return unit.support != null && unit.support < 0.7 ? <Chip tone="warn">partly supported</Chip> : null;
  }
  const shown = ev.entries.filter((e) => e.quote && !e.stale);
  return (
    <>
      {ev.state === "check" && <Chip tone="warn">check this</Chip>}
      {ev.state === "yours" && <Chip>yours</Chip>}
      {shown.length > 0 && (
        <details className="inline font-sans text-[12px] text-mut">
          <summary className="inline cursor-pointer hover:text-acc">show source</summary>
          {shown.map((e, i) => (
            <blockquote key={i} className="!my-1 border-l-2 border-hair pl-2 text-soft">
              {e.quote}
              <span className="block text-[11.5px] text-mut">
                {e.origin === "vision_description" ? `From ${e.origin_label}` : `In ${e.origin_label}`}
                {e.locator ? ` · ${e.locator}` : ""}
              </span>
            </blockquote>
          ))}
        </details>
      )}
    </>
  );
}
