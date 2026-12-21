import { expect, test, type Page } from "@playwright/test";
import { axeViolations, guardConsole, open } from "./app";

guardConsole();

const caps = (channels: boolean) => ({
  hosted: true,
  demo: false,
  features: { channels, models: true, tasks: true, privacy: true, data: true },
  ai: { paused: false, message: null, quota: null },
});

const card = (over: object) => ({
  id: "telegram",
  title: "Telegram",
  available: true,
  linked: false,
  links: 0,
  tag: "AB-12",
  bot: "@pith_bot",
  ...over,
});

async function hosted(page: Page, tg: object = card({})) {
  await page.route("**/api/capabilities", (r) => r.fulfill({ json: caps(true) }));
  await page.route("**/api/channels", (r) => r.fulfill({ json: { hosted: true, channels: [tg] } }));
  await page.route("**/api/channels/telegram/pair", (r) =>
    r.fulfill({ json: { url: "https://t.me/pith_bot?start=AB12CD", code: "AB12CD", expires_in: 600 } }),
  );
}

async function replay(page: Page) {
  await page.keyboard.press("?");
  await page.getByRole("button", { name: "Take the tour" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
}

test("replay from Help walks every step, then stays done", async ({ page }) => {
  await hosted(page);
  await open(page);
  await replay(page);
  const card = page.getByRole("dialog");
  await expect(card).toContainText("1 of 5");
  expect(await axeViolations(page)).toEqual([]);
  for (const title of ["Inbox", "Home", "Ask your saves", "Save from your phone"]) {
    await page.getByRole("button", { name: "Next" }).click();
    await expect(card.getByRole("heading", { name: title })).toBeVisible();
  }
  await expect(page.getByTestId("tour-code")).toHaveText("AB12CD");
  await expect(page.getByRole("link", { name: "Open Telegram" })).toHaveAttribute("href", /t\.me\/pith_bot\?start=AB12CD/);
  await card.getByRole("button", { name: "Done" }).click();
  await expect(card).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("Skip and Escape end the tour; Back works", async ({ page }) => {
  await hosted(page);
  await open(page);
  await replay(page);
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Back" }).click();
  await expect(page.getByRole("dialog").getByRole("heading", { name: "Save anything" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("pith.tour"))).toBe("done");
});

test("without Telegram the tour has four steps", async ({ page }) => {
  await hosted(page, card({ available: false }));
  await open(page);
  await replay(page);
  await expect(page.getByRole("dialog")).toContainText("1 of 4");
});

test("a paired chat moves the guide on after a test save", async ({ page }) => {
  await hosted(page, card({ linked: true, links: 1 }));
  await open(page);
  await replay(page);
  for (let i = 0; i < 4; i++) await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByRole("dialog")).toContainText("Connected.");
});

test("local Pith has no tour entry", async ({ page }) => {
  await open(page);
  await page.keyboard.press("?");
  await expect(page.getByRole("button", { name: "Take the tour" })).toHaveCount(0);
});

for (const width of [1440, 390]) {
  test(`card stays inside the viewport at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await hosted(page);
    await open(page);
    await replay(page);
    const box = await page.getByRole("dialog").boundingBox();
    expect(box && box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= 800).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`tour-${width}.png`) });
  });
}

test("a phone-width tour shows every step, Inbox included", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await hosted(page);
  await open(page);
  await replay(page);
  const card = page.getByRole("dialog");
  for (const title of ["Inbox", "Home", "Ask your saves", "Save from your phone"]) {
    await page.getByRole("button", { name: "Next" }).click();
    await expect(card.getByRole("heading", { name: title })).toBeVisible();
  }
});
