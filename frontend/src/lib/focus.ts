/** Focus mode: Home shows one thing and the rest of the app steps back. Remembered per browser. */
import { useSyncExternalStore } from "react";
import { read, write } from "./local";

const KEY = "pith.focus";
let on = read(KEY) === "1";
const listeners = new Set<() => void>();

export function setFocusMode(next: boolean): void {
  on = next;
  write(KEY, next ? "1" : "");
  listeners.forEach((l) => l());
}

export const useFocusMode = (): boolean =>
  useSyncExternalStore(
    (l) => (listeners.add(l), () => void listeners.delete(l)),
    () => on,
    () => false,
  );
