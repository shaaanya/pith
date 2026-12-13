import { expect, test, type APIRequestContext } from "@playwright/test";
import { axeViolations, guardConsole, open, TOKEN } from "./app";

guardConsole();

async function noteId(request: APIRequestContext, title: string) {
  const lib = await (await request.get("/api/library?limit=200", { headers: { "X-Token": TOKEN } })).json();
  return lib.items.find((i: { title: string }) => i.title === title).id as string;
}

test("steps from a video are listed in order, open full size, and one can be removed", async ({ page, request }) => {
  await open(page, `/note/${await noteId(request, "Five mobility moves")}`);
  const steps = page.getByRole("region", { name: "Pictures from the video" });
  await expect(steps).toBeVisible();
  await expect(steps.getByRole("button")).toHaveCount(1);
  await steps.getByText("Show all 3 pictures, in order").click();
  const buttons = steps.locator("details").getByRole("button");
  await expect(buttons).toHaveCount(3);
  await expect(buttons.nth(0)).toContainText("Wall kneel");
  await expect(buttons.nth(2)).toContainText("Lift your hips");
  for (const img of await steps.locator("img").all()) expect(await img.evaluate((e: HTMLImageElement) => e.naturalWidth)).toBeGreaterThan(0);
  expect(await axeViolations(page)).toEqual([]);

  await buttons.nth(0).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Step 1 of 3, at 0:01 in the video")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Previous" })).toBeDisabled();
  await dialog.getByRole("button", { name: /Next/ }).click();
  await expect(dialog.getByText("Step 2 of 3, at 0:04 in the video")).toBeVisible();
  await expect(dialog.getByRole("img")).toHaveAttribute("alt", "Step 2");
  await page.screenshot({ path: "test-results/stills-open.png" });

  await dialog.getByRole("button", { name: "Remove picture" }).click();
  await page.getByRole("dialog", { name: "Remove this picture?" }).getByRole("button", { name: "Remove", exact: true }).click();
  await expect(buttons).toHaveCount(2);
  await expect(buttons.nth(1)).toContainText("Lift your hips");
});

test("a video with one cover picture shows it without a steps heading", async ({ page, request }) => {
  await open(page, `/note/${await noteId(request, "Desk setup tip")}`);
  const cover = page.getByRole("region", { name: "Picture from the video" });
  await expect(cover.getByRole("button")).toHaveCount(1);
  await expect(page.getByRole("heading", { name: "Steps from the video" })).toHaveCount(0);
  expect(await cover.locator("img").evaluate((e: HTMLImageElement) => e.naturalWidth)).toBeGreaterThan(0);
});

test("a note with no video has no pictures section", async ({ page, request }) => {
  await open(page, `/note/${await noteId(request, "A random thought about naming things")}`);
  await expect(page.getByRole("region", { name: /from the video/ })).toHaveCount(0);
});

test("@mobile the steps strip fits a phone without sideways scroll and opens full size", async ({ page, request }) => {
  await open(page, `/note/${await noteId(request, "Five mobility moves")}`);
  const steps = page.getByRole("region", { name: "Pictures from the video" });
  await steps.getByText("Show all 3 pictures, in order").click();
  await expect(steps.locator("details").getByRole("button")).toHaveCount(3);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: "test-results/stills-mobile.png" });
  await steps.locator("details").getByRole("button").first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("img")).toBeVisible();
  const box = await dialog.getByRole("img").boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  expect(await axeViolations(page)).toEqual([]);
});
