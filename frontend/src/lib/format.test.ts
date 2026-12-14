import { leadOf } from "@/features/home/worth-doing";
import type { Placed } from "@/lib/shelves";
import { cleanTitle, clip, plainMd, urlLabel, byMonth } from "./format";

// The same cases as tests/test_display.py, so the frontend and backend helpers agree.
describe("plain titles and leads", () => {
  it.each([
    ["**Bold** and [a link](https://x.test)", "Bold and a link"],
    ["## A heading with `code`", "A heading with code"],
    ["> quoted __words__", "quoted words"],
    ["![a picture](https://x.test/p.png) after", "after"],
    ["snake_case stays", "snake_case stays"],
  ])("plainMd(%j) keeps only the words", (text, want) => {
    expect(plainMd(text)).toBe(want);
  });

  it.each([
    ["short", 10, "short"],
    ["  padded  ", 10, "padded"],
    ["hello world this is long", 12, "hello world…"],
    ["one two three", 8, "one two…"],
    ["a · b · c d e f", 9, "a · b…"],
    ["abcdefghijklmnop", 8, "abcdefg…"],
  ])("clip(%j, %i) cuts at a word boundary", (text, n, want) => {
    expect(clip(text, n)).toBe(want);
    expect(clip(text, n).length).toBeLessThanOrEqual(n);
  });

  it("never ends mid-word", () => {
    const text = "Quokkas are small marsupials from Australia that live on Rottnest Island";
    for (let n = "Quokkas".length + 1; n < text.length; n++) {
      const out = clip(text, n);
      expect(out.endsWith("…")).toBe(true);
      expect(text.split(" ")).toContain(out.slice(0, -1).split(" ").pop());
    }
  });

  it.each([
    ["https://www.example.com/blog/2026/a-post/?utm_source=x#top", "example.com · blog/2026/a-post"],
    ["https://example.com/", "example.com"],
    ["https://example.com/a/very/long/path/that/goes/on/and/on", "example.com · a/very/long/path/that/goes/o…"],
  ])("urlLabel(%j) is host and path", (url, want) => {
    expect(urlLabel(url)).toBe(want);
  });

  it("cleans markdown and bare-URL titles, and clips a long fallback at a word", () => {
    expect(cleanTitle("**Bold** and [a link](https://x.test)")).toBe("Bold and a link");
    expect(cleanTitle("https://www.example.com/blog/2026/a-post/?utm_source=x")).toBe("example.com · blog/2026/a-post");
    expect(cleanTitle("See https://example.com for more")).toBe("See https://example.com for more");
    const fallback = cleanTitle("Summary", "word ".repeat(40));
    expect(fallback.endsWith("word…")).toBe(true);
  });

  it("drops a repeated title from the lead only when the title ends on a word", () => {
    const placed = (title: string, lead: string) => ({ item: { title, lead } }) as unknown as Placed;
    expect(leadOf(placed("Keep 50g starter and feed it", "Keep 50g starter and feed it · It doubles in hours"))).toBe(
      "It doubles in hours",
    );
    expect(leadOf(placed("Keep 50g starter and feed the s", "Keep 50g starter and feed the starter daily"))).toBe(
      "Keep 50g starter and feed the starter daily",
    );
  });
});

describe("byMonth", () => {
  it("groups in the given order and names the year only when it is not this one", () => {
    const now = new Date("2026-12-14T12:00:00Z");
    const dates = ["2026-12-02T12:00:00Z", "2026-11-20T12:00:00Z", "2026-12-01T12:00:00Z", "2025-12-05T12:00:00Z"];
    expect(byMonth(dates, (d) => d, now)).toEqual([
      ["December", [dates[0], dates[2]]],
      ["November", [dates[1]]],
      ["December 2025", [dates[3]]],
    ]);
  });
});
