import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCapture } from "@/app/capture";
import { Finder } from "@/components/page";
import { ErrorState, Skeleton } from "@/components/ui";
import { BookOpen, GitBranch, Play } from "lucide-react";
import { cleanTitle, dayLabel, plainMd, plural, sourceOf, when } from "@/lib/format";
import { useAppState, useDesk, useLibrary, useResurface } from "@/lib/queries";
import { useShelfData } from "@/lib/shelf-data";
import { mind } from "@/lib/shelves";
import type { LibraryItem } from "@/lib/schemas";
import { leadOf, groupOpen } from "./home/worth-doing";

const HOME_PILES = 4;

/** A quiet hint of what kind of save this is. */
function SourceIcon({ i }: { i: LibraryItem }) {
  const k = `${i.host ?? ""} ${i.platform ?? ""} ${i.type ?? ""}`.toLowerCase();
  const Icon = /github|gitlab/.test(k) ? GitBranch : /video|reel|youtube|vimeo|tiktok|audio|podcast/.test(k) ? Play : BookOpen;
  return <Icon className="src" size={14} aria-hidden="true" />;
}

/**
 * Home, from mock B: one visible search, then a desk with a sheet for what to open next,
 * a slip when something needs you, and a few groups as piles. Little at a time; everything else is one step away.
 */
