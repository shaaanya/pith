import { expect, test, type Page } from "@playwright/test";

const TOKEN = "e2e-token-0123456789";
const headers = { "X-Token": TOKEN };
let errors: string[] = [];

async function open(page: Page, hash = "/") {
  await page.goto(`/?token=${TOKEN}`);
  await page.goto(`/#${hash}`);
  await expect(page.locator("#main")).toBeVisible();
}

test.beforeEach(({ page }) => {
  errors = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
});
test.afterEach(() => expect(errors, "console errors / CSP violations").toEqual([]));

// Seeded in e2e/seed.py: a Markdown title, a bare-URL title and a lead whose 220th character is mid-word.
const SEEDED = [
  { starts: "**Bold**", title: "Bold and a link" },
  { starts: "https://www.example.com/articles/", title: "example.com · articles/slow-cooking-beans" },
  { starts: "Bread dough hydration", title: "Bread dough hydration" },
];

test("Markdown, bare-URL titles and long leads read as clean text on Home and in the Library", async ({ page }) => {
  const { request } = page.context();
  const items: { id: string; title: string }[] = [];
  for (const topic of ["baking", "food"])
    items.push(...(await (await request.get(`/api/library?topic=${topic}&limit=100`, { headers })).json()).items);
  const ids = SEEDED.map((s) => items.find((i) => i.title.startsWith(s.starts))?.id ?? "");
  expect(ids.every(Boolean)).toBe(true);
  const raw = /\*\*|\]\(|https?:\/\//;

  await open(page, "/library?by=notes&topic=baking");
  const rows = page.getByTestId("note-row");
  await expect(rows.filter({ hasText: "Bold and a link" })).toBeVisible();
  await expect(rows.filter({ hasText: "Bread dough hydration" })).toBeVisible();
  for (const text of await rows.allInnerTexts()) expect(text).not.toMatch(raw);
  await open(page, "/library?by=notes&topic=food");
  await expect(rows.filter({ hasText: SEEDED[1]!.title })).toBeVisible();
  for (const text of await rows.allInnerTexts()) expect(text).not.toMatch(raw);

  try {
    // A past reminder puts each seeded note in Up next, with its lead shown under the title.
    for (const [n, id] of ids.entries()) {
      expect((await request.patch(`/api/items/${id}`, { headers, data: { remind_at: "2026-01-05T09:00:00Z" } })).ok()).toBeTruthy();
      await open(page);
      const up = page.getByRole("region", { name: "Up next" });
      await expect(up.getByRole("link", { name: SEEDED[n]!.title, exact: true })).toBeVisible();
      expect(await up.innerText()).not.toMatch(raw);
      if (n === 2) {
        const lead = (await up.locator(".ex").innerText()).trim();
        expect(lead).toMatch(/ by hand…$/); // the 220th character falls inside "without": the cut lands on the word before
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.screenshot({ path: "test-results/clean-text-home-1440.png" });
        await page.setViewportSize({ width: 390, height: 844 });
        await page.screenshot({ path: "test-results/clean-text-home-390.png", fullPage: true });
      }
      await request.patch(`/api/items/${id}`, { headers, data: { remind_at: null } });
    }
  } finally {
    for (const id of ids) await request.patch(`/api/items/${id}`, { headers, data: { remind_at: null } });
  }
});
