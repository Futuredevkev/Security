import { test, expect } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import type { Page } from "@playwright/test";

const ID = "0123456789abcdef0123456789abcdef";

async function mockIncidents(page: Page) {
  const calls: string[] = [];
  let state = "notified";
  let answer = {};
  let override: { mode: string; until: number } | null = null;
  const summary = () => ({
    id: ID,
    state,
    created: 1700000000,
    camera: "front_door",
    zone: "yard",
    category: "intrusion",
    severity: "critical",
    delivery: "failed",
  });
  await page.route("**/api/events/*/snapshot.jpg", (route) =>
    route.fulfill({ status: 404 }),
  );
  await page.route("**/api/security-alerts/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.split("/security-alerts/")[1];
    if (request.method() !== "GET")
      calls.push(`${request.method()} ${path} ${request.postData() ?? ""}`);
    if (path === "mode") {
      if (request.method() === "POST")
        override = { mode: request.postDataJSON().mode, until: 1700030000 };
      if (request.method() === "DELETE") override = null;
      return route.fulfill({
        json: {
          mode: override?.mode ?? "disarmed",
          override,
          dry_run: false,
          now: 1700000010,
          duty: { primary: ["ana"], backup: ["luis"] },
        },
      });
    }
    if (path === "summary")
      return route.fulfill({
        json: {
          incidents: 3,
          categories: { intrusion: 3 },
          false_alarm: 1,
          unattended: 1,
          undelivered: 0,
          equipment: 1,
          cameras: ["garage"],
        },
      });
    const closed = ["resolved", "false_alarm"].includes(state);
    if (path === "health")
      return route.fulfill({
        json: {
          signals: {},
          failed: ["camera_offline/garage", "camera_obscured/front_door"],
          unlearned: ["backyard"],
          open: closed ? 0 : 1,
          queued: 0,
          dropped: 0,
          undelivered: closed ? 0 : 1,
          unattended: 0,
          heartbeat: { sent: null, failing: true },
        },
      });
    if (path === "incidents")
      return route.fulfill({
        json:
          (url.searchParams.get("status") === "closed") === closed
            ? [summary()]
            : [],
      });
    if (request.method() === "PUT") answer = request.postDataJSON();
    if (request.method() === "POST") {
      const action = path.split("/")[2];
      state =
        { ack: "acknowledged", resolve: "resolved" }[action] ?? "unexpected";
    }
    return route.fulfill({
      json: {
        ...summary(),
        ...answer,
        event: "1700000000.1-abc",
        now: 1700000010,
        recording: "sent",
        export: "incident_0123456789abcdef",
        history: [
          {
            seq: 1,
            ts: 1700000000,
            action: "detected",
            actor: "system",
          },
        ],
        deliveries: [
          {
            id: "a",
            channel: "webhook",
            status: "failed",
            attempts: 8,
            due: 0,
          },
          {
            id: "b",
            channel: "voice",
            status: "pending",
            attempts: 0,
            due: 1700000040,
          },
        ],
      },
    });
  });
  return calls;
}

