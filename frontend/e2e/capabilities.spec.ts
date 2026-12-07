import { expect, test, type Page } from "@playwright/test";
import { guardConsole, open } from "./app";

guardConsole();

const caps = (over: object) => ({
  hosted: true,
  demo: false,
  features: { channels: true, models: true, tasks: true, privacy: true, data: true },
  ai: { paused: false, message: null, quota: null },
  ...over,
});

async function serve(page: Page, body: object) {
  await page.route("**/api/capabilities", (route) => route.fulfill({ json: body }));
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

test("local defaults: every Settings section is shown and there is no AI banner", async ({ page }) => {
  await open(page, "/settings");
  for (const h of ["Models", "What each job uses", "Privacy", "Your data"])
    await expect(page.getByRole("heading", { name: h })).toBeVisible();
  await expect(page.locator("#channels")).toBeVisible();
  await expect(page.getByTestId("ai-banner")).toHaveCount(0);
});

test("a host can hide Settings sections", async ({ page }) => {
  await serve(page, caps({ features: { channels: false, models: false, tasks: false, privacy: true, data: false } }));
  await open(page, "/settings");
  await expect(page.getByRole("heading", { name: "Privacy" })).toBeVisible();
  for (const h of ["Models", "What each job uses", "Your data"]) await expect(page.getByRole("heading", { name: h })).toHaveCount(0);
  await expect(page.locator("#channels")).toHaveCount(0);
  await look(page, "hidden");
});

test("an AI banner shows the paused message and the quota", async ({ page }) => {
  await serve(page, caps({ ai: { paused: true, message: "AI is resting for today.", quota: { used: 4, limit: 10 } } }));
  await open(page, "/");
  const banner = page.getByTestId("ai-banner");
  await expect(banner).toContainText("AI is resting for today.");
  await expect(banner).toContainText("4 of 10 AI notes used.");
  await look(page, "banner");
});

test("a message alone shows the banner without pausing AI", async ({ page }) => {
  await serve(page, caps({ ai: { paused: false, message: "Some notes are waiting for AI. They will finish on their own.", quota: null } }));
  await open(page, "/");
  const banner = page.getByTestId("ai-banner");
  await expect(banner).toHaveText("Some notes are waiting for AI. They will finish on their own.");
  await look(page, "message");
});