export function Desk() {
  const nav = useNavigate();
  const capture = useCapture();
  const [q, setQ] = useState("");
  const desk = useDesk();
  const state = useAppState();
  const working = (state.data?.counts.pending ?? 0) + (state.data?.counts.processing ?? 0) + (state.data?.counts.new ?? 0);
  const attention = (state.data?.counts.failed ?? 0) + (state.data?.counts.needs_clarification ?? 0);
  const recent = useLibrary({}, working > 0);
  const data = useShelfData();
  const back = useResurface();

  const finder = (
    <>
      <h1 id="page-title" tabIndex={-1} className="sr-h1">
        Home
      </h1>
      <Finder
        value={q}
        onChange={setQ}
        onSubmit={(v) => nav(v ? `/search?q=${encodeURIComponent(v)}` : "/search")}
        label="Search or ask your saves"
        placeholder="Search or ask your saves"
      />
    </>
  );
  if (desk.isError) return <ErrorState error={desk.error} retry={() => void desk.refetch()} />;
  if (desk.isPending || !data.ready || recent.isPending || back.isPending)
    return (
      <div aria-busy="true">
        {finder}
        <Skeleton className="h-64 w-full" />
      </div>
    );

  const groups = [...(desk.data?.groups ?? [])].sort((a, b) => Number(b.focused) - Number(a.focused));
  const last = recent.data?.pages[0]?.items[0];
  const first = groupOpen(data)[0];
  // A date you asked for comes before anything Pith picks; it stays until done or re-dated.
  const asked = back.data?.items.find((i) => i.kind === "remind" && data.byId.has(i.id));
  const next = asked ? data.byId.get(asked.id) : first?.rows[0];
  const waiting = asked ? 0 : (first?.rows.length ?? 0) - 1;

  if (!last && groups.length === 0 && attention === 0 && working === 0)
    return (
      <>
        {finder}
        <h2 className="crumbs ct" style={{ font: "400 clamp(32px,1.4vw + 22px,56px)/1.16 var(--font-serif)", marginBottom: 8 }}>
          Nothing saved yet
        </h2>
        <p className="sub">Send Pith a link and it will show up here</p>
        <ol className="steps">
          <li className="step">
            <i>1</i>
            <div>
              <b>Connect Telegram or email</b>
              <p>Pith runs on your computer, with your own bot or mailbox</p>
            </div>
          </li>
          <li className="step">
            <i>2</i>
            <div>
              <b>Send it a link</b>
              <p>A reel, a post, a page, a screenshot or a voice note</p>
            </div>
          </li>
          <li className="step">
            <i>3</i>
            <div>
              <b>Come back later</b>
              <p>Pith reads it and files it, and you don&apos;t have to do anything</p>
            </div>
          </li>
        </ol>
        <div className="acts">
          <Link className="btn" to="/settings?show=channels">
            Connect Telegram or email
          </Link>
          <button type="button" className="btn ghost" onClick={() => capture.open()}>
            Paste a link here instead
          </button>
        </div>
      </>
    );

  const recentRows = (recent.data?.pages[0]?.items ?? []).filter((i) => i.id !== next?.item.id).slice(0, 5);
  const place = (shelf: string | undefined) => data.shelves.find((s) => s.id === shelf)?.name;
  const homeTrail = { trail: [{ label: "Home", to: "/" }] };
  const intentions = data.shelves.map((s) => ({ s, n: data.open.filter((p) => p.placement.shelf === s.id).length })).filter((x) => x.s.todo && x.n > 0);
  // Why this note: your own reason first, else where it waits and for how long. Never a random pick.
  const why = asked
    ? asked.why
    : next
    ? next.item.intent
      ? `You saved it for: ${plainMd(next.item.intent)}`
      : `Waiting on your ${place(next.placement.shelf) ?? "to-do"} shelf since ${when(next.item.created_at)}`
    : "";
  const lead = next ? plainMd(leadOf(next)) : "";
  let lastDay = "";
  return (
    <>
      {finder}
      {attention > 0 && (
        <Link className="slip" to="/inbox?show=attention">
          <b>{attention}</b> {attention === 1 ? "save needs" : "saves need"} a paste
        </Link>
      )}
      <div className={`desk${recentRows.length ? "" : " norecent"}`}>
        {next && (
          <section className="sheet now" aria-labelledby="up-next">
            <h2 className="lab" id="up-next">
              Up next
            </h2>
            <Link className="big" to={`/note/${next.item.id}`} state={homeTrail}>
              {cleanTitle(next.item.title, next.item.lead)}
            </Link>
            <p className="sm">{[place(next.placement.shelf), sourceOf(next.item)].filter(Boolean).join(" · ")}</p>
            {lead && <p className="ex">{lead}</p>}
            <p className="why-here">{why}</p>
            <div className="acts">
              <Link className="btn" to={`/note/${next.item.id}`} state={homeTrail}>
                Open
              </Link>
              <button type="button" className="btn ghost" onClick={() => mind.setDone(next.item.id, true)}>
                Done
              </button>
              <button type="button" className="btn ghost" onClick={() => mind.snooze(next.item.id, 1)}>
                Later
              </button>
              {waiting > 0 && first && (
                <Link className="link" to={`/shelf/${first.s.id}`}>
                  {waiting} more waiting in {first.s.name}
                </Link>
              )}
            </div>
          </section>
        )}
        {recentRows.length > 0 && (
          <section className="zone recent" aria-labelledby="recent-h">
            <h2 className="lab" id="recent-h">
              Recently saved
            </h2>
            <ul className="minis">
              {recentRows.map((i) => {
                const day = dayLabel(i.created_at);
                const head = day !== lastDay ? day : "";
                lastDay = day;
                const t = cleanTitle(i.title, i.lead);
                return (
                  <li key={i.id}>
                    {head && <span className="day">{head}</span>}
                    <Link className="mini" to={`/note/${i.id}`} state={homeTrail}>
                      <SourceIcon i={i} />
                      <span className="t">{t}</span>
                    </Link>
                  </li>
                );
              })}
            </ul>
            <Link className="link more-link" to="/library?by=all">
              All notes
            </Link>
          </section>
        )}
        <nav className="drawer" aria-label="Your groups">
          <div className="head">
            <h2 className="lab">Your groups</h2>
            <Link className="link" to="/library">
              All groups
            </Link>
          </div>
          <div className="piles">
            {groups.slice(0, HOME_PILES).map((g) => (
              <Link className="pile" key={g.id} to={`/group/${g.id}`}>
                <span className="stack" aria-hidden="true" />
                <b>{g.title}</b>
                <span>{plural(g.items.length, "note")}</span>
              </Link>
            ))}
          </div>
        </nav>
        {intentions.length > 0 && (
          <nav className="intents" aria-label="Your intentions">
            <div className="head">
              <h2 className="lab">Your intentions</h2>
              <Link className="link" to="/library?by=shelves">
                View all
              </Link>
            </div>
            <div className="chips">
              {intentions.map(({ s, n }) => (
                <Link className="chip" key={s.id} to={`/shelf/${s.id}`}>
                  <b>{n}</b>
                  <span>{s.name}</span>
                </Link>
              ))}
            </div>
          </nav>
        )}
      </div>
      {attention === 0 && working > 0 && (
        <p className="after" role="status">
          <Link className="link" to="/inbox">
            Reading {working} {working === 1 ? "capture" : "captures"}
          </Link>
        </p>
      )}
    </>
  );
}
