import { useWindowVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useCapture } from "@/app/capture";
import { AttachFile, AttentionCard, LoginHelp, RemoveSave, useRecover } from "@/components/attention";
import { Crumbs } from "@/components/page";
import { useToast } from "@/components/toast";
import { Checkbox, EmptyState, ErrorState, Skeleton } from "@/components/ui";
import { captionOf, cleanTitle, explainError, fullDate, plural, when } from "@/lib/format";
import { isNew } from "@/lib/local";
import { useAppState, useInbox, useInboxDetail, useRetry } from "@/lib/queries";
import type { InboxRow, InboxStatus } from "@/lib/schemas";
import { cn, safeHref } from "@/lib/utils";

const GROUPS = {
  attention: { label: "Needs you", match: (s: InboxStatus) => s === "failed" || s === "needs_clarification" },
  working: { label: "In progress", match: (s: InboxStatus) => s === "new" || s === "pending" || s === "processing" },
  done: { label: "Done", match: (s: InboxStatus) => s === "processed" },
  all: { label: "All", match: (_s: InboxStatus) => true },
} as const;
type Group = keyof typeof GROUPS;

/** One plain word per state: no pipeline vocabulary. */
function statusLabel(s: InboxStatus) {
  switch (s) {
    case "processed":
      return "In library";
    case "failed":
      return "Could not read";
    case "needs_clarification":
      return "Needs you";
    case "processing":
      return "Reading";
    default:
      return "Waiting";
  }
}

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
    return cleanTitle(row.what).slice(0, 60);
  }
}

