import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { once } from "node:events";
import { test, expect } from "../fixtures/frigate-test";

// Chromium logs this test's explicit forbidden monitor write.
test.use({
  expectedErrors: [
    /^Failed to load resource: the server responded with a status of 403 \(Forbidden\)$/,
  ],
});

test("review lifecycle with isolated ASGI @medium @mobile", async ({
  frigateApp,
}) => {
  const image = process.env.FRIGATE_REVIEW_TEST_IMAGE;
  const python = process.env.FRIGATE_REVIEW_TEST_PYTHON;
  const distro = process.env.FRIGATE_REVIEW_TEST_WSL;
  test.skip(
    !image && !python,
    "Select an offline test image or isolated Python",
  );
  test.setTimeout(150000);
  const command = python
    ? [
        ...(distro ? ["wsl.exe", "-d", distro, "--exec"] : []),
        python,
        "-B",
        "-u",
        "-m",
        "frigate.test.review_bridge",
      ]
    : [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--no-healthcheck",
        "-i",
        "--network",
        "none",
        "-v",
        resolve("..") + ":/src:ro",
        "-w",
        "/tmp",
        "-e",
        "PYTHONPATH=/tmp:/src",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "--entrypoint",
        "sh",
        image!,
        "-c",
        "mkdir frigate && cp /src/frigate/*.py frigate/ && for x in /src/frigate/*/; do ln -s $x frigate/; done && ln -s /src/sensors . && cp /opt/frigate/frigate/version.py frigate/ && python3 -u -m frigate.test.review_bridge",
      ];
  const bridge = spawn(command[0], command.slice(1), {
    cwd: resolve(".."),
    stdio: ["pipe", "pipe", "inherit"],
  });
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const closed = once(bridge, "close");
  const { page } = frigateApp;
  try {
    expect((await lines.next()).value).toBe("ready");
    await page.route("**/api/genai/models", (route) =>
      route.fulfill({ json: {} }),
    );
    let tail = Promise.resolve();
    await page.route(
      /\/api\/(chat\/security|security-alerts\/learning|sensor-console\/[^?]+)$/,
      async (route) => {
        tail = tail.then(async () => {
          bridge.stdin.write(
            JSON.stringify({
              path: new URL(route.request().url()).pathname.slice(4),
              method: route.request().method(),
              body: route.request().postData()
                ? route.request().postDataJSON()
                : undefined,
            }) + "\n",
          );
          await route.fulfill(JSON.parse((await lines.next()).value));
        });
        await tail;
      },
    );
    page.on("dialog", (dialog) => dialog.accept());
    await frigateApp.goto("/sensors");
    await expect(page.getByText(/Simulation · operator/)).toBeVisible();
    await page
      .getByRole("button", { name: "Simulate open", exact: true })
      .first()
      .click();
    await page.getByRole("button", { name: /high · contact/ }).click();
    await page
      .getByRole("button", { name: "Acknowledge", exact: true })
      .click();
    await expect(page.getByText(/acknowledged/).first()).toBeVisible();
    await page.getByLabel("Closing reason").selectOption("inspected");
    await page.getByRole("button", { name: "Close incident" }).click();
    await expect(
      page.getByText("No open incidents in this view"),
    ).toBeVisible();
    await page
      .getByRole("combobox", { name: "Installation" })
      .selectOption("west");
    await expect(
      page.getByText(/Read-only monitoring · operator/),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: /Simulate/ })).toHaveCount(0);
    expect(
      await page.evaluate(async () => {
        const response = await fetch("/api/sensor-console/west/simulate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            device: "entrance",
            capability: "contact",
            state: "open",
          }),
        });
        // Finish the denied request before navigation can cancel the body.
        await response.text();
        return response.status;
      }),
    ).toBe(403);
    for (const width of [1440, 768, 375]) {
      await page.setViewportSize({ width, height: 850 });
      await page.emulateMedia({
        colorScheme: width === 1440 ? "light" : "dark",
        forcedColors: width === 768 ? "active" : "none",
      });
      await page.addInitScript(
        (lang) => localStorage.setItem("frigate-ui-language", lang),
        width === 1440 ? "en" : "es",
      );
      await frigateApp.goto("/chat");
      const button = (name: RegExp) => page.getByRole("button", { name });
      for (const question of [
        /^(Sensor status|Estado de sensores)$/,
        /^(Image health|Salud de imagen)$/,
        /^(Storage pressure|Presión de almacenamiento)$/,
        /^(Proposed placement|Ubicación propuesta)$/,
        /^(Recurring incidents|Incidentes recurrentes)$/,
      ]) {
        const suggested = button(question);
        const label = await suggested.innerText();
        await suggested.click();
        await button(/^(Ask|Consultar)$/).click();
        await expect(
          page.locator("details[open] > summary").first(),
        ).toContainText(label);
      }
      await button(/^(Zone coverage|Cobertura por zona)$/).click();
      await button(/^(Ask|Consultar)$/).click();
      await expect(
        page
          .getByText(
            /Latest matching event start|Inicio del último evento coincidente/,
          )
          .first(),
      ).toBeVisible();
      await page
        .getByText(/Review and model lab|Revisión y laboratorio/)
        .click();
      await button(/Load or refresh|Cargar o actualizar/).click();
      if (width === 1440) {
        const selectStyle = await page
          .locator("select")
          .first()
          .evaluate((el) => {
            const style = getComputedStyle(el);
            return {
              border: parseFloat(style.borderTopWidth),
              padding: parseFloat(style.paddingLeft),
            };
          });
        expect(selectStyle.border).toBeGreaterThanOrEqual(1);
        expect(selectStyle.padding).toBeGreaterThan(0);
        await button(/Load synthetic examples/).click();
        await button(/Train and compare/).click();
        await button(/^Approve$/).click();
        await button(/Activate in lab/).click();
      }
      await expect(
        page.getByRole("heading", { name: /^(Active|Activo) ·/ }),
      ).toBeVisible();
      await page
        .getByText(/Class metrics|Métricas por clase/)
        .last()
        .click();
      await expect(
        page.getByRole("table", { name: /Rows show|Las filas/ }),
      ).toBeVisible();
      const pause = button(/^(Pause|Pausar)$/);
      const pattern = page.getByRole("group", {
        name: /Reviewed weekly pattern|Patrón semanal revisado/,
      });
      await expect(pattern).toContainText(
        /Outside reference|Fuera de referencia/,
      );
      await pause.focus();
      await page.keyboard.press("Enter");
      await expect(pattern).toHaveCount(0);
      await button(/^(Resume|Reanudar)$/).click();
      await expect(pause).toBeVisible();
      await expect(pattern).toContainText(
        /Outside reference|Fuera de referencia/,
      );
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBeTruthy();
      if (width === 375) {
        await button(/Retirar modelo activo/).click();
        await expect(
          page.getByRole("heading", { name: /Retirado ·/ }),
        ).toBeVisible();
      }
    }
  } finally {
    try {
      // Stop the periodic access check while the isolated routes still exist.
      if (!page.isClosed()) await page.close();
    } finally {
      bridge.stdin.end();
      await closed;
    }
  }
});
