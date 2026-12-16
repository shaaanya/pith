import { expect, test, type Page } from "@playwright/test";
import { guardConsole, open } from "./app";

guardConsole();

const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

/** Fire a paste at `target` carrying optional text and image files, like a real clipboard. */
async function paste(page: Page, target: string, what: { text?: string; images?: number }) {
  await page.evaluate(
    ([sel, text, images, b64]) => {
      const data = new DataTransfer();
      if (text) data.setData("text/plain", text);
      for (let i = 0; i < Number(images); i++) {
        const bytes = Uint8Array.from(atob(String(b64)), (c) => c.charCodeAt(0));
        data.items.add(new File([bytes], "image.png", { type: "image/png" }));
      }
      const el = sel === "window" ? document.body : document.querySelector(String(sel))!;
      el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
    },
    [target, what.text ?? "", what.images ?? 0, PNG] as const,
  );
}

const dialog = (page: Page) => page.getByRole("dialog", { name: "Save something" });

test("pasting into the Save dialog: text stays in the field, an image becomes a chip", async ({ page }) => {
  await open(page);
  await page.keyboard.press("n");
  await expect(dialog(page)).toBeVisible();
  await expect(dialog(page).getByText("Paste or drop a link, text or image.")).toBeVisible();

  await paste(page, "#cap-text", { text: "just words" });
  await expect(dialog(page).getByRole("listitem")).toHaveCount(0);

  await paste(page, "#cap-text", { images: 1 });
  const chip = dialog(page).getByRole("listitem");
  await expect(chip).toHaveCount(1);
  await expect(chip).toContainText(/pasted-\d{8}-\d{6}\.png/);
  await expect(chip.locator("canvas")).toBeVisible(); // shown once the image has decoded

  await paste(page, "#cap-text", { images: 2 });
  await expect(chip).toHaveCount(3);
  const names = await chip.locator("span").allTextContents();
  expect(new Set(names).size).toBe(3);
  await dialog(page)
    .getByRole("button", { name: /^Remove / })
    .first()
    .click();
  await expect(chip).toHaveCount(2);
});

test("pasting an image with the dialog closed opens it filled, and nothing is saved until Save", async ({ page }) => {
  const posts: string[] = [];
  await page.route("**/api/inbox", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    posts.push(route.request().postData() ?? "");
    return route.fulfill({ json: { id: "p1", status: "queued" } });
  });
  await open(page);
  await expect(dialog(page)).toHaveCount(0);

  await paste(page, "window", { text: "see attached", images: 1 });
  await expect(dialog(page)).toBeVisible();
  await expect(page.getByLabel("Link or text")).toHaveValue("see attached");
  await expect(dialog(page).getByRole("listitem")).toContainText(/pasted-\d{8}-\d{6}\.png/);
  expect(posts).toEqual([]);
  await dialog(page).screenshot({ path: test.info().outputPath("paste-dialog.png") });

  await dialog(page).getByRole("button", { name: "Save", exact: true }).click();
  await expect.poll(() => posts.length).toBe(2); // the text first, then the file
  expect(posts[0]).toContain("see attached");
  expect(posts[1]).toContain('name="file"');
  expect(posts[1]).toMatch(/filename="pasted-\d{8}-\d{6}\.png"/);
  await expect(dialog(page)).toHaveCount(0);
});

test("pasting text outside a field opens the dialog; pasting into another field does not", async ({ page }) => {
  await open(page, "/search");
  await page.locator("#main").getByRole("searchbox").focus();
  await paste(page, "#main input", { text: "into search" });
  await expect(dialog(page)).toHaveCount(0);

  await paste(page, "window", { text: "https://example.com/a" });
  await expect(page.getByLabel("Link or text")).toHaveValue("https://example.com/a");
  await page.keyboard.press("Escape");
  await expect(dialog(page)).toHaveCount(0);

  await paste(page, "window", {});
  await expect(dialog(page)).toHaveCount(0);
});