/** A captured link reads as "instagram.com · reel/DgK_JN9z", not the whole tracking URL. */
function friendlyWhat(what: string): string {
  try {
    const u = new URL(what);
    const path = u.pathname.replace(/\/$/, "").replace(/^\//, "");
    return `${u.host.replace(/^www\./, "")}${path ? ` · ${path.length > 28 ? `${path.slice(0, 28)}…` : path}` : ""}`;
  } catch {
    return cleanTitle(what);
  }
}

/** Needs you, from mock B: one save at a time, plain words, no rush. Everything else is one tap away. */
export function Inbox() {
  const [params, setParams] = useSearchParams();
  const requested = (params.get("show") as Group) in GROUPS ? (params.get("show") as Group) : null;
  const state = useAppState();
  const working = (state.data?.counts.pending ?? 0) + (state.data?.counts.processing ?? 0) + (state.data?.counts.new ?? 0) > 0;
  const inbox = useInbox(working);
  const { open } = useCapture();
  const toast = useToast();
  const retry = useRetry();
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [openId, setOpenId] = useState<string | null>(null);

  const rows = useMemo(() => (inbox.data ?? []).slice().sort((a, b) => b.submitted_at.localeCompare(a.submitted_at)), [inbox.data]);
  const counts = useMemo(() => {
    const c: Record<Group, number> = { all: rows.length, attention: 0, working: 0, done: 0 };
    for (const r of rows) for (const g of ["attention", "working", "done"] as const) if (GROUPS[g].match(r.status)) c[g]++;
    return c;
  }, [rows]);
  // The inbox opens on what needs the person; finished items are the exception to look at, not the default.
  const group: Group = requested ?? (counts.attention > 0 ? "attention" : "all");
  const shown = useMemo(() => rows.filter((r) => GROUPS[group].match(r.status)), [rows, group]);
  const fresh = rows.filter((r) => isNew(r.submitted_at)).length;
  const selectable = (r: InboxRow) => r.status === "failed" || r.status === "needs_clarification";

  const retrySelected = async () => {
    const ids = [...sel];
    const res = await Promise.allSettled(ids.map((id) => retry.mutateAsync(id)));
    const bad = res.filter((r) => r.status === "rejected").length;
    setSel(new Set());
    toast(bad ? `${ids.length - bad} queued again; ${bad} could not be.` : `${plural(ids.length, "item")} queued again.`, { bad: !!bad });
  };
  const pick = (g: Group) => (setParams({ show: g }, { replace: true }), setSel(new Set()));

  return (
    <div className="enter">
      <Crumbs
        trail={[{ label: "Home", to: "/" }]}
        title={group === "attention" ? "Needs you" : "Inbox"}
        sub={
          group === "attention"
            ? undefined
            : inbox.isSuccess
              ? `${plural(rows.length, "item")} captured${fresh ? ` · ${fresh} since you were last here` : ""}. Finished items live in the Library.`
              : "Everything that arrives, as it is read"
        }
      />

      <div className="seg" role="group" aria-label="Show" style={{ marginTop: 16 }}>
        {(Object.keys(GROUPS) as Group[]).map((g) => (
          <button key={g} type="button" aria-pressed={group === g} onClick={() => pick(g)}>
            {GROUPS[g].label} {counts[g] > 0 || g === "all" ? <span className="ml-1.5 text-mut">{counts[g]}</span> : null}
          </button>
        ))}
        <button type="button" onClick={open} style={{ marginLeft: "auto" }}>
          Save something
        </button>
      </div>

      {inbox.isPending ? (
        <div aria-busy className="space-y-2">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-16" />
          ))}
        </div>
      ) : inbox.isError ? (
        <ErrorState error={inbox.error} retry={() => void inbox.refetch()} />
      ) : shown.length === 0 ? (
        <EmptyState
          title={
            group === "attention"
              ? "Nothing needs you"
              : group === "working"
                ? "Nothing is being read"
                : group === "done"
                  ? "Nothing finished yet"
                  : "The inbox is empty"
          }
          action={
            group === "all" ? (
              <button type="button" className="btn" onClick={open}>
                Save something
              </button>
            ) : undefined
          }
        >
          {group === "all"
            ? "Anything you save, from the drop folder, the share endpoint, the CLI or this page, shows up here while it is read."
            : "All clear."}
        </EmptyState>
      ) : group === "attention" ? (
        <Focus rows={shown} />
      ) : (
        <>
          <Feed
            rows={shown}
            sel={sel}
            onSel={(id, on) => setSel((s) => (on ? new Set(s).add(id) : (s.delete(id), new Set(s))))}
            openId={openId}
            setOpenId={setOpenId}
            selectableRow={group === "all" ? selectable : () => false}
          />
          {sel.size > 0 && (
            <div className="acts" style={{ marginTop: 8 }}>
              <button type="button" className="btn" disabled={retry.isPending} onClick={() => void retrySelected()}>
                Try {sel.size} again
              </button>
              <button type="button" className="btn ghost" onClick={() => setSel(new Set())}>
                Clear selection
              </button>
            </div>
          )}
        </>
      )}
      {rows.length >= 200 && <p className="note">Showing the latest 200. Older finished items are in the Library.</p>}
    </div>
  );
}

/** One save that needs you, in a soft card. Skip only moves on; Remove forgets the save once confirmed. */
function Focus({ rows }: { rows: InboxRow[] }) {
  const [index, setIndex] = useState(0);
  const at = Math.min(index, rows.length - 1);
  const row = rows[at]!;
  return (
    <FocusCard
      key={row.id}
      row={row}
      left={rows.length - 1 - at}
      total={rows.length}
      next={() => setIndex((i) => (i + 1 >= rows.length ? 0 : i + 1))}
    />
  );
}

