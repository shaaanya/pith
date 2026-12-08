import { Link } from "react-router";
import { cleanTitle } from "@/lib/format";
import type { Excerpt } from "@/lib/schemas";
import { safeHref } from "@/lib/utils";

const TRAIL = [
  { label: "Home", to: "/" },
  { label: "Ask", to: "/search?mode=ask" },
];

const ORIGINS: Record<string, string> = {
  asr: "In the transcript",
  author_caption: "In the author's caption",
  ocr: "In text read from the image",
  vision_description: "From an AI description of the image or frame",
  user: "Your own note",
};

/** Where a passage came from, or null when the server did not say. An AI description is never worded as a quote. */
export function originLine(e: Pick<Excerpt, "origin" | "origin_label">): string | null {
  if (e.origin === "vision_description") return e.origin_label ? `From ${e.origin_label}` : ORIGINS.vision_description!;
  if (e.origin_label) return `In ${e.origin_label}`;
  return (e.origin && ORIGINS[e.origin]) || null;
}

/** Move keyboard focus to passage `n`, not only the scroll position. */
export function jumpToSource(n: number) {
  const el = document.getElementById(`excerpt-${n}`);
  if (!el) return;
  el.focus({ preventScroll: true });
  el.scrollIntoView({ block: "center", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

/** The numbered passages, quote-styled, each with its full text behind "show source". Not a claim: the heading says whose words these are. */
export function Sources({ passages, cited, heading }: { passages: Excerpt[]; cited: number[]; heading: string }) {
  if (passages.length === 0) return null;
  const used = new Set(cited);
  return (
    <section style={{ marginTop: 32 }}>
      <h2 className="lab">{heading}</h2>
      <ol className="rows" style={{ marginTop: 4 }} aria-label="Sources">
        {passages.map((e) => {
          const link = safeHref(e.deep_link ?? e.url);
          const target = e.note_id ?? e.item_id;
          const title = cleanTitle(e.title, e.text);
          const meta = [e.locator && !e.locator.startsWith("char=") ? e.locator : "", used.has(e.n) ? "cited" : ""].filter(Boolean);
          const origin = originLine(e);
          return (
            <li key={e.n} id={`excerpt-${e.n}`} tabIndex={-1} className="row flat scroll-mt-28">
              <span className="cite" style={{ marginTop: 4 }}>
                {e.n}
              </span>
              <div className="min-w-0 flex-1">
                <h3>
                  {target ? (
                    <Link to={`/note/${target}`} state={{ trail: TRAIL }}>
                      {title}
                    </Link>
                  ) : (
                    title
                  )}
                </h3>
                <blockquote className="snip quote">{e.text}</blockquote>
                {meta.length > 0 && <div className="m">{meta.join(" · ")}</div>}
                <div className="srcrow">
                  <details className="open:basis-full">
                    <summary className="link" aria-label={`Show source of passage ${e.n}`}>
                      show source
                    </summary>
                    <blockquote className="quote full">{e.text}</blockquote>
                    {origin && <p className="note">{origin}</p>}
                  </details>
                  {target && (
                    <Link to={`/note/${target}`} state={{ trail: TRAIL }} className="link" aria-label={`Open note for passage ${e.n}`}>
                      Open note
                    </Link>
                  )}
                  {link && (
                    <a
                      href={link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="link"
                      aria-label={`Open passage ${e.n} at its source`}
                    >
                      Open at source
                    </a>
                  )}
                </div>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
