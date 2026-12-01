import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Crumbs } from "@/components/page";
import { AnswerCard, Sources } from "@/features/answer";
import { EmptyState, ErrorState, Select, Skeleton, Spinner } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { cleanTitle, hostOf, snippetParts } from "@/lib/format";
import { read, write } from "@/lib/local";
import { useAsk, useSearch, useTopics } from "@/lib/queries";
import type { SearchHit } from "@/lib/schemas";
import { cn, safeHref } from "@/lib/utils";

/** A hit that contains the query's words is a match; one found only by meaning is a guess. */
const isStrong = (h: SearchHit) => h.matched_by.includes("keyword");

/** One row per note (best hit first), remembering how many more passages of it matched. */
function perNote(hits: SearchHit[]): Array<{ hit: SearchHit; more: number }> {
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

const RECENT = "pith.recent";
const loadRecent = (): string[] => {
  try {
    const v: unknown = JSON.parse(read(RECENT) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string").slice(0, 6) : [];
  } catch {
    return [];
  }
};

const HOME = [{ label: "Home", to: "/" }];

/** Search and Ask, from mock B: two plain-text modes over one finder. Search shows passages as you type; Ask writes a cited answer. */
export function Search() {
  const [params, setParams] = useSearchParams();
  const urlQ = params.get("q") ?? "";
  const kind = params.get("kind") ?? "";
  const topic = params.get("topic") ?? "";
  const mode = params.get("mode") === "ask" ? "ask" : "search";
  const [text, setText] = useState(urlQ);
  const [recent, setRecent] = useState(loadRecent);
  const input = useRef<HTMLInputElement>(null);
  const topics = useTopics();
  const ask = useAsk();

  useEffect(() => {
    if (params.get("focus")) input.current?.focus();
  }, [params]);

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
  useEffect(() => setText(urlQ), [urlQ]);

  const q = urlQ.trim();
  const res = useSearch(mode === "search" ? q : "", { kind: kind || undefined, topic: topic || undefined });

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
  const doAsk = () => {
    if (!text.trim() || ask.isPending) return;
    remember(text.trim());
    ask.mutate(text.trim());
    if (mode !== "ask") setParam("mode", "ask");
  };
  const switchTo = (next: "search" | "ask") => setParam("mode", next === "ask" ? "ask" : "");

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

      <form
        role="search"
        className="find"
        style={{ marginBottom: 20 }}
        onSubmit={(e) => {
          e.preventDefault();
          if (mode === "ask") doAsk();
          else if (text.trim()) remember(text.trim());
        }}
      >
        <svg
          width="20"
          height="20"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          aria-hidden
        >
          <circle cx="11" cy="11" r="6" />
          <path d="M20 20l-4.5-4.5" />
        </svg>
        <input
          ref={input}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
              e.preventDefault();
              doAsk();
            }
          }}
          type="search"
          enterKeyHint={mode === "ask" ? "send" : "search"}
          autoComplete="off"
          aria-label={mode === "ask" ? "Ask your saves" : "Search your saves"}
          placeholder={mode === "ask" ? "Ask a question about what you saved" : "Search a word, a tool, a number"}
        />
        <kbd aria-hidden>/</kbd>
      </form>

      {mode === "ask" ? (
        <section aria-label="Answer">
          <div className="acts" style={{ marginTop: 0, marginBottom: 24 }}>
            <button type="button" className="btn" onClick={doAsk} disabled={!text.trim() || ask.isPending}>
              {ask.isPending ? "Reading your notes…" : "Ask"}
            </button>
            {ask.isPending && (
              <button type="button" className="btn ghost" onClick={ask.stop}>
                Stop
              </button>
            )}
          </div>
          {ask.isPending && !ask.retrieved && (
            <div role="status">
              <Spinner label="Reading your notes" />
              <p className="note">Reading your notes and writing an answer. A local model can take a minute.</p>
            </div>
          )}
          {ask.isPending && ask.retrieved && (
            <>
              <Sources a={ask.retrieved} />
              <div role="status" className="mt-4 flex items-center gap-2">
                <Spinner label="Writing an answer" />
                <p className="note">Writing an answer… A local model can take a minute.</p>
              </div>
            </>
          )}
          {ask.isError && <ErrorState error={ask.error instanceof ApiError ? ask.error : new Error("Could not answer.")} retry={doAsk} />}
          {ask.data && !ask.isPending && <AnswerCard a={ask.data} />}
          {!ask.data && !ask.isPending && !ask.isError && (
            <p className="note">
              Answers use only what you saved and added. Each one cites its sources. If Pith can&apos;t find it there, it says so.
            </p>
          )}
        </section>
      ) : (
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
      )}
    </div>
  );
}

function Idle({ recent, pick }: { recent: string[]; pick: (v: string) => void }) {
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

function Results({ rows, fetching, skeleton }: { rows?: Array<{ hit: SearchHit; more: number }>; fetching?: boolean; skeleton?: boolean }) {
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
