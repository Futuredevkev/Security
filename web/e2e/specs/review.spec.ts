/**
 * Review/Events page tests -- CRITICAL tier.
 *
 * Severity tabs, filter popovers, calendar, show-reviewed toggle,
 * timeline, and the nested-overlay regression migrated from
 * radix-overlay-regressions.spec.ts.
 */

import type { Locator } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import { seedLayout } from "../helpers/grid-layout";
import { openRecordingView } from "../helpers/recording-view";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { LivePage } from "../pages/live.page";
import { ReviewPage } from "../pages/review.page";
import {
  expectBodyInteractive,
  waitForBodyInteractive,
} from "../helpers/overlay-interaction";

test.describe("Review — severity tabs @critical", () => {
  test("tabs render with Alerts default-on", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await expect(review.detectionsTab).toBeVisible();
    await expect(review.motionTab).toBeVisible();
    await expect(review.alertsTab).toHaveAttribute("data-state", "on");
  });

  test("review shows the age of the latest alert @mobile", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/review");
    const page = frigateApp.page;
    const review = new ReviewPage(page, !frigateApp.isMobile);
    const card = review.reviewItems.filter({
      has: page.locator('img[src*="review-alert-001-thumb"]'),
    });
    await expect(card.getByText("2h ago", { exact: true })).toBeVisible();
    await expect(review.alertsTab).toContainText("1");
    await expect(page.locator("#pageRoot")).not.toContainText("Invalid Time");
  });

  test("clicking Detections flips data-state", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await review.detectionsTab.click();
    await expect(review.detectionsTab).toHaveAttribute("data-state", "on");
    await expect(review.alertsTab).toHaveAttribute("data-state", "off");
  });

  test("clicking Motion flips data-state", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await review.motionTab.click();
    await expect(review.motionTab).toHaveAttribute("data-state", "on");
  });

  test("switching back to Alerts works", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await review.detectionsTab.click();
    await expect(review.detectionsTab).toHaveAttribute("data-state", "on");
    await review.alertsTab.click();
    await expect(review.alertsTab).toHaveAttribute("data-state", "on");
  });

  test("switching tabs updates active data-state (client-side filter)", async ({
    frigateApp,
  }) => {
    // The severity tabs filter the already-fetched review data client-side;
    // they do not trigger a new /api/review network request. This test
    // verifies the state-change assertion that the tab switch takes effect.
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await expect(review.alertsTab).toHaveAttribute("data-state", "on");
    await review.detectionsTab.click();
    await expect(review.detectionsTab).toHaveAttribute("data-state", "on");
    await expect(review.alertsTab).toHaveAttribute("data-state", "off");
  });
});

