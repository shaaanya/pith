import { AlertTriangle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { Confirm } from "@/components/overlay";
import { Crumbs, type Crumb } from "@/components/page";
import { useToast } from "@/components/toast";
import { RemindMe } from "@/components/remind";
import { DoneToggle, MoveMenu } from "@/components/shelf-bits";
import { Stills } from "@/features/stills";
import { UnitSource } from "@/features/unit-source";
import { Button, Checkbox, EmptyState, ErrorState, Input, Label, Skeleton, Textarea } from "@/components/ui";
import { ApiError, blobUrl } from "@/lib/api";
import { cleanTitle, fullDate, hostOf, sourceOf, takeawayOf, when } from "@/lib/format";
import { useHotkeys } from "@/lib/hotkeys";
import { remindLine } from "@/lib/remind";
import { asMarkdown, Markdown } from "@/lib/markdown";
import { useShelfData } from "@/lib/shelf-data";
import { mind, shelfById, type Placed } from "@/lib/shelves";
import { useDeleteItem, useInboxDetail, useItem, useReprocess, useUpdateItem } from "@/lib/queries";
import type { Entry, ItemDetail, LibraryItem, NoteUnit } from "@/lib/schemas";
import { cn, safeHref } from "@/lib/utils";

/** Same rule the backend uses for cited excerpts: YouTube time, PDF page, else the plain URL. */
export function deepLink(platform: string | null | undefined, url: string | null | undefined, locator: string | null | undefined) {
  const base = safeHref(url);
  if (!base) return undefined;
  const t = /^t=(\d+(?:\.\d+)?)/.exec(locator ?? "");
  if (t && platform === "youtube") return `${base}${base.includes("?") ? "&" : "?"}t=${Math.floor(Number(t[1]))}s`;
  const p = /^page=(\d+)/.exec(locator ?? "");
  if (p) return `${base}#page=${p[1]}`;
  return base;
}

export const niceLocator = (l: string) => {
  const ai = l.split(";").includes("vision") ? "AI reading, not checked" : "";
  const t = /^t=(\d+(?:\.\d+)?)/.exec(l);
  const p = /^page=(\d+)/.exec(l);
  const where = t
    ? `${Math.floor(Math.floor(Number(t[1])) / 60)}:${String(Math.floor(Number(t[1])) % 60).padStart(2, "0")}`
    : p
      ? `p. ${p[1]}`
      : "";
  if (ai) return where ? `${where} · ${ai}` : ai;
  if (where) return where;
  if (l === "ocr") return "text in the picture";
  return l.startsWith("char=") ? "passage" : l;
};

const Edit = z.object({
  title: z.string().trim().min(1, "A note needs a title.").max(500, "Keep the title under 500 characters."),
  body: z.string().trim().min(1, "A note needs some content."),
});

const HOME_LIBRARY: Crumb[] = [
  { label: "Home", to: "/" },
  { label: "Library", to: "/library" },
];

/** A note, from mock B: a quiet trail of where you came from, the title, what it is, then the text. */
export function Reader() {
  const { id = "" } = useParams();
  const nav = useNavigate();
  const state = useLocation().state as { trail?: unknown } | null;
  const given = Array.isArray(state?.trail)
    ? (state.trail as Crumb[]).filter((c) => typeof c?.label === "string" && typeof c?.to === "string")
    : [];
  return (
    <ReaderContent
      key={id}
      id={id}
      trail={given.length ? given : HOME_LIBRARY}
      onBack={() => (history.length > 1 ? nav(-1) : nav("/library"))}
    />
  );
}

function ReaderContent({ id, trail, onBack }: { id: string; trail: Crumb[]; onBack: () => void }) {
  const q = useItem(id);
  const nav = useNavigate();
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const del = useDeleteItem();
  const re = useReprocess();

  useEffect(() => {
    if (id) mind.opened(id);
  }, [id]);
  const d = q.data;
  const copy = async () => {
    if (!d) return;
    try {
      await navigator.clipboard.writeText(asMarkdown(cleanTitle(d.title), d.body));
      toast("Copied as Markdown.");
    } catch {
      toast("Copying is blocked by the browser.", { bad: true });
    }
  };
  useHotkeys(
    {
      e: () => d && setEditing(true),
      c: () => void copy(),
      // A dialog that took this Escape (Radix marks it handled) must not also send you back.
      Escape: (e) =>
        editing ? setEditing(false) : e.defaultPrevented || document.querySelector('[role="dialog"], dialog[open]') ? undefined : onBack(),
    },
    !!d,
  );
  useEffect(() => {
    document.title = d ? `${cleanTitle(d.title)} · Pith` : "Pith";
  }, [d]);

  if (q.isPending) return <ReaderSkeleton />;
  if (q.isError) {
    const gone = q.error instanceof ApiError && q.error.status === 404;
    return gone ? (
      <EmptyState title="This note is gone" action={<Button onClick={() => nav("/library")}>Back to the library</Button>}>
        It was deleted, or the link is wrong.
      </EmptyState>
    ) : (
      <ErrorState error={q.error} retry={() => void q.refetch()} />
    );
  }
  const item = q.data;

  return (
    <article className="read enter">
      <Crumbs trail={trail} small />
      {editing ? <Editor key={item.id} item={item} done={() => setEditing(false)} /> : <NoteBody key={item.id} item={item} />}
      {!editing && (
        <>
          <Stills item={item} />
          <Aside item={item} trail={[...trail, { label: cleanTitle(item.title), to: `/note/${item.id}` }]} />
          <div className="qa" role="toolbar" aria-label="Note actions">
            <button type="button" onClick={() => void copy()}>
              Copy as Markdown
            </button>
            <Link to={`/search?mode=ask&ids=${encodeURIComponent(item.id)}&focus=1`}>Ask about this note</Link>
            <button type="button" onClick={() => setEditing(true)}>
              Edit
            </button>
            <RemindMe at={item.state.remind_at} onSet={(at) => mind.remind(item.id, at)} />
            <button
              type="button"
              disabled={re.isPending}
              onClick={() =>
                re.mutate(item.id, {
                  onSuccess: () => toast("Reading it again. Your edits are kept."),
                  onError: (e) => toast(e instanceof ApiError ? e.message : "Could not queue that.", { bad: true }),
                })
              }
            >
              Read again
            </button>
            <button type="button" onClick={() => setConfirm(true)}>
              Delete
            </button>
          </div>
        </>
      )}
      <Confirm
        open={confirm}
        onOpenChange={setConfirm}
        title="Delete this note?"
        body="It disappears from the library and search. The original file is kept."
        confirmLabel="Delete"
        busy={del.isPending}
        onConfirm={() =>
          del.mutate(item.id, {
            onSuccess: () => (toast("Note deleted."), nav("/library", { replace: true })),
            onError: () => toast("Could not delete.", { bad: true }),
          })
        }
      />
    </article>
  );
}

function ReaderSkeleton() {
  return (
    <div aria-busy className="max-w-[68ch] space-y-3">
      <Skeleton className="h-8 w-3/4" />
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="mt-6 h-20 w-full" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-11/12" />
      <Skeleton className="h-4 w-4/5" />
    </div>
  );
}

function Editor({ item, done }: { item: ItemDetail; done: () => void }) {
  const upd = useUpdateItem(item.id);
  const toast = useToast();
  const notify = (message: string, bad = false) => toast(message, { bad });
  const form = useForm<z.infer<typeof Edit>>({ resolver: zodResolver(Edit), defaultValues: { title: item.title, body: item.body } });
  const save = form.handleSubmit((v) =>
    upd.mutate(v, {
      onSuccess: () => (notify("Saved."), done()),
      onError: (e) => notify(e instanceof ApiError ? e.message : "Could not save.", true),
    }),
  );
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- Cmd/Ctrl+Enter shortcut; focus is always in a field inside
    <form
      onSubmit={save}
      className="max-w-[68ch] space-y-3"
      onKeyDown={(e) => {
        if ((e.metaKey || e.ctrlKey) && e.key === "Enter") void save();
      }}
    >
      <div>
        <Label htmlFor="ed-title">Title</Label>
        <Input id="ed-title" className="h-10 text-[16px] font-semibold" {...form.register("title")} />
        {form.formState.errors.title && <p className="mt-1 text-[13px] text-bad">{form.formState.errors.title.message}</p>}
      </div>
      <div>
        <Label htmlFor="ed-body" hint="Markdown">
          Content
        </Label>
        <Textarea id="ed-body" rows={20} className="font-mono text-[13.5px]" {...form.register("body")} />
        {form.formState.errors.body && <p className="mt-1 text-[13px] text-bad">{form.formState.errors.body.message}</p>}
      </div>
      <p className="text-[13px] text-mut">
        Your edits are kept if Pith reads this note again. The structured view is replaced by your text.
      </p>
      <div className="flex gap-2">
        <Button variant="primary" type="submit" loading={upd.isPending}>
          Save changes
        </Button>
        <Button onClick={done}>Cancel</Button>
        <span className="ml-auto self-center text-[12.5px] text-mut">⌘↵ to save · Esc to cancel</span>
      </div>
    </form>
  );
}

