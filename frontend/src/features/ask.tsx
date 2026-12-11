import { useEffect, useRef, useState } from "react";
import { Link, type SetURLSearchParams } from "react-router";
import { AnswerCard } from "@/features/answer";
import { AskScope } from "@/features/ask-scope";
import { Sources } from "@/features/ask-sources";
import { FindForm } from "@/features/find-form";
import { ErrorState, Spinner } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { askRoute, libraryEmpty } from "@/lib/ask-route";
import { useAppState, useAsk, useCapabilities } from "@/lib/queries";
import { isEverything, scopeBody, scopeFromParams, scopeProblem, scopeSentence, withoutScope } from "@/lib/scope";
import { useScopeData } from "@/lib/scope-data";

type Asked = { key: string; sentence: string; narrowed: boolean };

/**
 * Ask, from mock B: one question, an answer written only from what was saved, with its passages.
 * The question lives in this page's state: it is never written to the address bar or to browser storage.
 * The scope lives in the address bar and is the only thing that survives a reload.
 */
export function Ask({
  text,
  setText,
  params,
  setParams,
}: {
  text: string;
  setText: (v: string) => void;
  params: URLSearchParams;
  setParams: SetURLSearchParams;
}) {
  const scope = scopeFromParams(params);
  const key = JSON.stringify(scope);
  const data = useScopeData(scope);
  const ask = useAsk();
  const state = useAppState();
  // A hosted server does not list its backends, so a missing model there would be a false claim.
  const route = useCapabilities().hosted ? null : askRoute(state.data);
  const empty = libraryEmpty(state.data);
  const [open, setOpen] = useState(false);
  const [asked, setAsked] = useState<Asked | null>(null);
  const [rejected, setRejected] = useState<string | null>(null);
  const narrowed = !isEverything(scope);
  const problem = scopeProblem(scope, data.names) ?? (rejected === key ? "Part of that scope is no longer available." : null);
  // A question never belongs in the address: drop a leftover ?q= from an old link, keeping the text in the box.
  const leftover = params.has("q");
  useEffect(() => {
    if (!leftover) return;
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        n.delete("q");
        return n;
      },
      { replace: true },
    );
  }, [leftover, setParams]);
  const blocked = !text.trim() || ask.isPending || !!problem || data.checking || empty;

  // Two quick changes must both land, so each builds on the last one written, not on this render's snapshot.
  const latest = useRef(params);
  latest.current = params;
  const edit = (fn: (n: URLSearchParams) => void) => {
    const n = new URLSearchParams(latest.current);
    fn(n);
    n.delete("focus");
    n.delete("q");
    latest.current = n;
    setParams(n, { replace: true });
  };
  const change = (k: string, v: string) => edit((n) => (v ? n.set(k, v) : n.delete(k)));
  const widen = () => {
    setRejected(null);
    setOpen(false);
    const n = withoutScope(latest.current);
    latest.current = n;
    setParams(n, { replace: true });
  };
  const run = () => {
    if (blocked) return;
    setAsked({ key, sentence: scopeSentence(scope, data.names), narrowed });
    ask.mutate(
      { q: text.trim(), scope: scopeBody(scope) },
      { onError: (e) => e instanceof ApiError && (e.status === 404 || e.status === 400) && narrowed && setRejected(key) },
    );
  };
  const scopeLine = asked && (asked.narrowed || asked.key !== key) ? asked.sentence : null;
  const partial = ask.retrieved;
  const passages = partial && (
    <Sources passages={partial.retrieved} cited={[]} heading={partial.abstained ? "Closest passages" : "From your saves"} />
  );

  return (
    <>
      <FindForm mode="ask" value={text} onChange={setText} onSubmit={run} onCtrlEnter={run} focusNow={!!params.get("focus")} />
      <AskScope
        scope={scope}
        data={data}
        problem={problem}
        narrowed={narrowed}
        open={open}
        setOpen={setOpen}
        change={change}
        widen={widen}
      />
      {route && !empty && (
        <p className="note" style={{ marginBottom: 16 }}>
          {route.sentence}
        </p>
      )}
      <section aria-label="Answer">
        <div className="acts" style={{ marginTop: 0, marginBottom: 24 }}>
          <button type="button" className="btn" onClick={run} disabled={blocked}>
            {ask.isPending ? "Reading your notes…" : "Ask"}
          </button>
          {ask.isPending && (
            <button type="button" className="btn ghost" onClick={ask.stop}>
              Stop
            </button>
          )}
        </div>
        {ask.isPending && !partial && (
          <div role="status">
            <Spinner label="Reading your notes" />
            <p className="note">Reading your notes and writing an answer. A local model can take a minute.</p>
          </div>
        )}
        {ask.isPending && partial && (
          <>
            {passages}
            {!partial.abstained && (
              <div role="status" className="mt-4 flex items-center gap-2">
                <Spinner label="Writing an answer" />
                <p className="note">Writing an answer… A local model can take a minute.</p>
              </div>
            )}
          </>
        )}
        {ask.isError &&
          !problem &&
          (partial ? (
            <>
              <p className="note" role="status">
                The answer could not be written. These are the passages.
              </p>
              <button type="button" className="link" onClick={run}>
                Try again
              </button>
              {passages}
            </>
          ) : (
            <ErrorState error={ask.error instanceof ApiError ? ask.error : new Error("Could not answer.")} retry={run} />
          ))}
        {ask.stopped && !ask.isPending && !ask.data && (
          <>
            <p className="note" role="status">
              Stopped. Pith may still finish this in the background.
            </p>
            {passages}
          </>
        )}
        {ask.data && !ask.isPending && <AnswerCard a={ask.data} scopeLine={scopeLine} onWiden={narrowed ? widen : undefined} />}
        {empty && (
          <p className="note">
            Nothing is saved yet, so there is nothing to ask about.{" "}
            <Link to="/" className="link">
              Save something first
            </Link>
            {" and come back."}
          </p>
        )}
        {!empty && !ask.data && !ask.isPending && !ask.isError && !ask.stopped && (
          <p className="note">
            Answers use only what you saved and added. Each one cites its sources. If Pith can&apos;t find it there, it says so.
          </p>
        )}
      </section>
    </>
  );
}
