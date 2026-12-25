/**
 * Config Editor tests -- MEDIUM tier.
 *
 * Monaco load + value, Save (config/save?save_option=saveonly),
 * Save error path, Save and Restart (WS frame via useRestart),
 * Copy (clipboard), schema markers.
 */

import { devices } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import { installWsFrameCapture, waitForWsFrame } from "../helpers/ws-frames";
import { grantClipboardPermissions, readClipboard } from "../helpers/clipboard";
import {
  getMonacoVisibleText,
  makeMonacoEdit,
  replaceMonacoValue,
  waitForErrorMarker,
} from "../helpers/monaco";

const SAMPLE_CONFIG =
  "mqtt:\n  host: mqtt\ncameras:\n  front_door:\n    enabled: true\n";

async function installSaveRoute(
  app: { page: import("@playwright/test").Page },
  status: number,
  body: Record<string, unknown>,
): Promise<{
  capturedUrl: () => string | null;
  capturedBody: () => string | null;
}> {
  let lastUrl: string | null = null;
  let lastBody: string | null = null;
  await app.page.route("**/api/config/save**", async (route) => {
    lastUrl = route.request().url();
    lastBody = route.request().postData();
    await route.fulfill({ status, json: { success: status === 200, ...body } });
  });
  return {
    capturedUrl: () => lastUrl,
    capturedBody: () => lastBody,
  };
}

test.describe("Config Editor — Monaco @medium", () => {
  test("editor loads with mocked configRaw content", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );
    // Assert via DOM-rendered visible text (Monaco virtualizes — works
    // for short configs which covers our mocked content).
    await expect
      .poll(() => getMonacoVisibleText(frigateApp.page), { timeout: 10_000 })
      .toContain("front_door");
  });
});

test.describe("Config Editor — Save @medium", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Save button copy is desktop-visible (hidden md:block)",
  );

  test("clicking Save Only POSTs config/save?save_option=saveonly", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    const capture = await installSaveRoute(frigateApp, 200, {
      message: "Config saved",
    });
    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );
    await makeMonacoEdit(frigateApp.page);
    await frigateApp.page.getByLabel("Save Only").click();
    await expect
      .poll(() => capture.capturedUrl(), { timeout: 5_000 })
      .toMatch(/config\/save\?save_option=saveonly/);
    // Body is the raw YAML as text/plain
    await expect
      .poll(() => capture.capturedBody(), { timeout: 5_000 })
      .toContain("front_door");
  });

  test.describe(() => {
    test.use({
      expectedErrors: [
        /^Failed to load resource: .*status of 400 .* https?:\/\/localhost:\d+\/api\/config\/save$/,
      ],
    });
    test("Save error shows the server message in the error area", async ({
      frigateApp,
    }) => {
      await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
      await installSaveRoute(frigateApp, 400, {
        message: "Invalid field `cameras.front_door`",
      });
      await frigateApp.goto("/config");
      await expect(
        frigateApp.page.locator(".monaco-editor").first(),
      ).toBeVisible({ timeout: 15_000 });
      await makeMonacoEdit(frigateApp.page);
      await frigateApp.page.getByLabel("Save Only").click();
      await expect(frigateApp.page.getByText(/Invalid field/i)).toBeVisible({
        timeout: 5_000,
      });
    });
  });
});

test.describe("Config Editor save confirmation @high @mobile", () => {
  // Match the engine for keyboard input. A Safari user agent on Chromium
  // triggers Monaco's WebKit-only clipboard workaround on every keydown.
  test.use({
    userAgent: async ({ isMobile }, provide, testInfo) => {
      await provide(
        isMobile
          ? devices["Pixel 5"].userAgent
          : testInfo.project.use.userAgent,
      );
    },
  });

  test("edits made during a save prevent restart and remain available", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    let release!: () => void;
    const delayed = new Promise<void>((resolve) => {
      release = resolve;
    });
    const requests: string[] = [];
    await page.route("**/api/config/save**", async (route) => {
      requests.push(route.request().postData() ?? "");
      await delayed;
      await route.fulfill({ json: { success: true } });
    });
    await frigateApp.goto("/config");
    await makeMonacoEdit(page);
    const save = page.getByLabel("Save Only");
    try {
      await page.getByLabel("Save & Restart").click();
      await expect(save).toBeDisabled();
      await expect.poll(() => requests.length).toBe(1);
      await replaceMonacoValue(page, "# latest draft");
      await page.keyboard.press("ControlOrMeta+s");
    } finally {
      release();
    }
    await expect(
      page.getByRole("alert").filter({ hasText: "Save your latest changes" }),
    ).toBeVisible();
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    expect(requests).toHaveLength(1);
    expect(requests[0]).toContain("# edited by e2e");
    await save.click();
    await expect.poll(() => requests[1]).toContain("# latest draft");
    await expect(page.getByText("Config successfully saved.")).toHaveCount(1);
  });

  test("an unconfirmed save keeps the draft and blocks restart", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await installSaveRoute(frigateApp, 200, { success: false });
    await frigateApp.goto("/config");
    await makeMonacoEdit(page);
    await page.getByLabel("Save & Restart").click();
    await expect(
      page.getByRole("alert").filter({ hasText: "Error saving config" }),
    ).toBeVisible();
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    const retry = await installSaveRoute(frigateApp, 200, { success: true });
    await page.getByLabel("Save Only").click();
    await expect.poll(retry.capturedBody).toContain("# edited by e2e");
    await expect(page.getByText("Config successfully saved.")).toHaveCount(1);
  });
});