const UNIT_ORDER = ["step", "fact", "claim", "warning", "resource"] as const;
const UNIT_TITLE: Record<string, string> = {
  step: "Steps",
  fact: "Facts",
  claim: "Claims",
  warning: "Watch out",
  resource: "Resources",
  other: "More",
};

function NoteBody({ item }: { item: ItemDetail }) {
  const noteIntent = item.note?.intent;
  const inboxId = noteIntent?.text ? null : (item.inbox[0]?.inbox_id ?? null);
  const saved = useInboxDetail(inboxId);
  const typedReason = saved.data?.user_context?.trim();
  const intent = noteIntent?.text ? noteIntent : typedReason ? { state: "explicit", text: typedReason } : null;
  const units = item.note?.units ?? [];
  const structured = units.length > 0 && !item.user_edited;
  const [mode, setMode] = useState<"structured" | "markdown">(structured ? "structured" : "markdown");
  const low = item.confidence != null && item.confidence < 0.5;
  const sourceUrl = item.source?.url;
  const meta = [
    item.source?.platform && item.source.platform !== "unknown" ? item.source.platform : null,
    hostOf(sourceUrl),
    item.read_as ?? item.source?.content_type,
  ].filter(Boolean);
  const own = item.source?.content_type === "note" && !sourceUrl;
  const title = cleanTitle(item.title, item.source?.title ?? hostOf(sourceUrl));
  const takeaway = takeawayOf(item.note?.takeaway, title);
  const bits = [
    ...meta,
    `Saved ${when(item.created_at)}`,
    item.user_edited ? "Edited by you" : "",
    item.provenance === "inferred" ? (own ? "Your own words" : "Written by Pith") : "",
    low ? "Low confidence" : "",
    item.flagged ? "Flagged" : "",
  ].filter(Boolean);

  return (
    <div>
      <h1>{title}</h1>
      {takeaway && (
        <p data-testid="takeaway" className="mt-3 text-[17px] text-soft">
          {takeaway}
        </p>
      )}
      <div className="m" title={fullDate(item.created_at)}>
        {bits.join(" · ")}
      </div>

      <Facts detail={item} intent={intent} />

      {units.length > 0 && !item.user_edited && (
        <div role="group" aria-label="Note view" className="seg" style={{ marginTop: 24, marginBottom: 0 }}>
          {(["structured", "markdown"] as const).map((m) => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => setMode(m)}>
              {m === "structured" ? "With sources" : "Markdown"}
            </button>
          ))}
        </div>
      )}

      <div className="mt-5">
        {mode === "structured" && structured ? (
          <Units units={units} platform={item.source?.platform} url={sourceUrl} entries={item.entries} />
        ) : (
          <Markdown source={item.body} />
        )}
        {mode === "markdown" && !item.body.trim() && <p className="text-mut">This note has no text.</p>}
      </div>
    </div>
  );
}

