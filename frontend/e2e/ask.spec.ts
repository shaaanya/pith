import { expect, test, type Page, type Request } from "@playwright/test";
import { axeViolations, open, TOKEN } from "./app";

// Like the shared guard, except that the browser's own note about an HTTP error status is allowed:
// two journeys here deliberately make the server answer 404 and 500.
let errors: string[] = [];
test.beforeEach(({ page }) => {
  errors = [];
  page.on("console", (m) => m.type() === "error" && !m.text().startsWith("Failed to load resource") && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
});
test.afterEach(() => expect(errors, "console errors / CSP violations").toEqual([]));

const QUESTION = "how long should the sourdough bake";
const SHOTS = process.env.ASK_SHOTS ?? "";
const headers = { "X-Token": TOKEN };

const passage = (n: number, over: object = {}) => ({
  n,
  title: n === 1 ? "Sourdough basics" : "Weekend bread",
  text: n === 1 ? "Keep the hydration at about 70 percent for a open crumb." : "Preheat the oven to 230 C and bake for 40 minutes.",
  locator: n === 1 ? null : "12:40",
  item_id: `item-${n}`,
  note_id: `note-${n}`,
  url: "https://example.com/bread",
  ...over,
});
const retrieved = {
  type: "retrieved",
  question: QUESTION,
  mode: "retrieval-only",
  retrieved: [passage(1), passage(2)],
  warnings: [],
  citations: [],
};
const answered = {
  ...retrieved,
  type: "answer",
  mode: "answer",
  generated_by: "local:test-model",
  citations: [1, 2],
  interpretation: "Keep the hydration at about 70% [1]. The oven should be 230 C [2]. Bake for 40 minutes [2]. Rest it overnight.",
  verification: [
    { text: "Keep the hydration at about 70%.", cites: [1], status: "mechanically matched" },
    { text: "The oven should be 230 C.", cites: [2], status: "unverified" },
    { text: "Bake for 40 minutes.", cites: [2], status: "unverified" },
    { text: "Rest it overnight.", cites: [], status: "unverified" },
  ],
};
const abstained = {
  ...retrieved,
  type: "answer",
  abstained: true,
  message: "Nothing in your notes clearly answers this. These are the closest passages Pith found.",
};
const noModel = {
  ...retrieved,
  type: "answer",
  message: "No model is set up to write answers, so these are the matching passages from your notes.",
};

const ndjson = (...events: object[]) => events.map((e) => JSON.stringify(e)).join("\n") + "\n";

/** Answer every Ask with `events` (or a status), recording the request bodies. */
async function stubAsk(page: Page, reply: object[] | number) {
  const bodies: Array<Record<string, unknown>> = [];
  await page.route("**/api/ask", async (route) => {
    bodies.push(route.request().postDataJSON());
    if (typeof reply === "number") await route.fulfill({ status: reply, json: { error: "x" } });
    else await route.fulfill({ status: 200, contentType: "application/x-ndjson", body: ndjson(...reply) });
  });
  return bodies;
}

const box = (page: Page) => page.getByRole("searchbox", { name: "Ask your saves" });
const answerRegion = (page: Page) => page.getByRole("region", { name: "Answer" });
const scopeLine = (page: Page) => page.getByRole("status").filter({ hasText: "Looking in:" });
const askButton = (page: Page) => answerRegion(page).getByRole("button", { name: "Ask", exact: true });

async function ask(page: Page, text = QUESTION) {
  await box(page).fill(text);
  await askButton(page).click();
}

async function noOverflow(page: Page, label: string) {
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(over, `horizontal overflow ${label}`).toBeLessThanOrEqual(0);
}

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
}

async function firstNote(page: Page) {
  const { request } = page.context();
  return (await (await request.get("/api/library?limit=1", { headers })).json()).items[0] as { id: string; title: string };
}
async function firstShelf(page: Page) {
  const { request } = page.context();
  return (await (await request.get("/api/shelves", { headers })).json()).shelves[0] as { id: string; name: string };
}

