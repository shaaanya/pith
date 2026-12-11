import { describe, expect, it } from "vitest";
import { listChecks, placeChecks } from "./sentences";

const bad = (text: string, cites: number[]) => ({ text, cites, status: "unverified" });
const ok = (text: string, cites: number[]) => ({ text, cites, status: "mechanically matched" });

describe("placeChecks", () => {
  it("puts one note under an unverified sentence and none under a matched one", () => {
    const text = "Dough needs 70% water [1]. The oven is 230 C [2]. Bake for 40 minutes [2].";
    const blocks = placeChecks(text, [ok("Dough needs 70% water.", [1]), bad("The oven is 230 C.", [2]), ok("Bake for 40 minutes.", [2])]);
    expect(blocks).toEqual([
      { text: "Dough needs 70% water [1]. The oven is 230 C [2].", note: "check this against [2]" },
      { text: "Bake for 40 minutes [2].", note: null },
    ]);
  });

  it("shares one note across neighbours with the same issue and sources", () => {
    const blocks = placeChecks("A one [2]. B two [2]. C three [1].", [bad("A one.", [2]), bad("B two.", [2]), bad("C three.", [1])]);
    expect(blocks?.map((b) => b.note)).toEqual(["check these against [2]", "check this against [1]"]);
  });

  it("says plainly when a sentence cites nothing", () => {
    const blocks = placeChecks("A bare claim here.", [bad("A bare claim here.", [])]);
    expect(blocks?.[0]?.note).toBe("No source is cited for this.");
  });

  it("returns no blocks with notes when nothing is flagged", () => {
    const blocks = placeChecks("Fine claim [1].", [ok("Fine claim.", [1])]);
    expect(blocks).toEqual([{ text: "Fine claim [1].", note: null }]);
  });

  it("gives up cleanly when a checked sentence cannot be found", () => {
    expect(placeChecks("Something else entirely.", [bad("A claim.", [1])])).toBeNull();
    expect(listChecks([bad("A claim.", [1]), ok("Fine.", [1])])).toEqual(["“A claim.”: check this against [1]"]);
  });

  it("places a note by the sentence's offsets, even when two sentences read the same", () => {
    const text = "Rent is due [1].\nRent is due [2].";
    const flagged = { ...bad("Rent is due.", [2]), start: 17, end: 33 };
    const first = { ...ok("Rent is due.", [1]), start: 0, end: 16 };
    expect(placeChecks(text, [first, flagged])).toEqual([
      { text: "Rent is due [1].\nRent is due [2].", note: "check this against [2]" },
    ]);
    expect(placeChecks(text, [{ ...bad("Rent is due.", [1]), start: 0, end: 16 }, { ...ok("Rent is due.", [2]), start: 17, end: 33 }])).toEqual([
      { text: "Rent is due [1].", note: "check this against [1]" },
      { text: "Rent is due [2].", note: null },
    ]);
  });

  it("gives up when an offset points at no sentence", () => {
    expect(placeChecks("One claim [1].", [{ ...bad("One claim.", [1]), start: 5, end: 9 }])).toBeNull();
  });
});
