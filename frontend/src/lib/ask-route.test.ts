import { describe, expect, it } from "vitest";
import { askRoute, libraryEmpty } from "./ask-route";
import type { AppState } from "./schemas";

const state = (over: Partial<AppState>): AppState => ({ counts: {}, jobs: {}, items: 3, backends: [], allow_remote: false, ...over });
const be = (name: string, locality: string, tasks: string[], extra = {}) => ({ name, locality, tasks, type: "fake", ...extra });

describe("askRoute", () => {
  it("claims nothing until the server has answered", () => {
    expect(askRoute(undefined)).toBeNull();
  });
  it("says a local model stays on this computer", () => {
    expect(askRoute(state({ backends: [be("ollama", "local", ["answer"])] }))?.kind).toBe("local");
  });
  it("names the cloud backend that will see the question", () => {
    const r = askRoute(state({ backends: [be("gemini", "remote", ["answer"])] }));
    expect(r?.kind).toBe("remote");
    expect(r?.sentence).toContain("gemini");
  });
  it("tells a held-back cloud model from no model", () => {
    expect(askRoute(state({ backends: [be("gemini", "remote", [], { blocked_reason: "remote blocked" })] }))?.kind).toBe("blocked");
    expect(askRoute(state({ backends: [be("heuristic", "local", ["answer"], { type: "heuristic" })] }))?.kind).toBe("none");
  });
});

describe("libraryEmpty", () => {
  it("is true only with no notes and nothing in progress", () => {
    expect(libraryEmpty(state({ items: 0 }))).toBe(true);
    expect(libraryEmpty(state({ items: 0, counts: { processing: 1 } }))).toBe(false);
    expect(libraryEmpty(state({ items: 2 }))).toBe(false);
    expect(libraryEmpty(undefined)).toBe(false);
  });
});