test.describe("Review — filters (desktop) @critical", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Filter bar differs on mobile",
  );

  test("Cameras popover lists configured camera names", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await expect(review.camerasFilterTrigger).toBeVisible({ timeout: 5_000 });
    await review.camerasFilterTrigger.click();
    await expect(review.filterOverlay).toBeVisible({ timeout: 3_000 });
    await expect(frigateApp.page.getByText("Front Door")).toBeVisible();
  });

  test("closing the Cameras popover with Escape leaves body interactive", async ({
    frigateApp,
  }) => {
    // Migrated from radix-overlay-regressions.spec.ts.
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await review.camerasFilterTrigger.click();
    await expect(review.filterOverlay).toBeVisible({ timeout: 3_000 });
    await frigateApp.page.keyboard.press("Escape");
    await expect(review.filterOverlay).not.toBeVisible({ timeout: 3_000 });
    await waitForBodyInteractive(frigateApp.page);
    await expectBodyInteractive(frigateApp.page);
  });

  test("Labels are shown inside the General Filter dialog", async ({
    frigateApp,
  }) => {
    // Labels are surfaced inside the "Filter" button's GeneralFilterContent
    // dialog, not as a standalone top-level button. We open that dialog and
    // confirm labels from the camera config are listed there.
    await frigateApp.goto("/review");
    const filterBtn = frigateApp.page
      .getByRole("button", { name: /^filter$/i })
      .first();
    await expect(filterBtn).toBeVisible({ timeout: 5_000 });
    await filterBtn.click();

    const overlay = frigateApp.page.locator(
      "[data-radix-popper-content-wrapper], [role='dialog']",
    );
    await expect(overlay.first()).toBeVisible({ timeout: 3_000 });
    // The default mock config for front_door tracks "person"
    await expect(overlay.first().getByText(/person/i)).toBeVisible();
    await frigateApp.page.keyboard.press("Escape");
  });

  test("Zones popover lists configured zones inside the General Filter dialog", async ({
    frigateApp,
  }) => {
    // Override config to guarantee a known zone on front_door.
    await frigateApp.installDefaults({
      config: {
        cameras: {
          front_door: {
            zones: {
              front_yard: { coordinates: "0.1,0.1,0.9,0.1,0.9,0.9,0.1,0.9" },
            },
          },
        },
      },
    });
    await frigateApp.goto("/review");
    const filterBtn = frigateApp.page
      .getByRole("button", { name: /^filter$/i })
      .first();
    await expect(filterBtn).toBeVisible({ timeout: 5_000 });
    await filterBtn.click();

    const overlay = frigateApp.page.locator(
      "[data-radix-popper-content-wrapper], [role='dialog']",
    );
    await expect(overlay.first()).toBeVisible({ timeout: 3_000 });
    await expect(overlay.first().getByText(/front.?yard/i)).toBeVisible();
    await frigateApp.page.keyboard.press("Escape");
  });

  test("Calendar trigger opens a date picker popover", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await expect(review.calendarTrigger).toBeVisible({ timeout: 5_000 });
    await review.calendarTrigger.click();

    // react-day-picker v9 renders a role="grid" calendar with day cells
    // as buttons inside gridcells (e.g. "Wednesday, April 1st, 2026").
    // The calendar is placed directly in the DOM (not always inside a
    // Radix popper wrapper), so scope by the grid role instead.
    const calendarGrid = frigateApp.page.locator('[role="grid"]').first();
    await expect(calendarGrid).toBeVisible({ timeout: 3_000 });
    const dayButton = calendarGrid.locator('[role="gridcell"] button').first();
    await expect(dayButton).toBeVisible({ timeout: 3_000 });
    await frigateApp.page.keyboard.press("Escape");
  });

  test("Show Reviewed switch flips its checked state", async ({
    frigateApp,
  }) => {
    // "Show Reviewed" is a Radix Switch (role=switch), not a button.
    // It filters review data client-side; it does not trigger a new
    // /api/review network request. Verify the switch state toggles.
    await frigateApp.goto("/review");
    const showReviewedSwitch = frigateApp.page.getByRole("switch", {
      name: /show reviewed/i,
    });
    await expect(showReviewedSwitch).toBeVisible({ timeout: 5_000 });

    // Record initial checked state and click to toggle
    const initialChecked =
      await showReviewedSwitch.getAttribute("aria-checked");
    await showReviewedSwitch.click();
    const flippedChecked = initialChecked === "true" ? "false" : "true";
    await expect(showReviewedSwitch).toHaveAttribute(
      "aria-checked",
      flippedChecked,
    );
  });
});

test.describe("Review — timeline (desktop) @critical", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Timeline not shown on mobile",
  );

  test("timeline renders time markers", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    await expect
      .poll(
        async () => (await frigateApp.page.textContent("#pageRoot")) ?? "",
        { timeout: 10_000 },
      )
      .toMatch(/[AP]M|\d+:\d+/);
  });
});

