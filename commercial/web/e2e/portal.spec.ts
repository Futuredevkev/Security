import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { test, expect } from "@playwright/test";
import en from "../src/portal/en.json" with { type: "json" };
import es from "../src/portal/es-UY.json" with { type: "json" };

test("independent customer registration, loyalty, QR, permissions and logout", async ({
  page,
}) => {
  expect(Object.keys(es).sort()).toEqual(Object.keys(en).sort());
  expect(Object.keys(es.actions).sort()).toEqual(
    Object.keys(en.actions).sort(),
  );
  const bridge = spawn(
    process.env.COMMERCIAL_PYTHON ?? "python",
    ["-u", "-m", "commercial.web.e2e.portal_bridge"],
    { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let sequence = Promise.resolve();
  try {
    const first = await lines.next();
    if (first.done) throw Error("Bridge failed to initialize");
    const invite = JSON.parse(first.value).code;
    await page.route("**/*", async (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== "https://club.test") {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (url.pathname === "/" || /^\/assets\/[\w.-]+$/.test(url.pathname)) {
        await route.fulfill({
          path: resolve(
            "portal/dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const payload = {
        method: req.method(),
        path: url.pathname,
        headers: await req.allHeaders(),
        body: req.postData(),
      };
      sequence = sequence.then(async () => {
        bridge.stdin.write(JSON.stringify(payload) + "\n");
        const line = await lines.next();
        if (line.done) throw Error("Bridge stopped");
        await route.fulfill(JSON.parse(line.value));
      });
      await sequence;
    });
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });
    await page.goto("https://club.test");
    await button(en.register).click();
    await page.getByLabel(en.code).fill(invite);
    await page.getByLabel(en.alias, { exact: true }).fill("Synthetic");
    const number = await page.locator("input[name=number]").inputValue();
    await page.locator("input[name=password]").fill("Example.club.42");
    await page.locator("input[name=repeat]").fill("Example.club.42");
    await page.getByLabel(en.notice).check();
    await button(en.register).click();
    await page.getByLabel(en.consent).check();
    await button(en.join).click();
    await expect(page.getByText(en.available)).toBeVisible();
    await button(en.show).click();
    await expect(page.locator("code")).toHaveText(/^[A-F0-9]{32}$/);
    await button(en.cancel).click();
    await expect(page.locator("code")).toHaveCount(0);
    await page.getByLabel(en.birthday).selectOption("4");
    await page.getByLabel(en.visits).check();
    await button(en.save).click();
    await expect(page.getByText(en.saved)).toBeVisible();
    await page.reload();
    await expect(page.getByLabel(en.birthday)).toHaveValue("4");
    await expect(page.getByLabel(en.visits)).toBeChecked();
    await button(en.language).click();
    await expect(page.getByText(es.available)).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    await button(es.logout).click();
    await expect(page.getByText("Synthetic")).toHaveCount(0);
    await page.locator("input[name=number]").fill(number);
    await page.locator("input[name=password]").fill("Example.club.42");
    await button(es.login).click();
    await expect(page.getByText(es.available)).toBeVisible();
    expect(
      await page.evaluate(
        () => JSON.stringify(localStorage) + JSON.stringify(sessionStorage),
      ),
    ).not.toContain(number);
    expect(errors).toEqual([]);
  } finally {
    await page.unrouteAll({ behavior: "wait" });
    bridge.stdin.end();
    if (bridge.exitCode === null)
      await new Promise<void>((done) => bridge.once("exit", () => done()));
  }
});
