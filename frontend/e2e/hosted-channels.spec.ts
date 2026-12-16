import { expect, test, type Page } from "@playwright/test";
import { guardConsole, open } from "./app";

guardConsole();

const caps = {
  hosted: true,
  demo: false,
  features: { channels: true, models: false, tasks: true, privacy: true, data: false },
  ai: { paused: false, message: null, quota: null },
};
const card = (over: object) => ({
  id: "telegram",
  title: "Telegram",
  available: true,
  linked: false,
  links: 0,
  tag: "K3QX",
  bot: "@PithSaveBot",
  ...over,
});

async function serve(page: Page, channel: object) {
  await page.route("**/api/capabilities", (route) => route.fulfill({ json: caps }));
  await page.route("**/api/channels", (route) => route.fulfill({ json: { hosted: true, channels: [channel] } }));
}

async function look(page: Page, name: string) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `overflow at ${width}`).toBeLessThanOrEqual(
      0,
    );
    await page.screenshot({ path: test.info().outputPath(`${name}-${width}.png`), fullPage: true });
  }
}

test("hosted Settings offers one tap to link Telegram and shows the account tag", async ({ page }) => {
  await serve(page, card({}));
  await page.route("**/api/channels/telegram/pair", (route) =>
    route.fulfill({ json: { url: "https://t.me/PithSaveBot?start=abc", code: "abc_DEF-123", expires_in: 600 } }),
  );
  await open(page, "/settings");
  const section = page.getByRole("region", { name: "Telegram" });
  await expect(section).toContainText("Not linked");
  await expect(section).toContainText("K3QX");
  await expect(page.getByText("Bot token")).toHaveCount(0);
  await section.getByRole("button", { name: "Link Telegram" }).click();
  await expect(section.getByRole("link", { name: "Open Telegram" })).toHaveAttribute("href", "https://t.me/PithSaveBot?start=abc");
  await expect(page.getByTestId("pairing-code")).toHaveText("abc_DEF-123");
  await look(page, "unlinked");
});

test("a linked account can unlink", async ({ page }) => {
  await serve(page, card({ linked: true, links: 1 }));
  await open(page, "/settings");
  const section = page.getByRole("region", { name: "Telegram" });
  await expect(section).toContainText("Linked");
  await expect(section.getByRole("button", { name: "Unlink" })).toBeVisible();
  await look(page, "linked");
});

test("an unavailable bot says so and offers no link", async ({ page }) => {
  await serve(page, card({ available: false }));
  await open(page, "/settings");
  const section = page.getByRole("region", { name: "Telegram" });
  await expect(section).toContainText("not available right now");
  await expect(section.getByRole("button")).toHaveCount(0);
});
