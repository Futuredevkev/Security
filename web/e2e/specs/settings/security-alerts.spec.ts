/**
 * Security alert settings -- CRITICAL tier.
 *
 * Only what changed may be written, a draft can be tried before saving it,
 * and a mistake must be explained where it was made.
 */

import { test, expect } from "../../fixtures/frigate-test";
import type { Page } from "@playwright/test";

const SETTINGS = {
  enabled: true,
  dry_run: true,
  language: "es",
  timezone: "America/Montevideo",
  base_mode: "disarmed",
  schedules: [],
  rules: [
    {
      camera: "front_door",
      zone: null,
      kind: "intrusion",
      modes: ["armed_away"],
      severity: "high",
      min_duration_seconds: 0,
      correlation_seconds: 0,
      verify: true,
    },
  ],
  responders: [],
  shifts: [],
  telegram: null,
  email: null,
  push: null,
  relay: { url: "https://relay.example.org/", secret: "{FRIGATE_RELAY}" },
  backup_after_seconds: 60,
  ack_timeout_seconds: 60,
  cooldown_seconds: 90,
};

async function open(page: Page, reply: object) {
  const calls: { path: string; body: Record<string, unknown> }[] = [];
  let restart = false;
  await page.route("**/api/security-alerts/settings", (route) =>
    route.fulfill({
      json: {
        settings: SETTINGS,
        restart_required: restart,
        running: true,
        cameras: [
          { name: "front_door", zones: ["porch"] },
          { name: "backyard", zones: [] },
        ],
      },
    }),
  );
  await page.route("**/api/security-alerts/feedback", (route) =>
    route.fulfill({
      json: {
        days: 30,
        needed: 5,
        rules: [
          {
            camera: "front_door",
            zone: null,
            kind: "intrusion",
            min_duration_seconds: 0,
            total: 9,
            real: 1,
            false_alarm: 6,
            causes: { animal: 4 },
            advice: [
              {
                code: "duration",
                seconds: 5,
                avoided: 5,
                false_alarm: 6,
                real: 1,
              },
              { code: "zone" },
            ],
          },
        ],
      },
    }),
  );
  await page.route("**/api/security-alerts/simulate", (route) => {
    calls.push({ path: "simulate", body: route.request().postDataJSON() });
    return route.fulfill({ json: reply });
  });
  await page.route("**/api/config/set", (route) => {
    calls.push({ path: "save", body: route.request().postDataJSON() });
    restart = true;
    return route.fulfill({ json: { success: true, message: "" } });
  });
  return calls;
}

