import { useState } from "react";
import { dayAt, fromInput, remindDay, remindLine, toInput } from "@/lib/remind";
import { cn } from "@/lib/utils";
import { Pop, PopContent, PopTrigger } from "./overlay";
import { useToast } from "./toast";

const option = "flex w-full items-center justify-between gap-4 rounded-md px-2.5 py-1.5 text-left text-[13.5px] hover:bg-panel";

/**
 * "Remind me…": Tomorrow, Next week, a date, and Clear once a date is set.
 * `at` is the current reminder; `onSet` sends the new one (an ISO time, or null to clear).
 */
export function RemindMe({
  at,
  onSet,
  what,
  className,
}: {
  at: string | null | undefined;
  onSet: (at: string | null) => unknown;
  /** Names the thing for screen readers, e.g. the entry text. */
  what?: string;
  className?: string;
}) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const now = new Date();
  const first = toInput(dayAt(now, 1));
  const shown = at ? `Back on ${remindDay(at)}` : "Remind me…";
  const set = (v: string | null) => {
    setOpen(false);
    void onSet(v);
    toast(v ? remindLine(v) : "Reminder cleared.");
  };
  const choices = [
    { label: "Tomorrow", at: dayAt(now, 1) },
    { label: "Next week", at: dayAt(now, 7) },
  ];
  return (
    <Pop open={open} onOpenChange={setOpen}>
      <PopTrigger asChild>
        <button type="button" className={className} aria-label={what ? `${shown}: ${what}` : undefined}>
          {shown}
        </button>
      </PopTrigger>
      <PopContent className="w-64">
        <p className="px-2.5 pt-1 pb-1.5 text-[11.5px] text-mut">Bring this back on</p>
        {choices.map((c) => (
          <button key={c.label} type="button" className={option} onClick={() => set(c.at)}>
            {c.label}
            <span className="text-[12.5px] text-mut">{remindDay(c.at)}</span>
          </button>
        ))}
        <label className={cn(option, "cursor-default hover:bg-transparent")}>
          A date
          <input
            type="date"
            aria-label="Pick a date"
            min={first}
            defaultValue={toInput(at)}
            onChange={(e) => {
              // typing a year passes through 0002, 0020…: only a day from tomorrow on is a choice
              const v = e.target.value >= first ? fromInput(e.target.value) : null;
              if (v) set(v);
            }}
            className="h-8 rounded-md border border-line bg-paper px-1.5 text-[13px]"
          />
        </label>
        {at && (
          <button type="button" className={cn(option, "text-mut")} onClick={() => set(null)}>
            Clear
          </button>
        )}
      </PopContent>
    </Pop>
  );
}
