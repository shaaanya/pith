import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCapture } from "@/app/capture";
import { Finder } from "@/components/page";
import { ErrorState, Skeleton } from "@/components/ui";
import { useFocusMode } from "@/lib/focus";
import { cleanTitle, plainMd, plural, when } from "@/lib/format";
import { useAppState, useCapabilities, useDesk, useLibrary, useResurface } from "@/lib/queries";
import { useShelfData } from "@/lib/shelf-data";
import { mind, type Placed } from "@/lib/shelves";
import { Bookcase } from "./home/bookcase";
import { groupOpen, leadOf, unlessTitle } from "./home/worth-doing";

const HOME_TRAIL = { trail: [{ label: "Home", to: "/" }] };

/** Home: one question box, the one thing for today, and the bookcase. Focus mode keeps only the middle one. */
export function Desk() {
  const nav = useNavigate();
  const focus = useFocusMode();
  const [q, setQ] = useState("");
  const state = useAppState();
  const working = (state.data?.counts.pending ?? 0) + (state.data?.counts.processing ?? 0) + (state.data?.counts.new ?? 0);
  const attention = (state.data?.counts.failed ?? 0) + (state.data?.counts.needs_clarification ?? 0);
  const recent = useLibrary({}, working > 0);
  const data = useShelfData();
  const back = useResurface();
  const desk = useDesk();

  const title = (
    <h1 id="page-title" tabIndex={-1} className="sr-h1">
      Home
    </h1>
  );
  const finder = (
    <Finder
      value={q}
      onChange={setQ}
      onSubmit={(v) => nav(v ? `/search?q=${encodeURIComponent(v)}` : "/search")}
      label="Search or ask your saves"
      placeholder="Search or ask your saves"
      action="Search"
    />
  );
  if (recent.isError) return <ErrorState error={recent.error} retry={() => void recent.refetch()} />;
  if (!data.ready || recent.isPending || back.isPending)
    return (
      <div aria-busy="true">
        {title}
        {!focus && finder}
        <Skeleton className="h-64 w-full" />
      </div>
    );

  const first = groupOpen(data)[0];
  // A date you asked for comes before anything Pith picks; it stays until done or re-dated.
  const asked = back.data?.items.find((i) => i.kind === "remind" && data.byId.has(i.id));
  const next = asked ? data.byId.get(asked.id) : first?.rows[0];
  const shelfName = (id: string) => data.shelves.find((s) => s.id === id)?.name;
  // Why this note: your own reason first, else where it waits and for how long. Never a random pick.
  const why = asked
    ? asked.why
    : next?.item.intent
      ? `You saved it for: ${plainMd(next.item.intent)}`
      : next
        ? `Waiting on your ${shelfName(next.placement.shelf) ?? "to-do"} shelf since ${when(next.item.created_at)}`
        : "";

  // Only groups you chose to keep here; the rest live with All saves.
  const kept = (desk.data?.groups ?? []).filter((g) => g.focused);

  if (focus)
    return (
      <div className="enter">
        {title}
        {next ? <Today next={next} why={why} focus /> : <p className="quiet-card">You&apos;re clear.</p>}
      </div>
    );

  if (!recent.data?.pages[0]?.items[0] && attention === 0 && working === 0)
    return (
      <>
        {title}
        {finder}
        <FirstRun />
      </>
    );

  return (
    <div className="enter">
      {title}
      {finder}
      {next && (
        <section aria-labelledby="today-h">
          <h2 className="lab" id="today-h">
            Today
          </h2>
          <Today next={next} why={why} />
        </section>
      )}
      <div className="section-head">
        <h2 className="lab">Shelves</h2>
        <Link className="link" to="/library?by=notes">
          All saves →
        </Link>
      </div>
      <Bookcase data={data} />
      {kept.length > 0 && (
        <nav className="kept-groups" aria-label="Your groups">
          <h2 className="lab">Kept groups</h2>
          {kept.map((g) => (
            <Link key={g.id} to={`/group/${g.id}`}>
              <b>{g.title}</b> <span>{plural(g.items.length, "note")}</span>
            </Link>
          ))}
        </nav>
      )}
      {working > 0 && (
        <p className="after" role="status">
          <Link className="link" to="/inbox">
            Reading {working} {working === 1 ? "capture" : "captures"}
          </Link>
        </p>
      )}
    </div>
  );
}

/** The one thing to do next. In Focus the reason is the headline and nothing else is on screen. */
function Today({ next, why, focus }: { next: Placed; why: string; focus?: boolean }) {
  const id = next.item.id;
  const title = cleanTitle(next.item.title, next.item.lead ?? next.item.host);
  const lead = unlessTitle(plainMd(leadOf(next)), title);
  const points = lead.split(" · ").map((x) => x.trim()).filter(Boolean).slice(0, 2);
  return (
    <>
      {focus && <h2 className="focus-why">{why}</h2>}
      <article className="today">
        {!focus && <p className="why">{why}</p>}
        <p className="title">
          <Link to={`/note/${id}`} state={HOME_TRAIL}>
            {title}
          </Link>
        </p>
        {points.length > 0 && (
          <ul className="facts">
            {points.map((x, i) => (
              <li key={i}>{x}</li>
            ))}
          </ul>
        )}
        <div className="acts">
          <Link className="btn" to={`/note/${id}`} state={HOME_TRAIL}>
            Open
          </Link>
          <button type="button" className="btn ghost" onClick={() => mind.setDone(id, true)}>
            Done
          </button>
          <button type="button" className="btn ghost" onClick={() => mind.snooze(id, 1)}>
            Later
          </button>
        </div>
      </article>
    </>
  );
}

/** Nothing saved yet. The hosted app and a local Pith get different words: only one runs on your computer. */
function FirstRun() {
  const capture = useCapture();
  const { hosted, shows } = useCapabilities();
  const steps = [
    hosted
      ? ["Paste a link", "A web page, a PDF, or just some text"]
      : ["Connect Telegram or email", "Pith runs on your computer, with your own bot or mailbox"],
    hosted ? ["Say why you are keeping it", "Optional, and it helps Pith file it"] : ["Send it a link", "A reel, a post, a page, a screenshot or a voice note"],
    ["Come back later", "Pith reads it and files it, and you don't have to do anything"],
  ] as const;
  return (
    <>
      <h2 className="page-h">Nothing saved yet</h2>
      <p className="sub">Your first save starts the bookcase</p>
      <ol className="steps">
        {steps.map(([head, body], i) => (
          <li className="step" key={head}>
            <i>{i + 1}</i>
            <div>
              <b>{head}</b>
              <p>{body}</p>
            </div>
          </li>
        ))}
      </ol>
      <div className="acts">
        <button type="button" className="btn" onClick={() => capture.open()}>
          Save something
        </button>
        {!hosted && shows("channels") && (
          <Link className="btn ghost" to="/settings?show=channels">
            Connect Telegram or email
          </Link>
        )}
      </div>
    </>
  );
}
