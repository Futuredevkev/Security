import { test, expect } from "../fixtures/frigate-test";

test("simulate, acknowledge and close a local incident @mobile", async ({
  frigateApp,
}) => {
  const { page } = frigateApp;
  let state = "";
  await page.route("**/api/sensor-console/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/sites"))
      return route.fulfill({
        json: [
          {
            id: "lab",
            site: "demo/shop/lab",
            role: "operator",
            mode: "simulation",
          },
        ],
      });
    if (path.endsWith("/status"))
      return route.fulfill({
        json: {
          devices: [
            {
              device: "entrance",
              capability: "contact",
              states: ["open", "closed"],
              area: "main/front",
              age: null,
              state: null,
              value: null,
              availability: "unknown",
            },
          ],
          cases:
            state && state !== "resolved"
              ? [
                  {
                    id: "abc",
                    area: "main/front",
                    created: 1700000000,
                    cause: "contact",
                    priority: "high",
                    state,
                    video: 0,
                  },
                ]
              : [],
          operators: ["alex"],
          depth: 0,
          lag: 0,
          frozen: 0,
          loss: {},
          timeline: [],
        },
      });
    if (request.method() === "POST") {
      const body = request.postDataJSON();
      if (path.endsWith("/simulate")) {
        expect(body).toEqual({
          device: "entrance",
          capability: "contact",
          state: "open",
        });
        state = "notified";
      } else {
        expect(path).toContain("/lab/incidents/abc");
        if (body.action === "resolved") expect(body.detail).toBe("inspected");
        state = body.action;
      }
      return route.fulfill({ json: {} });
    }
    return route.fulfill({ json: { history: [], jobs: [], readings: [] } });
  });
  await frigateApp.goto("/sensors");
  await expect(page.getByText(/Simulation · operator/)).toBeVisible();
  await expect(
    page.locator('div.overflow-y-auto[aria-label="Open incidents"]'),
  ).toHaveAttribute("tabindex", "0");
  await page.getByRole("button", { name: "Simulate open" }).click();
  await page.getByRole("button", { name: /high · contact/ }).click();
  await page.getByRole("button", { name: "Acknowledge", exact: true }).click();
  await expect(page.getByText(/acknowledged/)).toBeVisible();
  const close = page.getByRole("button", { name: "Close incident" });
  await expect(close).toBeDisabled();
  await page.getByLabel("Closing reason").selectOption("inspected");
  await close.click();
  await expect(page.getByText("No open incidents in this view")).toBeVisible();
});
test("monitor hides exercises and auditor decisions @mobile", async ({
  frigateApp,
}) => {
  const { page } = frigateApp;
  await page.route("**/api/sensor-console/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/sites"))
      return route.fulfill({
        json: [
          {
            id: "west",
            site: "other/shop/west",
            mode: "monitor",
            role: "auditor",
          },
        ],
      });
    if (path.endsWith("/status"))
      return route.fulfill({
        json: {
          devices: [
            {
              device: "view",
              area: "main/front",
              capability: "video",
              age: 90,
              availability: "unknown",
              state: "clear",
              value: null,
            },
          ],
          cases: [
            {
              id: "abc",
              area: "main/front",
              cause: "video",
              state: "notified",
              priority: "high",
              created: 1700000000,
              video: 1,
            },
          ],
          operators: [],
          timeline: [],
          frozen: 1,
          loss: {},
          depth: 0,
          lag: 0,
        },
      });
    return route.fulfill({ json: { history: [], jobs: [], readings: [] } });
  });
  await frigateApp.goto("/sensors");
  await expect(page.getByText(/Read-only monitoring · auditor/)).toBeVisible();
  await expect(page.getByText(/Recovery hold/)).toBeVisible();
  await page.getByRole("button", { name: /high · video/ }).click();
  await expect(page.getByText(/Incident history/)).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: /Simulate|Acknowledge|Escalate|Review motion/,
    }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /Export latest/ }),
  ).toBeVisible();
});
