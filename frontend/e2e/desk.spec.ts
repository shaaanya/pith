import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";

const headers = { "X-Token": "e2e-token-0123456789" };
async function getDesk(request: APIRequestContext) {
  return (await request.get("/api/desk", { headers })).json();
}
async function reset(request: APIRequestContext) {
  const desk = await getDesk(request);
  expect((await request.patch("/api/desk", { headers, data: { revision: desk.revision, groups: [] } })).ok()).toBeTruthy();
}
/** Groups live in Library > Groups: open it by deep link, the way a person returns to it. */
async function open(page: Page) {
  await page.goto("/?token=e2e-token-0123456789");
  await page.goto("/#/library");
  await expect(page.getByRole("heading", { level: 1, name: "Library" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Groups", exact: true })).toHaveAttribute("aria-pressed", "true");
}
const door = (page: Page, name: string) => page.getByRole("link", { name: new RegExp(name) }).first();
/** The editor searches after a short pause and swaps its list: wait for the results, not the typing. */
async function findItems(editor: Locator, query: string) {
  // The dialog re-asserts initial focus one frame after opening; typing before that would land in the name field.
  await editor.page().evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  await expect(async () => {
    await editor.getByLabel("Find items").fill(query);
    await expect(editor.getByText("Top matching saved notes")).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 15_000 });
  await expect(editor.getByText("Loading saved knowledge")).toHaveCount(0);
}
async function create(page: Page, name: string, query = "logical replication") {
  await page.getByRole("button", { name: "New group", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "New group", exact: true });
  await expect(editor.getByLabel("Group name")).toBeFocused();
  await editor.getByLabel("Group name").fill(name);
  await findItems(editor, query);
  const checkbox =
    query === "logical replication"
      ? editor.locator(".desk-membership-list").getByRole("checkbox", { name: /Postgres logical replication, step by step/ })
      : editor
          .locator(".desk-membership-list")
          .getByRole("checkbox", { name: /sourdough/i })
          .first();
  await expect(checkbox).toBeVisible();
  await checkbox.check();
  await editor.getByRole("button", { name: "Save group" }).click();
  await expect(editor).toHaveCount(0);
  await expect(door(page, name)).toBeVisible();
}
async function refresh(page: Page) {
  const response = page.waitForResponse((r) => r.url().endsWith("/api/desk") && r.request().method() === "GET");
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    window.dispatchEvent(new Event("visibilitychange"));
    Reflect.deleteProperty(document, "visibilityState");
    window.dispatchEvent(new Event("visibilitychange"));
  });
  await response;
}
let errors: string[];
test.beforeEach(async ({ request, page }) => {
  errors = [];
  page.on("console", (m) => {
    if (m.type() === "error" && !m.text().includes("status of 409")) errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(String(e)));
  await reset(request);
});
test.afterEach(async ({ request }) => {
  await reset(request);
  expect(errors).toEqual([]);
});

test("Real groups persist, open as a page, notes trail back, Keep on Home and Remove work, Undo restores", async ({ page, request }) => {
  await open(page);
  await create(page, "Database work");
  const saved = await getDesk(request);
  expect(saved.groups[0].item_ids).toHaveLength(1);
  expect(saved.groups[0].items[0].title).toContain("Postgres");
  // Pith says how many notes sit in no group, from the backend's own count.
  expect(saved.loose_count).toBeGreaterThan(0);
  await expect(page.getByTestId("loose-count")).toHaveText(new RegExp(`^${saved.loose_count} notes? (is|are) in no group yet\\.$`));
  await page.reload();
  await door(page, "Database work").click();
  await expect(page).toHaveURL(/#\/group\//);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Database work");
  await page.getByRole("link", { name: /Postgres/ }).click();
  await expect(page).toHaveURL(/#\/note\//);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Postgres");
  await expect(page.getByText(/wal_level/).first()).toBeVisible();
  await expect(page.getByRole("complementary", { name: "About this note" })).toBeVisible();
  await page.screenshot({ path: "test-results/groups-note-desktop.png" });
  // The trail names where the note was opened from.
  await expect(page.getByRole("navigation", { name: "Breadcrumbs" }).getByRole("link")).toHaveText(["Home", "Database work"]);
  await page.getByRole("toolbar", { name: "Note actions" }).getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Delete this note?" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Delete this note?" })).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Postgres"); // cancelling kept the note and the page
  const related = page
    .getByRole("complementary", { name: "About this note" })
    .getByRole("link", { name: /Kubernetes debugging cheatsheet/ });
  await expect(related).toBeVisible();
  await related.click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Kubernetes debugging cheatsheet");
  // Escape steps back to the note you came from...
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Postgres");
  // ...and the trail's crumb returns to the group it was opened from.
  await page.getByRole("navigation", { name: "Breadcrumbs" }).getByRole("link", { name: "Database work" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Database work");
  // Keep on Home survives a reload and shows the group on Home.
  await page.getByRole("button", { name: "Keep on Home" }).click();
  await expect(page.getByRole("button", { name: "Stop keeping on Home" })).toBeVisible();
  expect((await getDesk(request)).groups[0].focused).toBe(true);
  await page.reload();
  await expect(page.getByRole("button", { name: "Stop keeping on Home" })).toBeVisible();
  await page.getByRole("navigation", { name: "Breadcrumbs" }).getByRole("link", { name: "Home" }).click();
  await expect(page.getByRole("navigation", { name: "Your groups" }).getByRole("link", { name: /Database work/ })).toBeVisible();
  // Remove is confirmed inline, keeps the notes, and lands back in the Library.
  await page
    .getByRole("navigation", { name: "Your groups" })
    .getByRole("link", { name: /Database work/ })
    .click();
  await page.getByRole("button", { name: "Remove group" }).click();
  await page.getByRole("group", { name: "Remove this group?" }).getByRole("button", { name: "Remove group" }).click();
  await expect(page).toHaveURL(/#\/library/);
  await expect(page.getByRole("heading", { level: 1, name: "Library" })).toBeVisible();
  await expect(door(page, "Database work")).toHaveCount(0);
  expect((await getDesk(request)).groups).toEqual([]);
  expect((await request.get(`/api/items/${saved.groups[0].item_ids[0]}`, { headers })).ok()).toBeTruthy(); // the note itself is untouched
  // Undo on the Groups view restores the server state from before the last change.
  await create(page, "Scratch");
  await page.getByRole("button", { name: "Undo last change" }).click();
  await expect(door(page, "Scratch")).toHaveCount(0);
  expect((await getDesk(request)).groups).toEqual([]);
  await page.screenshot({ path: "test-results/groups-library-desktop.png", fullPage: true });
  for (const width of [375, 768, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
    await page.screenshot({ path: `test-results/groups-library-${width}.png`, fullPage: true });
  }
});

test("Mixed groups, arrange, Keep on Home ordering, editing a group and live conflicts", async ({ page, request }) => {
  await open(page);
  await create(page, "Database work");
  await create(page, "Weekend plans", "sourdough");
  await page.getByRole("button", { name: "Arrange", exact: true }).click();
  await page.getByRole("button", { name: "Move Weekend plans up" }).click();
  await expect(page.locator("a.dd").first()).toContainText("Weekend plans");
  expect((await getDesk(request)).groups[0].title).toBe("Weekend plans");
  // Keep the second group on Home: it leads the piles there.
  await door(page, "Database work").click();
  await page.getByRole("button", { name: "Keep on Home" }).click();
  await expect(page.getByRole("button", { name: "Stop keeping on Home" })).toBeVisible();
  await page.getByRole("navigation", { name: "Breadcrumbs" }).getByRole("link", { name: "Home" }).click();
  await expect(page.getByRole("navigation", { name: "Your groups" }).locator("a.pile").first()).toContainText("Database work");
  // Edit a group from its page: the editor keeps what it had and adds what you tick.
  await page
    .getByRole("navigation", { name: "Your groups" })
    .getByRole("link", { name: /Database work/ })
    .click();
  await page.getByRole("button", { name: "Edit group", exact: true }).click();
  const edit = page.getByRole("dialog", { name: "Edit group" });
  await expect(edit.getByLabel("Group name")).toBeFocused();
  await expect(edit.getByLabel("Group name")).toHaveValue("Database work");
  await findItems(edit, "sourdough");
  await edit
    .locator(".desk-membership-list")
    .getByRole("checkbox", { name: /sourdough/i })
    .first()
    .check();
  await edit.getByRole("button", { name: "Save group" }).click();
  await expect(edit).toHaveCount(0);
  await expect
    .poll(async () => (await getDesk(request)).groups.find((g: { title: string }) => g.title === "Database work")?.item_ids.length)
    .toBe(2);
  // Another tab changes the groups while an old editor is open: never rebase its snapshot silently.
  await page.goto("/#/library");
  await page.getByRole("button", { name: "New group", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "New group" });
  await editor.getByLabel("Group name").fill("My stale edit");
  const current = await getDesk(request);
  const external = {
    ...current,
    groups: current.groups.map(
      (g: { id: string; title: string; description: string; icon: string; focused: boolean; item_ids: string[] }) => ({
        id: g.id,
        title: `${g.title} external`,
        description: g.description,
        icon: g.icon,
        focused: g.focused,
        item_ids: g.item_ids,
      }),
    ),
  };
  expect((await request.patch("/api/desk", { headers, data: external })).ok()).toBeTruthy();
  await refresh(page);
  await editor.getByRole("button", { name: "Save group" }).click();
  await expect(editor.getByRole("alert")).toContainText("not been saved");
  expect((await getDesk(request)).groups.map((g: { title: string }) => g.title)).not.toContain("My stale edit");
  expect((await getDesk(request)).groups[0].title).toContain("external");
  await editor.getByRole("button", { name: "Load latest groups" }).click();
  await expect(editor).toHaveCount(0);
  await expect(page.locator("a.dd").first()).toContainText("external");
});

test("Stale Undo cannot overwrite another tab after a background refetch", async ({ page, request }) => {
  await open(page);
  await create(page, "Database work");
  const current = await getDesk(request);
  await request.patch("/api/desk", {
    headers,
    data: {
      ...current,
      groups: current.groups.map((g: { id: string; description: string; icon: string; focused: boolean; item_ids: string[] }) => ({
        id: g.id,
        title: "Another tab",
        description: g.description,
        icon: g.icon,
        focused: g.focused,
        item_ids: g.item_ids,
      })),
    },
  });
  await refresh(page);
  await page.getByRole("button", { name: "Undo last change" }).click();
  await expect(page.getByRole("alert")).toContainText("not been saved");
  expect((await getDesk(request)).groups[0].title).toBe("Another tab");
});

test("@mobile real groups, modal focus and light/dark accessibility", async ({ page }) => {
  await open(page);
  await create(page, "My saved context");
  await door(page, "My saved context").click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("My saved context");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
    await page.waitForTimeout(400); // colours transition for 150ms: axe must not sample mid-fade
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
    await page.screenshot({ path: `test-results/groups-mobile-${theme}.png`, fullPage: true });
  }
  await page.getByRole("link", { name: /Postgres/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Postgres");
  await page.goBack();
  // The group editor is a modal: focus starts inside it, stays inside it, and Escape returns to where it was opened.
  const edit = page.getByRole("button", { name: "Edit group", exact: true });
  await edit.click();
  const dialog = page.getByRole("dialog", { name: "Edit group" });
  await expect(dialog.getByLabel("Group name")).toBeFocused();
  await page.keyboard.press("Tab");
  expect(await dialog.evaluate((d) => d.contains(document.activeElement))).toBeTruthy();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(edit).toBeFocused();
});

test("the card pile under a Home group follows the theme", async ({ page }) => {
  await open(page);
  await create(page, "Databases");
  await page.goto("/#/");
  const stack = page.locator(".pile:not(.more) .stack").first();
  const shadow = () => stack.evaluate((e) => getComputedStyle(e).boxShadow);
  const cream = /rgb\(247, 243, 236\)|rgb\(239, 234, 224\)/;
  await page.emulateMedia({ colorScheme: "light" });
  expect(await shadow()).toMatch(cream);
  await page.emulateMedia({ colorScheme: "dark" });
  expect(await shadow()).not.toMatch(cream);
  await page.emulateMedia({ colorScheme: "light" });
  await page.evaluate(() => (document.documentElement.dataset.theme = "dark"));
  expect(await shadow()).not.toMatch(cream);
});
