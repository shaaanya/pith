import { useMemo, useState } from "react";
import { Link } from "react-router";
import { useCapture } from "@/app/capture";
import { AttentionCard } from "@/components/attention";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui";
import { clip, cleanTitle, explainError, fullDate, urlLabel, when } from "@/lib/format";
import { useAppState, useInbox, useInboxDetail } from "@/lib/queries";
import type { InboxRow, InboxStatus } from "@/lib/schemas";

const needsYou = (s: InboxStatus) => s === "failed" || s === "needs_clarification";
const isWorking = (s: InboxStatus) => s === "new" || s === "pending" || s === "processing";
const JUST_ADDED = 5;
const NEEDS_PAGE = 20;

const KIND: Record<string, string> = {
  reel: "reel",
  reels: "reel",
  p: "post",
  post: "post",
  status: "post",
  watch: "video",
  video: "video",
};
/** "Instagram reel from Nov 17": what a save is, in the words a person would use. */
function nameOf(row: InboxRow): string {
  try {
    const u = new URL(row.url ?? row.what);
    const host = u.host.replace(/^www\./, "").split(".")[0] ?? "";
    const seg = u.pathname
      .split("/")
      .filter(Boolean)
      .find((x) => KIND[x]);
    const label = host ? host.charAt(0).toUpperCase() + host.slice(1) : "";
    return `${label} ${seg ? KIND[seg] : "link"} from ${when(row.submitted_at)}`.trim();
  } catch {
    return clip(cleanTitle(row.what), 60);
  }
}

/** A captured link reads as "instagram.com · reel/DFAKE_id", not the whole tracking URL. */
const friendlyWhat = (what: string) => urlLabel(what) ?? cleanTitle(what);

/** Inbox answers one question, "what needs me?": stuck saves first, one open at a time, then what is being read and what arrived. */
export function Inbox() {
  const state = useAppState();
  const working = (state.data?.counts.pending ?? 0) + (state.data?.counts.processing ?? 0) + (state.data?.counts.new ?? 0) > 0;
  const inbox = useInbox(working);
  const { open } = useCapture();
  const [openId, setOpenId] = useState<string | null>(null);
  const [limit, setLimit] = useState(NEEDS_PAGE);

  const rows = useMemo(() => (inbox.data ?? []).slice().sort((a, b) => b.submitted_at.localeCompare(a.submitted_at)), [inbox.data]);
  const needs = rows.filter((r) => needsYou(r.status));
  const reading = rows.filter((r) => isWorking(r.status));
  const added = rows.filter((r) => r.status === "processed").slice(0, JUST_ADDED);
  // The first stuck save is open until the person picks another or closes it.
  const openNeed = openId ?? needs[0]?.id ?? "";

  const line = (row: InboxRow, open: boolean, note: string) => (
    <details
      key={row.id}
      className="fold"
      open={open}
      onToggle={(e) => {
        const now = e.currentTarget.open;
        if (now !== open) setOpenId(now ? row.id : "");
      }}
    >
      <summary>
        <span>
          {needsYou(row.status) ? (
            nameOf(row)
          ) : row.title && (row.url || !/\s/.test(row.what)) ? (
            <span className="headline">
              <span>{row.title}</span>
              <span className="from">{friendlyWhat(row.what)}</span>
            </span>
          ) : (
            row.title || friendlyWhat(row.what)
          )}
          <small title={fullDate(row.submitted_at)}>{note}</small>
        </span>
      </summary>
      {open && (
        <div className="fold-body">
          <Detail row={row} />
        </div>
      )}
    </details>
  );

  return (
    <div className="enter">
      <h1 id="page-title" tabIndex={-1} className="page-h">
        Inbox
      </h1>
      {inbox.isPending ? (
        <div aria-busy className="space-y-2">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-16" />
          ))}
        </div>
      ) : inbox.isError ? (
        <ErrorState error={inbox.error} retry={() => void inbox.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          title="The inbox is empty"
          action={
            <button type="button" className="btn" onClick={() => open()}>
              Save something
            </button>
          }
        >
          Anything you save shows up here while it is read.
        </EmptyState>
      ) : (
        <>
          <section aria-labelledby="needs-h">
            <h2 className="lab" id="needs-h">
              Needs you{needs.length > 0 && ` · ${needs.length}`}
            </h2>
            {needs.length === 0 ? (
              <p className="quiet-card">Nothing needs you.</p>
            ) : (
              <div className="sheets">
                {needs.slice(0, limit).map((row) => {
                  const why = explainError(row.status, row.error);
                  return line(row, openNeed === row.id, why.title);
                })}
              </div>
            )}
            {needs.length > limit && (
              <button type="button" className="link" onClick={() => setLimit((l) => l + NEEDS_PAGE)}>
                {needs.length - limit} more
              </button>
            )}
          </section>
          {reading.length > 0 && (
            <section aria-labelledby="reading-h">
              <div className="section-head">
                <h2 className="lab" id="reading-h">
                  Being read
                </h2>
              </div>
              <ul className="sheets">
                {reading.slice(0, NEEDS_PAGE).map((row) => (
                  <li key={row.id} className="reading">
                    <i aria-hidden />
                    <span>{friendlyWhat(row.what)}</span>
                    <small>{row.status === "processing" ? "Reading" : "Waiting"}</small>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {added.length > 0 && (
            <section aria-labelledby="added-h">
              <div className="section-head">
                <h2 className="lab" id="added-h">
                  Just added
                </h2>
                <Link className="link" to="/library?by=notes">
                  All saves →
                </Link>
              </div>
              <div className="sheets">
                {added.map((row) => line(row, openId === row.id, row.preview || when(row.submitted_at)))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function Detail({ row }: { row: InboxRow }) {
  const d = useInboxDetail(row.id);
  const note = d.data?.items.find((i) => i.kind === "note") ?? d.data?.items.find((i) => i.kind === "summary") ?? d.data?.items[0];
  return (
    <div className="space-y-3 pb-4 pl-2">
      {(row.status === "failed" || row.status === "needs_clarification") && <AttentionCard row={row} />}
      {row.status === "processed" && (
        <p>
          {d.isPending ? (
            <Skeleton className="h-8 w-40" />
          ) : note ? (
            <Link to={`/note/${note.id}`} className="btn">
              Open note
            </Link>
          ) : (
            <span className="text-mut">The note was deleted.</span>
          )}
        </p>
      )}
      {row.user_context && (
        <p className="text-[14px]">
          <span className="text-mut">Why you saved it:</span> {row.user_context}
        </p>
      )}
      <div>
        <h3 className="lab">What happened</h3>
        {d.isPending ? (
          <Skeleton className="h-12" />
        ) : d.isError ? (
          <p className="text-[13px] text-bad">Could not load the history.</p>
        ) : d.data.events.length === 0 ? (
          <p className="text-[13px] text-mut">Waiting to be picked up.</p>
        ) : (
          <ol className="space-y-1 border-l border-line pl-3 text-[13px]">
            {d.data.events.map((e, i) => (
              <li key={i} className="text-soft">
                <span className="text-mut tabular-nums">{when(e.at)}</span> ·{" "}
                <span className="font-medium">{e.stage.replaceAll("_", " ")}</span>{" "}
                {e.detail ? <span className="text-mut">· {e.detail}</span> : null}
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}
