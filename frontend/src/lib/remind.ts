/** Reminder dates. A day is sent as local midnight with its offset, so "Tue" means Tuesday where you are. */
const label = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });

const pad = (n: number) => String(n).padStart(2, "0");

/** Local midnight of the day `days` after `from`, as an ISO time with the local offset. */
export function dayAt(from: Date, days = 0): string {
  const d = new Date(from.getFullYear(), from.getMonth(), from.getDate() + days);
  const off = -d.getTimezoneOffset();
  const sign = off >= 0 ? "+" : "-";
  const abs = Math.abs(off);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T00:00:00${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

/** The `yyyy-mm-dd` of a date input as local midnight; null when the value is not a date. */
export function fromInput(v: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(d.getTime()) || d.getDate() !== Number(m[3]) ? null : dayAt(d);
}

/** A stored reminder as the local `yyyy-mm-dd` a date input shows. */
export function toInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "Tue 9 Dec". */
export const remindDay = (iso: string) => label.format(new Date(iso)).replace(",", "");

/** "I'll bring this back on Tue 9 Dec." */
export const remindLine = (iso: string) => `I'll bring this back on ${remindDay(iso)}.`;