test("A · scope: the sentence is always there, narrowing sends the scope, widening removes it", async ({ page }) => {
  const shelf = await firstShelf(page);
  const bodies = await stubAsk(page, [retrieved, answered]);
  await open(page, `/search?mode=ask&shelf=${shelf.id}`);
  await expect(scopeLine(page)).toHaveText(`Looking in: ${shelf.name} shelf.`);
  await ask(page);
  await expect(answerRegion(page).getByText("Written by local:test-model from the passages below.")).toBeVisible();
  expect(bodies[0]).toEqual({ q: QUESTION, scope: { shelves: [shelf.id] } });
  await expect(scopeLine(page)).toHaveText(`Looking in: ${shelf.name} shelf.`);
  await page.getByRole("button", { name: "Widen to everything" }).click();
  await expect(scopeLine(page)).toHaveText("Looking in: Everything.");
  expect(page.url()).not.toContain("shelf=");
  expect(bodies).toHaveLength(1);
  await expect(answerRegion(page).getByText(`Looking in: ${shelf.name} shelf.`)).toBeVisible();
  await ask(page);
  await expect.poll(() => bodies.length).toBe(2);
  expect(bodies[1]).toEqual({ q: QUESTION });
});

test("B · scope: choosing from the Narrow pickers changes the sentence and sends nothing", async ({ page }) => {
  const shelf = await firstShelf(page);
  const bodies = await stubAsk(page, [retrieved, answered]);
  await open(page, "/search?mode=ask");
  await expect(scopeLine(page)).toHaveText("Looking in: Everything.");
  await page.getByText("Narrow", { exact: true }).click();
  await page.getByLabel("Shelf", { exact: true }).selectOption(shelf.id);
  await page.getByLabel("Since", { exact: true }).fill("2025-11-01");
  await expect(scopeLine(page)).toHaveText(`Looking in: ${shelf.name} shelf, since 1 Nov 2025.`);
  expect(page.url()).toContain(`shelf=${shelf.id}`);
  expect(page.url()).toContain("since=2025-11-01");
  expect(bodies).toHaveLength(0);
  await page.reload();
  await expect(scopeLine(page)).toHaveText(`Looking in: ${shelf.name} shelf, since 1 Nov 2025.`);
  await page.getByRole("button", { name: "Widen to everything" }).click();
  await page.reload();
  await expect(scopeLine(page)).toHaveText("Looking in: Everything.");
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toMatch(/shelf|since/);
});

test("C · scope: an unavailable scope is explained, never widened silently, and asks nothing", async ({ page }) => {
  const bodies = await stubAsk(page, [retrieved, answered]);
  await open(page, "/search?mode=ask&shelf=no-such-shelf");
  await expect(page.getByText("That shelf no longer exists.")).toBeVisible();
  await expect(scopeLine(page)).toHaveText("Looking in: a shelf that is not available.");
  await box(page).fill(QUESTION);
  await expect(askButton(page)).toBeDisabled();
  await shot(page, "invalid-scope-1280");
  await page.getByRole("button", { name: "Choose another scope" }).click();
  await expect(page.getByLabel("Shelf", { exact: true })).toBeFocused();
  expect(bodies).toHaveLength(0);
  await page.getByLabel("Shelf", { exact: true }).selectOption("");
  await expect(scopeLine(page)).toHaveText("Looking in: Everything.");
  await expect(askButton(page)).toBeEnabled();
  expect(bodies).toHaveLength(0);

  await open(page, "/search?mode=ask&since=yesterday");
  await expect(page.getByText("That date is not valid.")).toBeVisible();
  await expect(scopeLine(page)).toHaveText("Looking in: a date that is not valid.");
  await page.getByRole("button", { name: "Widen to everything" }).first().click();
  await expect(scopeLine(page)).toHaveText("Looking in: Everything.");
  expect(bodies).toHaveLength(0);
});

test("D · scope: a scope the server turns down shows the same explanation and asks nothing more", async ({ page }) => {
  const shelf = await firstShelf(page);
  const bodies = await stubAsk(page, 404);
  await open(page, `/search?mode=ask&shelf=${shelf.id}`);
  await ask(page);
  await expect(page.getByText("Part of that scope is no longer available.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Choose another scope" })).toBeVisible();
  expect(bodies).toHaveLength(1);
  await expect(page.getByRole("button", { name: "Widen to everything" }).first()).toBeVisible();
  await page.waitForTimeout(500);
  expect(bodies).toHaveLength(1);
});

