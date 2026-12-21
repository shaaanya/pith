import {
  Check,
  Circle,
  CircleCheck,
  Clapperboard,
  Compass,
  FileText,
  Gamepad2,
  Headphones,
  Inbox,
  Library,
  ExternalLink,
  FolderInput,
  MapPin,
  Wrench,
} from "lucide-react";
import { Link } from "react-router";
import { cleanTitle, when } from "@/lib/format";
import { isNew } from "@/lib/local";
import { useShelfData } from "@/lib/shelf-data";
import { mind, type Placed } from "@/lib/shelves";
import { cn, safeHref } from "@/lib/utils";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "./overlay";
import { Button } from "./ui";

const ICONS: Record<string, typeof Library> = {
  watch: Clapperboard,
  listen: Headphones,
  read: FileText,
  play: Gamepad2,
  try: Wrench,
  visit: MapPin,
  reference: Library,
  other: Inbox,
};
export function ShelfIcon({ id, className }: { id: string; className?: string }) {
  const I = ICONS[id] ?? Compass;
  return <I className={cn("size-[17px] shrink-0", className)} aria-hidden />;
}

/** One-click correction: move a note to another shelf. Placement is automatic, this is the override. */
export function MoveMenu({ placed, label = "Move", size = "sm" }: { placed: Placed; label?: string; size?: "sm" | "iconSm" }) {
  const { shelves } = useShelfData();
  const cur = placed.placement.shelf;
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button size={size} variant="ghost" className="relative z-10" aria-label={size === "iconSm" ? "Move to another shelf" : undefined} title="Move to another shelf">
          {size === "sm" ? (
            <>
              <ShelfIcon id={cur} className="size-3.5" /> {label}
            </>
          ) : (
            <FolderInput className="size-4" aria-hidden />
          )}
        </Button>
      </MenuTrigger>
      <MenuContent>
        <p className="px-2.5 pt-1 pb-1.5 text-[11.5px] text-mut">Put on shelf</p>
        {shelves.map((s) => (
          <MenuItem key={s.id} onSelect={() => mind.move(placed.item.id, s.id)}>
            <ShelfIcon id={s.id} className="size-4 text-mut" />
            {s.name}
            {cur === s.id && <Check className="ml-auto size-3.5 text-acc" aria-label="Current shelf" />}
          </MenuItem>
        ))}
        {placed.placement.by === "you" && <MenuItem onSelect={() => mind.move(placed.item.id, undefined)}>Let Pith decide again</MenuItem>}
      </MenuContent>
    </Menu>
  );
}

/** Put every selected note on one shelf. */
export function MoveSelected({ ids, onMoved }: { ids: Set<string>; onMoved: (n: number, shelf: string) => void }) {
  const { shelves } = useShelfData();
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button size="sm">
          <FolderInput className="size-3.5" aria-hidden /> Move to shelf
        </Button>
      </MenuTrigger>
      <MenuContent align="start">
        {shelves.map((s) => (
          <MenuItem
            key={s.id}
            onSelect={() => {
              ids.forEach((id) => mind.move(id, s.id));
              onMoved(ids.size, s.name);
            }}
          >
            <ShelfIcon id={s.id} className="size-4 text-mut" />
            {s.name}
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  );
}

/** Done toggle with a per-shelf verb ("Watched", "Tried"). */
export function DoneToggle({ placed, doneLabel, compact }: { placed: Placed; doneLabel?: string; compact?: boolean }) {
  const done = !!placed.state.done;
  const verb = doneLabel ?? "Done";
  const Icon = done ? CircleCheck : Circle;
  return (
    <button
      type="button"
      aria-pressed={done}
      aria-label={done ? `${verb}. Mark as to do again` : `Mark as ${verb.toLowerCase()}`}
      onClick={() => mind.setDone(placed.item.id, !done)}
      className={cn(
        "relative z-10 inline-flex items-center gap-1.5 rounded-md text-[13px] font-medium transition-colors",
        compact ? "size-8 justify-center pointer-coarse:size-11" : "h-7 px-2",
        done ? "text-ok hover:bg-ok-tint" : "text-mut hover:bg-panel hover:text-ink",
      )}
    >
      <Icon className="size-[18px]" aria-hidden />
      {!compact && <span>{done ? verb : `Mark ${verb.toLowerCase()}`}</span>}
    </button>
  );
}

/** A shelf row, from mock B: a tick for the per-shelf verb, the title in serif, one quiet line. The whole row opens the note. */
export function ShelfRow({
  placed,
  doneLabel,
  todo,
  showShelf,
  entries,
  openable,
}: {
  placed: Placed;
  doneLabel?: string;
  todo: boolean;
  showShelf?: boolean;
  entries?: { id: string; text: string }[];
  /** Offer a link to the original page (Try, Read: places you go next). */
  openable?: boolean;
}) {
  const { item, placement, state } = placed;
  const href = openable ? safeHref(item.url) : undefined;
  const title = cleanTitle(item.title, item.lead ?? item.host);
  const done = !!state.done;
  const verb = doneLabel ?? "Done";
  return (
    <li data-testid="shelf-row" className={cn("row flat group", done && "done")}>
      {todo && (
        <button
          type="button"
          className="tick"
          aria-pressed={done}
          aria-label={done ? `${verb}. Mark as to do again` : `Mark as ${verb.toLowerCase()}`}
          onClick={() => mind.setDone(item.id, !done)}
        >
          <Check size={14} aria-hidden />
        </button>
      )}
      <Link to={`/note/${item.id}`} className="grow" data-row-link>
        <h3>
          {isNew(item.created_at) && <span className="mr-2 inline-block size-2 rounded-full bg-acc align-middle" role="img" aria-label="New since your last visit" />}
          {title}
        </h3>
        <div className="m">
          {[
            showShelf ? placement.shelf.replace(/^u-/, "").replace(/-/g, " ") : "",
            item.host,
            when(item.created_at),
            done && state.done ? `${verb.toLowerCase()} ${when(state.done)}` : "",
          ]
            .filter(Boolean)
            .join(" · ")}
        </div>
        {item.intent && !done && <div className="m line-clamp-1">Why saved: {item.intent}</div>}
        {!done && entries && entries.length > 0 && (
          <ul className="relative z-10 mt-2 space-y-px" aria-label="Items in this note">
            {entries.slice(0, 5).map((e) => (
              <li key={e.id}>
                <button
                  type="button"
                  onClick={(ev) => (ev.preventDefault(), mind.entry(e.id, true))}
                  aria-label={`Mark done: ${e.text}`}
                  className="flex min-h-11 w-full items-start gap-2 rounded px-1 py-1 text-left text-[14px] text-soft hover:text-ink"
                >
                  <Circle className="mt-0.5 size-4 shrink-0 text-mut" aria-hidden />
                  <span className="line-clamp-2">{e.text}</span>
                </button>
              </li>
            ))}
            {entries.length > 5 && <li className="ml-7 text-[13px] text-mut">{entries.length - 5} more in the note</li>}
          </ul>
        )}
      </Link>
      {href && (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open the original of ${title}`}
          title="Open the original"
          className="relative z-10 grid size-11 shrink-0 place-items-center rounded-md text-mut hover:text-ink"
        >
          <ExternalLink className="size-4" aria-hidden />
        </a>
      )}
      <MoveMenu placed={placed} size="iconSm" />
    </li>
  );
}
