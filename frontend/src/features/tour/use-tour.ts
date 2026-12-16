import { useSyncExternalStore } from "react";
import { read, remove, write } from "@/lib/local";

const KEY = "pith.tour";

type State = { open: boolean; index: number };
let state: State = { open: false, index: 0 };
const listeners = new Set<() => void>();
const set = (next: State) => {
  state = next;
  listeners.forEach((l) => l());
};

export const tourDone = () => read(KEY) === "done";

/** Replay from the first step. */
export function startTour() {
  remove(KEY);
  set({ open: true, index: 0 });
}
/** Close the tour and remember it, so it never starts by itself again in this browser. */
export function endTour() {
  write(KEY, "done");
  set({ open: false, index: 0 });
}
export const goTo = (index: number) => set({ open: true, index });

export function useTour(): State {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => void listeners.delete(l);
    },
    () => state,
  );
}
