import { expect, test, type Page } from "@playwright/test";
import { axeViolations, guardConsole, open } from "./app";

// Telegram and the mail server are the stand-ins that e2e/stubbed_pith.py starts; Pith itself is real.
const BOT_TOKEN = "123456:SECRET-TOKEN";
const APP_PASSWORD = 'app"pass\\word';

guardConsole();

const region = (page: Page, name: string) => page.getByRole("region", { name, exact: true });

async function look(page: Page, name: string) {
  const section = page.locator("#channels");
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `overflow at ${width}`).toBeLessThanOrEqual(0);
    await section.screenshot({ path: test.info().outputPath(`${name}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1280, height: 800 });
}

test("Settings: connect Telegram, get a pairing code, disconnect", async ({ page }) => {
  await open(page, "/settings");
  const tg = region(page, "Telegram");
  await expect(tg.getByText("Not connected")).toBeVisible();
  await expect(tg.getByText("@BotFather").first()).toBeVisible();
  await expect(tg.getByRole("button", { name: "Connect Telegram" })).toBeDisabled();
  await tg.getByLabel("Bot token").fill(BOT_TOKEN);
  await tg.getByRole("button", { name: "Connect Telegram" }).click();
  await expect(tg.getByText("Connected", { exact: true })).toBeVisible();
  await expect(tg.getByLabel("Bot token")).toHaveValue("");
  await tg.getByRole("button", { name: "Get a pairing code" }).click();
  await expect(tg.getByTestId("pairing-code")).toHaveText(/^[\w-]{8,}$/);
  expect(await page.content()).not.toContain(BOT_TOKEN);
  expect(await axeViolations(page)).toEqual([]);
  await look(page, "telegram");
  await tg.getByRole("button", { name: "Disconnect Telegram" }).click();
  await expect(tg.getByText("Not connected")).toBeVisible();
  await expect(tg.getByTestId("pairing-code")).toHaveCount(0);
});

test("Settings: test, save and disconnect email", async ({ page }) => {
  await open(page, "/settings");
  const mail = region(page, "Email");
  await expect(mail.getByLabel("Mail provider")).toHaveValue("gmail");
  await expect(mail.getByRole("link", { name: /app password/i })).toHaveAttribute("href", /google\.com/);
  await mail.getByLabel("Mail provider").selectOption("other");
  await mail.getByLabel("Mail server").fill("imap.example.com");
  await mail.getByLabel("Email address").fill("me@example.com");
  await expect(mail.getByRole("button", { name: "Test connection" })).toBeDisabled();
  await mail.getByLabel("App password").fill("wrong");
  await mail.getByRole("button", { name: "Test connection" }).click();
  await expect(mail.getByRole("status")).toContainText("Could not sign in");
  await mail.getByLabel("App password").fill(APP_PASSWORD);
  await mail.getByLabel("Folder").fill("Nowhere");
  await expect(mail.getByRole("status")).toHaveText(""); // an old result does not describe new values
  await mail.getByRole("button", { name: "Test connection" }).click();
  await expect(mail.getByRole("status")).toContainText("there is no folder 'Nowhere' yet");
  await mail.getByLabel("Folder").fill("Pith");
  await mail.getByRole("button", { name: "Test connection" }).click();
  await expect(mail.getByRole("status")).toContainText("Signed in and opened the folder");
  await mail.getByRole("button", { name: "Save email" }).click();
  await expect(mail.getByText("Connected", { exact: true })).toBeVisible();
  await expect(mail.getByLabel("App password")).toHaveValue("");
  await expect(mail.getByRole("button", { name: "Test connection" })).toBeEnabled(); // the saved password is reused
  await expect(mail.getByText(/Last checked/)).toBeVisible({ timeout: 15_000 }); // the live channel polled
  expect(await axeViolations(page)).toEqual([]);
  await look(page, "email");
  await mail.getByLabel("Email address").fill("other@example.com");
  await expect(mail.getByRole("button", { name: "Save email" })).toBeDisabled(); // a new address needs the password again
  await mail.getByRole("button", { name: "Disconnect email" }).click();
  await expect(mail.getByText("Not connected")).toBeVisible();
});

test("Settings: says to start pith run when channels are not running", async ({ page }) => {
  await page.route("**/api/channels", async (route) => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), running: false } });
  });
  await open(page, "/settings");
  await expect(page.locator("#channels").getByText(/Start Pith with/)).toBeVisible();
});

test("Home with nothing saved leads to the channels section", async ({ page }) => {
  const empty: Record<string, object> = {
    desk: { groups: [], loose_count: 0 },
    library: { items: [], total: 0, next: null, active: [], attention: [] },
    state: { counts: {} },
    resurface: { items: [] },
  };
  await page.route(/\/api\/(desk|library|state|resurface)(\?|$)/, async (route) => {
    const res = await route.fetch();
    const name = new URL(route.request().url()).pathname.split("/").pop()!;
    await route.fulfill({ response: res, json: { ...(await res.json()), ...empty[name] } });
  });
  await open(page);
  await page.getByRole("link", { name: "Connect Telegram or email" }).click();
  await expect(page).toHaveURL(/#\/settings\?show=channels/);
  await expect(page.getByRole("heading", { name: "Telegram and email" })).toBeInViewport();
  await expect(page.getByRole("heading", { name: "Telegram and email" })).toBeFocused();
});
