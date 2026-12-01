import { Fragment } from "react";
import { Link } from "react-router";
import { cleanTitle } from "@/lib/format";
import type { Answer } from "@/lib/schemas";
import { safeHref } from "@/lib/utils";

const TRAIL = [
  { label: "Home", to: "/" },
  { label: "Ask", to: "/search?mode=ask" },
];

/** The numbered passages an answer is written from, each linking to its note and the original. */
export function Sources({ a }: { a: Answer }) {
  if (a.retrieved.length === 0) return null;
  const used = new Set(a.citations);
  return (
    <section style={{ marginTop: 32 }}>
      <h2 className="lab">From your saves</h2>
      <ol className="rows" style={{ marginTop: 4 }} aria-label="Sources">
        {a.retrieved.map((e) => {
          const link = safeHref(e.deep_link ?? e.url);
          const target = e.note_id ?? e.item_id;
          const title = cleanTitle(e.title, e.text);
          const meta = [e.locator && !e.locator.startsWith("char=") ? e.locator : "", used.has(e.n) ? "cited" : ""].filter(Boolean);
          return (
            <li key={e.n} id={`excerpt-${e.n}`} className="row flat scroll-mt-28">
              <span className="cite" style={{ marginTop: 4 }}>
                {e.n}
              </span>
              {target ? (
                <Link to={`/note/${target}`} state={{ trail: TRAIL }} className="grow">
                  <h3>{title}</h3>
                  <p className="snip">{e.text}</p>
                  {meta.length > 0 && <div className="m">{meta.join(" · ")}</div>}
                </Link>
              ) : (
                <div className="grow">
                  <h3>{title}</h3>
                  <p className="snip">{e.text}</p>
                </div>
              )}
              {link && (
                <a href={link} target="_blank" rel="noopener noreferrer" className="link relative z-10 shrink-0">
                  Open at source
                </a>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/** A cited answer, or a plain "no answer was written", above the passages it came from. */
export function AnswerCard({ a }: { a: Answer }) {
  const answered = a.mode === "answer" && !!a.interpretation;
  const body = (a.interpretation ?? "").split(/(\[\d+\])/g);
  return (
    <div>
      {answered ? (
        <>
          <p className="ans whitespace-pre-line">
            {body.map((part, i) => {
              const m = /^\[(\d+)\]$/.exec(part);
              return m ? (
                <a key={i} href={`#excerpt-${m[1]}`} className="cite no-underline hover:underline" aria-label={`Source ${m[1]}`}>
                  {m[1]}
                </a>
              ) : (
                <Fragment key={i}>{part}</Fragment>
              );
            })}
          </p>
          <p className="note">
            Written by {a.generated_by ?? "a model"} from the {a.retrieved.length} passages below. Check the sources before relying on it.
          </p>
          {a.invalid_citations.length > 0 && (
            <p className="note text-warn">
              The answer pointed to sources that do not exist ({a.invalid_citations.join(", ")}). Ignore those references.
            </p>
          )}
        </>
      ) : (
        <div>
          <p className="ans">No answer was written.</p>
          <p className="note">
            {a.message || "No model is set up to answer, or it could not. These are the most relevant passages from your notes."}
          </p>
        </div>
      )}
      {a.warnings.map((w) => (
        <p key={w} className="note text-warn">
          {w}
        </p>
      ))}
      <Sources a={a} />
    </div>
  );
}