test.describe("Config Editor — Save and Restart @medium", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Save and Restart button copy is desktop-visible",
  );

  test("Save and Restart opens dialog; confirm sends WS restart frame", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await installSaveRoute(frigateApp, 200, { message: "Saved" });
    await installWsFrameCapture(frigateApp.page);

    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );

    await makeMonacoEdit(frigateApp.page);
    await frigateApp.page.getByLabel("Save & Restart").click();
    const dialog = frigateApp.page.getByRole("alertdialog");
    await expect(dialog).toBeVisible({ timeout: 5_000 });

    await dialog.getByRole("button", { name: /restart/i }).click();
    await waitForWsFrame(
      frigateApp.page,
      (frame) => frame.includes('"restart"') || frame.includes("restart"),
      { message: "useRestart should send a WS frame on the restart topic" },
    );
  });

  test("cancelling the restart dialog leaves body interactive", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await installSaveRoute(frigateApp, 200, { message: "Saved" });

    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );

    await makeMonacoEdit(frigateApp.page);
    await frigateApp.page.getByLabel("Save & Restart").click();
    const dialog = frigateApp.page.getByRole("alertdialog");
    await expect(dialog).toBeVisible({ timeout: 5_000 });
    await dialog.getByRole("button", { name: /cancel/i }).click();
    await expect(dialog).not.toBeVisible({ timeout: 3_000 });
    await expect(
      frigateApp.page.locator(".monaco-editor").first(),
    ).toBeVisible();
  });
});

test.describe("Config Editor — Copy @medium", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Copy button copy is desktop-visible",
  );

  test("Copy places the editor value in the clipboard", async ({
    frigateApp,
    context,
  }) => {
    await grantClipboardPermissions(context);
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );

    await frigateApp.page.getByLabel("Copy Config").click();
    await expect
      .poll(() => readClipboard(frigateApp.page), { timeout: 5_000 })
      .toContain("front_door");
  });
});

test.describe("Config Editor — schema markers @medium", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Schema validation assumes focused desktop editing",
  );

  test("invalid YAML renders at least one error marker in the DOM", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );

    // Replace editor contents with clearly invalid YAML via keyboard.
    await replaceMonacoValue(
      frigateApp.page,
      "this is not: [yaml: and has {unbalanced",
    );
    // Monaco debounces marker evaluation; the .squiggly-error decoration
    // appears asynchronously in the .view-overlays layer.
    await waitForErrorMarker(frigateApp.page);
  });
});

test.describe("Config Editor — Cmd+S keyboard shortcut @medium", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Keyboard save shortcut is desktop-only",
  );

  test("Cmd/Ctrl+S fires the same config/save POST as the Save button", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    const capture = await installSaveRoute(frigateApp, 200, {
      message: "Saved",
    });
    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );

    // Focus the editor so Monaco's keybinding receives the shortcut.
    await frigateApp.page.locator(".monaco-editor").first().click();
    await frigateApp.page.keyboard.press("ControlOrMeta+s");

    await expect
      .poll(() => capture.capturedUrl(), { timeout: 5_000 })
      .toMatch(/config\/save\?save_option=saveonly/);
  });
});

test.describe("Config Editor — Safe Mode auto-validation @medium", () => {
  test.describe(() => {
    test.use({
      expectedErrors: [
        /^Failed to load resource: .*status of 400 .* https?:\/\/localhost:\d+\/api\/config\/validate$/,
      ],
    });
    test("safe mode validates without saving and shows the inline error", async ({
      frigateApp,
    }) => {
      await frigateApp.installDefaults({
        config: { safe_mode: true } as unknown as Record<string, unknown>,
        configRaw: "cameras:\n  front_door:\n    ffmpeg: {}\n",
      });
      let saveCount = 0;
      await frigateApp.page.route("**/api/config/save**", (route) => {
        saveCount++;
        return route.fulfill({ json: { success: true } });
      });
      let validated = false;
      await frigateApp.page.route("**/api/config/validate", async (route) => {
        validated = true;
        await route.fulfill({
          status: 400,
          json: { message: "safe-mode validation failure" },
        });
      });

      await frigateApp.goto("/config");
      await expect(
        frigateApp.page.locator(".monaco-editor").first(),
      ).toBeVisible({ timeout: 15_000 });
      await expect.poll(() => validated, { timeout: 10_000 }).toBe(true);
      await expect(
        frigateApp.page.getByText(/safe-mode validation failure/i),
      ).toBeVisible({ timeout: 5_000 });
      expect(saveCount).toBe(0);
    });
  });
});

test.describe("Config Editor — mobile @medium @mobile", () => {
  test.skip(({ frigateApp }) => !frigateApp.isMobile, "Mobile-only");

  test("editor renders at narrow viewport", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ configRaw: SAMPLE_CONFIG });
    await frigateApp.goto("/config");
    await expect(frigateApp.page.locator(".monaco-editor").first()).toBeVisible(
      { timeout: 15_000 },
    );
  });
});