function FocusCard({ row, left, total, next }: { row: InboxRow; left: number; total: number; next: () => void }) {
  const why = explainError(row.status, row.error);
  const rec = useRecover();
  const [text, setText] = useState(() => captionOf(row.error));
  const href = safeHref(row.url);
  return (
    <>
      <div className="focus">
        <div className="lab">Needs you</div>
        <h2 className="ft">{nameOf(row)}</h2>
        <p className="why">
          {why.title}.{why.detail && why.detail !== why.title ? ` ${why.detail}` : ""}
          {why.canPaste && " If you have the caption or transcript, paste it and Pith will file it."}
        </p>
        <LoginHelp error={row.error} className="why" />
        {href ? (
          <a className="url" href={href} target="_blank" rel="noopener noreferrer">
            {row.url}
          </a>
        ) : (
          <p className="url" style={{ textDecoration: "none" }}>
            {cleanTitle(row.what)}
          </p>
        )}
        {why.canPaste && (
          <textarea
            className="pm-textarea"
            aria-label="Paste the caption or transcript"
            placeholder="Paste the caption or transcript here"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        )}
        <div className="acts">
          {why.canPaste && (
            <button
              type="button"
              className="btn"
              disabled={!text.trim() || rec.busy}
              onClick={() => rec.clarify(row.id, text.trim(), () => setText(""))}
            >
              Save it
            </button>
          )}
          <button type="button" className={why.canPaste ? "btn ghost" : "btn"} disabled={rec.busy} onClick={() => rec.retry(row.id)}>
            Try again
          </button>
          <AttachFile id={row.id} className="btn ghost" />
          {total > 1 && (
            <button type="button" className="btn ghost" onClick={next}>
              Skip for now
            </button>
          )}
          <RemoveSave id={row.id} className="btn ghost" />
        </div>
      </div>
      <p className="after" role="status">
        {left > 0 ? `${left} more after this one, no rush` : total > 1 ? "That was the last one" : "Nothing else is waiting"}
      </p>
    </>
  );
}

function Feed({
  rows,
  sel,
  onSel,
  openId,
  setOpenId,
  selectableRow,
}: {
  rows: InboxRow[];
  sel: Set<string>;
  onSel: (id: string, on: boolean) => void;
  openId: string | null;
  setOpenId: (id: string | null) => void;
  selectableRow: (r: InboxRow) => boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const virt = useWindowVirtualizer({
    count: rows.length,
    estimateSize: () => 84,
    overscan: 8,
    scrollMargin: ref.current?.offsetTop ?? 0,
    getItemKey: (i) => rows[i]?.id ?? i,
  });
  useEffect(() => {
    virt.measure();
  }, [openId, virt]);
  return (
    <div ref={ref} role="list" aria-label="Inbox items" style={{ marginTop: 8 }}>
      <div style={{ height: virt.getTotalSize(), position: "relative" }}>
        {virt.getVirtualItems().map((v) => {
          const r = rows[v.index];
          if (!r) return null;
          return (
            <div
              key={v.key}
              data-index={v.index}
              ref={virt.measureElement}
              role="listitem"
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${v.start - virt.options.scrollMargin}px)`,
              }}
            >
              <InboxItem
                row={r}
                open={openId === r.id}
                onToggle={() => setOpenId(openId === r.id ? null : r.id)}
                checked={sel.has(r.id)}
                onCheck={selectableRow(r) ? (on) => onSel(r.id, on) : undefined}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}

function InboxItem({
  row,
  open,
  onToggle,
  checked,
  onCheck,
}: {
  row: InboxRow;
  open: boolean;
  onToggle: () => void;
  checked: boolean;
  onCheck?: (on: boolean) => void;
}) {
  const fresh = isNew(row.submitted_at);
  const needs = row.status === "failed" || row.status === "needs_clarification";
  const e = needs ? explainError(row.status, row.error) : null;
  return (
    <div>
      <div className={cn("row flat", checked && "bg-acc-tint/50")}>
        {onCheck && (
          <div className="relative z-10 pt-1">
            <Checkbox checked={checked} onCheckedChange={(c) => onCheck(c === true)} aria-label={`Select ${row.what}`} />
          </div>
        )}
        <button type="button" onClick={onToggle} aria-expanded={open} className="grow text-left">
          <h3>
            {fresh && (
              <span
                className="mr-2 inline-block size-2 rounded-full bg-acc align-middle"
                role="img"
                aria-label="New since your last visit"
              />
            )}
            {friendlyWhat(row.what)}
          </h3>
          <div className="m" title={fullDate(row.submitted_at)}>
            {[statusLabel(row.status), when(row.submitted_at), row.content_type].filter(Boolean).join(" · ")}
          </div>
          {e ? (
            <div className="m line-clamp-1">{e.detail && e.detail !== e.title ? `${e.title} · ${e.detail}` : e.title}</div>
          ) : row.preview ? (
            <div className="m line-clamp-2">{row.preview}</div>
          ) : row.user_context ? (
            <div className="m line-clamp-1">Why: {row.user_context}</div>
          ) : null}
        </button>
      </div>
      {open && <Detail row={row} />}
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