test.describe("Review — mobile @critical @mobile", () => {
  test.skip(({ frigateApp }) => !frigateApp.isMobile, "Mobile-only");

  test("severity tabs render on mobile", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, false);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await expect(review.detectionsTab).toBeVisible();
  });

  test("back navigation returns to Live", async ({ frigateApp }) => {
    await frigateApp.goto("/");
    const live = new LivePage(frigateApp.page, false);
    await live.expectIdleFrame("front_door");
    await live.navigateTo("/review");
    await expect(frigateApp.page).toHaveURL(/\/review/);
    await expect(
      new ReviewPage(frigateApp.page, false).alertsTab,
    ).toBeVisible();
    const freshFrames: string[] = [];
    frigateApp.page.on("request", (request) => {
      const url = new URL(request.url());
      if (
        url.pathname === "/api/front_door/latest.webp" &&
        !url.searchParams.has("store")
      ) {
        freshFrames.push(url.href);
      }
    });
    await live.navigateTo("/");
    await live.expectIdleFrame("front_door");
    await expect(frigateApp.page).toHaveURL(/\/$/);
    await expect(
      live
        .cameraCard("front_door")
        .locator('img[src*="latest.webp"]:not([src*="store=1"])'),
    ).toHaveJSProperty("complete", true);
    expect(freshFrames).toHaveLength(1);
  });
});

async function holdThumbnail(thumbnail: Locator) {
  await thumbnail.evaluate((target) => {
    const rect = target.getBoundingClientRect();
    const touch = new Touch({
      identifier: 1,
      target,
      clientX: rect.left + rect.width / 2,
      clientY: rect.top + rect.height / 2,
    });
    target.dispatchEvent(
      new TouchEvent("touchstart", {
        bubbles: true,
        cancelable: true,
        touches: [touch],
        targetTouches: [touch],
        changedTouches: [touch],
      }),
    );
  });
}

