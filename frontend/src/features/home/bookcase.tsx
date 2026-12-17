import { Link } from "react-router";
import { cleanTitle, plural } from "@/lib/format";
import type { ShelfData } from "@/lib/shelf-data";

const SPINES = ["#1f4d3a", "#6b2230", "#2d3a5c", "#8a6d2f", "#5a4a3a", "#3b5a66", "#4a3a5c", "#5f7040", "#8a3a2a", "#55584f"];
const BOOKS = 6;

/** The same shelf keeps its colour wherever it is drawn. */
export const shelfTint = (data: ShelfData, id: string) => SPINES[Math.max(0, data.shelves.findIndex((s) => s.id === id)) % SPINES.length]!;

/** One wooden bookcase: each compartment is a shelf of titled spines with its name on the board. */
export function Bookcase({ data }: { data: ShelfData }) {
  const filled = data.shelves.map((shelf) => ({ shelf, notes: data.byShelf.get(shelf.id) ?? [] })).filter((x) => x.notes.length > 0);
  return (
    <nav className="bookcase" aria-label="Your shelves">
      {filled.map(({ shelf, notes }, i) => (
        <Link
          key={shelf.id}
          to={`/shelf/${shelf.id}`}
          aria-label={`${shelf.name}, ${plural(notes.length, "save")}`}
          style={{ "--tint": shelfTint(data, shelf.id) } as React.CSSProperties}
        >
          <span className="books" aria-hidden="true">
            {notes.slice(0, BOOKS).map((p, n) => (
              <i key={p.item.id} style={{ height: 96 + (((n + i) * 7) % 17) }}>
                {cleanTitle(p.item.title, p.item.lead ?? p.item.host)}
              </i>
            ))}
          </span>
          <span className="plate" aria-hidden="true">
            <b>{shelf.name}</b>
            <span>{notes.length}</span>
          </span>
        </Link>
      ))}
    </nav>
  );
}
