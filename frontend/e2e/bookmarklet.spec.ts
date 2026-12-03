import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { once } from "node:events";
import type { AddressInfo } from "node:net";
import { expect, test } from "@playwright/test";

const TOKEN = "e2e-token-0123456789";
const auth = { headers: { "X-Token": TOKEN } };

test("the documented bookmarklet fills the save dialog and saves only after a click", async ({ page, context, baseURL }) => {
  const site = createServer((_q, res) => res.end("<title>A page</title><p>Worth keeping</p>")).listen(0, "127.0.0.1");
  await once(site, "listening");
  const from = `http://127.0.0.1:${(site.address() as AddressInfo).port}/article?id=7&ref=a#part`;
  const doc = readFileSync(new URL("../../docs/recipes/bookmarklet.md", import.meta.url), "utf8");
  const script = /^javascript:(.+)$/m.exec(doc)![1]!.replace("http://127.0.0.1:8777", baseURL!);
  const posts: string[] = [];
  context.on("request", (r) => r.method() === "POST" && posts.push(r.url()));
  try {
    await page.goto(`/?token=${TOKEN}`); // sign this browser in, as the recipe says
    await page.goto(from);
    const popup = context.waitForEvent("page");
    await page.evaluate(script);
    const dash = await popup;
    await expect(dash.getByRole("textbox", { name: "Link or text" })).toHaveValue(from);
    await expect(dash).not.toHaveURL(/save=/);
    expect(posts).toEqual([]);
    await dash.getByRole("button", { name: "Save", exact: true }).click();
    await expect(dash.getByText("Saved. Pith is reading it now.")).toBeVisible();
    const rows: { id: string; what: string }[] = await (await dash.request.get("/api/inbox", auth)).json();
    const saved = rows.find((r) => r.what.includes("/article?id=7"));
    expect(saved).toBeDefined();
    // The other journeys share this home: leave it as it was found.
    await expect.poll(async () => (await dash.request.delete(`/api/inbox/${saved!.id}`, auth)).status()).toBe(200);
  } finally {
    site.close();
  }
});
