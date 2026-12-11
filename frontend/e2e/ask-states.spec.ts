import { expect, test, type Page } from "@playwright/test";
import { axeViolations, open, TOKEN } from "./app";

let errors: string[] = [];
test.beforeEach(({ page }) => {
  errors = [];
  page.on("console", (m) => m.type() === "error" && !m.text().startsWith("Failed to load resource") && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
});
test.afterEach(() => expect(errors, "console errors / CSP violations").toEqual([]));

const SHOTS = process.env.ASK_SHOTS ?? "";
const headers = { "X-Token": TOKEN };
const box = (page: Page) => page.getByRole("searchbox", { name: "Ask your saves" });
const answerRegion = (page: Page) => page.getByRole("region", { name: "Answer" });

const be = (name: string, locality: string, tasks: string[], extra: object = {}) => ({ name, locality, tasks, type: "fake", ...extra });
const ndjson = (...events: object[]) => events.map((e) => JSON.stringify(e)).join("\n") + "\n";

/** The real app state with `over` laid on it, so every other panel keeps working. */
async function stubState(page: Page, over: object) {
  await page.route("**/api/state", async (route) => {
    const real = await (await route.fetch()).json();
    await route.fulfill({ json: { ...real, ...over } });
  });
}

async function noOverflow(page: Page, label: string) {
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(over, `horizontal overflow ${label}`).toBeLessThanOrEqual(0);
}
const shot = async (page: Page, name: string) => SHOTS && (await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }));

test("shelf and group pages open Ask scoped to them, with the box ready", async ({ page }) => {
  const { request } = page.context();
  await open(page, "/");
  const shelves = (await (await request.get("/api/shelves", { headers })).json()).shelves as Array<{ id: string; name: string }>;
  let found = false;
  for (const s of shelves) {
    await open(page, `/shelf/${s.id}`);
    const link = page.getByRole("link", { name: "Ask about this shelf" });
    if (!(await link.count())) continue;
    await link.click();
    await expect(page).toHaveURL(new RegExp(`mode=ask&shelf=${s.id}`));
    await expect(page.getByRole("status").filter({ hasText: "Looking in:" })).toContainText(s.name);
    await expect(box(page)).toBeFocused();
    found = true;
    break;
  }
  expect(found, "some seeded shelf holds notes").toBe(true);
  const note = (await (await request.get("/api/library?limit=1", { headers })).json()).items[0].id as string;
  const desk = await (await request.get("/api/desk", { headers })).json();
  const group = { id: "ask-group", title: "Ask group", description: "", icon: "bookmark", focused: false, item_ids: [note] };
  expect((await request.patch("/api/desk", { headers, data: { revision: desk.revision, groups: [group] } })).ok()).toBeTruthy();
  await open(page, "/group/ask-group");
  await page.getByRole("link", { name: "Ask about this group" }).click();
  await expect(page).toHaveURL(/mode=ask&group=ask-group/);
  await expect(page.getByRole("status").filter({ hasText: "Looking in:" })).toBeVisible();
  await expect(box(page)).toBeFocused();
});

test("before asking, one sentence says where the answer will be written", async ({ page }) => {
  await stubState(page, { backends: [be("ollama", "local", ["answer"])] });
  await open(page, "/search?mode=ask");
  await expect(page.getByText("The answer is written on this computer. Nothing leaves it.")).toBeVisible();
  await page.unroute("**/api/state");
  await stubState(page, { backends: [be("gemini", "remote", ["answer"])], allow_remote: true });
  await open(page, "/search?mode=ask");
  await expect(page.getByText("To write the answer, Pith sends your question and the matching passages to gemini.")).toBeVisible();
  await page.unroute("**/api/state");
  await stubState(page, { backends: [be("gemini", "remote", [], { blocked_reason: "remote blocked: allow_remote=false" })] });
  await open(page, "/search?mode=ask");
  await expect(page.getByText(/turned off, so Ask will show matching passages only/)).toBeVisible();
});

for (const width of [1440, 390]) {
  test(`an empty library says so and does not ask · ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    let asked = 0;
    await page.route("**/api/ask", (r) => (asked++, r.abort()));
    await stubState(page, { items: 0, counts: { new: 0, pending: 0, processing: 0 }, jobs: {} });
    await open(page, "/search?mode=ask");
    await expect(answerRegion(page).getByText(/Nothing is saved yet/)).toBeVisible();
    await box(page).fill("anything at all");
    await expect(answerRegion(page).getByRole("button", { name: "Ask", exact: true })).toBeDisabled();
    expect(asked).toBe(0);
    await noOverflow(page, `empty ${width}`);
    expect(await axeViolations(page), `axe empty ${width}`).toEqual([]);
    await shot(page, `empty-library-${width}`);
  });

  test(`offline: Ask says Pith cannot be reached and keeps the question · ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await open(page, "/search?mode=ask");
    await page.route("**/api/ask", (r) => r.abort("internetdisconnected"));
    await box(page).fill("will this work offline");
    await answerRegion(page).getByRole("button", { name: "Ask", exact: true }).click();
    await expect(answerRegion(page).getByRole("alert")).toContainText("Pith is not responding");
    await expect(box(page)).toHaveValue("will this work offline");
    await expect(answerRegion(page).getByRole("button", { name: "Try again" })).toBeVisible();
    await noOverflow(page, `offline ${width}`);
    expect(await axeViolations(page), `axe offline ${width}`).toEqual([]);
    await shot(page, `offline-${width}`);
  });
}

test("a held-back cloud model is named, with a link to settings", async ({ page }) => {
  const passage = { n: 1, title: "Sourdough basics", text: "bake for 40 minutes", item_id: "i1", note_id: "n1" };
  const retrieved = { type: "retrieved", question: "q", mode: "retrieval-only", retrieved: [passage] };
  await page.route("**/api/ask", (r) =>
    r.fulfill({ contentType: "application/x-ndjson", body: ndjson(retrieved, { ...retrieved, type: "answer", reason: "remote_blocked", message: "x" }) }),
  );
  await open(page, "/search?mode=ask");
  await box(page).fill("how long to bake");
  await answerRegion(page).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(answerRegion(page).getByText("No answer was written: models that run in the cloud are turned off.")).toBeVisible();
  await expect(answerRegion(page).getByRole("link", { name: "Privacy settings" })).toHaveAttribute("href", /settings/);
});

test("the old recent-searches list, which could hold Ask questions, is dropped once", async ({ page }) => {
  await page.goto(`/?token=${TOKEN}`);
  await page.evaluate(() => localStorage.setItem("pith.recent", JSON.stringify(["what did my doctor say about my blood pressure"])));
  await open(page, "/search");
  expect(await page.evaluate(() => localStorage.getItem("pith.recent"))).toBeNull();
  await page.getByRole("searchbox").fill("sourdough");
  await page.getByRole("searchbox").press("Enter");
  expect(await page.evaluate(() => localStorage.getItem("pith.recent.v2"))).toContain("sourdough");
});

test.afterEach(async ({ page }) => {
  const { request } = page.context();
  const desk = await (await request.get("/api/desk", { headers })).json();
  if (desk.groups.some((g: { id: string }) => g.id === "ask-group"))
    await request.patch("/api/desk", { headers, data: { revision: desk.revision, groups: [] } });
});