test("E · per-note Ask: a text link in the note's action row scopes to that note", async ({ page }) => {
  const note = await firstNote(page);
  const bodies = await stubAsk(page, [retrieved, answered]);
  await open(page, `/note/${note.id}`);
  await page.getByRole("toolbar", { name: "Note actions" }).getByRole("link", { name: "Ask about this note" }).click();
  expect(page.url()).toContain(`ids=${note.id}`);
  await expect(scopeLine(page)).toContainText("Looking in: this note");
  await expect(box(page)).toBeFocused();
  await expect.poll(() => bodies.length).toBe(0);
  await ask(page);
  await expect(answerRegion(page).getByRole("heading", { name: /^Written by/ })).toBeVisible();
  expect(bodies[0]).toEqual({ q: QUESTION, scope: { item_ids: [note.id] } });
  await page.getByRole("button", { name: "Widen to everything" }).click();
  expect(page.url()).not.toContain("ids=");
});

test("F · an answer: label above the wording, one muted note per run of unchecked sentences, passages as quotes", async ({ page }) => {
  await stubAsk(page, [retrieved, answered]);
  await open(page, "/search?mode=ask");
  await ask(page);
  const a = answerRegion(page);
  const label = a.getByRole("heading", { name: "Written by local:test-model from the passages below." });
  await expect(label).toBeVisible();
  await expect(label).toBeFocused();
  await expect(a.locator(".chk", { hasText: "Verify here 2" })).toHaveCount(1);
  await expect(a.getByText("No source is cited for this.")).toHaveCount(1);
  await expect(a.locator(".chk", { hasText: "Verify here 1" })).toHaveCount(0);
  await expect(a.getByText("From your saves")).toBeVisible();
  await expect(a.locator("blockquote.quote").first()).toBeVisible();
  await expect(a.getByText("Written by a model. Check the sources before relying on it.")).toBeVisible();
  // The application adds no score, percent, bar or verified label to its own parts.
  const own = await a.locator(".lab, .note, .chk, .link, summary, h3").allTextContents();
  expect(own.join(" | ")).not.toMatch(/verified|matched|confidence|score|%/i);
  await shot(page, "answered-1280");
});

test("G · [n] moves focus to its passage, and show source opens by keyboard with its origin", async ({ page }) => {
  const withVision = {
    ...answered,
    retrieved: [passage(1), passage(2, { origin: "vision_description", origin_label: "an AI description of the image or frame" })],
  };
  await stubAsk(page, [retrieved, withVision]);
  await open(page, "/search?mode=ask");
  await ask(page);
  const a = answerRegion(page);
  await a.getByRole("link", { name: "Source 2" }).first().focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("#excerpt-2")).toBeFocused();
  expect(page.url()).not.toContain("excerpt");
  const summary = a.getByText("show source").nth(1);
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(a.getByText("From an AI description of the image or frame")).toBeVisible();
  await expect(a.locator("#excerpt-2 blockquote.full")).toContainText("Preheat the oven to 230 C");
  await page.keyboard.press("Enter");
  await expect(a.locator("#excerpt-2 blockquote.full")).toBeHidden();
});

test("H · abstained: the server's words, the closest passages, no cited marks, Widen only when narrowed", async ({ page }) => {
  const shelf = await firstShelf(page);
  await stubAsk(page, [{ ...retrieved, abstained: true }, abstained]);
  await open(page, `/search?mode=ask&shelf=${shelf.id}`);
  await ask(page);
  const a = answerRegion(page);
  await expect(a.getByText("Nothing in your notes clearly answers this.", { exact: false })).toBeVisible();
  await expect(a.getByRole("heading", { name: "Closest passages" })).toBeVisible();
  await expect(a.getByRole("list", { name: "Sources" }).getByRole("listitem")).toHaveCount(2);
  await expect(a.getByText("cited")).toHaveCount(0);
  await expect(a.getByRole("link", { name: /^Source \d/ })).toHaveCount(0);
  await expect(a.getByText("No answer was written.")).toHaveCount(0);
  await expect(a.getByRole("button", { name: "Widen to everything" })).toBeVisible();
  await shot(page, "abstained-1280");
  await a.getByRole("button", { name: "Widen to everything" }).click();
  await expect(a.getByRole("button", { name: "Widen to everything" })).toHaveCount(0);
});

