import { Fragment } from "react";
import { Link } from "react-router";
import { Skeleton } from "@/components/ui";
import { cleanTitle, hostOf, snippetParts } from "@/lib/format";
import type { SearchHit } from "@/lib/schemas";
import { cn, safeHref } from "@/lib/utils";

export const HOME = [{ label: "Home", to: "/" }];

/** A hit that contains the query's words is a match; one found only by meaning is a guess. */
export const isStrong = (h: SearchHit) => h.matched_by.includes("keyword");

/** One row per note (best hit first), remembering how many more passages of it matched. */
export function perNote(hits: SearchHit[]): Array<{ hit: SearchHit; more: number }> {
  const seen = new Map<string, { hit: SearchHit; more: number }>();
  const out: Array<{ hit: SearchHit; more: number }> = [];
  for (const h of hits) {
    const key = h.note_id ?? h.item_id ?? h.source_id ?? `${h.segment_id}`;
    const row = seen.get(key);
    if (row) row.more++;
    else {
      const fresh = { hit: h, more: 0 };
      seen.set(key, fresh);
      out.push(fresh);
    }
  }
  return out;
}

export function Idle({ recent, pick }: { recent: string[]; pick: (v: string) => void }) {
  return (
    <div>
      {recent.length > 0 && (
        <>
          <h2 className="lab">Recent</h2>
          <div className="tags plain" style={{ marginTop: 0 }}>
            {recent.map((r) => (
              <button key={r} type="button" onClick={() => pick(r)} className="min-h-11 text-[15px] text-soft hover:text-ink">
                {r}
              </button>
            ))}
          </div>
        </>
      )}
      <p className="note">Search finds passages as you type, including a single mention inside a long video, PDF or article.</p>
    </div>
  );
}

export function Results({
  rows,
  fetching,
  skeleton,
}: {
  rows?: Array<{ hit: SearchHit; more: number }>;
  fetching?: boolean;
  skeleton?: boolean;
}) {
  if (skeleton)
    return (
      <div aria-busy className="space-y-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i}>
            <Skeleton className="h-5 w-1/3" />
            <Skeleton className="mt-2 h-4 w-full" />
          </div>
        ))}
      </div>
    );
  return (
    <ul className={cn("rows transition-opacity", fetching && "opacity-70")} style={{ marginTop: 8 }} aria-live="polite">
      {rows?.map(({ hit, more }, i) => (
        <Hit key={`${hit.item_id ?? hit.segment_id}-${i}`} h={hit} more={more} />
      ))}
    </ul>
  );
}

function Hit({ h, more = 0 }: { h: SearchHit; more?: number }) {
  const target = h.note_id ?? h.item_id;
  const src = safeHref(h.source_url);
  const title = cleanTitle(
    h.title,
    snippetParts(h.snippet)
      .map((p) => p.text)
      .join("")
      .slice(0, 80),
  );
  const meta = [
    h.kind === "segment" ? "From the source" : "",
    // Only locators a person can use (page 3, 01:20); internal labels like "description" are noise.
    h.locator && /\d/.test(h.locator) && !h.locator.startsWith("char=") && !h.locator.startsWith("t=") ? h.locator : "",
    hostOf(src) ?? "",
    more > 0 ? `+${more} more in this note` : "",
  ].filter(Boolean);
  const body = (
    <>
      <h3>{title}</h3>
      <p className="snip">
        {snippetParts(h.snippet).map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <Fragment key={i}>{p.text}</Fragment>))}
      </p>
      {meta.length > 0 && <div className="m">{meta.join(" · ")}</div>}
    </>
  );
  return (
    <li className="row flat">
      {target ? (
        <Link to={`/note/${target}`} state={{ trail: [...HOME, { label: "Search", to: "/search" }] }} className="grow">
          {body}
        </Link>
      ) : (
        <div className="grow">{body}</div>
      )}
      {src && (
        <a
          href={src}
          target="_blank"
          rel="noopener noreferrer"
          className="link relative z-10 shrink-0"
          aria-label={`Open the original of ${title}`}
        >
          Original
        </a>
      )}
    </li>
  );
}
