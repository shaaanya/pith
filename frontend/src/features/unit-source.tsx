import type { ReactNode } from "react";
import { Chip } from "@/components/ui";
import type { NoteUnit } from "@/lib/schemas";

/**
 * One line of a note. When there is a cited passage, the whole line opens it (the + at its end);
 * "check this" marks weak or machine-described support. `children` is the link to that point of the original.
 */
export function UnitSource({ unit, head, children }: { unit: NoteUnit; head: ReactNode; children?: ReactNode }) {
  const ev = unit.evidence;
  const shown = ev?.entries.filter((e) => e.quote && !e.stale) ?? [];
  const chips = (
    <>
      {ev?.state === "check" && <small className="check">check this</small>}
      {ev?.state === "yours" && <Chip>yours</Chip>}
      {!ev && unit.support != null && unit.support < 0.7 && <Chip tone="warn">partly supported</Chip>}
    </>
  );
  const line = (
    <p className="unit-line">
      {head} {chips}
    </p>
  );
  if (shown.length === 0)
    return (
      <>
        {line}
        {children}
      </>
    );
  return (
    <>
      <details className="unit-open">
        <summary>
          <span>
            {head} {chips}
          </span>
        </summary>
        {shown.map((e, i) => (
          <blockquote key={i}>
            <mark>{e.quote}</mark>
            <small>
              {e.origin === "vision_description" ? `From ${e.origin_label}` : `In ${e.origin_label}`}
              {e.locator ? ` · ${e.locator}` : ""}
            </small>
          </blockquote>
        ))}
      </details>
      {children}
    </>
  );
}
