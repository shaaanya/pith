import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { Ask } from "@/features/ask";
import { FindForm } from "@/features/find-form";
import { HOME, Idle, isStrong, perNote, Results } from "@/features/search-results";
import { Crumbs } from "@/components/page";
import { EmptyState, ErrorState, Select } from "@/components/ui";
import { read, remove, write } from "@/lib/local";
import { useSearch, useTopics } from "@/lib/queries";

const RECENT = "pith.recent.v2";
// Older versions also saved Ask questions here, indistinguishable from searches: drop that list once.
remove("pith.recent");
const loadRecent = (): string[] => {
  try {
    const v: unknown = JSON.parse(read(RECENT) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string").slice(0, 6) : [];
  } catch {
    return [];
  }
};

/**
 * Search and Ask, from mock B: two plain-text modes over one finder. Search shows passages as you type and keeps
 * its query in the address; Ask keeps the question in the page only, so switching modes carries the text but not the URL.
 */
export function Search() {
  const [params, setParams] = useSearchParams();
  const mode = params.get("mode") === "ask" ? "ask" : "search";
  const [text, setText] = useState(params.get("q") ?? "");
  const switchTo = (next: "search" | "ask") =>
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        if (next === "ask") {
          n.set("mode", "ask");
          n.delete("q");
        } else {
          n.delete("mode");
          if (text.trim()) n.set("q", text);
        }
        return n;
      },
      { replace: true },
    );

  return (
    <div className="enter">
      <Crumbs trail={HOME} title={mode === "ask" ? "Ask" : "Search"} />
      <div className="seg" role="group" aria-label="Mode">
        <button type="button" aria-pressed={mode === "search"} onClick={() => switchTo("search")}>
          Search
        </button>
        <button type="button" aria-pressed={mode === "ask"} onClick={() => switchTo("ask")}>
          Ask
        </button>
      </div>
      {mode === "ask" ? (
        <Ask text={text} setText={setText} params={params} setParams={setParams} />
      ) : (
        <SearchMode text={text} setText={setText} params={params} setParams={setParams} />
      )}
    </div>
  );
}

function SearchMode({
  text,
  setText,
  params,
  setParams,
}: {
  text: string;
  setText: (v: string) => void;
  params: URLSearchParams;
  setParams: ReturnType<typeof useSearchParams>[1];
}) {
  const urlQ = params.get("q") ?? "";
  const kind = params.get("kind") ?? "";
  const topic = params.get("topic") ?? "";
  const [recent, setRecent] = useState(loadRecent);
  const topics = useTopics();

  // Debounce typing into the URL (the URL is the source of truth, so searches are shareable and back-able).
  useEffect(() => {
    if (text === urlQ) return;
    const t = window.setTimeout(() => {
      setParams(
        (p) => {
          const n = new URLSearchParams(p);
          if (text.trim()) n.set("q", text);
          else n.delete("q");
          n.delete("focus");
          return n;
        },
        { replace: true },
      );
    }, 250);
    return () => window.clearTimeout(t);
  }, [text, urlQ, setParams]);
  useEffect(() => setText(urlQ), [urlQ, setText]);

  const q = urlQ.trim();
  const res = useSearch(q, { kind: kind || undefined, topic: topic || undefined });

  const remember = (v: string) => {
    const next = [v, ...recent.filter((x) => x !== v)].slice(0, 6);
    setRecent(next);
    write(RECENT, JSON.stringify(next));
  };
  const setParam = (k: string, v: string) =>
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        if (v) n.set(k, v);
        else n.delete(k);
        return n;
      },
      { replace: true },
    );

  return (
    <>
      <FindForm
        mode="search"
        value={text}
        onChange={setText}
        onSubmit={() => text.trim() && remember(text.trim())}
        focusNow={!!params.get("focus")}
      />
      <>
        {(kind || topic || q.length > 1) && (
          <details open={!!(kind || topic)}>
            <summary className="link">Filters{kind || topic ? " · on" : ""}</summary>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Select
                aria-label="Search in"
                value={kind}
                onChange={(e) => setParam("kind", e.target.value)}
                className="h-11 w-auto text-[14px]"
              >
                <option value="">Notes and source passages</option>
                <option value="note">Notes only</option>
                <option value="segment">Source passages only</option>
              </Select>
              <Select
                aria-label="Topic"
                value={topic}
                onChange={(e) => setParam("topic", e.target.value)}
                className="h-11 w-auto max-w-48 text-[14px]"
              >
                <option value="">Any topic</option>
                {topics.data?.map((t) => (
                  <option key={t.name} value={t.name}>
                    {t.name} ({t.n})
                  </option>
                ))}
              </Select>
            </div>
          </details>
        )}
        <section aria-label="Search results">
          {q.length <= 1 && <Idle recent={recent} pick={(v) => setText(v)} />}
          {q.length > 1 && res.isPending && <Results skeleton />}
          {res.isError && <ErrorState error={res.error} retry={() => void res.refetch()} />}
          {res.data && (
            <>
              {res.data.warnings.map((w) => (
                <p key={w} className="note">
                  {w}
                </p>
              ))}
              {(() => {
                const all = res.data.hits;
                const strong = all.filter(isStrong);
                const weak = all.filter((h) => !strong.includes(h));
                const rows = perNote(strong);
                return (
                  <>
                    {strong.length === 0 ? (
                      <EmptyState title={`Nothing matches “${q}” closely`}>
                        Try fewer or different words{kind || topic ? ", or remove a filter" : ""}. A single mention inside a long video or
                        PDF is searched too.
                        {res.data.mode === "fts" && " Matching is by keyword here, so a related word will not match."}
                      </EmptyState>
                    ) : (
                      <>
                        <h2 className="lab">
                          {rows.length} result{rows.length === 1 ? "" : "s"}
                          {res.data.mode !== "hybrid" && " · keyword match only"}
                        </h2>
                        <Results rows={rows} fetching={res.isFetching} />
                      </>
                    )}
                    {weak.length > 0 && (
                      <details>
                        <summary className="link">
                          {strong.length === 0 ? "Show" : "Also show"} {weak.length} loosely related
                        </summary>
                        <p className="note">These share a topic with your words but do not contain them.</p>
                        <Results rows={perNote(weak)} fetching={res.isFetching} />
                      </details>
                    )}
                  </>
                );
              })()}
            </>
          )}
        </section>
      </>
    </>
  );
}