/** Units are plain text with `code` spans: render the spans as code instead of showing the backticks. */
function Inline({ text }: { text?: string | null }) {
  return (
    <>
      {(text ?? "")
        .split(/(`[^`]+`)/g)
        .map((t, i) =>
          t.startsWith("`") && t.endsWith("`") && t.length > 2 ? <code key={i}>{t.slice(1, -1)}</code> : <span key={i}>{t}</span>,
        )}
    </>
  );
}

const normText = (t: string | null | undefined) => (t ?? "").replace(/\s+/g, " ").trim().toLowerCase();

function Units({ units, platform, url, entries }: { units: NoteUnit[]; platform?: string | null; url?: string | null; entries: Entry[] }) {
  const entryOf = useMemo(() => new Map(entries.map((e) => [normText(e.text), e])), [entries]);
  const groups = useMemo(() => {
    const g = new Map<string, NoteUnit[]>();
    for (const u of units) {
      const k = (UNIT_ORDER as readonly string[]).includes(u.type ?? "") ? (u.type as string) : "other";
      g.set(k, [...(g.get(k) ?? []), u]);
    }
    // Keep the source order when everything is the same kind; otherwise group by kind.
    return [...g.entries()].sort(
      (a, b) => (UNIT_ORDER as readonly string[]).indexOf(a[0]) - (UNIT_ORDER as readonly string[]).indexOf(b[0]),
    );
  }, [units]);

  const loc = (u: NoteUnit) => {
    if (!u.locator) return null;
    const href = deepLink(platform, url, u.locator);
    const label = niceLocator(u.locator);
    return href ? (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="rounded border border-line px-1.5 py-px font-sans text-[11.5px] whitespace-nowrap text-mut hover:border-acc hover:text-acc"
        title="Open the source at this point"
      >
        {label}
      </a>
    ) : (
      <span className="rounded border border-hair px-1.5 py-px font-sans text-[11.5px] whitespace-nowrap text-mut">{label}</span>
    );
  };
  const weak = (u: NoteUnit) => <UnitSource unit={u} />;

  return (
    <div className="prose-pith space-y-7">
      {groups.map(([kind, list]) => (
        <section key={kind} aria-label={UNIT_TITLE[kind]}>
          {groups.length > 1 && <h2 className={cn("!mt-0 mb-2", kind === "warning" && "text-bad")}>{UNIT_TITLE[kind]}</h2>}
          {kind === "resource" ? (
            <ul className="!list-none !pl-0">
              {list.length > 1 && (
                <li className="!mt-0 mb-2 font-sans text-[12.5px] text-mut">
                  {list.filter((u) => entryOf.get(normText(u.text))?.done_at).length} of {list.length} done · each one is tracked on its own
                </li>
              )}
              {list.map((u, i) => {
                const entry = entryOf.get(normText(u.text));
                const done = !!entry?.done_at;
                return (
                  <li key={i} className="flex items-start gap-3 !mt-1.5 rounded-md py-1">
                    <Checkbox
                      className="mt-[7px]"
                      checked={done}
                      disabled={!entry}
                      onCheckedChange={(c) => entry && mind.entry(entry.id, c === true)}
                      aria-label={`${done ? "Mark as to do" : "Mark as done"}: ${u.text}`}
                    />
                    <span className={cn(done && "text-mut line-through decoration-mut/50")}>
                      <Inline text={u.text} />{" "}
                      <span className="ml-1 inline-flex items-center gap-1.5 align-middle">
                        {loc(u)}
                        {weak(u)}
                        {entry && !done && (
                          <RemindMe
                            at={entry.remind_at}
                            what={u.text ?? "this"}
                            onSet={(at) => mind.remindEntry(entry.id, at)}
                            className={cn("font-sans text-[12px] hover:text-acc", entry.remind_at ? "text-soft" : "text-mut")}
                          />
                        )}
                      </span>
                    </span>
                  </li>
                );
              })}
            </ul>
          ) : kind === "step" ? (
            <ol>
              {list.map((u, i) => (
                <li key={i} className="pl-1">
                  <Inline text={u.text} />{" "}
                  <span className="ml-1 inline-flex items-center gap-1.5 align-middle">
                    {loc(u)}
                    {weak(u)}
                  </span>
                </li>
              ))}
            </ol>
          ) : kind === "warning" ? (
            <ul className="!list-none !pl-0 space-y-2">
              {list.map((u, i) => (
                <li key={i} className="flex gap-2.5 rounded-lg border border-bad/30 bg-bad-tint px-3 py-2 !font-serif">
                  <AlertTriangle className="mt-1.5 size-4 shrink-0 text-bad" aria-hidden />
                  <span>
                    <Inline text={u.text} />{" "}
                    <span className="ml-1 inline-flex items-center gap-1.5 align-middle">
                      {loc(u)}
                      {weak(u)}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <ul>
              {list.map((u, i) => (
                <li key={i}>
                  {u.focus && (
                    <span className="mr-1.5 rounded bg-acc-tint px-1 font-sans text-[11px] font-semibold text-acc uppercase">
                      your focus
                    </span>
                  )}
                  <Inline text={u.text} />{" "}
                  <span className="ml-1 inline-flex items-center gap-1.5 align-middle">
                    {loc(u)}
                    {weak(u)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </div>
  );
}

/** Why you saved it and where it lives, as a plain list. Placement is automatic; this is where it is corrected. */
function Facts({ detail, intent }: { detail: ItemDetail; intent: { state?: string | null; text?: string | null } | null }) {
  const data = useShelfData();
  // the note index is capped, so an older note comes from its own detail
  const p: Placed = data.byId.get(detail.id) ?? {
    item: { id: detail.id } as LibraryItem,
    placement: { shelf: detail.shelf, by: detail.placement.by, why: detail.placement.why },
    state: {
      done: detail.state.done_at ?? undefined,
      snooze: detail.state.snooze_until ?? undefined,
      hide: detail.state.hidden || undefined,
    },
  };
  const shelf = shelfById(data.shelves, p.placement.shelf);
  return (
    <dl className="props">
      {intent?.text && (
        <div>
          <dt>{intent.state === "explicit" ? "Why you saved it" : "Probably saved for"}</dt>
          <dd>
            {intent.text}
            {intent.state && intent.state !== "explicit" && (
              <span className="block text-[13px] text-mut">Pith guessed this. You did not write a reason.</span>
            )}
          </dd>
        </div>
      )}
      {detail.state.remind_at && (
        <div>
          <dt>Reminder</dt>
          <dd data-testid="reminder">{remindLine(detail.state.remind_at)}</dd>
        </div>
      )}
      <div>
        <dt>Shelf</dt>
        <dd>
          <span className="flex flex-wrap items-center gap-x-3">
            <span>
              {shelf?.name ?? "Other"}
              {p.placement.why ? <span className="text-mut"> · {p.placement.why}</span> : null}
            </span>
            <span className="ml-auto flex items-center gap-1">
              {shelf?.todo && <DoneToggle placed={p} doneLabel={shelf.doneLabel} />}
              <MoveMenu placed={p} label="Move" />
            </span>
          </span>
        </dd>
      </div>
    </dl>
  );
}

/** The source, how it was read, what it connects to. Little is open by default; the rest is one tap away. */
function Aside({ item, trail }: { item: ItemDetail; trail: Crumb[] }) {
  const src = item.source;
  const href = safeHref(src?.url);
  const isImage = src?.content_type === "image";
  const first = item.inbox[0]?.inbox_id ?? null;
  const [openMentions, setOpenMentions] = useState(false);
  const mentionsInbox = useInboxDetail(openMentions ? first : null);
  const mentionsId = mentionsInbox.data?.items.find((i) => i.kind === "mentions")?.id ?? "";
  const mentions = useItem(mentionsId);
  const note = item.note;
  const own = src?.content_type === "note" && !src?.url;
  const sourceName =
    src?.platform && src.platform !== "unknown" ? sourceOf({ platform: src.platform, kind: "" }) : (hostOf(src?.url) ?? "a note");

  return (
    <aside aria-label="About this note">
      <div className="srcbox">
        <div>
          <b>{own ? "Written by you" : `Saved from ${sourceName}`}</b>
          {[hostOf(src?.url), when(item.inbox[0]?.added_at ?? item.created_at)].filter(Boolean).join(" · ")}
        </div>
        {href && (
          <a className="link" href={href} target="_blank" rel="noopener noreferrer">
            Open original
          </a>
        )}
      </div>
      {src?.blob_sha256 && (
        <div className="note">
          {isImage && <img src={blobUrl(src.blob_sha256)} alt="" className="mb-2 max-h-48 rounded-xl" />}
          <a href={blobUrl(src.blob_sha256)} className="link" download>
            {isImage ? "Download image" : "Download saved file"}
          </a>
        </div>
      )}
      <p className="note">
        {item.provenance === "stated"
          ? "Everything above is stated in the source. Nothing was inferred."
          : own
            ? "These are your own words."
            : "Pith wrote this from the source. Check anything that matters against the original."}
        {item.inbox.length > 1 && ` Saved ${item.inbox.length} times, first ${when(item.inbox[0]?.added_at)}.`}
      </p>

      {item.topics.length > 0 && (
        <div className="tags" role="group" aria-label="Topics">
          {item.topics.map((t) => (
            <Link key={t} to={`/library?by=notes&topic=${encodeURIComponent(t)}`}>
              {t}
            </Link>
          ))}
        </div>
      )}
      {item.entities.length > 0 && (
        <details>
          <summary className="link">Names and tools · {item.entities.length}</summary>
          <div className="tags plain">
            {item.entities.map((t) => (
              <Link key={t} to={`/search?q=${encodeURIComponent(t)}`} title="Find everywhere this appears">
                {t}
              </Link>
            ))}
          </div>
        </details>
      )}

      {item.related.length > 0 && (
        <section>
          <h2 className="lab" style={{ marginTop: 32 }}>
            Related
          </h2>
          <ul className="rows" style={{ marginTop: 0 }}>
            {item.related.map((r) => (
              <li key={r.id} className="row flat">
                <Link to={`/note/${r.id}`} state={{ trail }} className="grow">
                  <h3>{cleanTitle(r.title)}</h3>
                  {r.type === "duplicate" && <div className="m">very similar</div>}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}

      {first && (
        <details onToggle={(e) => setOpenMentions((e.currentTarget as HTMLDetailsElement).open)}>
          <summary className="link">Also mentioned</summary>
          <div className="note">
            {mentionsInbox.isPending || (mentionsId && mentions.isPending) ? (
              <Skeleton className="h-10" />
            ) : mentions.data ? (
              <Markdown source={mentions.data.body} className="prose-pith !text-[14px]" />
            ) : (
              <p className="text-mut">Nothing was mentioned only briefly.</p>
            )}
          </div>
        </details>
      )}

      {item.citations.length > 0 && (
        <details>
          <summary className="link">Source passages · {item.citations.length}</summary>
          <ul className="mt-2 space-y-2.5">
            {item.citations.map((c) => (
              <li key={c.segment_id} className="rounded-xl bg-side p-3">
                {c.locator && <p className="mb-1 font-mono text-[11.5px] text-mut">{niceLocator(c.locator)}</p>}
                <p className="font-serif text-[15px] leading-relaxed">{c.text}</p>
              </li>
            ))}
          </ul>
        </details>
      )}

      <details>
        <summary className="link">How this note was made</summary>
        <dl className="note grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
          <dt className="text-mut">Method</dt>
          <dd>{item.extracted_by === "verbatim" ? "Kept as written (short text)" : (item.extracted_by ?? "unknown")}</dd>
          <dt className="text-mut">Version</dt>
          <dd>
            {note?.version ?? "n/a"} · revision {item.version ?? 1}
          </dd>
          <dt className="text-mut">Updated</dt>
          <dd>{item.updated_at ? fullDate(item.updated_at) : "n/a"}</dd>
        </dl>
        {note && (note.limits.length > 0 || note.gaps.length > 0 || note.repairs.length > 0 || Object.keys(note.dropped).length > 0) && (
          <div className="note space-y-1.5">
            {note.limits.map((l, i) => (
              <p key={`l${i}`}>Limit: {String(l)}</p>
            ))}
            {note.gaps.map((l, i) => (
              <p key={`g${i}`}>Gap: {String(l)}</p>
            ))}
            {note.repairs.length > 0 && <p>{note.repairs.length} term(s) corrected from the description.</p>}
            {Object.entries(note.dropped).map(([k, v]) => (
              <p key={k}>
                Left out {String(v)} unsupported {k}.
              </p>
            ))}
          </div>
        )}
      </details>
    </aside>
  );
}
