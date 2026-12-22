import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { test, expect, type Route } from "@playwright/test";
import en from "../src/portal/en.json" with { type: "json" };
import es from "../src/portal/es-UY.json" with { type: "json" };

test("independent customer registration, loyalty, QR, permissions and logout", async ({
  page,
  browser,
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
    const bridgeRoute = (staff: boolean) => async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== (staff ? "https://store.test" : "https://club.test")) {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (url.pathname === "/" || /^\/assets\/[\w.-]+$/.test(url.pathname)) {
        await route.fulfill({
          path: resolve(
            staff ? "dist" : "portal/dist",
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
        staff,
        method: req.method(),
        path: url.pathname + url.search,
        headers: await req.allHeaders(),
        body: req.postData(),
      };
      const runRequest = async () => {
        bridge.stdin.write(JSON.stringify(payload) + "\n");
        const line = await lines.next();
        if (line.done) throw Error("Bridge stopped");
        await route.fulfill(JSON.parse(line.value));
      };
      const pending = sequence.then(runRequest, runRequest);
      sequence = pending.catch(() => undefined);
      await pending;
    };
    await page.route("**/*", bridgeRoute(false));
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
    await button(en.contrast).click();
    await button(en.campaign.claim).click();
    const proofText = page.getByText(new RegExp("^" + en.campaign.proof));
    await expect(proofText).toBeVisible();
    const proof = (await proofText.innerText()).split(" · ")[1];
    const manager = await browser.newPage({
      viewport: page.viewportSize(),
      locale: "en-US",
    });
    try {
      await manager.route("**/*", bridgeRoute(true));
      await manager.goto("https://store.test");
      await manager
        .getByLabel("Organization ID")
        .fill(JSON.parse(first.value).org);
      await manager.getByLabel("Username").fill("manager");
      await manager.getByLabel("Password").fill("a test credential only");
      const control = (name: string) =>
        manager.getByRole("button", { name, exact: true });
      await control("Sign in").click();
      await expect(manager.getByRole("navigation")).toBeVisible();
      const menu = manager.locator("#section-menu");
      if (
        !(await control("Sales and loyalty").isVisible()) &&
        (await menu.isVisible())
      )
        await menu.click();
      await control("Sales and loyalty").click();
      await control("Campaigns").click();
      await expect(manager.getByText("Campaign editor")).toHaveCount(0);
      await control("Review ranking").click();
      await manager.getByLabel(en.campaign.proof).fill(proof);
      await control("Confirm delivery").click();
      await expect(
        manager
          .getByRole("status")
          .filter({ hasText: /[a-f0-9]{32}/ })
          .first(),
      ).toBeVisible();
      await button(en.refresh).click();
      await expect(
        page.getByText(new RegExp("^" + en.campaign.receipt + " · ")),
      ).toBeVisible();
      await expect(proofText).toHaveCount(0);
    } finally {
      await manager.close();
    }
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