test.describe("Security alert settings @critical @mobile", () => {
  test("a suggestion fills the rule and waits for the person", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const calls = await open(page, { problems: [], outcome: null });
    await frigateApp.goto("/settings?page=securityAlerts");
    await expect(
      page.getByText("9 incidents · 1 real · 6 false alarms · 2 without"),
    ).toBeVisible();
    await expect(
      page.getByText(/5 of 6 false alarms were shorter/),
    ).toBeVisible();
    await page.screenshot({
      path: test.info().outputPath("quality.png"),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Use 5 seconds" }).click();
    expect(calls).toHaveLength(0);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText(/waiting for a restart/)).toBeVisible();
    expect(calls.at(-1)?.body).toMatchObject({
      config_data: {
        security_alerts: {
          rules: [{ camera: "front_door", min_duration_seconds: 5 }],
        },
      },
      replace_paths: ["security_alerts.rules"],
    });
  });

  test("choose the cameras whose view is checked", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const calls = await open(page, { problems: [], outcome: null });
    await frigateApp.goto("/settings?page=securityAlerts");
    await page.getByLabel("Covered or moved cameras").first().click();
    const part = page.getByRole("group", { name: "Covered or moved cameras" });
    await part
      .getByRole("group", { name: "Cameras", exact: true })
      .getByText("backyard")
      .click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText(/waiting for a restart/)).toBeVisible();
    expect(calls.at(-1)).toMatchObject({
      path: "save",
      body: {
        config_data: {
          security_alerts: {
            tamper: { cameras: ["backyard"], confirm_seconds: 120 },
          },
        },
        replace_paths: ["security_alerts.tamper"],
      },
    });
  });

  test("write only what changed and ask for a restart", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const calls = await open(page, { problems: [], outcome: null });
    await frigateApp.goto("/settings?page=securityAlerts");
    const save = page.getByRole("button", { name: "Save", exact: true });
    await expect(save).toBeDisabled();
    // Fields without help must not show the technical name of the setting
    await expect(page.getByText("Base Mode", { exact: true })).toHaveCount(0);

    await page.getByRole("button", { name: "Add a rule" }).click();
    const rule = page.getByRole("group", { name: "Rules 2" });
    await rule.getByLabel("Zone").selectOption("porch");
    await rule.getByLabel("Seconds present").fill("8");
    await rule
      .getByRole("button", { name: "On, with people inside", exact: true })
      .click();

    const channel = page.getByRole("group", { name: "Telegram" });
    await channel.getByRole("switch").click();
    await channel.getByLabel("Variable with the token").fill("frigate_bot");
    await channel.getByLabel("Chats that receive").fill("-100123, 45");
    await channel.getByLabel("People who may answer").fill("45");

    // The bar of the phone must not cover the buttons
    const covered = await save.evaluate((button) => {
      const box = button.getBoundingClientRect();
      const top = document.elementFromPoint(
        box.x + box.width / 2,
        box.bottom - 2,
      );
      return top !== button;
    });
    expect(covered).toBe(false);
    await save.click();
    await expect(page.getByText("waiting for a restart")).toBeVisible();
    await expect(save).toBeDisabled();
    expect(calls).toHaveLength(1);
    expect(calls[0].body).toEqual({
      requires_restart: 1,
      config_data: {
        security_alerts: {
          enabled: true,
          rules: [
            expect.objectContaining({ camera: "front_door" }),
            {
              camera: "front_door",
              zone: "porch",
              kind: "intrusion",
              modes: ["armed_away"],
              severity: "high",
              min_duration_seconds: 8,
              correlation_seconds: 0,
              verify: true,
            },
          ],
          telegram: {
            token: "{FRIGATE_BOT}",
            allowed_chat_ids: [-100123, 45],
            allowed_user_ids: [45],
          },
        },
      },
      replace_paths: ["security_alerts.rules", "security_alerts.telegram"],
    });
  });

  test("try a draft and explain its mistakes", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const calls = await open(page, {
      problems: [
        { field: "", message: "Missing or invalid {FRIGATE_BOT}" },
        { field: "rules.0.severity", message: "Field required" },
      ],
      outcome: {
        mode: "armed_away",
        rules: [
          {
            rule: 0,
            severity: "high",
            result: "alert",
            messages: [
              { after: 0, channel: "telegram", who: "ana", backup: false },
              { after: 60, channel: "email", who: "luis", backup: true },
            ],
            calls: { after: 60, every: 45, contacts: ["operator_ana"] },
          },
          { rule: 1, severity: "low", result: "mode" },
        ],
      },
    });
    await frigateApp.goto("/settings?page=securityAlerts");
    await page.getByLabel("Usual mode").selectOption("armed_away");
    await page.getByRole("button", { name: "See what would happen" }).click();

    const result = page.getByRole("region", { name: "Try it" });
    await expect(result).toContainText("FRIGATE_BOT does not exist");
    await expect(result).toContainText(
      "Rules · No. 1 · Severity: this value is required",
    );
    await expect(result).toContainText("After 0 s · Telegram · ana");
    await expect(result).toContainText(
      "After 60 s, if nobody attends · Email · luis",
    );
    await expect(result).toContainText("Rule 2: does not apply in this mode.");
    await expect(result).toContainText("Rehearsal is on");
    expect(calls.map(({ path }) => path)).toEqual(["simulate"]);
    expect(calls[0].body.settings).toMatchObject({ base_mode: "armed_away" });

    // The answer belongs to the draft that produced it
    await page.getByLabel("Usual mode").selectOption("disarmed");
    await expect(result).not.toContainText("After 0 s");

    const overflow = await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });

  test("keep a refused change on the page", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await open(page, {});
    await page.route("**/api/config/set", (route) =>
      route.fulfill({
        status: 400,
        json: {
          success: false,
          message:
            "Error saving config: Live mode requires a notification channel",
        },
      }),
    );
    await frigateApp.goto("/settings?page=securityAlerts");
    const rehearsal = page.getByRole("switch", { name: /Rehearsal/ });
    await rehearsal.click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(
      page.getByText("turn on a channel or keep rehearsal on"),
    ).toBeVisible();
    await expect(rehearsal).not.toBeChecked();
  });
});