test.describe("Review select all @high @mobile", () => {
  // Three unreviewed alerts so that selecting one item leaves more to select.
  const now = Date.now() / 1000;
  const selectAllReviews = Array.from({ length: 3 }, (_, i) => ({
    id: `select-all-review-${i}`,
    camera: "front_door",
    start_time: now - 600 - i * 300,
    end_time: now - 580 - i * 300,
    has_been_reviewed: false,
    severity: "alert",
    thumb_path: `/clips/front_door/select-all-review-${i}-thumb.jpg`,
    data: {
      audio: [],
      detections: [`person-${i}`],
      objects: ["person"],
      sub_labels: [],
      significant_motion_areas: [],
      zones: ["front_yard"],
    },
  }));

  test.beforeEach(async ({ frigateApp }) => {
    await frigateApp.api.install({ reviews: selectAllReviews });
  });

  test("empty recording windows report gaps despite alert thumbnails", async ({
    frigateApp,
  }) => {
    const read = async (path: string) => {
      const response = await frigateApp.page.goto("/api/" + path);
      expect(response?.status()).toBe(200);
      return response?.json();
    };
    expect(await read("genai/roles")).toEqual({});
    expect(await read("review/activity/motion?scale=15")).toEqual([]);
    const range = "?after=100&before=180";
    const coverage = "front_door/recordings/coverage" + range;
    const empty = { spans: [], codecs_compatible: true, streams: {} };
    expect(await read(coverage)).toEqual(empty);
    expect(await read(coverage + "&timelines=true")).toEqual({
      ...empty,
      timelines: { auto: [], main: [], sub: [] },
    });
    expect(await read("recordings/unavailable" + range)).toEqual([
      { start_time: 100, end_time: 180 },
    ]);
  });

  test("calendar uses the requested day independently of the rolling window", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    const start = Date.parse("2025-01-01T01:30:00Z") / 1000;
    await frigateApp.api.install({
      reviews: [
        { ...selectAllReviews[0], start_time: start, end_time: start + 20 },
      ],
    });
    const local = await page.goto(
      "/api/review/summary?timezone=America%2FMontevideo",
    );
    expect(await local?.json()).toMatchObject({
      "2024-12-31": { day: "2024-12-31", total_alert: 1 },
      last24Hours: { total_alert: 0 },
    });
    const utc = await page.goto("/api/review/summary?timezone=UTC");
    expect(await utc?.json()).toMatchObject({
      "2025-01-01": { day: "2025-01-01", total_alert: 1 },
    });
  });

  test("mixed IDs update only existing alerts and can be unmarked", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    await page.goto("/api/review");
    const write = (ids: string[], reviewed?: boolean) =>
      page.evaluate(
        async (body) => {
          const response = await fetch("/api/reviews/viewed", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          });
          const result = await response.json();
          if (!response.ok || result.success !== true) {
            throw new Error("Review update was not acknowledged");
          }
          if (result.confirmed !== !body.ids.includes("missing")) {
            throw new Error("Confirmation must cover the entire batch");
          }
          const rows: { id: string; has_been_reviewed: boolean }[] = await (
            await fetch("/api/review")
          ).json();
          return rows
            .filter((row) => row.has_been_reviewed)
            .map((row) => row.id);
        },
        { ids, reviewed },
      );
    const first = selectAllReviews[0].id;
    const last = selectAllReviews[2].id;
    expect(await write(["missing"], true)).toEqual([]);
    expect(await write([first])).toEqual([first]);
    expect(await write([first], false)).toEqual([]);
    expect(await write([first, "missing", last, first], true)).toEqual([
      first,
      last,
    ]);
    expect(await write([last], false)).toEqual([first]);
    const summary = await page.goto("/api/review/summary");
    expect(await summary?.json()).toMatchObject({
      last24Hours: { reviewed_alert: 1, total_alert: 3 },
    });
  });

  test("review status survives reload and updates the rolling count", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !frigateApp.isMobile);
    await expect(review.reviewItems).toHaveCount(3);
    await review.reviewItems
      .first()
      .getByRole("button", {
        name: /Select review item for/i,
      })
      .press("Space");
    await page.keyboard.press("r");
    await expect(review.reviewItems).toHaveCount(2);
    await expect(review.alertsTab).toContainText("2");
    // Let background revalidation finish before tearing down this document.
    await page.waitForLoadState("networkidle");
    await page.reload();
    await expect(review.reviewItems).toHaveCount(2);
    await expect(review.alertsTab).toContainText("2");
    await expect(
      page.locator('img[src*="select-all-review-0-thumb"]'),
    ).toHaveCount(0);
  });

  test("keyboard selection returns focus after clearing at 320 pixels", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    await page.setViewportSize({ width: 320, height: 568 });
    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !frigateApp.isMobile);
    const select = review.reviewItems.first().getByRole("button", {
      name: /Select review item for/i,
    });
    await select.focus();
    await page.keyboard.press("Space");
    await expect(select).toHaveAttribute("aria-pressed", "true");
    const clear = page.getByRole("button", { name: "Unselect", exact: true });
    const mark = page.getByRole("button", {
      name: "Mark as reviewed",
      exact: true,
    });
    await expect(clear).toBeInViewport({ ratio: 1 });
    await expect(mark).toBeInViewport({ ratio: 1 });
    await clear.focus();
    await page.keyboard.press("Enter");
    await expect(select).toHaveAttribute("aria-pressed", "false");
    await expect(select).toBeFocused();
    await expect(clear).toHaveCount(0);
  });

  test("a delayed deletion clears only confirmed items and keeps failures selected", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await page.setViewportSize({ width: 320, height: 640 });
    const requests: unknown[] = [];
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/reviews/delete", async (route) => {
      requests.push(route.request().postDataJSON());
      if (requests.length === 1)
        return route.fulfill({ json: { success: false } });
      await gate;
      return route.fulfill({ json: { success: true } });
    });
    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !frigateApp.isMobile);
    const select = (index: number) =>
      review.reviewItems
        .nth(index)
        .getByRole("button", { name: /Select review item for/i });
    await expect(review.reviewItems).toHaveCount(3);
    await select(0).press("Space");
    await select(1).press("Space");
    const remove = page.getByRole("button", { name: "Delete", exact: true });
    const dialog = page.getByRole("alertdialog");
    const confirm = async () => {
      await remove.press("Enter");
      await expect(dialog).toContainText("2 selected review items");
      await dialog.getByRole("button", { name: "Delete", exact: true }).click();
      await expect(dialog).toHaveCount(0);
      await expect(remove).toBeFocused();
    };
    await confirm();
    await expect(
      page.getByText("Could not confirm deletion.", { exact: false }),
    ).toBeVisible();
    await expect(select(0)).toHaveAttribute("aria-pressed", "true");
    await expect(select(1)).toHaveAttribute("aria-pressed", "true");
    try {
      await confirm();
      await expect(remove).toBeDisabled();
      await select(2).press("Space");
      await expect(select(2)).toHaveAttribute("aria-pressed", "true");
      await expect.poll(() => requests.length).toBe(2);
    } finally {
      release();
    }
    await expect(
      page.getByText("The server processed the deletion request."),
    ).toBeVisible();
    await expect(page.getByText(/1.*selected/i)).toBeVisible();
    await expect(select(2)).toHaveAttribute("aria-pressed", "true");
    const ids = selectAllReviews.slice(0, 2).map((review) => review.id);
    expect(requests).toEqual([{ ids }, { ids }]);
  });

  test("a delayed review leaves only newly added alerts selected", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    const requests: unknown[] = [];
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/reviews/viewed", async (route) => {
      requests.push(route.request().postDataJSON());
      await gate;
      await route.fallback();
    });

    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !frigateApp.isMobile);
    const select = (index: number) =>
      review.reviewItems.nth(index).getByRole("button", {
        name: /Select review item for/i,
      });
    await expect(review.reviewItems).toHaveCount(3);
    await select(0).press("Space");
    try {
      await page.keyboard.press("r");
      await expect.poll(() => requests.length).toBe(1);
      await page.keyboard.press("r");
      await select(1).press("Space");
      await expect(select(1)).toHaveAttribute("aria-pressed", "true");
      await expect(page.getByText(/2.*selected/i)).toBeVisible();
    } finally {
      release();
    }
    await expect(review.reviewItems).toHaveCount(2);
    await expect(page.getByText(/1.*selected/i)).toBeVisible();
    await expect(select(0)).toHaveAttribute("aria-pressed", "true");
    await page.keyboard.press("r");
    await expect(review.reviewItems).toHaveCount(1);
    expect(requests).toEqual([
      { ids: [selectAllReviews[0].id], reviewed: true },
      { ids: [selectAllReviews[1].id], reviewed: true },
    ]);
  });

  for (const [reason, reply] of [
    ["partial batch", { success: true, confirmed: false }],
    ["legacy acknowledgment", { success: true }],
  ] as const) {
    test(`a ${reason} keeps the selected alert visible`, async ({
      frigateApp,
    }) => {
      const page = frigateApp.page;
      await page.route("**/api/reviews/viewed", (route) =>
        route.fulfill({ json: reply }),
      );
      await frigateApp.goto("/review");
      const review = new ReviewPage(page, !frigateApp.isMobile);
      const first = review.reviewItems.first().getByRole("button", {
        name: /Select review item for/i,
      });
      await first.press("Space");
      await page.keyboard.press("r");
      await expect(
        page.getByText(/Could not confirm the review status/),
      ).toBeVisible();
      await expect(first).toHaveAttribute("aria-pressed", "true");
      await expect(review.reviewItems).toHaveCount(3);
    });
  }

  test("Live keeps an unconfirmed alert until a successful retry", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    await frigateApp.api.install({ reviews: [selectAllReviews[0]] });
    await page.route(
      "**/api/reviews/viewed",
      (route) => route.fulfill({ json: { success: true, confirmed: false } }),
      { times: 1 },
    );
    await frigateApp.goto("/");
    const mark = page.getByRole("button", {
      name: "Mark as Reviewed",
      exact: true,
    });
    const clip = page.locator(
      'video:has(source[src*="select-all-review-0/preview"])',
    );
    await expect(clip).toHaveJSProperty("videoWidth", 320);
    await expect(clip).toHaveJSProperty("videoHeight", 180);
    await mark.press("Enter");
    await expect(
      page.getByText(/Could not confirm the review status/),
    ).toBeVisible();
    await expect(mark).toHaveCount(1);
    await mark.press("Enter");
    await expect(mark).toHaveCount(0);
    await page.reload();
    await new LivePage(page, !frigateApp.isMobile).expectIdleFrame(
      "front_door",
    );
    await expect(mark).toHaveCount(0);
  });

  test("a failed review keeps the selection and retries only that alert", async ({
    frigateApp,
  }) => {
    const page = frigateApp.page;
    const requests: unknown[] = [];
    await page.route("**/api/reviews/viewed", (route) => {
      requests.push(route.request().postDataJSON());
      if (requests.length === 1) {
        return route.fulfill({ json: { success: false } });
      }
      return route.fallback();
    });

    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !frigateApp.isMobile);
    await expect(review.reviewItems).toHaveCount(3);
    const first = review.reviewItems.first();
    if (frigateApp.isMobile) {
      await holdThumbnail(first.locator("img").first());
    } else {
      await first.click({ modifiers: ["Meta"] });
    }
    const selected = page.getByText(/1.*selected/i);
    await expect(selected).toBeVisible();
    await page.keyboard.press("r");
    await expect(
      page.getByText(/Could not confirm the review status/),
    ).toBeVisible();
    await expect(selected).toBeVisible();
    await expect(review.reviewItems).toHaveCount(3);
    const expected = { ids: [selectAllReviews[0].id], reviewed: true };
    expect(requests).toEqual([expected]);

    await page
      .getByRole("button", { name: "Mark as reviewed", exact: true })
      .click();
    await expect(selected).toBeHidden();
    await expect(review.reviewItems).toHaveCount(2);
    await expect(
      page.locator('img[src*="select-all-review-0-thumb"]'),
    ).toHaveCount(0);
    expect(requests).toEqual([expected, expected]);
  });

  test("mobile action group selects every review item", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");

    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, false);
    const thumbnail = review.reviewItems.first().locator("img").first();
    await expect(thumbnail).toBeVisible({ timeout: 10_000 });

    // The mobile project uses an iOS user agent, where a long press
    // (touchstart held past the use-contextmenu delay) starts selection.
    await holdThumbnail(thumbnail);
    await expect(frigateApp.page.getByText(/1.*selected/i)).toBeVisible({
      timeout: 5_000,
    });

    const selectAll = frigateApp.page.getByRole("button", {
      name: "All",
      exact: true,
    });
    await expect(selectAll).toBeVisible();
    await selectAll.click();

    await expect(frigateApp.page.getByText(/3.*selected/i)).toBeVisible();
    // Nothing is left to select, so the control goes away.
    await expect(selectAll).toHaveCount(0);
  });

  test("desktop action group has no select all control", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "Desktop-only");

    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await expect(review.reviewItems.first()).toBeVisible({ timeout: 10_000 });

    // PreviewThumbnailPlayer reads e.metaKey to start multi-select.
    await review.reviewItems.first().click({ modifiers: ["Meta"] });
    await expect(frigateApp.page.getByText(/1.*selected/i)).toBeVisible({
      timeout: 5_000,
    });

    await expect(
      frigateApp.page.getByRole("button", { name: "All", exact: true }),
    ).toHaveCount(0);
  });
});