test("I · no model: passages stay with a link to settings; a server error offers a retry", async ({ page }) => {
  await stubAsk(page, [retrieved, noModel]);
  await open(page, "/search?mode=ask");
  await ask(page);
  const a = answerRegion(page);
  await expect(a.getByText("No answer was written.")).toBeVisible();
  await expect(a.getByRole("link", { name: "Model settings" })).toBeVisible();
  await expect(a.getByText("From your saves")).toBeVisible();
  await page.unroute("**/api/ask");
  await stubAsk(page, 500);
  await ask(page, `${QUESTION} again`);
  await expect(a.getByRole("alert")).toBeVisible();
  await expect(a.getByRole("button", { name: "Try again" })).toBeVisible();
  await shot(page, "failure-1280");
});

test("J · partial failure: the passages stay when the answer cannot be written", async ({ page }) => {
  await stubAsk(page, [retrieved, { type: "error", message: "Pith could not finish this answer." }]);
  await open(page, "/search?mode=ask");
  await ask(page);
  const a = answerRegion(page);
  await expect(a.getByText("The answer could not be written. These are the passages.")).toBeVisible();
  await expect(a.getByRole("list", { name: "Sources" }).getByRole("listitem")).toHaveCount(2);
  await shot(page, "partial-1280");
});

test("K · Stop keeps the passages that already arrived", async ({ page }) => {
  await page.addInitScript((first) => {
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      if (!url.endsWith("/api/ask")) return real(input, init);
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(new TextEncoder().encode(`${first}\n`));
          init?.signal?.addEventListener("abort", () => c.error(new DOMException("aborted", "AbortError")));
        },
      });
      return new Response(body, { status: 200, headers: { "Content-Type": "application/x-ndjson" } });
    };
  }, JSON.stringify(retrieved));
  await open(page, "/search?mode=ask");
  await ask(page);
  const a = answerRegion(page);
  await expect(a.getByRole("list", { name: "Sources" })).toBeVisible();
  await a.getByRole("button", { name: "Stop", exact: true }).click();
  await expect(a.getByText("Stopped. Pith may still finish this in the background.")).toBeVisible();
  await expect(a.getByRole("list", { name: "Sources" }).getByRole("listitem")).toHaveCount(2);
  await expect(askButton(page)).toBeEnabled();
});

test("L · history off: no question or answer in the address, local or session storage, or the offline cache", async ({ page }) => {
  await stubAsk(page, [retrieved, answered]);
  await open(page, "/search?mode=ask");
  await ask(page);
  await expect(answerRegion(page).getByRole("heading", { name: /^Written by/ })).toBeVisible();
  await page.waitForTimeout(600); // longer than the Search debounce
  expect(decodeURIComponent(page.url())).not.toMatch(/sourdough|bake/i);
  expect(page.url()).not.toMatch(/[?&]q=/);
  const stored = await page.evaluate(async () => {
    const names = await caches.keys();
    const entries: string[] = [];
    for (const n of names) for (const r of await (await caches.open(n)).keys()) entries.push(r.url);
    return { local: JSON.stringify({ ...localStorage }), session: JSON.stringify({ ...sessionStorage }), entries };
  });
  expect(stored.local + stored.session).not.toMatch(/sourdough|hydration|bake/i);
  expect(stored.entries.filter((u) => u.includes("/api/ask"))).toEqual([]);
  expect(await page.evaluate(() => localStorage.getItem("pith.recent"))).toBeNull();
  // a legacy link that still carries ?q= keeps the text in the box and removes it from the address
  await open(page, "/search?mode=ask&q=replica");
  await expect(box(page)).toHaveValue("replica");
  await expect.poll(() => page.url()).not.toContain("q=replica");
});

test("M · switching modes carries the text but only Search puts it in the address", async ({ page }) => {
  await open(page, "/search?q=replica");
  await page.getByRole("group", { name: "Mode" }).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(box(page)).toHaveValue("replica");
  await expect.poll(() => page.url()).not.toContain("q=");
  await box(page).fill("replica lag");
  await page.waitForTimeout(500);
  expect(page.url()).not.toContain("q=");
  await page.getByRole("group", { name: "Mode" }).getByRole("button", { name: "Search", exact: true }).click();
  await expect.poll(() => page.url()).toContain("q=replica");
});

