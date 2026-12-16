import { beforeEach, describe, expect, it } from "vitest";
import { endTour, goTo, startTour, tourDone } from "./use-tour";

beforeEach(() => localStorage.clear());

describe("tour state", () => {
  it("remembers done after finish or skip, and replay starts over", () => {
    expect(tourDone()).toBe(false);
    startTour();
    goTo(2);
    endTour();
    expect(tourDone()).toBe(true);
    startTour();
    expect(tourDone()).toBe(false);
  });

  it("survives storage that throws", () => {
    const real = Storage.prototype.setItem;
    Storage.prototype.setItem = () => {
      throw new Error("blocked");
    };
    try {
      expect(() => endTour()).not.toThrow();
    } finally {
      Storage.prototype.setItem = real;
    }
  });
});
