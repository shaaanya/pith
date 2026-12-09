import { describe, expect, it } from "vitest";
import { deepLink, niceLocator } from "./reader";

describe("niceLocator", () => {
  it("labels a machine reading as unchecked, with or without a position", () => {
    expect(niceLocator("vision")).toBe("AI reading, not checked");
    expect(niceLocator("t=30;vision")).toBe("0:30 · AI reading, not checked");
    expect(niceLocator("page=4;vision")).toBe("p. 4 · AI reading, not checked");
  });
  it("keeps the plain position for text read from the source", () => {
    expect(niceLocator("t=75;ocr")).toBe("1:15");
    expect(niceLocator("page=4;table=2")).toBe("p. 4");
    expect(niceLocator("ocr")).toBe("text in the picture");
    expect(niceLocator("char=0-9")).toBe("passage");
  });
  it("still opens the right place", () => {
    expect(deepLink("youtube", "https://youtu.be/x", "t=30;vision")).toContain("t=30s");
    expect(deepLink("web", "https://e.com/a.pdf", "page=4;vision")).toBe("https://e.com/a.pdf#page=4");
  });
});
