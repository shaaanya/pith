import { Check, Dices, Plus, Undo2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router";
import { Crumbs, Door } from "@/components/page";
import { Confirm } from "@/components/overlay";
import { MoveMenu, ShelfIcon, ShelfRow } from "@/components/shelf-bits";
import { Button, EmptyState, Input, Skeleton } from "@/components/ui";
import { cleanTitle, plural, when } from "@/lib/format";
import { isNew } from "@/lib/local";
import { useEntries } from "@/lib/queries";
import { useShelfData } from "@/lib/shelf-data";
import { BUILTIN, layout, mind, shelfById, usePrefs, type Placed } from "@/lib/shelves";
import { leadOf, unlessTitle } from "./home/worth-doing";

const PAGE = 20;
/** Shelves where each extracted title is the thing you choose between (a film, an album, a game, a place). */
const QUEUE = new Set(["watch", "listen", "play", "visit"]);
const PICK: Record<string, string> = { watch: "Pick something to watch", listen: "Pick something to listen to", play: "Pick something to play", visit: "Pick a place" };

type Candidate = { key: string; name: string; detail: string; note: Placed; entry?: { id: string; text: string } };

/** "Prisoners (2013): a thriller" -> name and detail. Falls back to the whole text as the name. */
function splitEntry(text: string): { name: string; detail: string } {
  const m = /^(.{3,70}?)(?::\s+|\s+[-–—]\s+)(.+)$/.exec(text);
  return m ? { name: m[1]!, detail: m[2]! } : { name: text, detail: "" };
}

/** One shelf, from mock B: "Home / Library / Try", its notes as quiet rows with a tick for the shelf's verb. */
export function ShelfPage() {
  const { id = "" } = useParams();
  const data = useShelfData();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [confirm, setConfirm] = useState(false);
  const shelf = shelfById(data.shelves, id);
  const topic = params.get("topic") ?? "";
  const oldest = params.get("sort") === "oldest";
  const show = params.get("show") === "done" ? "done" : "todo";
  const openEntries = useEntries({ shelf: id, done: "0" });
  const doneEntries = useEntries({ shelf: id, done: "1" });

  const entryMap = useMemo(() => {
    const m = new Map<string, { id: string; text: string }[]>();
    for (const e of openEntries.data?.entries ?? []) m.set(e.note.id, [...(m.get(e.note.id) ?? []), e]);
    return m;
  }, [openEntries.data]);
  const all = useMemo(() => data.byShelf.get(id) ?? [], [data.byShelf, id]);
  const rows = useMemo(() => {
    const term = q.trim().toLowerCase();
    const out = all.filter((p) => {
      if (topic && !p.item.topics.includes(topic)) return false;
      if (shelf?.todo && show === "todo" && p.state.done) return false;
      if (shelf?.todo && show === "done" && !p.state.done) return false;
      if (!term) return true;
      return `${p.item.title} ${p.item.lead ?? ""} ${p.item.intent ?? ""} ${p.item.host ?? ""} ${p.item.topics.join(" ")}`.toLowerCase().includes(term);
    });
    return oldest ? [...out].reverse() : out;
  }, [all, q, show, shelf?.todo, topic, oldest]);
  const topics = useMemo(() => {
    const c = new Map<string, number>();
    for (const p of all) for (const t of p.item.topics) c.set(t, (c.get(t) ?? 0) + 1);
    return [...c].sort((a, b) => b[1] - a[1]).slice(0, 24);
  }, [all]);
  const setParam = (k: string, v: string) => {
    setLimit(PAGE);
    setParams((o) => { const n = new URLSearchParams(o); if (v) n.set(k, v); else n.delete(k); return n; }, { replace: true });
  };

  if (!shelf) return <Navigate to="/library?by=shelves" replace />;
  const doneN = all.filter((p) => p.state.done).length + (doneEntries.data?.entries.length ?? 0);
  const openN = all.filter((p) => !p.state.done).length;
  const isOther = shelf.id === "other";
  const queue = shelf.todo && (QUEUE.has(shelf.id) || !shelf.builtin);
  const reference = !shelf.todo && !isOther;
  const trail = [
    { label: "Home", to: "/" },
    { label: "Library", to: "/library?by=shelves" },
  ];

  const body = !data.ready ? (
    <div aria-busy className="space-y-2">
      <Skeleton className="h-16" />
      <Skeleton className="h-16" />
      <Skeleton className="h-16" />
    </div>
  ) : queue ? (
    <Queue shelf={shelf} notes={all} openEntries={openEntries.data?.entries ?? []} doneEntries={doneEntries.data?.entries ?? []} show={show} q={q} topic={topic} />
  ) : rows.length === 0 ? (
    <Empty shelfName={shelf.name} custom={!shelf.builtin} filtered={!!q || !!topic} done={show === "done"} anyDone={doneN > 0} />
  ) : (
    <>
      <ul className="rows" aria-label={`${shelf.name} notes`}>
        {rows.slice(0, limit).map((p) =>
          reference ? (
            <RefRow key={p.item.id} placed={p} />
          ) : (
            <ShelfRow key={p.item.id} placed={p} todo={shelf.todo} doneLabel={shelf.doneLabel} entries={shelf.todo ? entryMap.get(p.item.id) : undefined} openable={shelf.todo} />
          ),
        )}
      </ul>
      {rows.length > limit && (
        <button type="button" className="link" onClick={() => setLimit((l) => l + PAGE)}>
          {rows.length - limit} more
        </button>
      )}
    </>
  );

  return (
    <div className="enter">
      <Crumbs trail={trail} title={shelf.name} sub={reference ? `${plural(all.length, "note")} to keep and look up. Nothing here is a to-do.` : shelf.blurb} />
      {all.length > 0 && (
        <p style={{ marginTop: 12 }}>
          <Link className="link" to={`/search?mode=ask&shelf=${encodeURIComponent(id)}&focus=1`}>
            Ask about this shelf
          </Link>
        </p>
      )}
      {isOther && (
        <p className="note">
          Pith could not find a shelf for these (no saved reason, no known site, nothing readable yet). Nothing is hidden here. Use the shelf
          button on a row to give it a home.
        </p>
      )}
      {shelf.todo && (
        <div className="seg" role="group" aria-label="Show" style={{ marginTop: 20 }}>
          <button type="button" aria-pressed={show === "todo"} onClick={() => setParam("show", "")}>
            {queue ? "Up next" : "To do"} {openN}
          </button>
          <button type="button" aria-pressed={show === "done"} onClick={() => setParam("show", "done")}>
            {shelf.doneLabel ?? "Done"} {doneN}
          </button>
        </div>
      )}
      {(reference ? all.length > 5 : all.length > 8) && !queue && (
        <div className="mt-4 max-w-80">
          <Input aria-label={`Filter ${shelf.name}`} placeholder={`Find in ${shelf.name}`} value={q} onChange={(e) => setQ(e.target.value)} className="h-11" />
        </div>
      )}
      {reference && topics.length > 1 && (
        <details className="mt-3">
          <summary className="link">{topic ? `Topic: ${topic}` : "Filter by topic"}</summary>
          <div className="seg" role="group" aria-label="Topics">
            {topics.map(([t, n]) => (
              <button key={t} type="button" aria-pressed={topic === t} onClick={() => setParam("topic", topic === t ? "" : t)}>
                {t} {n}
              </button>
            ))}
          </div>
        </details>
      )}
      {body}
      {data.truncated && <p className="note">Showing shelves for your newest 3,000 notes. Older notes stay in All notes and search.</p>}
      <div className="qa">
        {!queue && all.length > 3 && (
          <button type="button" onClick={() => setParam("sort", oldest ? "" : "oldest")}>
            {oldest ? "Newest first" : "Oldest first"}
          </button>
        )}
        {shelf.builtin && !isOther && (
          <button type="button" onClick={() => layout.toggleHidden(shelf.id)}>
            Hide this shelf
          </button>
        )}
        {!shelf.builtin && (
          <button type="button" onClick={() => setConfirm(true)}>
            Delete shelf
          </button>
        )}
      </div>
      <Confirm
        open={confirm}
        onOpenChange={setConfirm}
        title={`Delete the ${shelf.name} shelf?`}
        body="Its notes are not deleted: they go back to automatic placement."
        confirmLabel="Delete shelf"
        onConfirm={() => (mind.removeShelf(shelf.id), setConfirm(false))}
      />
    </div>
  );
}

/** Reference row: built for finding and reading, so no done mark, no placement chatter. */
function RefRow({ placed }: { placed: Placed }) {
  const { item } = placed;
  const title = cleanTitle(item.title, item.lead ?? item.host);
  const lead = unlessTitle(leadOf(placed), title);
  return (
    <li data-testid="shelf-row" className="row flat group">
      <Link to={`/note/${item.id}`} data-row-link className="grow">
        <h3>
          {isNew(item.created_at) && <span className="mr-2 inline-block size-2 rounded-full bg-acc align-middle" role="img" aria-label="New since your last visit" />}
          {title}
        </h3>
        {lead && <div className="m clamp-words">{lead}</div>}
        <div className="m">
          {[item.host, ...item.topics.slice(0, 3).map((t) => `#${t}`), when(item.created_at), placed.placement.by === "you" ? placed.placement.why : ""]
            .filter(Boolean)
            .join(" · ")}
        </div>
      </Link>
      <MoveMenu placed={placed} size="iconSm" />
    </li>
  );
}

/**
 * Watch / Listen / Play / Visit: the individual titles Pith found are the things you choose between, so each is its own row
 * (a note that has no extracted titles stands in as one row). "Pick one" answers "what tonight?" without scrolling.
 */
function Queue({
  shelf,
  notes,
  openEntries,
  doneEntries,
  show,
  q,
  topic,
}: {
  shelf: { id: string; name: string; doneLabel?: string };
  notes: Placed[];
  openEntries: { id: string; text: string; note: { id: string } }[];
  doneEntries: { id: string; text: string; note: { id: string; title: string } }[];
  show: "todo" | "done";
  q: string;
  topic: string;
}) {
  const [pick, setPick] = useState<string | null>(null);
  const [limit, setLimit] = useState(PAGE);
  const verb = (shelf.doneLabel ?? "Done").toLowerCase();
  const term = q.trim().toLowerCase();
  const byNote = useMemo(() => {
    const m = new Map<string, { id: string; text: string }[]>();
    for (const e of openEntries) m.set(e.note.id, [...(m.get(e.note.id) ?? []), e]);
    return m;
  }, [openEntries]);

  const { cands, wholeNotes } = useMemo(() => {
    const out: Candidate[] = [];
    let whole = 0;
    for (const p of notes) {
      if (p.state.done || (topic && !p.item.topics.includes(topic))) continue;
      const es = byNote.get(p.item.id);
      if (es?.length) for (const e of es) out.push({ key: e.id, ...splitEntry(e.text), note: p, entry: e });
      else {
        whole++;
        const title = cleanTitle(p.item.title, p.item.lead ?? p.item.host);
        out.push({ key: p.item.id, name: title, detail: p.item.intent ?? unlessTitle(leadOf(p), title), note: p });
      }
    }
    const f = term ? out.filter((c) => `${c.name} ${c.detail} ${c.note.item.title}`.toLowerCase().includes(term)) : out;
    return { cands: f, wholeNotes: whole };
  }, [notes, byNote, topic, term]);

  const picked = cands.find((c) => c.key === pick);
  const tick = (c: Candidate) => (c.entry ? mind.entry(c.entry.id, true) : mind.setDone(c.note.item.id, true));

  if (show === "done") {
    const doneNotes = notes.filter((p) => p.state.done);
    if (doneEntries.length === 0 && doneNotes.length === 0)
      return <EmptyState title={`Nothing ${verb} yet`}>Tick the circle on anything here when you have got to it. It moves to this list and is never deleted.</EmptyState>;
    return (
      <ul className="rows" aria-label={`${shelf.doneLabel ?? "Done"}`}>
        {doneEntries.map((e) => (
          <li key={e.id} className="row flat done">
            <span className="tick" aria-hidden>
              <Check size={14} />
            </span>
            <div className="grow">
              <h3>{e.text}</h3>
            </div>
            <Button size="sm" variant="ghost" className="relative z-10" onClick={() => mind.entry(e.id, false)} aria-label={`Put back: ${e.text}`}>
              <Undo2 className="size-3.5" aria-hidden /> Put back
            </Button>
          </li>
        ))}
        {doneNotes.map((p) => (
          <ShelfRow key={p.item.id} placed={p} todo doneLabel={shelf.doneLabel} />
        ))}
      </ul>
    );
  }

  if (cands.length === 0)
    return term || topic ? (
      <EmptyState title={`Nothing on ${shelf.name} matches`}>Try a different word.</EmptyState>
    ) : (
      <EmptyState title="All caught up">Nothing is waiting on this shelf. What you have {verb} is under {shelf.doneLabel ?? "Done"}.</EmptyState>
    );

  const shuffle = () => setPick(cands[Math.floor(Math.random() * cands.length)]!.key);
  return (
    <div>
      {cands.length > 2 && (
        <div className="mt-4">
          {picked ? (
            <div className="focus" aria-live="polite">
              <p className="lab">Your pick</p>
              <h2 className="ft">{picked.name}</h2>
              {picked.detail && <p className="why" style={{ marginTop: 4 }}>{picked.detail}</p>}
              <p className="after" style={{ marginTop: 8 }}>
                From <Link to={`/note/${picked.note.item.id}`} className="underline underline-offset-2 hover:text-ink">{cleanTitle(picked.note.item.title, picked.note.item.lead ?? picked.note.item.host)}</Link>
              </p>
              <div className="acts" style={{ marginTop: 16 }}>
                <button type="button" className="btn" onClick={() => (tick(picked), setPick(null))}>
                  I {verb} it
                </button>
                <button type="button" className="btn ghost" onClick={shuffle}>
                  Another
                </button>
                <button type="button" className="btn ghost" onClick={() => setPick(null)}>
                  Close
                </button>
              </div>
            </div>
          ) : (
            <button type="button" className="link" onClick={shuffle}>
              <Dices className="mr-2 size-4" aria-hidden /> {PICK[shelf.id] ?? "Pick one for me"}
            </button>
          )}
        </div>
      )}
      <ul className="rows" aria-label={`Up next on ${shelf.name}`}>
        {cands.slice(0, limit).map((c) => (
          <li key={c.key} data-testid="shelf-row" className="row flat group">
            <button type="button" className="tick" onClick={() => tick(c)} aria-label={`Mark ${verb}: ${c.name}`}>
              <Check size={14} aria-hidden />
            </button>
            <Link to={`/note/${c.note.item.id}`} className="grow">
              <h3>{c.name}</h3>
              {c.detail && <div className="m line-clamp-2">{c.detail}</div>}
              <div className="m">
                {[c.entry ? `from ${cleanTitle(c.note.item.title, c.note.item.lead ?? c.note.item.host)}` : "Open note", c.note.item.host, when(c.note.item.created_at)]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
            </Link>
            {!c.entry && <MoveMenu placed={c.note} size="iconSm" />}
          </li>
        ))}
      </ul>
      {cands.length > limit && (
        <button type="button" className="link" onClick={() => setLimit((l) => l + PAGE)}>
          {cands.length - limit} more
        </button>
      )}
      {wholeNotes > 0 && cands.some((c) => c.entry) && (
        <p className="note">Where Pith could not pick out separate titles, the whole saved note is listed instead.</p>
      )}
    </div>
  );
}

function Empty({ shelfName, custom, filtered, done, anyDone }: { shelfName: string; custom: boolean; filtered: boolean; done: boolean; anyDone: boolean }) {
  if (filtered) return <EmptyState title="Nothing on this shelf matches">Try a different word.</EmptyState>;
  if (done) return <EmptyState title="Nothing marked done yet">Tick the circle on a row when you have got to it. It leaves the to-do list but is never deleted.</EmptyState>;
  if (anyDone) return <EmptyState title="Everything here is done">Switch to the done list to look back at it.</EmptyState>;
  return (
    <EmptyState title={`${shelfName} is empty`}>
      {custom
        ? "Put notes here with the shelf button on any row or in the reader. Pith does not file into your own shelves automatically yet."
        : "Pith puts a note here when your saved reason or the site it came from says so. You can also move any note here yourself."}
    </EmptyState>
  );
}

/** Library → Shelves: what each note is for. Shelves with something on them are doors; the empty ones wait behind one line. */
export function ShelvesView() {
  const m = usePrefs();
  const data = useShelfData();
  const [name, setName] = useState("");
  const [blurb, setBlurb] = useState("");
  const add = () => {
    if (!name.trim()) return;
    mind.addShelf(name, blurb);
    setName("");
    setBlurb("");
  };
  const hiddenBuiltins = BUILTIN.filter((s) => m.hidden.includes(s.id) && s.id !== "other");
  const count = (id: string) => data.byShelf.get(id)?.length ?? 0;
  const full = data.shelves.filter((s) => count(s.id) > 0);
  const empty = data.shelves.filter((s) => count(s.id) === 0);
  const door = (s: (typeof data.shelves)[number]) => {
    const list = data.byShelf.get(s.id) ?? [];
    const open = list.filter((p) => !p.state.done).length;
    return (
      <Door
        key={s.id}
        to={`/shelf/${s.id}`}
        icon={<ShelfIcon id={s.id} className="size-5" />}
        title={s.name}
        desc={s.blurb}
        meta={list.length === 0 ? "empty" : s.todo ? `${open} to do` : plural(list.length, "note")}
      />
    );
  };
  return (
    <div className="enter">
      <p className="sub">What each note is useful for. Pith places notes by your saved reason or the site they came from.</p>
      <div className="mt-6">{full.map(door)}</div>
      {empty.length > 0 && (
        <details>
          <summary className="link">
            {empty.length} empty {empty.length === 1 ? "shelf" : "shelves"} ({empty.map((s) => s.name).join(", ")})
          </summary>
          <div className="mt-2">{empty.map(door)}</div>
        </details>
      )}
      {hiddenBuiltins.length > 0 && (
        <p className="note">
          Hidden:{" "}
          {hiddenBuiltins.map((s) => (
            <button key={s.id} type="button" className="link" onClick={() => layout.toggleHidden(s.id)}>
              Show {s.name}
            </button>
          ))}
        </p>
      )}
      <details>
        <summary className="link">
          <Plus className="mr-2 size-4" aria-hidden /> Make your own shelf
        </summary>
        <form onSubmit={(e) => (e.preventDefault(), add())} className="mt-2 grid max-w-md gap-2">
          <Input aria-label="Shelf name" placeholder="Name, for example Recipes to cook" value={name} onChange={(e) => setName(e.target.value)} maxLength={40} />
          <Input aria-label="What belongs here" placeholder="What belongs here (one line)" value={blurb} onChange={(e) => setBlurb(e.target.value)} maxLength={120} />
          <div>
            <button type="submit" className="btn" disabled={!name.trim()}>
              Add shelf
            </button>
          </div>
        </form>
      </details>
      <details>
        <summary className="link">How placement works</summary>
        <div className="note space-y-2">
          <p>
            When a note is saved, the model reads it, your reason for saving it and the site it came from, and picks the best shelf from
            this list. If no model is running, simple rules decide: your reason, then a known site (GitHub goes to Try, Letterboxd to
            Watch). Where you move a note, it stays.
          </p>
          <p>
            Write a one-line description for your own shelves: it is what the model reads to decide what belongs there. Run{" "}
            <code className="font-mono text-[12px]">pith place</code> to place notes saved before.
          </p>
        </div>
      </details>
    </div>
  );
}
