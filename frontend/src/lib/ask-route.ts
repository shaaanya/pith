import type { AppState } from "@/lib/schemas";

/** Where the answer will be written, from the server's own routing: the sentence shown before a question is sent. */
export type AskRoute = { kind: "local" | "remote" | "blocked" | "none"; sentence: string };

/** Null while the server has not said (the state failed to load): nothing is claimed then. */
export function askRoute(state: AppState | undefined): AskRoute | null {
  if (!state) return null;
  const answering = state.backends.filter((b) => b.tasks.includes("answer") && b.type !== "heuristic");
  const first = answering[0];
  if (!first) {
    const held = state.backends.some((b) => b.locality === "remote" && b.blocked_reason);
    return held
      ? { kind: "blocked", sentence: "A cloud model is set up but turned off, so Ask will show matching passages only." }
      : { kind: "none", sentence: "No model is set up, so Ask will show matching passages only." };
  }
  if (first.locality === "remote") {
    return { kind: "remote", sentence: `To write the answer, Pith sends your question and the matching passages to ${first.name}.` };
  }
  return { kind: "local", sentence: "The answer is written on this computer. Nothing leaves it." };
}

/** True when the library is known to hold no notes and nothing is still being read. */
export function libraryEmpty(state: AppState | undefined): boolean {
  if (!state || state.items > 0) return false;
  const busy = (state.counts.pending ?? 0) + (state.counts.processing ?? 0) + (state.counts.new ?? 0);
  return busy === 0;
}
