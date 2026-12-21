import { Fragment, useCallback } from "react";
import { Link } from "react-router";
import { jumpToSource, Sources } from "@/features/ask-sources";
import type { Answer } from "@/lib/schemas";
import { listChecks, placeChecks } from "@/lib/sentences";

const UNCITED_COUNT = /^\d+ answer sentence\(s\) carry no citation$/;

/** `[1]` and `[1, 2]` as links that move focus to the passage, the rest as plain text. */
function WithCites({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\[\d+(?:, \d+)*\])/g).map((part, i) => {
        if (!/^\[/.test(part)) return <Fragment key={i}>{part}</Fragment>;
        return part
          .slice(1, -1)
          .split(", ")
          .map((n) => (
            <a
              key={`${i}-${n}`}
              href={`#excerpt-${n}`}
              className="cite no-underline hover:underline"
              aria-label={`Source ${n}`}
              onClick={(e) => {
                e.preventDefault();
                jumpToSource(Number(n));
              }}
            >
              {n}
            </a>
          ));
      })}
    </>
  );
}

/** The answer's sentences, each unverified one followed by one muted line. Matched sentences get nothing. */
function AnswerText({ a }: { a: Answer }) {
  const text = a.interpretation ?? "";
  const placed = placeChecks(text, a.verification);
  const blocks = placed ?? [{ text, note: null }];
  const loose = placed ? [] : listChecks(a.verification);
  return (
    <>
      {blocks.map((b, i) => (
        <Fragment key={i}>
          <p className="ans whitespace-pre-line">
            <WithCites text={b.text} />
          </p>
          {b.note && <p className="note chk">
              <WithCites text={b.note} />
            </p>}
        </Fragment>
      ))}
      {loose.map((l) => (
        <p key={l} className="note chk">
          <WithCites text={l} />
        </p>
      ))}
    </>
  );
}

/** What to say when no answer was written, by the server's reason. The server's own message follows as detail. */
function missing(a: Answer): { lead: string; settings: string | null } {
  switch (a.reason) {
    case "remote_blocked":
      return { lead: "No answer was written: models that run in the cloud are turned off.", settings: "Privacy settings" };
    case "model_failed":
      return { lead: "The model could not write an answer.", settings: "Model settings" };
    case "declined":
      return { lead: "The model found no answer in these passages.", settings: null };
    case "ungrounded":
      return { lead: "The model's reply did not cite your notes, so Pith did not use it.", settings: null };
    case "stopped":
      return { lead: "Stopped before an answer was written.", settings: null };
    case "retrieval_failed":
      return { lead: "Pith could not search your notes just now.", settings: null };
    case "no_results":
      return { lead: "Nothing in your notes matched this question.", settings: null };
    default:
      return { lead: a.retrieved.length === 0 ? "Nothing in your notes matched this question." : "No answer was written.", settings: "Model settings" };
  }
}

/**
 * The answer of one question, in one of four calm shapes: written (cited, with check notes), abstained (nothing
 * clearly answers it), retrieval-only (no answer was written) or empty. The passages are always kept.
 * `scopeLine` is where this answer looked, when that was not everything; `onWiden` is given only for a narrow scope.
 */
export function AnswerCard({ a, scopeLine, onWiden }: { a: Answer; scopeLine: string | null; onWiden?: () => void }) {
  // Focus lands on the answer's first line once, when the card appears.
  const head = useCallback((el: HTMLElement | null) => el?.focus(), []);
  const written = !a.abstained && a.mode === "answer" && !!a.interpretation;
  const remote = a.egress.filter((x): x is string => typeof x === "string");
  const warnings = a.warnings.filter((w) => !(a.verification.length > 0 && UNCITED_COUNT.test(w)));
  const gone = missing(a);
  const widen = onWiden && (
    <button type="button" className="link" onClick={onWiden}>
      Widen to everything
    </button>
  );

  return (
    <div>
      {written ? (
        <>
          <h2 ref={head} tabIndex={-1} className="lab outline-offset-4">
            Written by {a.generated_by ?? "a model"} from the passages below.
          </h2>
          {scopeLine && <p className="note">{scopeLine}</p>}
          <AnswerText a={a} />
          <p className="note">Written by a model. Check the sources before relying on it.</p>
          {remote.length > 0 && <p className="note">Sent to {remote.join(", ")}.</p>}
          {a.invalid_citations.length > 0 && (
            <p className="note text-warn">
              The answer pointed to sources that do not exist ({a.invalid_citations.join(", ")}). Ignore those references.
            </p>
          )}
        </>
      ) : a.abstained ? (
        <>
          {scopeLine && <p className="note">{scopeLine}</p>}
          <p ref={head} tabIndex={-1} className="ans outline-offset-4">
            {a.message}
          </p>
          <p className="note">Try different words{widen ? ", or look wider." : "."}</p>
          {widen}
        </>
      ) : (
        <>
          {scopeLine && <p className="note">{scopeLine}</p>}
          <p ref={head} tabIndex={-1} className="ans outline-offset-4">
            {gone.lead}
          </p>
          {a.retrieved.length > 0 && <p className="note">{a.message || "These are the most relevant passages from your notes."}</p>}
          {a.retrieved.length === 0 ? (
            widen
          ) : (
            gone.settings && (
              <Link to="/settings" className="link">
                {gone.settings}
              </Link>
            )
          )}
        </>
      )}
      {warnings.map((w) => (
        <p key={w} className="note text-warn">
          {w}
        </p>
      ))}
      <Sources
        passages={a.retrieved}
        cited={a.abstained ? [] : a.citations}
        heading={a.abstained ? "Closest passages" : "From your saves"}
      />
    </div>
  );
}
