import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const TOKEN = "e2e-token-0123456789";
let errors: string[] = [];

/** Open the app the way a user does: the token URL sets the cookie, then deep-link into a hash route. */
async function open(page: Page, hash = "/") {
  await page.goto(`/?token=${TOKEN}`);
  await page.goto(`/#${hash}`);
  await expect(page.locator("#main")).toBeVisible();
}

/** Needs you shows one save at a time: step through them until the one we want is on the card. */
async function showItem(page: Page, name: RegExp) {
  const heading = page.getByRole("heading", { level: 2, name });
  for (let i = 0; i < 4 && !(await heading.isVisible()); i++) await page.getByRole("button", { name: "Skip for now" }).click();
  await expect(heading).toBeVisible();
}

test.beforeEach(({ page }) => {
  errors = [];
  // Any console error (CSP violations included) or uncaught exception fails the journey.
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
});
test.afterEach(() => expect(errors, "console errors / CSP violations").toEqual([]));

test("1 · Home opens real knowledge and directs capture problems to Needs you", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Home");
  await expect(page.getByRole("searchbox", { name: "Search or ask your saves" })).toBeVisible();
  const up = page.getByRole("region", { name: "Up next" });
  await expect(up).toBeVisible();
  await expect(up.getByRole("link", { name: "Open", exact: true })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Your groups" })).toBeVisible();
  await expect(page.getByRole("link", { name: /saves? needs? a paste/ })).toBeVisible();
  await page.getByRole("link", { name: /saves? needs? a paste/ }).click();
  await expect(page).toHaveURL(/#\/inbox\?show=attention/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Needs you");
  await showItem(page, /pasta.reel/);
});

test("2 · Open a waiting item and recover it by pasting the text", async ({ page }) => {
  await open(page, "/inbox?show=attention");
  await showItem(page, /blank.notes/);
  await page
    .getByLabel("Paste the caption or transcript")
    .fill("Pasta trick: add a spoon of starchy pasta water to the sauce and toss for 30 seconds off the heat so it emulsifies.");
  await page.getByRole("button", { name: "Save it" }).click();
  await expect(page.getByText("Queued with your text.")).toBeVisible();
  await page.getByRole("button", { name: /^Done/ }).click();
  await page.getByRole("button", { name: /blank.notes/ }).click(); // the row opens to show what happened
  await expect(page.getByText("What happened")).toBeVisible();
  await expect(page.getByRole("button", { name: /blank.notes/ })).toContainText("In library", { timeout: 30_000 });
});

test("2b · A problem pasted text cannot fix is named honestly, with no false remedy", async ({ page }) => {
  await open(page, "/inbox?show=attention");
  await showItem(page, /pasta.reel/);
  await expect(page.getByText("Pith has no way to read this yet").first()).toBeVisible();
  await expect(page.getByLabel("Paste the caption or transcript")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Save it" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});

test("3 · Library is virtualized: many notes, few DOM rows, more load on scroll", async ({ page }) => {
  await open(page, "/library?by=notes");
  await expect(page.getByTestId("note-row").first()).toBeVisible();
  const total = Number(
    (
      await page
        .getByText(/\d+ notes/)
        .first()
        .textContent()
    )?.match(/(\d+) notes/)?.[1],
  );
  expect(total).toBeGreaterThan(70);
  const initial = await page.getByTestId("note-row").count();
  expect(initial).toBeLessThan(total);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect(page.getByText(/That is everything/)).toBeVisible({ timeout: 15_000 });
  expect(await page.getByTestId("note-row").count()).toBeLessThan(total); // still virtualized at the end
});

test("4 · Filter the library by type and topic, URL-backed", async ({ page }) => {
  await open(page, "/library?by=notes");
  await page.getByRole("group", { name: "Filter by type" }).getByRole("button", { name: /Notes/ }).click();
  await expect(page).toHaveURL(/type=note/);
  await page.getByRole("button", { name: "Clear" }).click();
  await expect(page).not.toHaveURL(/type=/);
});

test("5 · Find an older note by search, read it, edit it and see the edit persist", async ({ page }) => {
  // The library is newest-first and long, so reach the older note the way a person would: search.
  await open(page, "/search?q=logical%20replication");
  await page.getByRole("region", { name: "Search results" }).getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Postgres logical replication");
  await expect(page.getByRole("complementary", { name: "About this note" })).toBeVisible();
  await expect(page.getByText("Why you saved it")).toBeVisible();
  await page.keyboard.press("e");
  const title = page.getByLabel("Title");
  await title.fill("Postgres logical replication (edited)");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Postgres logical replication (edited)");
  await expect(page.getByText("Edited by you")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Postgres logical replication (edited)"); // deep link survives reload
});

test("6 · Find a tool mentioned once, then open the whole note from the passage", async ({ page }) => {
  await open(page, "/search");
  await page.locator("#main").getByRole("searchbox").fill("pgbadger");
  const hit = page.getByRole("region", { name: "Search results" });
  await expect(hit.locator("mark").first()).toHaveText(/pgbadger/i);
  await hit.getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page).toHaveURL(/#\/note\//);
});

/** Let the first streamed Ask line (the sources) through and hold the rest until `releaseAnswer()`.
 * `page.route` can only fulfil a whole body, so the hold sits in the page's fetch instead. */
async function holdAnswer(page: Page) {
  await page.addInitScript(() => {
    const real = window.fetch.bind(window);
    let release = () => {};
    const held = new Promise<void>((r) => (release = r));
    Object.assign(window, { releaseAnswer: () => release() });
    window.fetch = async (input, init) => {
      const res = await real(input, init);
      const url = input instanceof Request ? input.url : String(input);
      if (!url.endsWith("/api/ask") || !res.ok) return res;
      const [first, ...rest] = (await res.text()).split("\n");
      const enc = new TextEncoder();
      const body = new ReadableStream<Uint8Array>({
        async start(c) {
          c.enqueue(enc.encode(`${first}\n`));
          await held;
          c.enqueue(enc.encode(rest.join("\n")));
          c.close();
        },
      });
      return new Response(body, { status: res.status, headers: res.headers });
    };
  });
}

test("7 · Ask a question: sources arrive first, then the answer, visibly separate from search results", async ({ page }) => {
  await holdAnswer(page);
  await open(page, "/search?q=replica");
  await expect(page.getByRole("region", { name: "Search results" })).toBeVisible();
  await page.getByRole("group", { name: "Mode" }).getByRole("button", { name: "Ask", exact: true }).click();
  const answer = page.getByRole("region", { name: "Answer" });
  await answer.getByRole("button", { name: "Ask", exact: true }).click(); // the question typed in Search carries over
  await expect(answer).toBeVisible();
  await expect(answer.getByRole("list", { name: "Sources" })).toBeVisible({ timeout: 30_000 });
  await expect(answer.getByText("Writing an answer…")).toBeVisible();
  await expect(answer.getByText("No answer was written.")).toHaveCount(0);
  await page.evaluate(() => (window as unknown as { releaseAnswer: () => void }).releaseAnswer());
  // No model is configured in the test backend, so the honest result is "no answer, here are passages".
  await expect(answer.getByText("No answer was written.")).toBeVisible({ timeout: 30_000 });
  await expect(answer.getByText("Writing an answer…")).toHaveCount(0);
  await expect(answer.getByRole("list", { name: "Sources" })).toBeVisible();
});

test("7b · A slow answer can be stopped, and the question asked again", async ({ page }) => {
  let release = () => {};
  await page.route("**/api/ask", async (route) => {
    await new Promise<void>((r) => (release = r));
    await route.continue().catch(() => {}); // the browser already gave up on it
  });
  await open(page, "/search?mode=ask&q=replica");
  const answer = page.getByRole("region", { name: "Answer" });
  await answer.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(answer.getByRole("status").first()).toContainText("Reading your notes");
  await answer.getByRole("button", { name: "Stop", exact: true }).click();
  await expect(answer.getByRole("status")).toHaveCount(0);
  await expect(answer.getByRole("button", { name: "Ask", exact: true })).toBeEnabled();
  release();
  await page.unroute("**/api/ask");
  await answer.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(answer.getByText("No answer was written.")).toBeVisible({ timeout: 30_000 });
});

test("8 · Keyboard only: go-to sequences, search focus, help, capture, escape", async ({ page }) => {
  await open(page);
  await page.keyboard.press("g");
  await page.keyboard.press("s");
  await expect(page).toHaveURL(/#\/library\?by=shelves/);
  await page.keyboard.press("g");
  await page.keyboard.press("l");
  await expect(page).toHaveURL(/#\/library/);
  await page.keyboard.press("g");
  await page.keyboard.press("i");
  await expect(page).toHaveURL(/#\/inbox/);
  await page.keyboard.press("/");
  await expect(page).toHaveURL(/#\/search/);
  await expect(page.locator("#main").getByRole("searchbox")).toBeFocused();
  await page.keyboard.press("Escape"); // typing target: does not leave the page
  await page.locator("#main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  await page.keyboard.press("n");
  await expect(page.getByRole("dialog", { name: "Save something" })).toBeVisible();
  await expect(page.getByLabel("Link or text")).toBeFocused();
  await page.keyboard.press("Escape");
  // Library list: j/k move, x selects, Esc clears.
  await open(page, "/library?by=notes");
  await expect(page.getByTestId("note-row").first()).toBeVisible();
  await page.keyboard.press("j");
  await page.keyboard.press("x");
  await expect(page.getByRole("toolbar", { name: "Bulk actions" })).toContainText("1 selected");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("toolbar", { name: "Bulk actions" })).toBeHidden();
});

test("9 · Settings: theme switch applies instantly; model settings load from the real config", async ({ page }) => {
  await open(page, "/settings");
  await page.getByLabel("Theme", { exact: true }).selectOption("dark");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByLabel("Theme", { exact: true }).selectOption("system");
  await expect(page.getByRole("heading", { name: "Models" })).toBeVisible();
  await expect(page.getByText("What each job uses")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save settings" })).toBeDisabled(); // nothing changed
});

test("10 · Accessibility: no serious or critical axe violations on the main screens", async ({ page }) => {
  const { request } = page.context();
  const headers = { "X-Token": TOKEN };
  const note = (await (await request.get("/api/library?limit=1", { headers })).json()).items[0].id;
  // a group page needs a group: make one through the API, and remove it afterwards (no other journey keeps groups)
  const desk = await (await request.get("/api/desk", { headers })).json();
  const group = { id: "axe-group", title: "Axe group", description: "", icon: "bookmark", focused: false, item_ids: [note] };
  const made = await request.patch("/api/desk", { headers, data: { revision: desk.revision, groups: [group] } });
  expect(made.ok()).toBeTruthy();
  for (const hash of [
    "/",
    "/library",
    "/library?by=shelves",
    "/library?by=notes",
    "/shelf/try",
    "/shelf/watch",
    "/shelf/reference",
    "/shelf/other",
    "/inbox",
    "/search?q=pgbadger",
    "/search?mode=ask",
    "/settings",
    `/note/${note}`,
    "/group/axe-group",
  ]) {
    await open(page, hash);
    await page.waitForTimeout(400);
    const res = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    const bad = res.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(
      bad.map((v) => `${hash}: ${v.id} (${v.nodes.length}) ${v.nodes[0]?.target.join(" ")}: ${v.nodes[0]?.any[0]?.message}`),
      `axe on ${hash}`,
    ).toEqual([]);
  }
  const now = await (await request.get("/api/desk", { headers })).json();
  await request.patch("/api/desk", { headers, data: { revision: now.revision, groups: [] } });
});

test("11 · @mobile the bottom tab bar reaches every real route without horizontal scroll", async ({ page }) => {
  await open(page);
  const tabs = page.getByRole("navigation", { name: "Primary" });
  await expect(tabs).toBeVisible();
  await expect(page.getByRole("button", { name: "Open navigation" })).toHaveCount(0); // no hamburger any more
  for (const [name, hash] of [
    ["Library", "/library"],
    ["Search", "/search"],
    ["(Inbox|Needs you)", "/inbox"],
    ["Settings", "/settings"],
    ["Home", "/"],
  ] as const) {
    await tabs.getByRole("link", { name: new RegExp(`^${name}`) }).click();
    await expect(page).toHaveURL(new RegExp(`#${hash}($|\\?)`));
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
      `horizontal overflow on ${hash}`,
    ).toBeLessThanOrEqual(0);
  }
  await tabs.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("dialog", { name: "Save something" })).toBeVisible();
  await page.keyboard.press("Escape");
  await open(page, "/library?by=notes");
  await page.getByTestId("note-row").first().getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test("12 · Shelves: a saved tool sits on Try with its reason, can be moved, ticked off and restored", async ({ page }) => {
  await open(page, "/shelf/try");
  const row = page.getByTestId("shelf-row").filter({ hasText: "uv: a fast Python" });
  await expect(row).toContainText("try this for my python projects");
  // Correct the placement in one click: move to Reference, then it leaves Try.
  await row.getByRole("button", { name: "Move to another shelf" }).click();
  await page.getByRole("menuitem", { name: "Reference" }).click();
  await expect(row).toHaveCount(0);
  await open(page, "/shelf/reference");
  await page.getByLabel("Filter Reference").fill("uv: a fast"); // Reference now holds every bulk note too
  const moved = page.getByTestId("shelf-row").filter({ hasText: "uv: a fast Python" });
  await expect(moved).toContainText("You put it here");
  await moved.getByRole("button", { name: "Move to another shelf" }).click();
  await page.getByRole("menuitem", { name: "Let Pith decide again" }).click();
  await open(page, "/shelf/try");
  // Done state: ticking removes it from To do and lists it under the done tab, never deleting it.
  await page
    .getByTestId("shelf-row")
    .filter({ hasText: "uv: a fast Python" })
    .getByRole("button", { name: /Mark as tried/ })
    .click();
  await expect(page.getByTestId("shelf-row").filter({ hasText: "uv: a fast Python" })).toHaveCount(0);
  await page.getByRole("button", { name: /^Tried/ }).click();
  await expect(page.getByTestId("shelf-row").filter({ hasText: "uv: a fast Python" })).toBeVisible();
});

test("13 · A reel that names five films keeps its note and five independently tickable entries", async ({ page }) => {
  await open(page, "/search?q=thrillers");
  await page.getByRole("region", { name: "Search results" }).getByRole("link").first().click();
  await expect(page.locator(".props")).toContainText("Watch");
  const boxes = page.getByRole("checkbox", { name: /Mark as done/ });
  await expect(boxes).toHaveCount(5);
  await boxes.first().click();
  await expect(page.getByText("1 of 5 done")).toBeVisible();
  await page.reload();
  await expect(page.getByText("1 of 5 done")).toBeVisible(); // saved by the backend
});

test("14 · Home leads with one Up next, and its shelf link opens the full shelf", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Home");
  const up = page.getByRole("region", { name: "Up next" });
  await expect(up).toBeVisible();
  await expect(up.getByRole("link", { name: "Open", exact: true })).toBeVisible(); // one thing, not a list
  await up.getByRole("link", { name: /more waiting in/ }).click();
  await expect(page).toHaveURL(/#\/shelf\//);
  await expect(page.getByTestId("shelf-row").first()).toBeVisible();
});

test("15 · A custom shelf can be made, filled by hand, and deleted without deleting notes", async ({ page }) => {
  await open(page, "/library?by=shelves");
  await page.getByText("Make your own shelf").click();
  await page.getByLabel("Shelf name").fill("Recipes to cook");
  await page.getByRole("button", { name: "Add shelf" }).click();
  await open(page, "/shelf/other");
  const row = page.getByTestId("shelf-row").first();
  await row.getByRole("button", { name: "Move to another shelf" }).click();
  await page.getByRole("menuitem", { name: "Recipes to cook" }).click();
  await open(page, "/library?by=shelves");
  await page.getByRole("link", { name: /Recipes to cook/ }).click();
  await expect(page.getByTestId("shelf-row")).toHaveCount(1);
  await page.getByRole("button", { name: "Delete shelf" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete shelf" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await open(page, "/library?by=shelves");
  await expect(page.getByRole("link", { name: /Recipes to cook/ })).toHaveCount(0);
});

test("16 · State kept in this browser by older versions is imported once, then the old key is gone", async ({ page, request }) => {
  const headers = { "X-Token": "e2e-token-0123456789" };
  const lib = await (await request.get("/api/library?shelf=try&limit=100", { headers })).json();
  const uv = lib.items.find((i: { title: string }) => i.title.includes("uv: a fast Python"));
  await page.addInitScript((id: string) => {
    if (sessionStorage.getItem("seeded")) return;
    sessionStorage.setItem("seeded", "1");
    localStorage.setItem(
      "pith.mind.v1",
      JSON.stringify({
        notes: { [id]: { shelf: "reference", done: new Date().toISOString() } },
        entries: {},
        opened: [id],
        shelves: [],
        hidden: ["play"],
        collapsed: false,
      }),
    );
  }, uv.id);
  await open(page);
  await expect.poll(async () => (await (await request.get(`/api/items/${uv.id}`, { headers })).json()).shelf).toBe("reference");
  const d = await (await request.get(`/api/items/${uv.id}`, { headers })).json();
  expect(d.state.done_at).toBeTruthy();
  expect(await page.evaluate(() => localStorage.getItem("pith.mind.v1"))).toBeNull();
  // restore so later journeys see the seeded placement
  await request.patch(`/api/items/${uv.id}`, { headers, data: { shelf: null, done: false } });
});

test("17 · Shelves are workspaces: Watch lists each film to pick from, Reference has no to-do state, every shelf is one click away on the Shelves page", async ({
  page,
}) => {
  await open(page, "/shelf/watch");
  // The five films in one reel are five separate cards (not a checklist buried in one row), each tickable.
  await expect(page.getByTestId("shelf-row").filter({ hasText: "Zodiac (2007)" })).toBeVisible();
  await page.getByRole("button", { name: /Pick something to watch/ }).click();
  await expect(page.getByText("Your pick")).toBeVisible();
  await page.getByRole("button", { name: "Another", exact: true }).click();
  await expect(page.getByText("Your pick")).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Mark watched: Zodiac (2007)" }).click();
  await expect(page.getByTestId("shelf-row").filter({ hasText: "Zodiac (2007)" })).toHaveCount(0);
  await page.getByRole("button", { name: /^Watched/ }).click();
  await expect(page.getByText("Zodiac (2007)")).toBeVisible();
  await page.getByRole("button", { name: "Put back: Zodiac (2007): David Fincher's procedural about the Zodiac killer" }).click();
  // Reference is knowledge to keep: nothing to complete.
  await open(page, "/shelf/reference");
  await expect(page.getByTestId("shelf-row").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^Mark as/ })).toHaveCount(0);
  await page.getByText("Filter by topic").click();
  await expect(page.getByRole("group", { name: "Topics" })).toBeVisible();
  // Every shelf is one click away in Library > Shelves; empty ones (Read, Play) wait behind one line.
  await open(page, "/library?by=shelves");
  await expect(page.getByRole("link", { name: /^Watch/ })).toBeVisible();
  await page.getByText(/empty shelves/).click();
  await expect(page.getByRole("link", { name: /^Play/ })).toBeVisible();
});

test("18 · A save that will not work can be removed from Needs you, after a confirmation", async ({ page }) => {
  await open(page, "/inbox?show=attention");
  await showItem(page, /^Instagram reel/);
  const name = await page.getByRole("heading", { level: 2 }).textContent();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Remove this save?" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { level: 2, name: name! })).toBeVisible(); // cancelling kept it
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await dialog.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.getByText("Removed.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: name! })).toHaveCount(0);
});

test("19 · A note row and the reader show the note's one-line takeaway under its title", async ({ page }) => {
  const takeaway = "One Rust binary in place of pip, virtualenv and pyenv";
  await open(page, "/library?by=notes&topic=python");
  const row = page.getByTestId("note-row").filter({ hasText: "uv: a fast Python package" });
  await expect(row.getByTestId("takeaway")).toHaveText(takeaway);
  await row.getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("uv: a fast Python package");
  await expect(page.getByTestId("takeaway")).toHaveText(takeaway);
});

test("20 · A login-walled post starts the paste from its caption and points at the cookie setup", async ({ page }) => {
  await open(page, "/inbox?show=attention");
  await showItem(page, /^Threads/);
  await expect(page.getByLabel("Paste the caption or transcript")).toHaveValue(/^Tomato butter sauce: one can of tomatoes/);
  const help = page.getByRole("link", { name: "Set up a browser session for them" });
  await expect(help).toHaveAttribute("href", /docs\/configuration\.md#instagram-threads-and-tiktok-login-walled-links$/);
  await page.getByRole("button", { name: "Save it" }).click();
  await expect(page.getByText("Queued with your text.")).toBeVisible();
});

test("21 · A stuck save takes the file itself from Needs you and is read from it", async ({ page }) => {
  await open(page, "/inbox?show=attention");
  await showItem(page, /pasta.reel/);
  await page.getByLabel("Attach the video or a screenshot").setInputFiles({
    name: "pasta-reel-transcript.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Cacio e pepe: toast black pepper, melt pecorino into starchy pasta water off the heat, toss fast so it turns creamy."),
  });
  await expect(page.getByText("Queued with your file.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: /pasta.reel/ })).toHaveCount(0);
  await page.getByRole("button", { name: /^Done/ }).click();
  await expect(page.getByRole("button", { name: /pasta.reel/ })).toContainText("In library", { timeout: 30_000 });
});

test("22 · A note you asked to see on a date leads Home with that reason until it is done", async ({ page }) => {
  const { request } = page.context();
  const headers = { "X-Token": TOKEN };
  const lib = await (await request.get("/api/library?limit=100", { headers })).json();
  const uv = lib.items.find((i: { title: string }) => i.title.startsWith("uv: a fast Python package"));
  const set = (body: object) => request.patch(`/api/items/${uv.id}`, { headers, data: body });
  expect((await set({ remind_at: "2026-01-05T09:00:00Z" })).ok()).toBeTruthy();
  try {
    await open(page);
    const up = page.getByRole("region", { name: "Up next" });
    await expect(up.getByRole("link", { name: /uv: a fast Python package/ })).toBeVisible();
    await expect(up.getByText("You asked to see this today.")).toBeVisible();
    await expect(up).not.toContainText(/overdue/i);
    await up.getByRole("button", { name: "Done" }).click();
    await expect(up.getByText("You asked to see this today.")).toHaveCount(0);
  } finally {
    await set({ remind_at: null, done: false });
  }
});

test("23 · Remind me… on a note and on a to-do entry, and a past date brings the note back on Home", async ({ page }) => {
  const { request } = page.context();
  const headers = { "X-Token": TOKEN };
  const lib = await (await request.get("/api/library?limit=100", { headers })).json();
  const find = (t: string) => lib.items.find((i: { title: string }) => i.title.startsWith(t)).id as string;
  const uv = find("uv: a fast Python package");
  const rg = find("ripgrep: recursive");
  try {
    await open(page, `/note/${uv}`);
    const actions = page.getByRole("toolbar", { name: "Note actions" });
    await actions.getByRole("button", { name: "Remind me…" }).click();
    await page.getByRole("button", { name: /^Tomorrow/ }).click();
    await expect(page.getByText(/^I'll bring this back on \w{3} \d{1,2} \w{3}\.$/).first()).toBeVisible();
    await expect(page.getByTestId("reminder")).toHaveText(/^I'll bring this back on \w{3} \d{1,2} \w{3}\.$/);
    await expect(page.locator("article")).not.toContainText(/overdue/i);
    await actions.getByRole("button", { name: /^Back on / }).click();
    await page.getByRole("button", { name: "Clear" }).click();
    await expect(page.getByTestId("reminder")).toHaveCount(0);
    await expect(actions.getByRole("button", { name: "Remind me…" })).toBeVisible();

    await open(page, `/note/${rg}`);
    await page.getByRole("button", { name: "Remind me…: Config file via the RIPGREP_CONFIG_PATH environment variable" }).click();
    await page.getByRole("button", { name: /^Next week/ }).click();
    await expect(page.getByRole("button", { name: /^Back on .*: Config file via/ })).toBeVisible();
    expect((await (await request.get("/api/entries", { headers })).json()).entries.find((e: { note: { id: string } }) => e.note.id === rg).remind_at).toBeTruthy();

    expect((await request.patch(`/api/items/${uv}`, { headers, data: { remind_at: "2026-01-05T00:00:00+01:00" } })).ok()).toBeTruthy();
    await open(page);
    const up = page.getByRole("region", { name: "Up next" });
    await expect(up.getByRole("link", { name: /uv: a fast Python package/ })).toBeVisible();
    await expect(up.getByText("You asked to see this today.")).toBeVisible();
  } finally {
    await request.patch(`/api/items/${uv}`, { headers, data: { remind_at: null } });
    const entries = (await (await request.get("/api/entries", { headers })).json()).entries as { id: string; note: { id: string } }[];
    for (const e of entries.filter((x) => x.note.id === rg)) await request.patch(`/api/entries/${e.id}`, { headers, data: { remind_at: null } });
  }
});
