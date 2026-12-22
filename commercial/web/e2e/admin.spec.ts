import { spawn, spawnSync } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { test as base, expect, type Page, type Route } from "@playwright/test";

// Route the production bundle to the real ASGI app without opening a network port.
const bridges = new WeakMap<Page, (route: Route) => Promise<void>>();
const test = base.extend<{ admin: Page }>({
  admin: async ({ page }, run) => {
    const processApi = spawn(
      process.env.COMMERCIAL_PYTHON ?? "python",
      ["-X", "utf8", "-u", "-m", "commercial.web.e2e.bridge"],
      { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
    );
    const lines = createInterface({ input: processApi.stdout })[
      Symbol.asyncIterator
    ]();
    let sequence = Promise.resolve();
    const unexpected: string[] = [];
    page.on("pageerror", (error) => unexpected.push(error.message));
    const bridge = async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== "https://admin.test") {
        unexpected.push(url.origin);
        await route.abort();
        return;
      }
      if (url.pathname === "/" || /^\/assets\/[\w.-]+$/.test(url.pathname)) {
        await route.fulfill({
          path: resolve(
            "dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
          headers: { "Referrer-Policy": "no-referrer" },
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const headers = await req.allHeaders();
      const payload = {
        method: req.method(),
        path: url.pathname + url.search,
        body: req.postData(),
        headers,
      };
      const runRequest = async () => {
        processApi.stdin.write(JSON.stringify(payload) + "\n");
        const line = await lines.next();
        if (line.done) throw new Error("ASGI bridge stopped");
        const response = JSON.parse(line.value);
        if (
          req.method() === "POST" &&
          url.pathname === "/api/v1/sales/write" &&
          JSON.parse(payload.body ?? "{}").reference === "TEST-LOST-ACK" &&
          response.status === 200
        ) {
          await route.abort("connectionfailed");
        } else await route.fulfill(response);
      };
      const pending = sequence.then(runRequest, runRequest);
      sequence = pending.catch(() => undefined);
      await pending;
    };
    bridges.set(page, bridge);
    await page.route("**/*", bridge);
    try {
      const ready = await lines.next();
      if (ready.done || ready.value !== "ready") {
        throw new Error("ASGI bridge failed to initialize");
      }
      await page.goto("https://admin.test");
      await run(page);
      expect(unexpected).toEqual([]);
    } finally {
      await page.unrouteAll({ behavior: "wait" });
      processApi.stdin.end();
      await new Promise<void>((resolveExit) => {
        if (processApi.exitCode !== null) resolveExit();
        else processApi.once("exit", () => resolveExit());
      });
    }
  },
});
const password = "Example!staff42";
async function setup(page: Page) {
  await page.getByLabel("Setup token").fill("t".repeat(32));
  await page.getByLabel("Organization", { exact: true }).fill("Demo Salto");
  await page.getByLabel("Username").fill("operator");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create owner account" }).click();
  await expect(
    page.getByRole("heading", { name: "Organization", exact: true }),
  ).toBeVisible();
}
function button(page: Page, name: string) {
  return page.getByRole("button", { name, exact: true });
}
async function navigate(page: Page, name: string, redirected = false) {
  const menu = page.locator("#section-menu");
  await expect(page.getByRole("navigation")).toBeVisible();
  if (
    !(await page
      .getByRole("navigation")
      .getByRole("button", { name, exact: true })
      .isVisible()) &&
    (await menu.isVisible()) &&
    (await menu.getAttribute("aria-expanded")) === "false"
  )
    await menu.click();
  await page
    .getByRole("navigation")
    .getByRole("button", { name, exact: true })
    .click();
  if (!redirected)
    await expect(
      page.getByRole("heading", { name, exact: true }).first(),
    ).toBeVisible();
}
async function create(page: Page, section: string, type: string, name: string) {
  await navigate(page, section);
  await button(page, "Add " + type).click();
  await page.getByLabel("Name", { exact: true }).fill(name);
  if (type !== "business") {
    const parent = page.getByRole("dialog").getByRole("combobox");
    await expect(parent.locator("option")).toHaveCount(2);
    await parent.selectOption({ index: 1 });
  }
  await button(page, "Save").click();
  await expect(page.getByText(name, { exact: true })).toBeVisible();
}
test("setup, business hierarchy, staff grants and session boundaries", async ({
  admin: page,
}, info) => {
  await setup(page);
  await button(page, "Edit").click();
  await page.getByLabel("Currency").selectOption("USD");
  await button(page, "Save").click();
  await expect(page.getByText("USD")).toBeVisible();
  await create(page, "Businesses", "business", "Market");
  await create(page, "Branches", "branch", "Centro");
  await create(page, "Installations", "installation", "Local");
  await create(page, "Registers", "register", "Register 1");
  await button(page, "Edit Register 1").click();
  await page.getByLabel("Name", { exact: true }).fill("Till A");
  await button(page, "Save").click();
  await expect(page.getByText("Till A")).toBeVisible();
  await navigate(page, "Staff access");
  await button(page, "Add user").click();
  await expect(
    page.getByRole("dialog").getByLabel("Branch").locator("option"),
  ).toHaveCount(2);
  await page.screenshot({
    path: info.outputPath("form.png"),
    animations: "disabled",
  });
  if (info.project.name === "mobile") {
    expect((await page.getByRole("dialog").boundingBox())?.width).toBe(
      page.viewportSize()?.width,
    );
    expect((await button(page, "Save").boundingBox())?.width).toBe(
      page.viewportSize()!.width - 32,
    );
  }
  await page.getByLabel("Username").fill("cashier_1");
  await page.getByLabel("Password").fill(password);
  await page
    .getByRole("dialog")
    .getByLabel("Branch")
    .selectOption({ index: 1 });
  await button(page, "Save").click();
  await expect(page.getByText("cashier_1")).toBeVisible();
  await expect(page.getByText("Branch · Centro")).toBeVisible();
  await page.screenshot({
    animations: "disabled",
    path: info.outputPath("staff.png"),
  });
  await button(
    page,
    info.project.name === "mobile" ? "Light mode" : "Dark mode",
  ).click();
  await page.screenshot({
    animations: "disabled",
    path: info.outputPath("staff-inverse.png"),
  });
  await button(page, "Edit cashier_1").click();
  await page.getByLabel("Active").uncheck();
  await button(page, "Save").click();
  await expect(page.getByText(/Cashier · Inactive/)).toBeVisible();
  await button(page, "Edit cashier_1").click();
  await page.getByLabel("Active").check();
  await button(page, "Save").click();
  await expect(page.getByText(/Cashier · Active/)).toBeVisible();
  await navigate(page, "System health");
  await expect(page.getByText("Service ready")).toBeVisible();
  await expect(button(page, "Enable integration")).toHaveCount(0);
  await navigate(page, "Audit log");
  await expect(page.getByText("Register updated")).toBeVisible();
  await button(page, "Sign out").click();
  await expect(page.getByLabel("Organization ID")).toHaveValue(
    /^[a-f0-9]{32}$/,
  );
  await page.getByLabel("Username").fill("cashier_1");
  await page.getByLabel("Password").fill(password);
  await button(page, "Sign in").click();
  await expect(page.getByText("Market", { exact: true })).toBeVisible();
  if (await page.locator("#section-menu").isVisible())
    await page.locator("#section-menu").click();
  await expect(button(page, "Staff access")).toHaveCount(0);
  await expect(button(page, "Add business")).toHaveCount(0);
  await expect(button(page, "Audit log")).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("Market", { exact: true })).toBeVisible();
});
test("language, keyboard, error handling, themes and empty state", async ({
  admin: page,
}, info) => {
  await setup(page);
  if (info.project.name !== "desktop") {
    const menu = button(page, "More");
    await expect(button(page, "Sales and loyalty")).toBeInViewport();
    await expect(button(page, "Customers")).toBeInViewport();
    await expect(button(page, "Business Insights")).toBeInViewport();
    await expect(button(page, "Businesses")).toBeHidden();
    await menu.click();
    await page.keyboard.press("Escape");
    await expect(menu).toBeFocused();
    await expect(menu).toHaveAttribute("aria-expanded", "false");
    await menu.click();
    await expect(menu).toHaveAttribute("aria-expanded", "true");
    await expect(button(page, "Businesses")).toBeInViewport();
  }
  await navigate(page, "Businesses");
  await expect(page.getByText("No records yet")).toBeVisible();
  await button(page, "Add business").click();
  await expect(page.getByLabel("Name", { exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(button(page, "Add business")).toBeFocused();
  await button(page, "Switch to Spanish").click();
  await expect(page.locator("html")).toHaveAttribute("lang", "es-UY");
  await navigate(page, "Estado del sistema");
  await expect(page.getByText("Servicio disponible")).toBeVisible();
  await page.screenshot({
    animations: "disabled",
    path: info.outputPath("health.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await button(
    page,
    info.project.name === "mobile" ? "Modo claro" : "Modo oscuro",
  ).click();
  await button(page, "Alto contraste").click();
  await expect(page.locator("html")).toHaveClass(/theme-high-contrast/);
  await page.screenshot({
    animations: "disabled",
    path: info.outputPath("contrast.png"),
  });
  await button(page, "Cerrar sesión").click();
  await page.getByLabel("Usuario").fill("invalid");
  await page.getByLabel("Contraseña").fill(password);
  await button(page, "Iniciar sesión").click();
  await expect(page.getByRole("alert")).toContainText("Verificá");
});
test("retry after a lost response and expire a session", async ({
  admin: page,
}) => {
  await setup(page);
  await navigate(page, "Businesses");
  await button(page, "Add business").click();
  await page.getByLabel("Name", { exact: true }).fill("Store");
  let key: string | undefined;
  await page.route("**/api/v1/businesses", async (route) => {
    const headers = await route.request().allHeaders();
    expect(headers["x-csrf-token"]).toBeTruthy();
    if (!key) {
      key = headers["idempotency-key"];
      expect(key).toBeTruthy();
      await route.abort();
      return;
    }
    expect(headers["idempotency-key"]).toBe(key);
    await route.fallback();
  });
  await button(page, "Save").click();
  await expect(page.getByRole("alert")).toContainText("did not confirm");
  await button(page, "Save").click();
  await expect(page.getByText("Store", { exact: true })).toHaveCount(1);
  await page.route("**/api/v1/registers?*", (route) =>
    route.fulfill({ status: 401, json: { detail: "unauthenticated" } }),
  );
  await navigate(page, "Registers", true);
  await expect(button(page, "Sign in")).toBeVisible();
  await expect(page.getByText("Store", { exact: true })).toHaveCount(0);
});
test("configured source requires explicit confirmation", async ({
  admin: page,
}) => {
  await setup(page);
  let enabled = false;
  const state = () => ({
    ready: true,
    mqtt: {
      configured: true,
      state: enabled ? "online" : "stopped",
      enabled,
      projected: 42,
      queue_depth: 0,
    },
  });
  await page.route("**/api/v1/health", (route) =>
    route.fulfill({ json: state() }),
  );
  await page.route("**/api/v1/integration", (route) => {
    expect(route.request().method()).toBe("POST");
    enabled = route.request().postDataJSON().enabled;
    return route.fulfill({ json: state() });
  });
  await navigate(page, "System health");
  await button(page, "Enable integration").click();
  await button(page, "Cancel").click();
  expect(enabled).toBeFalsy();
  await button(page, "Enable integration").click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Enable integration" })
    .click();
  await expect(page.getByText("MQTT source · Online")).toBeVisible();
  await expect(page.getByText("42", { exact: true })).toBeVisible();
  await button(page, "Disable integration").click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Disable integration" })
    .click();
  await expect(page.getByText("MQTT source · Stopped")).toBeVisible();
});

test("Insights empty, degraded and calibration filters", async ({
  admin: page,
}, info) => {
  await setup(page);
  await create(page, "Businesses", "business", "Demo");
  await create(page, "Branches", "branch", "North");
  await create(page, "Installations", "installation", "Entrance");
  await navigate(page, "Business Insights");
  await expect(
    page.getByText("No measurements for this selection."),
  ).toBeVisible();
  await expect(page.getByText(/Source unavailable/)).toBeVisible();
  await page
    .getByRole("combobox", { name: "Mode", exact: true })
    .selectOption("true");
  await expect(
    page.getByRole("heading", {
      name: "Entrance · All access points · Calibration",
    }),
  ).toBeVisible();
  await page
    .getByRole("combobox", { name: "Period", exact: true })
    .selectOption("hour");
  await button(page, "High contrast").click();
  await button(page, "Switch to Spanish").click();
  await expect(
    page.getByText("No hay mediciones para esta selección."),
  ).toBeVisible();
  await page.screenshot({ path: info.outputPath("insights.png") });
});

test("Insights uses a fixed scale and excludes dwell-only hours", async ({
  admin: page,
}, info) => {
  await setup(page);
  await create(page, "Businesses", "business", "Test");
  await create(page, "Branches", "branch", "Demo");
  await create(page, "Installations", "installation", "Rates");
  await navigate(page, "Business Insights");
  await page
    .getByRole("combobox", { name: "Access point", exact: true })
    .selectOption({ label: "Gate" });
  const region = page.getByRole("region", {
    name: "Entries per sampled hour",
    exact: true,
  });
  await page.setViewportSize({ width: 1366, height: 768 });
  await expect(region.getByRole("row")).toHaveCount(3);
  await expect(page.getByText(/A full bar means 60/)).toBeVisible();
  for (const [rate, percent] of [
    ["24", 40],
    ["72", 100],
  ] as const) {
    const cell = region.getByRole("cell", { name: rate, exact: true });
    await expect(cell).toBeVisible();
    const bar = cell.locator('[aria-hidden="true"]');
    expect(
      await bar.evaluate((el) =>
        Math.round(
          (100 * el.firstElementChild!.getBoundingClientRect().width) /
            el.getBoundingClientRect().width,
        ),
      ),
    ).toBe(percent);
  }
  await page.setViewportSize({ width: 320, height: 640 });
  await expect(region.getByRole("table")).toHaveCount(0);
  await expect(region.getByRole("definition")).toHaveCount(16);
  await expect(
    region.getByRole("definition").filter({ hasText: "72" }),
  ).toBeVisible();
  await expect
    .poll(() => region.evaluate((el) => el.scrollWidth <= el.clientWidth))
    .toBe(true);
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    )
    .toBe(true);
  await region
    .locator("dl")
    .first()
    .evaluate((el) => el.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: info.outputPath("rates.png") });
});

test("Insights measurements, owner calibration, keyboard and download", async ({
  admin: page,
}, info) => {
  await setup(page);
  await create(page, "Businesses", "business", "Test");
  await create(page, "Branches", "branch", "Demo");
  await create(page, "Installations", "installation", "Synthetic");
  await navigate(page, "Business Insights");
  await expect(
    page.getByRole("region", { name: /Entries by weekday/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: /Observed results/ }),
  ).toBeVisible();
  await expect(page.getByText(/Spatial coverage is unavailable/)).toBeVisible();
  await page
    .getByRole("region", { name: /Entries by weekday/ })
    .screenshot({ path: info.outputPath("temporal.png") });
  const region = page.getByRole("region", { name: /Entries by weekday/ });
  await expect(
    region.getByRole("cell", { name: "4", exact: true }),
  ).toBeVisible();
  const viewport = page.viewportSize()!;
  for (const width of [320, 375, 390, 768, 820, 1024, 1366, 1440, 1920]) {
    await page.setViewportSize({ width, height: 480 });
    await expect
      .poll(
        () =>
          region.evaluate((el) => {
            const cell = el
              .querySelector("tbody td:last-child")
              ?.getBoundingClientRect();
            return (
              !!cell &&
              cell.right <= innerWidth &&
              cell.left >= 0 &&
              document.documentElement.scrollWidth <= innerWidth
            );
          }),
        { message: "Recorded count reflows at " + width },
      )
      .toBe(true);
  }
  await page.setViewportSize(viewport);
  await button(page, "Show all hours").click();
  await expect(region.getByRole("columnheader", { name: "23" })).toBeVisible();
  await region.screenshot({ path: info.outputPath("grid.png") });
  await button(page, "Show recorded hours").click();
  const pending = page.waitForEvent("download");
  await button(page, "Export CSV").click();
  expect((await pending).suggestedFilename()).toBe("insights.csv");
  await button(page, "Add access point").click();
  await page.getByLabel("Name", { exact: true }).fill("Calibration");
  await page.getByLabel("Outside zone").fill("Outdoor");
  await page.getByLabel("Inside zone").fill("Indoor");
  await expect(
    page.getByRole("checkbox", { name: "Calibration" }),
  ).toBeChecked();
  await button(page, "Save").click();
  await expect(page.getByText("Calibration · v1")).toBeVisible();
  await button(page, "Edit").click();
  await page.keyboard.press("Escape");
  await expect(button(page, "Edit")).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: info.outputPath("measurements.png"),
    fullPage: true,
  });
  const access = page.getByRole("combobox", {
    name: "Access point",
    exact: true,
  });
  await page.route("**/api/v1/insights?*access_id=*", async (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set("access_offset", "100");
    await route.fallback({ url: url.toString() });
  });
  await access.selectOption({ label: "Calibration" });
  await expect(
    page.getByRole("heading", {
      name: "Synthetic · Calibration · Observed traffic",
    }),
  ).toBeVisible();
  await expect(page.getByText("Calibration · v1")).toHaveCount(0);
  await expect(access.locator("option:checked")).toHaveText("Calibration");
});

async function registerCustomer(page: Page) {
  await button(page, "Enroll customer").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Customer alias").fill("Test Alias");
  await dialog.getByRole("button", { name: "Enroll customer" }).click();
  await expect(dialog.getByRole("checkbox").first()).toBeFocused();
  await dialog.getByRole("checkbox").first().check();
  await dialog.getByRole("checkbox").last().check();
  await dialog.getByRole("button", { name: "Enroll customer" }).click();
  await expect(page.getByRole("img", { name: "Customer QR" })).toBeVisible();
  const code = await page.locator("code").innerText();
  expect(code).toMatch(/^[A-F0-9]{32}$/);
  await page.emulateMedia({ media: "print" });
  await expect(page.getByRole("img", { name: "Customer QR" })).toBeVisible();
  await expect(page.getByText("Test Alias")).toHaveCount(0);
  await page.emulateMedia({ media: "screen" });
  await button(page, "Close").click();
  await expect(page.getByText(code)).toHaveCount(0);
  return code;
}
async function scan(page: Page, code: string) {
  const field = page.getByLabel("Scan or enter");
  await field.fill(code);
  await field.press("Enter");
}
test("customer consent, visits, history, rights and revoked QR", async ({
  admin: page,
}, info) => {
  await setup(page);
  await create(page, "Businesses", "business", "Market");
  await create(page, "Branches", "branch", "Centro");
  await navigate(page, "Customers");
  const branch = page.getByRole("combobox", { name: "Branch" });
  await branch.selectOption({ index: 1 });
  const code = await registerCustomer(page);
  await scan(page, code);
  await button(page, "Confirm visit").click();
  await expect(page.getByText("Changes saved")).toBeVisible();
  await page.getByLabel("Alias starts with").fill("te");
  await button(page, "Search").click();
  const profile = page.getByRole("button", { name: /Test Alias/ });
  await profile.click();
  await expect(page.getByText("Verified visit", { exact: true })).toBeVisible();
  await page.screenshot({
    path: info.outputPath("customer.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await button(page, "Export this page").click();
  const pending = page.waitForEvent("download");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Export this page" })
    .click();
  expect((await pending).suggestedFilename()).toMatch(/\.json$/);
  for (const action of ["Change visit consent", "Revoke QR"]) {
    await button(page, action).click();
    await button(page, "Confirm").click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }
  await button(page, "Back to customers").click();
  await scan(page, code);
  await expect(page.getByRole("alert")).toBeVisible();
  await profile.click();
  for (const action of ["Close registration", "Erase profile"]) {
    await button(page, action).click();
    await button(page, "Confirm").click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }
  await expect(page.getByText("No records yet")).toBeVisible();
  await button(page, "Switch to Spanish").click();
  await expect(button(page, "Registrar cliente")).toBeVisible();
});
test("cashier customer workflow requires a register and hides directory", async ({
  admin: page,
}) => {
  await setup(page);
  await create(page, "Businesses", "business", "Market");
  await create(page, "Branches", "branch", "Centro");
  await create(page, "Registers", "register", "Counter");
  await navigate(page, "Staff access");
  await button(page, "Add user").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Username").fill("clerk");
  await dialog.getByLabel("Password").fill(password);
  await dialog.getByLabel("Branch").selectOption({ index: 1 });
  await button(page, "Save").click();
  await expect(page.getByText("clerk")).toBeVisible();
  await button(page, "Sign out").click();
  await page.getByLabel("Username").fill("clerk");
  await page.getByLabel("Password").fill(password);
  await button(page, "Sign in").click();
  await navigate(page, "Customers");
  await expect(button(page, "Enroll customer")).toHaveCount(0);
  await page
    .getByRole("combobox", { name: "Register" })
    .selectOption({ index: 1 });
  const code = await registerCustomer(page);
  await expect(button(page, "Search")).toHaveCount(0);
  await scan(page, code);
  await button(page, "Confirm visit").click();
  await expect(page.getByText("Changes saved")).toBeVisible();
  await expect(page.getByText("Test Alias")).toHaveCount(0);
});

async function salesSetup(page: Page) {
  await setup(page);
  await create(page, "Businesses", "business", "Market");
  await create(page, "Branches", "branch", "Centro");
  await create(page, "Registers", "register", "Register 1");
  page.on("dialog", (dialog) => dialog.accept());
}
async function selectTill(page: Page) {
  await navigate(page, "Sales and loyalty");
  await page
    .getByRole("combobox", { name: "Branch", exact: true })
    .selectOption({ index: 1 });
  await page
    .getByRole("combobox", { name: "Register", exact: true })
    .selectOption({ index: 1 });
}
async function openTill(page: Page) {
  await button(page, "Register access").click();
  const grant = page.waitForEvent("dialog");
  await button(page, "Grant").click();
  expect((await grant).message()).toContain("Grant");
  expect((await grant).message()).toContain("Centro");
  expect((await grant).message()).toContain("operator");
  await expect(page.getByText(/Changes saved ·/)).toBeVisible();
  const checkoutStart = performance.now();
  await button(page, "Checkout").click();
  await expect(page.getByLabel("Opening cash")).toBeVisible();
  const elapsed = performance.now() - checkoutStart;
  process.stdout.write(
    `Checkout ready ${page.viewportSize()?.width} ${elapsed.toFixed(1)} ms\n`,
  );
  expect(elapsed).toBeLessThan(5000);
  await page.getByLabel("Opening cash").fill("50");
  await button(page, "Open shift").click();
  await expect(page.getByText("Expected cash", { exact: false })).toBeVisible();
}
test("register access identifies the action, operator and branch", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await button(page, "Register access").click();
  for (const action of ["Grant", "Revoke"]) {
    const dialog = page.waitForEvent("dialog");
    await button(page, action).click();
    const message = (await dialog).message();
    expect(message.split("\n")).toContain(action);
    expect(message).toContain("operator");
    expect(message).toContain("Centro");
    await expect(page.getByText(/Changes saved ·/)).toBeVisible();
    await button(page, "Close").click();
  }
});

test("team: scoped synthetic history", async ({ admin: page }) => {
  await salesSetup(page);
  await selectTill(page);
  await button(page, "Team").click();
  await expect(page.getByText("No goals for this register")).toBeVisible();
  const refresh = button(page, "Refresh goals");
  await refresh.focus();
  await page.keyboard.press("Shift+Tab");
  await expect(refresh).not.toBeFocused();
  await page.keyboard.press("Tab");
  await expect(refresh).toBeFocused();
  const refreshed = page.waitForResponse("**/api/v1/team/read");
  await page.keyboard.press("Enter");
  expect((await refreshed).ok()).toBeTruthy();
  await expect(page.getByText("No goals for this register")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await expect(page.getByText(/Synthetic only/)).toBeVisible();
});
test("sales: split payments, duplicate receipt, shift and report", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await openTill(page);
  await page.getByLabel("Amount", { exact: true }).first().fill("100,50");
  await page.getByLabel("Receipt number").fill("T-123");
  await page.getByLabel("Split payment").check();
  await page.getByLabel("Cash", { exact: true }).fill("50");
  await button(page, "Review purchase").click();
  await expect(page.getByRole("alert")).toContainText("must match");
  await page.getByLabel("Card", { exact: true }).fill("50.50");
  await button(page, "Review purchase").click();
  await button(page, "Cancel").click();
  await expect(page.getByLabel("Receipt number")).toHaveValue("T-123");
  await expect(page.getByLabel("Card", { exact: true })).toHaveValue("50.50");
  await expect(page.getByLabel("Split payment")).toBeChecked();
  await button(page, "Review purchase").click();
  await button(page, "Confirm purchase").click();
  await expect(page.getByText("Expected cash", { exact: false })).toContainText(
    "100.00",
  );
  await page.getByLabel("Amount", { exact: true }).first().fill("100.50");
  await page.getByLabel("Receipt number").fill("T-123");
  await button(page, "Review purchase").click();
  await button(page, "Confirm purchase").click();
  await expect(page.getByRole("alert")).toContainText("conflicting");
  await button(page, "Cancel").click();
  await page.getByLabel("Counted cash").fill("100");
  await button(page, "Close shift").click();
  await expect(button(page, "Open shift")).toBeVisible();
  await button(page, "Reports").click();
  await expect(page.getByRole("cell", { name: /100.50/ })).toHaveCount(1);
  await expect(page.getByText("Sales comparison")).toBeVisible();
  await page.getByLabel("Guided question").selectOption("returning");
  await expect(page.getByText(/No recorded return/)).toBeVisible();
  await button(page, "Campaign draft").click();
  await page.getByLabel("Draft message").fill("Synthetic suggestion");
  await button(page, "Campaign draft").click();
  await expect(page.getByLabel("Draft message")).toHaveCount(0);
  const pending = page.waitForEvent("download");
  await button(page, "Export daily CSV").click();
  expect((await pending).suggestedFilename()).toBe("sales.csv");
  await button(page, "Reconciliation").click();
  await expect(page.getByText("Balance discrepancies · 0")).toBeVisible();
});
test("sales: program, enrollment, scanner and identified sale", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await navigate(page, "Customers");
  await page
    .getByRole("combobox", { name: "Branch" })
    .selectOption({ index: 1 });
  const code = await registerCustomer(page);
  await selectTill(page);
  await openTill(page);
  await button(page, "Program").click();
  await button(page, "Add · Rewards").click();
  await page.getByLabel("Stable reference").fill("coffee");
  await page.getByLabel("Name", { exact: true }).last().fill("Coffee");
  await page.getByLabel("Point cost").fill("10");
  await page.getByLabel("Lifetime stock limit").fill("1");
  await button(page, "Simulate purchase").click();
  await button(page, "Publish program").click();
  await expect(
    page.getByRole("heading", { name: "Program · 1" }),
  ).toBeVisible();
  await button(page, "Membership").click();
  await page.getByLabel("Customer QR or code").fill(code);
  await page.getByLabel("Customer QR or code").press("Enter");
  await page.getByLabel(/customer accepted/).check();
  await button(page, "Join loyalty program").click();
  await expect(page.getByLabel("Customer QR or code")).toBeVisible();
  await button(page, "Checkout").click();
  const qr = page.getByLabel("Customer QR or code");
  await qr.fill(code);
  await qr.press("Enter");
  const amount = page.getByLabel("Amount", { exact: true }).first();
  await expect(amount).toBeFocused();
  await page.clock.install();
  await amount.fill("1250");
  await page.getByLabel("Receipt number").fill("QR-EXPIRY");
  await button(page, "Add item").click();
  await page.getByLabel("Product code", { exact: true }).fill("SKU1");
  await page.getByLabel("Quantity", { exact: true }).fill("2");
  await page.getByLabel("Line total", { exact: true }).fill("1250");
  await page.getByLabel("Split payment").check();
  await page.getByLabel("Cash", { exact: true }).fill("250");
  await page.getByLabel("Card", { exact: true }).fill("1000");
  await button(page, "Review purchase").click();
  await expect(page.getByText(/Points \+12/)).toBeVisible();
  await page.clock.fastForward(121000);
  await expect(page.getByRole("status")).toContainText("Code expired");
  await expect(qr).toBeFocused();
  await expect(qr).toHaveValue("");
  await expect(amount).toHaveValue("1250");
  await expect(page.getByLabel("Receipt number")).toHaveValue("QR-EXPIRY");
  await expect(page.getByLabel("Product code", { exact: true })).toHaveValue(
    "SKU1",
  );
  await expect(page.getByLabel("Quantity", { exact: true })).toHaveValue("2");
  await expect(page.getByLabel("Line total", { exact: true })).toHaveValue(
    "1250",
  );
  await expect(page.getByLabel("Cash", { exact: true })).toHaveValue("250");
  await expect(page.getByLabel("Card", { exact: true })).toHaveValue("1000");
  await qr.fill(code);
  await button(page, "Review purchase").click();
  await button(page, "Confirm purchase").click();
  await expect(page.getByText("Points · 12")).toBeVisible();
  async function present() {
    const field = page.getByLabel("Customer QR or code", { exact: true });
    await field.fill(code);
    await field.press("Enter");
  }
  await button(page, "Membership").click();
  await present();
  await button(page, "Issue physical authorization").click();
  const proof = await page.locator("code").innerText();
  await button(page, "Close").click();
  await present();
  await page.getByLabel("Single-use authorization").fill(proof);
  await button(page, "Redeem").click();
  await present();
  await expect(page.getByText(/2 Points ·/)).toBeVisible();
  await button(page, "Checkout").click();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await button(page, "Switch to Spanish").click();
  await expect(button(page, "Revisar compra")).toBeVisible();
});

test("sales: interrupted response body retains the committed purchase key", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await openTill(page);
  await page.getByLabel("Amount", { exact: true }).first().fill("23");
  await page.getByLabel("Receipt number").fill("TEST-BODY");
  await button(page, "Review purchase").click();
  await page.evaluate(() => {
    const read = Response.prototype.json;
    Response.prototype.json = async function () {
      if (this.ok && this.url.endsWith("/sales/write")) {
        Response.prototype.json = read;
        throw new TypeError("Interrupted response stream");
      }
      return read.call(this);
    };
  });
  await button(page, "Confirm purchase").click();
  await button(page, "Check confirmation").click();
  await expect(page.getByText("Expected cash", { exact: false })).toContainText(
    "73.00",
  );
  await button(page, "Operations").click();
  await expect(page.getByText(/TEST-BODY/)).toHaveCount(1);
});

test("sales: lost purchase acknowledgment survives reload and resolves once", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await openTill(page);
  await page.getByLabel("Amount", { exact: true }).first().fill("23");
  await page.getByLabel("Receipt number").fill("TEST-LOST-ACK");
  await button(page, "Review purchase").click();
  await button(page, "Confirm purchase").click();
  await expect(button(page, "Check confirmation")).toBeVisible();
  await page.reload();
  await selectTill(page);
  await button(page, "Check confirmation").click();
  await expect(page.getByText("Expected cash", { exact: false })).toContainText(
    "73.00",
  );
  await button(page, "Operations").click();
  await expect(page.getByText(/TEST-LOST-ACK/)).toHaveCount(1);
});

test("sales: cashier requests partial refund and owner approves original channel", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await navigate(page, "Staff access");
  await button(page, "Add user").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Username").fill("clerk");
  await dialog.getByLabel("Password").fill(password);
  await dialog.getByLabel("Branch").selectOption({ index: 1 });
  await button(page, "Save").click();
  await expect(page.getByText("clerk")).toBeVisible();
  async function change(username: string) {
    await button(page, "Sign out").click();
    await page.getByLabel("Username").fill(username);
    await page.getByLabel("Password").fill(password);
    await button(page, "Sign in").click();
  }
  await change("clerk");
  await navigate(page, "Sales and loyalty");
  await page
    .getByRole("combobox", { name: "Register", exact: true })
    .selectOption({ index: 1 });
  await expect(button(page, "Approvals")).toHaveCount(0);
  await page.getByLabel("Opening cash").fill("100");
  await button(page, "Open shift").click();
  await page.getByLabel("Amount", { exact: true }).first().fill("35");
  await button(page, "Review purchase").click();
  await button(page, "Confirm purchase").click();
  await expect(page.getByText(/Expected cash ·/)).toContainText("135.00");
  await button(page, "Operations").click();
  await page.locator("summary").first().click();
  await page.getByLabel("Amount", { exact: true }).fill("10");
  await page.getByLabel("Cash", { exact: true }).fill("10");
  await page.getByLabel("Reason").fill("Partial return");
  await button(page, "Request refund").click();
  await expect(page.getByText(/Partial return/)).toBeVisible();
  await change("operator");
  await selectTill(page);
  await button(page, "Approvals").click();
  await expect(page.getByText(/Cash ·/)).toContainText("10.00");
  await button(page, "Approve").click();
  await expect(page.getByText(/Changes saved ·/)).toBeVisible();
  await button(page, "Checkout").click();
  await expect(page.getByText(/Expected cash ·/)).toContainText("125.00");
});

test("imports: reviewed offline delivery and recovery", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await openTill(page);
  await button(page, "Imports").click();
  await page
    .getByLabel("Source text")
    .fill("reference,amount,channel,currency\nA,123,cash,UYU");
  await button(page, "Preview batch").click();
  await expect(button(page, "Approve and queue")).toBeDisabled();
  await page.getByRole("checkbox", { name: /I checked/ }).check();
  await button(page, "Approve and queue").click();
  await button(page, "Simulate outage").click();
  await expect(page.getByText(/Failed attempts 1/)).toBeVisible();
  await button(page, "Checkout").click();
  await button(page, "Imports").click();
  await button(page, "Check latest batch").click();
  await button(page, "Post next ticket").click();
  await expect(page.getByText(/Batch reconciled/)).toBeVisible();
});

