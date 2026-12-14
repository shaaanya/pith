import { useState, type ReactNode } from "react";
import { byMonth, plural } from "@/lib/format";

/**
 * A long shelf, folded by the month each save arrived: only the newest is open, so there is little to read at once.
 * While searching, every month with a match opens. Rows are drawn only for open months.
 */
export function Months<T>({
  items,
  dateOf,
  row,
  label,
  searching,
}: {
  items: T[];
  dateOf: (item: T) => string;
  row: (item: T) => ReactNode;
  label: string;
  searching: boolean;
}) {
  // What the person opened or closed themselves; everything else follows the default.
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  return (
    <>
      {byMonth(items, dateOf).map(([month, list], i) => {
        const open = searching || (chosen[month] ?? i === 0);
        return (
          <details
            className="month"
            key={month}
            open={open}
            onToggle={(e) => {
              const now = e.currentTarget.open;
              if (!searching && now !== open) setChosen((c) => ({ ...c, [month]: now }));
            }}
          >
            <summary>
              <b>{month}</b>
              <span>{plural(list.length, "save")}</span>
            </summary>
            {open && (
              <ul className="rows" aria-label={`${label}, ${month}`}>
                {list.map(row)}
              </ul>
            )}
          </details>
        );
      })}
    </>
  );
}