test.describe("Incidents @critical @mobile", () => {
  test("take and resolve an incident whose messages failed", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ config: { security_incidents: true } });
    const calls = await mockIncidents(page);
    await frigateApp.goto("/");
    await page.locator('a[href="/incidents"]').first().click();
    await expect(
      page.getByText("1 open incident has no confirmed message"),
    ).toBeVisible();
    await expect(page.getByText("Camera offline: garage")).toBeVisible();
    const day = page.getByRole("region", { name: "Last 24 hours" });
    await expect(day.getByText("Intrusion: 3")).toBeVisible();
    await expect(
      day.getByText("1 false alarm · 1 that nobody attended"),
    ).toBeVisible();
    await expect(day.getByText("1 equipment problem (garage)")).toBeVisible();
    await expect(
      page.getByText("The outside monitor cannot be reached"),
    ).toBeVisible();

    await page.getByRole("button", { name: /Intrusion · front_door/ }).click();
    await expect(page.getByText("Next call in 30 seconds")).toBeVisible();
    await expect(page.getByText("No snapshot available")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Open the saved recording" }),
    ).toHaveAttribute("href", "/export?id=incident_0123456789abcdef");
    await page.getByRole("button", { name: "Take incident" }).click();
    await expect(page.getByText("You took this incident")).toBeVisible();
    await expect(page.getByText("Next call in")).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Take incident" }),
    ).toHaveCount(0);

    await page.getByRole("button", { name: "Resolve", exact: true }).click();
    await page.getByRole("button", { name: "Cancel", exact: true }).click();
    expect(calls).toHaveLength(1);
    await page.getByRole("button", { name: "Resolve", exact: true }).click();
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await expect(page.getByText("Incident resolved")).toBeVisible();
    expect(calls).toEqual([
      `POST incidents/${ID}/ack `,
      `POST incidents/${ID}/resolve `,
    ]);

    await page
      .getByRole("button", { name: "False alarm", exact: true })
      .click();
    await expect(page.getByText("Answer saved")).toBeVisible();
    await page.getByLabel("What caused it").selectOption("An animal");
    await expect(page.getByLabel("What caused it")).toHaveValue("animal");
    expect(calls.at(-1)).toBe(
      `PUT incidents/${ID}/label {"label":"false_alarm","cause":"animal"}`,
    );
    await page.getByRole("button", { name: "Close", exact: true }).click();
    await expect(page.getByText("No open incidents")).toBeVisible();
    await page.getByRole("button", { name: "Closed", exact: true }).click();
    await expect(
      page.getByRole("button", { name: /Intrusion · front_door/ }),
    ).toBeVisible();
  });

  test("change the mode for a while and return to the schedule", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ config: { security_incidents: true } });
    const calls = await mockIncidents(page);
    await frigateApp.goto(`/incidents?id=${ID}`);
    await expect(page.getByText("Mode: Disarmed")).toBeVisible();
    await page.getByLabel("New mode").selectOption("armed_home");
    await page.getByRole("button", { name: "Change mode" }).click();
    await expect(page.getByText("Mode: Armed, people inside")).toBeVisible();
    await page.getByRole("button", { name: "Return to schedule" }).click();
    await expect(page.getByText("Following the schedule")).toBeVisible();
    expect(calls).toEqual([
      'POST mode {"mode":"armed_home","ttl_seconds":28800}',
      "DELETE mode ",
    ]);
  });

  test("let a responder attend without administering", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({
      config: { security_incidents: true },
      profile: viewerProfile(),
    });
    await mockIncidents(page);
    await frigateApp.goto("/");
    await page.locator('a[href="/incidents"]').first().click();
    await expect(page.getByText("On duty: ana · Backup: luis")).toBeVisible();
    await expect(page.getByLabel("New mode")).toHaveCount(0);
    await page.getByRole("button", { name: /Intrusion · front_door/ }).click();
    await page.getByRole("button", { name: "Take incident" }).click();
    await expect(page.getByText("You took this incident")).toBeVisible();
  });

  test("say when the connection is lost", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ config: { security_incidents: true } });
    await mockIncidents(page);
    await frigateApp.goto("/incidents");
    await expect(
      page.getByRole("button", { name: /Intrusion · front_door/ }),
    ).toBeVisible();
    await page.route("**/api/security-alerts/**", (route) => route.abort());
    await expect(page.getByText("Connection lost")).toBeVisible({
      timeout: 10_000,
    });
    await expect(
      page.getByRole("button", { name: /Intrusion · front_door/ }),
    ).toBeVisible();
  });

  test("stay hidden when security alerts are off", async ({ frigateApp }) => {
    await frigateApp.goto("/");
    await expect(frigateApp.page.locator('a[href="/incidents"]')).toHaveCount(
      0,
    );
  });
});