test("N · keyboard only: mode, box, Narrow, Escape back to Narrow, ask with Ctrl+Enter, [n] and show source", async ({ page }) => {
  const bodies = await stubAsk(page, [retrieved, answered]);
  await open(page, "/search?mode=ask");
  await box(page).focus();
  await box(page).fill(QUESTION);
  await page.keyboard.press("Tab");
  const narrow = page.getByText("Narrow", { exact: true });
  await expect(narrow).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Shelf", { exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(narrow).toBeFocused();
  await expect(page.getByLabel("Shelf", { exact: true })).toBeHidden();
  await box(page).focus();
  await page.keyboard.press("Control+Enter");
  await expect(answerRegion(page).getByRole("heading", { name: /^Written by/ })).toBeVisible();
  expect(bodies).toHaveLength(1);
  const order: string[] = [];
  for (let i = 0; i < 14; i++) {
    await page.keyboard.press("Tab");
    order.push(
      await page.evaluate(() => document.activeElement?.getAttribute("aria-label") || document.activeElement?.textContent?.trim() || ""),
    );
  }
  expect(order.join(" | ")).toMatch(/Source 1.*Source 2.*Show source of passage 1.*Open note for passage 1/);
  // focus is visible on a summary and a link
  await page.getByText("show source").first().focus();
  const ring = await page.evaluate(() => {
    const s = getComputedStyle(document.activeElement as Element);
    return { outline: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0, shadow: s.boxShadow !== "none" };
  });
  expect(ring.outline || ring.shadow).toBe(true);
});

test("O · reduced motion: nothing animates on the answer", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await stubAsk(page, [retrieved, answered]);
  await open(page, "/search?mode=ask");
  await ask(page);
  await expect(answerRegion(page).getByRole("heading", { name: /^Written by/ })).toBeVisible();
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running").length)).toBe(0);
});

for (const width of [1440, 768, 390]) {
  test(`P · layout and axe at ${width}: scope, answer, abstained, failure`, async ({ page }) => {
    const shelf = await firstShelf(page);
    await page.setViewportSize({ width, height: 900 });
    await stubAsk(page, [retrieved, answered]);
    await open(page, "/search?mode=ask");
    await noOverflow(page, `idle ${width}`);
    await shot(page, `everything-${width}`);
    await page.getByText("Narrow", { exact: true }).click();
    await page.getByLabel("Shelf", { exact: true }).selectOption(shelf.id);
    await noOverflow(page, `narrow ${width}`);
    await shot(page, `narrow-open-${width}`);
    await ask(page);
    await expect(answerRegion(page).getByRole("heading", { name: /^Written by/ })).toBeVisible();
    await noOverflow(page, `answered ${width}`);
    expect(await axeViolations(page), `axe answered ${width}`).toEqual([]);
    await shot(page, `answered-${width}`);
    await page.unroute("**/api/ask");
    await stubAsk(page, [{ ...retrieved, abstained: true }, abstained]);
    await ask(page, "something unrelated");
    await expect(answerRegion(page).getByRole("heading", { name: "Closest passages" })).toBeVisible();
    await noOverflow(page, `abstained ${width}`);
    expect(await axeViolations(page), `axe abstained ${width}`).toEqual([]);
    await shot(page, `abstained-${width}`);
    await page.unroute("**/api/ask");
    await stubAsk(page, [retrieved, noModel]);
    await ask(page, "no model here");
    await expect(answerRegion(page).getByText("No answer was written.")).toBeVisible();
    await noOverflow(page, `no-model ${width}`);
    await shot(page, `no-model-${width}`);
    await open(page, "/search?mode=ask&shelf=gone");
    await expect(page.getByText("That shelf no longer exists.")).toBeVisible();
    await noOverflow(page, `invalid ${width}`);
    expect(await axeViolations(page), `axe invalid ${width}`).toEqual([]);
    await shot(page, `invalid-scope-${width}`);
  });
}

test("Q · requests: no Ask request is made by changing scope or switching modes", async ({ page }) => {
  const seen: Request[] = [];
  page.on("request", (r) => r.url().endsWith("/api/ask") && seen.push(r));
  const shelf = await firstShelf(page);
  await open(page, "/search?mode=ask");
  await page.getByText("Narrow", { exact: true }).click();
  await page.getByLabel("Shelf", { exact: true }).selectOption(shelf.id);
  await page.getByRole("group", { name: "Mode" }).getByRole("button", { name: "Search", exact: true }).click();
  await page.getByRole("group", { name: "Mode" }).getByRole("button", { name: "Ask", exact: true }).click();
  await page.waitForTimeout(400);
  expect(seen).toHaveLength(0);
});
