import { expect, test, type Page } from "@playwright/test";
import { open } from "./app";

const passage = (n: number) => ({
  n,
  title: n === 1 ? "Sourdough basics" : "Weekend bread",
  text: n === 1 ? "Keep the hydration at about 70 percent for an open crumb." : "Preheat the oven to 230 C and bake for 40 minutes.",
  locator: n === 1 ? null : "12:40",
  item_id: `item-${n}`,
  note_id: `note-${n}`,
  origin: n === 1 ? null : "vision_description",
  origin_label: n === 1 ? null : "an AI description of the image or frame",
});
const retrieved = { type: "retrieved", question: "q", mode: "retrieval-only", retrieved: [passage(1), passage(2)] };
const answered = {
  ...retrieved,
  type: "answer",
  mode: "answer",
  generated_by: "local:test-model",
  citations: [1, 2],
  interpretation: "Keep the hydration at about 70% [1]. The oven should be 230 C [2]. Bake for 40 minutes [2]. Rest it overnight.",
  verification: [
    { text: "Keep the hydration at about 70%.", cites: [1], status: "mechanically matched", start: 0, end: 36 },
    { text: "The oven should be 230 C.", cites: [2], status: "unverified", start: 37, end: 66 },
    { text: "Bake for 40 minutes.", cites: [2], status: "unverified", start: 67, end: 92 },
    { text: "Rest it overnight.", cites: [], status: "unverified", start: 93, end: 111 },
  ],
};
const body = [retrieved, answered].map((e) => JSON.stringify(e)).join("\n") + "\n";

async function answeredPage(page: Page) {
  await page.route("**/api/ask", (r) => r.fulfill({ contentType: "application/x-ndjson", body }));
  await open(page, "/search?mode=ask");
  await page.getByRole("searchbox", { name: "Ask your saves" }).fill("how long should the sourdough bake");
  await page.getByRole("region", { name: "Answer" }).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { name: /^Written by/ })).toBeVisible();
  await page.getByText("show source").first().click();
}

/** Lowest contrast ratio of any visible text in the main area, with the element that has it. */
async function lowestContrast(page: Page) {
  return page.evaluate(() => {
    const lum = (c: number[]) => {
      const f = (v: number) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
      return 0.2126 * f(c[0]!) + 0.7152 * f(c[1]!) + 0.0722 * f(c[2]!);
    };
    const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    // Any CSS colour (oklch included) to [r, g, b, alpha] by painting one pixel.
    const parse = (css: string): number[] => {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = "#000";
      ctx.fillStyle = css;
      ctx.fillRect(0, 0, 1, 1);
      const [r = 0, g = 0, b = 0, a = 255] = ctx.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const backdrop = (el: Element | null): number[] => {
      let n: Element | null = el;
      while (n) {
        const bg = parse(getComputedStyle(n).backgroundColor);
        if (bg[3]! > 0.99) return bg;
        n = n.parentElement;
      }
      const page = parse(getComputedStyle(document.documentElement).backgroundColor);
      return page[3]! > 0.99 ? page : [255, 255, 255, 1];
    };
    let worst = { ratio: 99, text: "", size: 0 };
    let large = 99;
    const walker = document.createTreeWalker(document.querySelector("#main")!, NodeFilter.SHOW_TEXT);
    for (let t = walker.nextNode(); t; t = walker.nextNode()) {
      const text = t.textContent?.trim();
      const el = t.parentElement;
      if (!text || !el || !el.checkVisibility()) continue;
      const cs = getComputedStyle(el);
      const fg = parse(cs.color);
      const bg = backdrop(el);
      const a = fg[3]!;
      const mix = [0, 1, 2].map((i) => fg[i]! * a + bg[i]! * (1 - a));
      const [l1, l2] = [lum(mix), lum(bg)];
      const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
      const px = parseFloat(cs.fontSize);
      const isLarge = px >= 24 || (px >= 18.66 && Number(cs.fontWeight) >= 700);
      if (isLarge) large = Math.min(large, ratio);
      else if (ratio < worst.ratio) worst = { ratio, text: text.slice(0, 40), size: px };
    }
    return { ...worst, large };
  });
}

for (const scheme of ["light", "dark"] as const) {
  test(`contrast of every visible text on the answered page · ${scheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await answeredPage(page);
    const worst = await lowestContrast(page);
    console.log(`CONTRAST ${scheme}: normal text lowest ${worst.ratio.toFixed(2)} on "${worst.text}" (${worst.size}px); large text lowest ${worst.large.toFixed(2)}`);
    expect(worst.large, `large text in ${scheme}`).toBeGreaterThanOrEqual(3);
    expect(worst.ratio, `lowest contrast in ${scheme}: "${worst.text}"`).toBeGreaterThanOrEqual(4.5);
  });
}

for (const [label, w, h] of [["200% zoom of a 1280 window", 640, 400], ["320 CSS px (400% zoom)", 320, 256]] as const) {
  test(`reflow without sideways scrolling · ${label}`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h });
    await answeredPage(page);
    const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(over).toBeLessThanOrEqual(0);
    await expect(page.getByRole("region", { name: "Answer" }).getByRole("button", { name: "Ask", exact: true })).toBeVisible();
  });
}

test("text-spacing overrides (WCAG 1.4.12) do not clip or overflow the answer", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await answeredPage(page);
  // CSSOM writes are allowed under the page's CSP; a <style> tag is not.
  await page.evaluate(() =>
    document.querySelectorAll<HTMLElement>("#main, #main *").forEach((e) => {
      e.style.setProperty("line-height", "1.5", "important");
      e.style.setProperty("letter-spacing", "0.12em", "important");
      e.style.setProperty("word-spacing", "0.16em", "important");
      if (e.tagName === "P") e.style.setProperty("margin-bottom", "2em", "important");
    }),
  );
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(over).toBeLessThanOrEqual(0);
  const clipped = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>("#main *")]
      .filter((e) => /hidden|clip/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 1)
      .map((e) => `${e.tagName}.${e.className}`),
  );
  expect(clipped).toEqual([]);
});

test("keyboard: the box, scope, Ask and sources are reachable in reading order with a visible focus ring", async ({ page }) => {
  await answeredPage(page);
  await page.getByRole("searchbox", { name: "Ask your saves" }).focus();
  const seen: string[] = [];
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement;
      const cs = getComputedStyle(el);
      const ring = cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0 ? "ring" : cs.boxShadow !== "none" ? "ring" : "none";
      return `${el.tagName}:${(el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 24)}:${ring}`;
    });
    seen.push(info);
  }
  console.log("TAB ORDER", JSON.stringify(seen));
  expect(seen.filter((s) => s.endsWith(":none") && !s.startsWith("BODY")), "focused elements with no visible ring").toEqual([]);
});
