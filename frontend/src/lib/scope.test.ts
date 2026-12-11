import { describe, expect, it } from "vitest";
import { isEverything, scopeBody, scopeFromParams, scopeProblem, scopeSentence, sinceLabel, withoutScope } from "./scope";

const from = (q: string) => scopeFromParams(new URLSearchParams(q));

describe("scope from the address", () => {
  it("reads every field and nothing else", () => {
    const s = from("mode=ask&shelf=recipes&group=g1&topic=bread&kind=note&since=2025-11-01&ids=a,b&q=secret");
    expect(s).toEqual({ shelf: "recipes", group: "g1", topic: "bread", kind: "note", since: "2025-11-01", ids: ["a", "b"] });
  });

  it("is Everything with no parameters and sends no scope", () => {
    const s = from("mode=ask");
    expect(isEverything(s)).toBe(true);
    expect(scopeBody(s)).toBeUndefined();
    expect(scopeSentence(s)).toBe("Looking in: Everything.");
  });

  it("builds exactly the chosen fields for the request", () => {
    expect(scopeBody(from("shelf=recipes&since=2025-11-01"))).toEqual({ shelves: ["recipes"], since: "2025-11-01" });
    expect(scopeBody(from("ids=n1"))).toEqual({ item_ids: ["n1"] });
  });

  it("widening removes every scope parameter and keeps the rest", () => {
    const n = withoutScope(new URLSearchParams("mode=ask&shelf=a&group=b&topic=c&kind=note&since=2025-01-01&ids=x"));
    expect(n.toString()).toBe("mode=ask");
  });
});

describe("scope sentence", () => {
  it("names where, then kind, then date", () => {
    const s = scopeSentence(from("shelf=r&kind=note&since=2025-11-01"), { shelf: "Recipes" });
    expect(s).toBe("Looking in: Recipes shelf, notes only, since 1 Nov 2025.");
  });

  it("names one note by title and several by count only", () => {
    expect(scopeSentence(from("ids=a"), { note: "Postgres replication" })).toBe("Looking in: this note, “Postgres replication”.");
    expect(scopeSentence(from("ids=a,b,c"))).toBe("Looking in: 3 notes you chose.");
  });

  it("shows an unusable scope as unavailable, never as Everything", () => {
    expect(scopeSentence(from("shelf=gone"), { shelf: null })).toBe("Looking in: a shelf that is not available.");
    expect(scopeSentence(from("since=nope"))).toBe("Looking in: a date that is not valid.");
  });
});

describe("scope problems", () => {
  it("explains each unusable part in plain words", () => {
    expect(scopeProblem(from("shelf=x"), { shelf: null })).toBe("That shelf no longer exists.");
    expect(scopeProblem(from("group=x"), { group: null })).toBe("That group no longer exists.");
    expect(scopeProblem(from("topic=x"), { topic: null })).toBe("That topic no longer exists.");
    expect(scopeProblem(from("ids=x"), { note: null })).toBe("This note is no longer available.");
    expect(scopeProblem(from("since=2025-13-40"), {})).toBe("That date is not valid.");
    expect(scopeProblem(from("kind=segment"), {})).toMatch(/cannot look at only that kind/);
  });

  it("is quiet while names are still loading and for a good scope", () => {
    expect(scopeProblem(from("shelf=x"), {})).toBeNull();
    expect(scopeProblem(from("shelf=x&since=2025-02-28&kind=note"), { shelf: "X" })).toBeNull();
  });

  it("rejects dates that do not exist", () => {
    expect(sinceLabel("2025-02-30")).toBeNull();
    expect(sinceLabel("1 Nov")).toBeNull();
    expect(sinceLabel("2025-11-01")).toBe("1 Nov 2025");
  });
});