test.describe("History event actions @critical @mobile", () => {
  for (const viewer of [false, true]) {
    test(
      viewer
        ? "a viewer can review but cannot delete"
        : "deletion explains footage loss and cancel leaves the recording intact",
      async ({ frigateApp }) => {
        const { page, isMobile } = frigateApp;
        if (viewer)
          await frigateApp.installDefaults({ profile: viewerProfile() });
        if (isMobile) await page.setViewportSize({ width: 320, height: 640 });
        // Seed IndexedDB on the app origin without starting a second Review load.
        await page.route(
          "**/__history_preference",
          (route) =>
            route.fulfill({
              contentType: "text/html",
              body: "<!doctype html>",
            }),
          { times: 1 },
        );
        await page.goto("/__history_preference");
        await seedLayout(
          page,
          viewer
            ? "recordingTimelineType:viewer"
            : "recordingTimelineType:admin",
          "events",
        );
        let deletes = 0;
        await page.route("**/api/reviews/delete", (route) => {
          deletes++;
          return route.fulfill({ json: { success: false } });
        });
        await openRecordingView(frigateApp);
        const trigger = page
          .getByRole("button", {
            name: isMobile ? /^Recording actions at/ : /^Play recording at/,
          })
          .first();
        await expect(trigger).toBeVisible();
        const action = (name: string) =>
          page.getByRole(isMobile ? "button" : "menuitem", {
            name,
            exact: true,
          });
        const open = async () => {
          if (isMobile) await trigger.tap();
          else {
            await trigger.focus();
            await trigger.press("Shift+F10");
          }
          await expect(action("Export")).toBeVisible();
        };
        await open();
        if (viewer) {
          await expect(action("Delete")).toHaveCount(0);
          const mark = action("Mark as reviewed");
          await expect(mark).toBeVisible();
          await page.route(
            "**/api/reviews/viewed",
            (route) => route.fulfill({ json: { success: true } }),
            { times: 1 },
          );
          if (isMobile) await mark.tap();
          else await mark.press("Enter");
          const warning = page.getByText(
            "Could not confirm the review status.",
            { exact: false },
          );
          await expect(warning).toBeVisible();
          if (!isMobile) await open();
          await expect(mark).toBeVisible();
          const saved = page.waitForResponse((response) =>
            response.url().endsWith("/api/reviews/viewed"),
          );
          if (isMobile) await mark.tap();
          else {
            await mark.focus();
            await page.keyboard.press("Enter");
          }
          expect(await (await saved).json()).toMatchObject({
            success: true,
            confirmed: true,
          });
          await expect(action("Export")).toHaveCount(0);
          await expect
            .poll(async () =>
              page.evaluate(
                async () =>
                  (await (await fetch("/api/review")).json()).find(
                    (row: { id: string }) => row.id === "review-alert-001",
                  )?.has_been_reviewed,
              ),
            )
            .toBe(true);
          await open();
          await expect(action("Mark as reviewed")).toHaveCount(0);
        } else {
          if (isMobile) await action("Delete").tap();
          else {
            await action("Delete").focus();
            await page.keyboard.press("Enter");
          }
          const dialog = page.getByRole("alertdialog");
          await expect(dialog).toContainText("delete all recorded video");
          await dialog.getByRole("button", { name: "Cancel" }).click();
          await expect(dialog).toHaveCount(0);
          await expect(trigger).toBeFocused();
          expect(deletes).toBe(0);
          await open();
          if (isMobile) await action("Delete").tap();
          else await action("Delete").press("Enter");
          await dialog
            .getByRole("button", { name: "Delete", exact: true })
            .click();
          await expect(
            page.getByText("Could not confirm deletion.", { exact: false }),
          ).toBeVisible();
          await expect(trigger).toBeFocused();
          await open();
          await expect(action("Delete")).toBeEnabled();
        }
        expect(deletes).toBe(viewer ? 0 : 1);
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        ).toBe(true);
      },
    );
  }
});
