import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { test, expect } from "@playwright/test";
import en from "../src/portal/en.json" with { type: "json" };
import es from "../src/portal/es-UY.json" with { type: "json" };

test("independent customer registration, loyalty, QR, permissions and logout", async ({
  page,
}, info) => {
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
    await page.getByLabel(en.segmentation).first().check();
    await button(en.join).click();
    await button(en.campaign.participate).click();
    await button(en.campaign.withdraw).click();
    await expect(button(en.campaign.participate)).toBeVisible();
    await expect(page.getByText(en.available)).toBeVisible();
    async function checkPages(list: string) {
      const group = page.getByRole("group", { name: list, exact: true });
      const control = (action: string) =>
        group.getByRole("button", { name: action + " · " + list, exact: true });
      await control(en.more).click();
      await expect(control(en.more)).toBeDisabled();
      await control(en.previous).click();
      await expect(control(en.previous)).toBeDisabled();
      await control(en.more).click();
      await control(en.first).click();
      await expect(control(en.first)).toBeDisabled();
    }
    await checkPages(en.history);
    await checkPages(en.purchases);
    await button(en.redeem).click();
    await checkPages(en.registerLabel);
    await page.locator("select[name=register_id]").selectOption({ index: 1 });
    await page
      .locator("form")
      .filter({ has: button(en.authorize) })
      .getByLabel(en.password, { exact: true })
      .fill("Example.club.42");
    await page.getByLabel(en.confirm).check();
    await button(en.authorize).click();
    await expect(
      page.getByRole("heading", { name: en.approval }),
    ).toBeFocused();
    await button(en.cancel).click();
    await expect(page.locator("code")).toHaveCount(0);
    await button(en.show).click();
    await expect(page.locator("code")).toHaveText(/^[A-F0-9]{32}$/);
    await expect(page.getByRole("heading", { name: en.scan })).toBeFocused();
    await button(en.cancel).click();
    await expect(page.locator("code")).toHaveCount(0);
    await page.getByLabel(en.birthday).selectOption("4");
    await page.getByLabel(en.visits).check();
    await page.getByLabel(en.preferenceLanguage).selectOption("es-UY");
    await button(en.save).click();
    await expect(page.getByText(es.saved)).toBeVisible();
    await page.reload();
    await expect(page.getByLabel(es.birthday)).toHaveValue("4");
    await expect(page.getByLabel(es.visits)).toBeChecked();
    await expect(page.getByText(es.available)).toBeVisible();
    await page.screenshot({
      path: info.outputPath("wallet.png"),
      mask: [page.locator(".font-mono")],
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    await button(es.language).click();
    await expect(page.getByText(en.available)).toBeVisible();
    await button(en.logout).click();
    await expect(page.getByText("Synthetic")).toHaveCount(0);
    await page.locator("input[name=number]").fill(number);
    await page.locator("input[name=password]").fill("Example.club.42");
    await button(en.login).click();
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
