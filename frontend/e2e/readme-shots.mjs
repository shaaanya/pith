// Captures the README screenshots from a throwaway Pith home seeded with readme_seed.py:
//   pnpm build && pnpm screenshots   (writes ../docs/assets/*.png)
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { chromium } from "@playwright/test";

const PORT = Number(process.env.SHOTS_PORT ?? 8794);
const TOKEN = "shots-token-0123456789";
const repo = resolve(import.meta.dirname, "../..");
const out = join(repo, "docs/assets");
const home = mkdtempSync(join(tmpdir(), "pith-shots-"));
if (spawnSync("uv", ["run", "pith", "--home", home, "init"], { cwd: repo, stdio: "ignore" }).status !== 0)
  throw new Error("pith init failed");
writeFileSync(join(home, "http_token"), TOKEN, { mode: 0o600 });
writeFileSync(
  join(home, "config.toml"),
  `[backends.heuristic]\ntype = "heuristic"\n\n[tasks]\ndistill = ["heuristic"]\nclassify = ["heuristic"]\n`,
);

const seeded = spawnSync("uv", ["run", "python", "frontend/e2e/readme_seed.py", home], { cwd: repo, stdio: "inherit" });
if (seeded.status !== 0) throw new Error("readme_seed.py failed");

const server = spawn("uv", ["run", "pith", "dashboard", "--home", home, "--port", String(PORT)], { cwd: repo, stdio: "ignore" });
const base = `http://127.0.0.1:${PORT}`;
const headers = { "X-Token": TOKEN };
try {
  for (let i = 0; ; i++) {
    try {
      if ((await fetch(base + "/favicon.ico")).ok) break;
    } catch {
      /* not up yet */
    }
    if (i > 100) throw new Error("dashboard did not start");
    await new Promise((r) => setTimeout(r, 300));
  }
  const { items } = await (await fetch(`${base}/api/library?limit=100`, { headers })).json();
  const reading = items.find((i) => i.title.startsWith("Postgres logical replication"))?.id;
  if (!reading) throw new Error("seeded note not found");
  const names = (...starts) => starts.map((t) => items.find((i) => i.title.startsWith(t))?.id).filter(Boolean);
  const desk = await (await fetch(`${base}/api/desk`, { headers })).json();
  const group = (id, title, description, icon, ...starts) => ({ id, title, description, icon, focused: true, item_ids: names(...starts) });
  const saved = await fetch(`${base}/api/desk`, {
    method: "PATCH",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({
      revision: desk.revision,
      groups: [
        group("databases", "Databases", "Postgres and cluster notes", "database", "Postgres", "Kubernetes"),
        group("kitchen", "Kitchen", "Bread, beans and baking", "book", "Sourdough", "Bread", "Slow-cooked"),
        group("tools", "Tools", "Command-line tools worth trying", "terminal", "uv:", "ripgrep"),
      ],
    }),
  });
  if (!saved.ok) throw new Error("groups were not saved");
  // A past reminder is what puts a note in Up next.
  await fetch(`${base}/api/items/${reading}`, {
    method: "PATCH",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ remind_at: new Date(Date.now() - 3600_000).toISOString() }),
  });

  const browser = await chromium.launch();
  for (const [theme, suffix] of [
    ["light", ""],
    ["dark", "-dark"],
  ]) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, colorScheme: theme });
    await page.goto(`${base}/?token=${TOKEN}`);
    await page.goto(`${base}/#/`);
    await page.locator("#main").waitFor();
    await page.getByRole("region", { name: "Up next" }).waitFor();
    await page.screenshot({ path: join(out, `dashboard${suffix}.png`) });
    if (theme === "light") {
      await page.goto(`${base}/#/note/${reading}`);
      await page.locator("#main h1").first().waitFor();
      await page.setViewportSize({ width: 1440, height: 1320 });
      await page.waitForTimeout(800); // the page fades in
      await page.screenshot({ path: join(out, "reader.png") });
    }
    await page.close();
  }
  await browser.close();
} finally {
  server.kill("SIGTERM");
}