test("voluntary synthetic check and removal preserve QR", async ({
  admin: page,
}) => {
  await setup(page);
  await create(page, "Businesses", "business", "Market");
  await create(page, "Branches", "branch", "Centro");
  await navigate(page, "Staff access");
  await button(page, "Add user").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Username").fill("supervisor");
  await dialog.getByLabel("Password").fill(password);
  await dialog.getByLabel("Role").selectOption("manager");
  await dialog.getByLabel("Branch").selectOption({ index: 1 });
  await button(page, "Save").click();
  await expect(page.getByText("supervisor")).toBeVisible();
  await button(page, "Sign out").click();
  await page.getByLabel("Username").fill("supervisor");
  await page.getByLabel("Password").fill(password);
  await button(page, "Sign in").click();
  await navigate(page, "Customers");
  const code = await registerCustomer(page);
  await scan(page, code);
  await page.getByText("Synthetic 1:1 assistance").click();
  await expect(button(page, "Enroll test template")).toBeDisabled();
  await page.getByLabel(/Separate consent/).check();
  await button(page, "Enroll test template").click();
  await expect(page.getByText(/Test template enrolled/)).toBeVisible();
  await scan(page, code);
  await page.getByText("Synthetic 1:1 assistance").click();
  await page.getByLabel("Test scenario").selectOption("clear");
  await page.getByLabel(/Customer volunteers/).check();
  await button(page, "Run simulation").click();
  await expect(page.getByText(/Synthetic match/)).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await button(page, "Cancel").click();
  await page.getByLabel("Alias starts with").fill("te");
  await button(page, "Search").click();
  await page.getByRole("button", { name: /Test Alias/ }).click();
  await button(page, "Withdraw consent and delete test template").click();
  await expect(page.getByText(/Synthetic consent withdrawn/)).toBeVisible();
  await button(page, "Back to customers").click();
  await scan(page, code);
  await button(page, "Confirm visit").click();
  await expect(page.getByText("Changes saved")).toBeVisible();
});

