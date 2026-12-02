import { Flag } from "lucide-react";
import { Link } from "react-router";
import { cleanTitle, sourceOf, takeawayOf, when } from "@/lib/format";
import { isNew } from "@/lib/local";
import type { LibraryItem } from "@/lib/schemas";
import { cn } from "@/lib/utils";
import { Checkbox } from "./ui";

/** A library row, from mock B: the title in serif, one quiet line under it. The whole row opens the note. */
export function NoteRow({
  item,
  selected,
  onSelect,
  selecting,
  active,
}: {
  item: LibraryItem;
  selected?: boolean;
  onSelect?: (id: string, on: boolean) => void;
  selecting?: boolean;
  active?: boolean;
}) {
  const fresh = isNew(item.created_at);
  const title = cleanTitle(item.title, item.lead ?? item.host);
  const takeaway = takeawayOf(item.takeaway, title);
  return (
    <div data-testid="note-row" className={cn("row flat group", selected && "bg-acc-tint/50", active && "bg-side")}>
      {onSelect && (
        <div
          className={cn(
            "relative z-10 pt-1 pointer-coarse:-m-2.5 pointer-coarse:p-2.5",
            !selecting && "md:absolute md:top-5 md:left-0 md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100",
          )}
        >
          <Checkbox checked={!!selected} onCheckedChange={(c) => onSelect(item.id, c === true)} aria-label={`Select ${title}`} />
        </div>
      )}
      <Link to={`/note/${item.id}`} className="grow" data-row-link>
        <h3>
          {fresh && <span className="mr-2 inline-block size-2 rounded-full bg-acc align-middle" title="New since your last visit" role="img" aria-label="New" />}
          {title}
          {item.flagged && <Flag className="ml-2 inline size-3.5 text-warn" aria-label="Flagged" />}
        </h3>
        {takeaway && <p data-testid="takeaway" className="clamp-words mt-1 text-[15px] text-soft [--lines:1]">{takeaway}</p>}
        <div className="m">{[sourceOf(item), when(item.created_at)].filter(Boolean).join(" · ")}</div>
        {item.intent && <div className="m line-clamp-1">Why saved: {item.intent}</div>}
      </Link>
    </div>
  );
}
