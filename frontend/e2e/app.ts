/** What every journey needs: the way in, the console guard and the accessibility check. */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

export const TOKEN = "e2e-token-0123456789";

/** Open the app the way a user does: the token URL sets the cookie, then deep-link into a hash route. */
export async function open(page: Page, hash = "/") {
  await page.goto(`/?token=${TOKEN}`);
  await page.goto(`/#${hash}`);
  await expect(page.locator("#main")).toBeVisible();
}

/** Any console error (CSP violations included) or uncaught exception fails the journey. */
export function guardConsole() {
  let errors: string[] = [];
  test.beforeEach(({ page }) => {
    errors = [];
    page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
    page.on("pageerror", (e) => errors.push(String(e)));
  });
  test.afterEach(() => expect(errors, "console errors / CSP violations").toEqual([]));
}

/** Serious and critical axe violations on the current page, one readable line each. */
export async function axeViolations(page: Page): Promise<string[]> {
  const res = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  return res.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id} (${v.nodes.length}) ${v.nodes[0]?.target.join(" ")}: ${v.nodes[0]?.any[0]?.message}`);
}