if (process.env.COMMERCIAL_WALKTHROUGH === "1") {
  test("local synthetic walkthrough", async ({ admin: page }) => {
    test.setTimeout(120000);
    await salesSetup(page);
    await create(page, "Installations", "installation", "Synthetic");
    await navigate(page, "Customers");
    await page
      .getByRole("combobox", { name: "Branch" })
      .selectOption({ index: 1 });
    await registerCustomer(page);
    await selectTill(page);
    await openTill(page);
    await page.getByLabel("Amount", { exact: true }).first().fill("125.50");
    await page.getByLabel("Receipt number").fill("DEMO-001");
    await button(page, "Review purchase").click();
    await button(page, "Confirm purchase").click();
    await expect(page.getByText(/Changes saved ·/)).toBeVisible();
    page.removeAllListeners("dialog");
    await navigate(page, "Business Insights");
    await button(page, "Switch to Spanish").click();
    await expect(
      page.getByRole("heading", { name: "Análisis comercial", exact: true }),
    ).toBeVisible();
    if (process.env.COMMERCIAL_INTERACTIVE === "1") {
      test.setTimeout(0);
      await page.waitForEvent("close", { timeout: 0 });
    }
  });
}

test("orders: separate seller and register recover a lost confirmation", async ({
  admin: page,
  browser,
}) => {
  test.slow();
  await salesSetup(page);
  await navigate(page, "Staff access");
  for (const role of ["seller", "cashier"]) {
    await button(page, "Add user").click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Username").fill(role);
    await dialog.getByLabel("Password").fill(password);
    await dialog.locator('[name="role"]').selectOption(role);
    await dialog.getByLabel("Branch").selectOption({ index: 1 });
    await button(page, "Save").click();
    await expect(page.getByText(role, { exact: true })).toBeVisible();
  }
  await selectTill(page);

  await button(page, "Orders").click();
  await page.getByText("Order and credit settings").click();
  await page.locator('[name="orders"]').selectOption("on");
  await page.locator('[name="attribution"]').selectOption("on");
  await button(page, "Approve now · v1").click();
  await expect(page.getByText("Changes saved", { exact: true })).toBeVisible();
  const cashier = await browser.newPage({
    viewport: page.viewportSize(),
    locale: "en-US",
  });
  async function selectRegister() {
    await navigate(cashier, "Sales and loyalty");
    await cashier
      .getByRole("combobox", { name: "Register", exact: true })
      .selectOption({ index: 1 });
  }
  const seller = await browser.newPage({
    viewport: { width: 375, height: 812 },
    locale: "en-US",
    colorScheme: "dark",
  });
  try {
    await cashier.route("**/*", bridges.get(page)!);
    await cashier.goto("https://admin.test");
    await cashier
      .getByLabel("Organization ID")
      .fill(
        await page.evaluate(() => localStorage.getItem("organization_id")!),
      );
    await cashier.getByLabel("Username").fill("cashier");
    await cashier.getByLabel("Password").fill(password);
    cashier.on("dialog", (dialog) => dialog.accept());
    await button(cashier, "Sign in").click();
    await selectRegister();
    await cashier.getByLabel("Opening cash").fill("50");
    await button(cashier, "Open shift").click();
    await expect(cashier.getByText(/Expected cash ·/)).toBeVisible();
    await button(cashier, "Orders").click();
    await seller.route("**/*", bridges.get(page)!);
    await seller.goto("https://admin.test");
    await seller
      .getByLabel("Organization ID")
      .fill(
        await page.evaluate(() => localStorage.getItem("organization_id")!),
      );
    await seller.getByLabel("Username").fill("seller");
    await seller.getByLabel("Password").fill(password);
    await button(seller, "Sign in").click();
    await button(seller, "High contrast").click();
    await button(seller, "Switch to Spanish").click();
    await expect(button(seller, "Nuevo pedido")).toBeVisible();
    await button(seller, "Cambiar a inglés").click();
    await button(seller, "New order").click();
    await button(seller, "Add item").click();
    for (const [i, sku] of ["A", "B"].entries()) {
      await seller.getByLabel("Product code").nth(i).fill(sku);
      await seller
        .getByLabel("Quantity")
        .nth(i)
        .fill(i ? "1" : "2");
      await seller
        .getByLabel("Line total")
        .nth(i)
        .fill(i ? "400" : "600");
    }
    await expect(button(seller, "Refresh")).toBeDisabled();
    await expect(seller.getByLabel("Product code").first()).toHaveValue("A");
    await expect(seller.getByLabel("Product code").nth(1)).toHaveValue("B");
    await button(seller, "Save").click();
    await expect(button(seller, "Refresh")).toBeEnabled();
    await button(seller, "Send to register").click();
    await expect(
      seller
        .locator("svg")
        .filter({ has: seller.locator("title", { hasText: "Order code" }) }),
    ).toHaveCount(1);
    const displayed = await seller.getByText(/^O-[A-F0-9]{16}$/).innerText();
    let token = displayed;
    const decoder = process.env.ORDER_QR_PYTHON;
    if (decoder || process.env.ORDER_QR_FIXTURE) {
      const image = await seller
        .locator("svg")
        .filter({ has: seller.locator("title", { hasText: "Order code" }) })
        .screenshot({ path: process.env.ORDER_QR_FIXTURE });
      if (decoder) {
        // Feed the actual seller image to an optional test-only scanner.
        const args = [
          "-c",
          "import cv2,numpy as np,sys; " +
            "image=cv2.imdecode(np.frombuffer(sys.stdin.buffer.read(),np.uint8),0); " +
            "print(cv2.QRCodeDetector().detectAndDecode(image)[0])",
        ];
        const distro = process.env.ORDER_QR_WSL;
        const result = spawnSync(
          distro ? "wsl.exe" : decoder,
          distro ? ["-d", distro, "--exec", decoder, ...args] : args,
          { input: image, encoding: "utf8", timeout: 30000, windowsHide: true },
        );
        expect(result.status, "Order QR decoder failed").toBe(0);
        token = result.stdout.trim();
        expect(token === displayed, "QR must match the manual code").toBe(true);
      }
    }
    await button(cashier, "Staff assistant").click();
    await button(cashier, "Which orders are waiting at my register?").click();
    await expect(cashier.getByRole("article")).toContainText("Reference");
    await expect(cashier.getByRole("article")).not.toContainText(token);
    await button(cashier, "Orders").click();
    await cashier.getByLabel("Order code").fill(token);
    await cashier.getByLabel("Order code").press("Enter");
    await cashier.getByLabel("Receipt number").fill("TEST-LOST-ACK");
    await expect(cashier.getByLabel("Order code")).toHaveValue("");
    await cashier.getByLabel("Split payment").check();
    await cashier.getByLabel("Cash", { exact: true }).fill("300");
    await cashier.getByLabel("Card", { exact: true }).fill("700");
    await button(cashier, "Review purchase").click();
    await button(cashier, "Confirm purchase").click();
    await expect(button(cashier, "Check confirmation")).toBeVisible();
    await cashier.reload();
    await selectRegister();
    await button(cashier, "Check confirmation").click();
    await expect(cashier.getByText(/Expected cash ·/)).toContainText("350.00");
    await button(seller, "Refresh").click();
    await expect(seller.getByText(/Sale confirmed/)).toHaveCount(1);
    await expect(seller.getByText("TEST-LOST-ACK")).toHaveCount(0);
    await button(seller, "Review credit").first().click();
    await button(seller, "Accept").click();
    await expect(seller.getByRole("alert")).toHaveCount(0);
  } finally {
    if (!seller.isClosed()) await seller.close();
    if (!cashier.isClosed()) await cashier.close();
  }
});
test("orders: draft expiry, provenance, 320px layout and credit reassignment", async ({
  admin: page,
  browser,
}) => {
  test.slow();
  await salesSetup(page);
  await navigate(page, "Staff access");
  const ids: Record<string, string> = {};
  for (const [username, role] of [
    ["seller1", "seller"],
    ["seller2", "seller"],
    ["cashier", "cashier"],
  ] as const) {
    await button(page, "Add user").click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Username").fill(username);
    await dialog.getByLabel("Password").fill(password);
    await dialog.locator('[name="role"]').selectOption(role);
    await dialog.getByLabel("Branch").selectOption({ index: 1 });
    const saved = page.waitForResponse(
      (r) => r.url().endsWith("/users") && r.request().method() === "POST",
    );
    await button(page, "Save").click();
    ids[username] = (await (await saved).json()).id;
    await expect(page.getByText(username, { exact: true })).toBeVisible();
  }
  await selectTill(page);
  await button(page, "Orders").click();
  await page.getByText("Order and credit settings").click();
  await page.locator('[name="orders"]').selectOption("on");
  await page.locator('[name="attribution"]').selectOption("on");
  await button(page, "Approve now · v1").click();
  await expect(page.getByText("Changes saved", { exact: true })).toBeVisible();
  const orgId = await page.evaluate(() =>
    localStorage.getItem("organization_id")!,
  );
  const seller1 = await browser.newPage({
    viewport: { width: 320, height: 640 },
    locale: "en-US",
  });
  const cashier = await browser.newPage({
    viewport: page.viewportSize(),
    locale: "en-US",
  });
  const seller2 = await browser.newPage({
    viewport: { width: 320, height: 640 },
    locale: "en-US",
  });
  try {
    await seller1.clock.install();
    await seller1.route("**/*", bridges.get(page)!);
    await seller1.goto("https://admin.test");
    await seller1.getByLabel("Organization ID").fill(orgId);
    await seller1.getByLabel("Username").fill("seller1");
    await seller1.getByLabel("Password").fill(password);
    await button(seller1, "Sign in").click();
    await expect(button(seller1, "New order")).toBeVisible();
    await button(seller1, "New order").click();
    await button(seller1, "Cancel").click();
    await expect(button(seller1, "New order")).toBeFocused();
    await button(seller1, "New order").click();
    await seller1.getByLabel("Product code").first().fill("SKU-1");
    await seller1.clock.fastForward(900000);
    await expect(
      seller1.getByText("Unsaved order changes expired after 15 minutes."),
    ).toBeVisible();
    await expect(button(seller1, "New order")).toBeFocused();
    await button(seller1, "New order").click();
    await seller1.getByLabel("Product code").first().fill("SKU-1");
    await seller1.getByLabel("Quantity").first().fill("2");
    await seller1.getByLabel("Line total").first().fill("500");
    await button(seller1, "Save").click();
    await button(seller1, "Send to register").click();
    const token = await seller1.getByText(/^O-[A-F0-9]{16}$/).innerText();
    expect(
      await seller1.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    await cashier.route("**/*", bridges.get(page)!);
    await cashier.goto("https://admin.test");
    await cashier.getByLabel("Organization ID").fill(orgId);
    await cashier.getByLabel("Username").fill("cashier");
    await cashier.getByLabel("Password").fill(password);
    cashier.on("dialog", (dialog) => dialog.accept());
    await button(cashier, "Sign in").click();
    await navigate(cashier, "Sales and loyalty");
    await cashier
      .getByRole("combobox", { name: "Register", exact: true })
      .selectOption({ index: 1 });
    await cashier.getByLabel("Opening cash").fill("50");
    await button(cashier, "Open shift").click();
    await expect(cashier.getByText(/Expected cash ·/)).toBeVisible();
    await button(cashier, "Orders").click();
    await cashier.getByLabel("Order code").fill(token);
    await cashier.getByLabel("Order code").press("Enter");
    await button(cashier, "Review purchase").click();
    await button(cashier, "Confirm purchase").click();
    await expect(cashier.getByText(/Changes saved/)).toBeVisible();
    await button(seller1, "Refresh").click();
    await expect(seller1.getByText(/Sale confirmed/)).toBeVisible();
    await button(seller1, "Review credit").first().click();
    await expect(
      seller1.getByText(/Mobile order · [a-f0-9]{32} · v\d+ · Prepared by/),
    ).toBeVisible();
    await expect(seller1.getByText(ids.seller1).first()).toBeVisible();
    await button(seller1, "Dispute").click();
    await button(page, "Refresh").click();
    await page
      .getByRole("button", { name: /^Review credit · [a-f0-9]{32}$/ })
      .click();
    await page.getByLabel("Staff ID 1", { exact: true }).fill(ids.seller2);
    await button(page, "Correct credit").click();
    await expect(
      page.getByText("Changes saved", { exact: true }),
    ).toBeVisible();
    await button(seller1, "Refresh").click();
    await expect(seller1.locator("article")).toContainText("Sale confirmed");
    await expect(
      seller1.locator("article").getByRole("button", { name: "Review credit" }),
    ).toHaveCount(0);
    await button(seller1, "New order").click();
    await seller1.getByLabel("Product code").first().fill("UNSAVED");
    await seller1.getByRole("button", { name: "Sign out" }).click();
    await seller1.getByLabel("Username").fill("seller1");
    await seller1.getByLabel("Password").fill(password);
    await button(seller1, "Sign in").click();
    await expect(seller1.getByLabel("Product code")).toHaveCount(0);
    await seller2.route("**/*", bridges.get(page)!);
    await seller2.goto("https://admin.test");
    await seller2.getByLabel("Organization ID").fill(orgId);
    await seller2.getByLabel("Username").fill("seller2");
    await seller2.getByLabel("Password").fill(password);
    await button(seller2, "Sign in").click();
    await seller2
      .getByRole("button", { name: /^Review credit · [a-f0-9]{32}$/ })
      .click();
    await expect(
      seller2.getByText(/Mobile order · [a-f0-9]{32} · v\d+ · Prepared by/),
    ).toBeVisible();
    await button(seller2, "Accept").click();
    await expect(seller2.getByRole("alert")).toHaveCount(0);
    expect(
      await seller2.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    await button(page, "Imports").click();
    const ta = await page.locator("textarea").evaluate((el) => {
      const style = getComputedStyle(el);
      return {
        border: parseFloat(style.borderTopWidth),
        padding: parseFloat(style.paddingLeft),
      };
    });
    expect(ta.border).toBeGreaterThanOrEqual(1);
    expect(ta.padding).toBeGreaterThan(0);
    await button(page, "Reports").click();
    await expect(page.getByText("Sales comparison")).toBeVisible();
    await expect(page.locator("div.overflow-auto").first()).toHaveAttribute(
      "tabindex",
      "0",
    );
  } finally {
    if (!seller1.isClosed()) await seller1.close();
    if (!cashier.isClosed()) await cashier.close();
    if (!seller2.isClosed()) await seller2.close();
  }
});
test("campaigns: owner simulates, approves and pauses", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await button(page, "Program").click();
  await button(page, "Simulate purchase").click();
  await button(page, "Publish program").click();
  await expect(
    page.getByRole("heading", { name: "Program · 1" }),
  ).toBeVisible();
  await button(page, "Campaigns").click();
  await page.getByText("Campaign editor").click();
  await page.getByLabel("Campaign name").fill("December");
  await page.getByLabel("Local start").fill("2099-12-01");
  await page.getByLabel("Last local day").fill("2099-12-31");
  await button(page, "Campaign draft").click();
  await button(page, "Simulate campaign").click();
  await expect(page.getByText(/Budget remaining/).first()).toBeVisible();
  await button(page, "Approve campaign").click();
  await button(page, "Pause").click();
  await button(page, "Resume").click();
  await button(page, "Review ranking").click();
  await expect(page.getByText(/Private · first/)).toBeVisible();
  await button(page, "Staff assistant").click();
  await button(page, "Campaign outcomes").click();
  const article = page.getByRole("article");
  await expect(article).toContainText("Choose an authorized edition");
  await page.getByRole("button", { name: /^[a-f0-9]{32}$/ }).click();
  await expect(article).toContainText("Group withheld");
  await expect(article.getByRole("table")).toHaveCount(0);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
});

test("incentives: manager proposes, owner publishes, seller declines privately", async ({
  admin: page,
  browser,
}) => {
  await salesSetup(page);
  await navigate(page, "Staff access");
  const sessions: Page[] = [];
  try {
    let member = "";
    for (const role of ["manager", "seller"]) {
      await button(page, "Add user").click();
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("Username").fill(role);
      await dialog.getByLabel("Password").fill(password);
      await dialog.locator('[name="role"]').selectOption(role);
      await dialog.getByLabel("Branch").selectOption({ index: 1 });
      const saved = page.waitForResponse(
        (r) => r.url().endsWith("/users") && r.request().method() === "POST",
      );
      await button(page, "Save").click();
      member = (await (await saved).json()).id;
      await expect(page.getByText(role, { exact: true })).toBeVisible();
      const staff = await browser.newPage({
        viewport: page.viewportSize(),
        locale: "en-US",
      });
      sessions.push(staff);
      await staff.route("**/*", bridges.get(page)!);
      await staff.goto("https://admin.test");
      await staff
        .getByLabel("Organization ID")
        .fill(
          await page.evaluate(() => localStorage.getItem("organization_id")!),
        );
      await staff.getByLabel("Username").fill(role);
      await staff.getByLabel("Password").fill(password);
      await button(staff, "Sign in").click();
    }
    const [lead, seller] = sessions;
    await navigate(lead, "Sales and loyalty");
    await button(lead, "Incentives").click();
    await lead
      .locator("summary")
      .filter({ hasText: "Preview proposal" })
      .click();
    await lead.getByLabel("Period name").fill("Weekend");
    await lead.getByLabel("Staff IDs").fill(member);
    await lead
      .locator('[name="start"]')
      .fill(new Date(Date.now() + 86400000).toISOString().slice(0, 10));
    await lead.getByLabel("Personal challenge").check();
    await button(lead, "Preview proposal").click();
    await expect(button(lead, "Weekend")).toBeVisible();
    await expect(button(lead, "Approve period")).toHaveCount(0);
    await selectTill(page);
    await button(page, "Incentives").click();
    await button(page, "Weekend").click();
    await button(page, "Approve period").focus();
    await page.keyboard.press("Enter");
    await expect(button(page, "Stop new sales credit")).toBeVisible();
    await button(seller, "High contrast").click();
    await button(seller, "Switch to Spanish").click();
    await button(seller, "Actualizar períodos").click();
    await button(seller, "Weekend").click();
    await button(seller, "No participar").click();
    await expect(button(seller, "Participar voluntariamente")).toHaveCount(0);
    await expect(
      seller.getByText("No participar", { exact: true }),
    ).toBeVisible();
    await expect(button(seller, "Aprobar período")).toHaveCount(0);
    await button(seller, "Asistente del personal").click();
    await expect(button(seller, "¿Cuánto vendimos?")).toHaveCount(0);
    const goal = seller.waitForResponse(
      (r) =>
        r.url().endsWith("/sales/ask") &&
        r.request().postDataJSON().question.length > 0,
    );
    await button(seller, "¿Qué me falta para mi objetivo?").click();
    expect(await (await goal).json()).toMatchObject({
      tool: "goal",
      choices: [expect.any(String)],
    });
    await seller
      .getByRole("button", { name: /^[0-9a-f]{32}$/ })
      .first()
      .click();
    await expect(seller.getByRole("article")).toContainText("Neto atribuido");
    for (const p of [page, lead, seller])
      expect(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBeTruthy();
  } finally {
    for (const p of sessions) await p.close();
  }
});

test("staff questions: verified sales, evidence, keyboard, history and abstention", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await openTill(page);
  await page.getByLabel("Amount", { exact: true }).first().fill("100.51");
  await button(page, "Review purchase").click();
  await button(page, "Confirm purchase").click();
  await expect(page.getByText("Expected cash", { exact: false })).toContainText(
    "150.51",
  );
  await button(page, "Staff assistant").click();
  const field = page.getByLabel("Staff question", { exact: true });
  await field.fill("Sales");
  await field.press("Enter");
  const article = page.getByRole("article");
  await expect(article).toContainText("100.51");
  await expect(article).toContainText("Open shift");
  await page.getByRole("button", { name: /Check source/ }).click();
  await expect(article).toContainText("Source read again");
  await expect(article).toContainText("100.51");
  await page.getByLabel("Conversation title").fill("Check");

  await button(page, "Reports").last().click();
  await expect(page.getByLabel("Reporting days")).toHaveValue("1");
  await expect(page.getByText("Sales comparison")).toBeVisible();
  await button(page, "Staff assistant").click();
  await expect(field).toBeVisible();
  await button(page, "New conversation").click();
  await field.fill("How long was the queue?");
  await field.press("Enter");
  await expect(article).toContainText("measured arrival");
  await page
    .getByLabel("Recent conversations")
    .selectOption({ label: "Check" });
  await expect(article).toHaveCount(0);
  await page.locator("ol").getByRole("button").first().click();
  await expect(article).toContainText("100.51");
  await button(page, "High contrast").click();
  await button(page, "Switch to Spanish").click();
  await expect(article).toContainText("100,51");
  await expect(article).toContainText("Turno abierto");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await button(page, "Borrar conversación").click();
  expect(
    await page.evaluate(() =>
      Object.keys(sessionStorage).filter((k) => k.startsWith("staff.read.")),
    ),
  ).toEqual([]);
});

test("adaptive staff questions use measured queues and abstain on missing weeks", async ({
  admin: page,
}) => {
  await salesSetup(page);
  await selectTill(page);
  await button(page, "Staff assistant").click();
  const article = page.getByRole("article");
  await page.getByText("Branch analysis settings", { exact: true }).click();
  await button(page, "Pause Net sales forecast").click();
  await expect(button(page, "Net sales forecast")).toHaveCount(0);
  await page.getByText("Branch analysis settings", { exact: true }).click();
  await button(page, "Resume Net sales forecast").click();
  await button(page, "Net sales forecast").click();
  await expect(article).toContainText("comparable shifts");
  await button(page, "When do more people enter but sales fall?").click();
  await expect(article).toContainText("twelve clean five-minute samples");
  await button(page, "Simulate another register").focus();
  await page.keyboard.press("Enter");
  await expect(article).toContainText("Projected queue");
  await expect(
    article
      .getByRole("row")
      .filter({ hasText: "Peak stations" })
      .getByRole("cell"),
  ).toHaveText(["4", "4"]);
  for (const name of ["Projected queue", "Projected wait (min)"]) {
    await expect(
      article
        .getByRole("row")
        .filter({ has: page.getByRole("rowheader", { name, exact: true }) })
        .getByRole("cell"),
    ).toHaveText(["13", "0"]);
  }
  await button(page, "High contrast").click();
  await button(page, "Switch to Spanish").click();
  await expect(article).toContainText("Fila estimada");
  await button(page, "Pronóstico de entradas").click();
  await expect(article).toContainText("turnos comparables");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});
