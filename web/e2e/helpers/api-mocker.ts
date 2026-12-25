/**
 * REST API mock using Playwright's page.route().
 *
 * Intercepts all /api/* requests and returns factory-generated responses.
 * Must be installed BEFORE page.goto() to prevent auth redirects.
 */

import type { Page, Route } from "@playwright/test";
import type { ReviewSegment } from "../../src/types/review";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import {
  BASE_CONFIG,
  type DeepPartial,
  configFactory,
} from "../fixtures/mock-data/config";
import { DETECTION_HARDWARE } from "../fixtures/mock-data/hardware";
import { adminProfile, type UserProfile } from "../fixtures/mock-data/profile";
import { BASE_STATS, statsFactory } from "../fixtures/mock-data/stats";

const __dirname = dirname(fileURLToPath(import.meta.url));
const MOCK_DATA_DIR = resolve(__dirname, "../fixtures/mock-data");

function loadMockJson(filename: string): unknown {
  return JSON.parse(readFileSync(resolve(MOCK_DATA_DIR, filename), "utf-8"));
}

// Synthetic SMPTE color bars, 640x360, encoded as lossless WebP.
const CAMERA_WEBP = readFileSync(resolve(MOCK_DATA_DIR, "camera.webp"));

type GeneratedReview = Omit<ReviewSegment, "start_time" | "end_time"> & {
  start_time: string;
  end_time: string | null;
};

// Pydantic fixtures serialize datetimes as ISO text. The review route returns
// raw database timestamps in seconds. Treat unzoned fixture dates as UTC so
// the machine's time zone cannot change the spacing between sample segments.
function fixtureSeconds(value: string): number {
  const zoned = /(?:Z|[+-]\d{2}:\d{2})$/.test(value);
  const seconds = Date.parse(zoned ? value : value + "Z") / 1000;
  if (!Number.isFinite(seconds)) throw new Error("Invalid review fixture date");
  return seconds;
}

function recentReviews(): ReviewSegment[] {
  const rows = loadMockJson("reviews.json") as GeneratedReview[];
  if (!rows.length) return [];
  // Keep the newest alert two hours old, as in generate_reviews(). One
  // offset preserves elapsed times and keeps repeated requests consistent.
  const latest = Math.max(...rows.map((row) => fixtureSeconds(row.start_time)));
  const offset = Math.floor(Date.now() / 1000) - 2 * 3600 - latest;
  return rows.map(({ start_time, end_time, ...row }) => ({
    ...row,
    start_time: fixtureSeconds(start_time) + offset,
    ...(end_time === null
      ? {}
      : { end_time: fixtureSeconds(end_time) + offset }),
  }));
}

// 1x1 transparent PNG
export const PLACEHOLDER_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

export interface ApiMockOverrides {
  config?: DeepPartial<typeof BASE_CONFIG>;
  profile?: UserProfile;
  stats?: DeepPartial<typeof BASE_STATS>;
  reviews?: unknown[];
  events?: unknown[];
  exports?: unknown[];
  cases?: unknown[];
  faces?: Record<string, unknown>;
  configRaw?: string;
  configSchema?: Record<string, unknown>;
  hardware?: unknown[];
  hwaccel?: {
    recommended: string;
    available?: { key: string; presets: Record<string, string> }[];
  };
  users?: { username: string; role: string }[];
  notices?: unknown[];
  mutedChecks?: unknown[];
  /** camera name to the ffprobe entries returned for `paths=camera:<name>` */
  ffprobe?: Record<string, unknown[]>;
}

export const FFPROBE_OK = [
  {
    return_code: 0,
    stderr: "",
    stdout: {
      streams: [
        {
          codec_type: "video",
          codec_name: "h264",
          width: 1920,
          height: 1080,
          avg_frame_rate: "15/1",
        },
        { codec_type: "audio", codec_name: "aac" },
      ],
    },
  },
];

export class ApiMocker {
  private page: Page;

  constructor(page: Page) {
    this.page = page;
  }

  async install(overrides?: ApiMockOverrides) {
    const config = configFactory(overrides?.config);
    const profile = overrides?.profile ?? adminProfile();
    const stats = statsFactory(overrides?.stats);
    const adminOnly = (json: object) => (route: Route) =>
      profile.role === "admin"
        ? route.fulfill({ json })
        : route.fulfill({ status: 403 });
    const canView = (camera: string) =>
      profile.allowed_cameras === null ||
      profile.allowed_cameras.includes(camera);
    const reviews = structuredClone(
      overrides?.reviews ?? recentReviews(),
    ) as ReviewSegment[];
    const events =
      overrides?.events ?? (loadMockJson("events.json") as unknown[]);
    const exports =
      overrides?.exports ?? (loadMockJson("exports.json") as unknown[]);
    const cases = overrides?.cases ?? (loadMockJson("cases.json") as unknown[]);
    // Config endpoint
    await this.page.route("**/api/config", (route) => {
      if (route.request().method() === "GET") {
        return route.fulfill({ json: config });
      }
      return route.fulfill({ json: { success: true } });
    });

    // Profile endpoint (AuthProvider fetches /profile directly via axios,
    // which resolves to /api/profile due to axios.defaults.baseURL)
    await this.page.route("**/profile", (route) =>
      route.fulfill({ json: profile }),
    );

    // Stats endpoint
    await this.page.route("**/api/stats", (route) =>
      route.fulfill({ json: stats }),
    );

    await this.page.route(/\/api\/stats\/history(\?|$)/, adminOnly([stats]));
    await this.page.route("**/api/genai/models", adminOnly({}));
    await this.page.route(
      "**/api/config/raw_paths",
      adminOnly({ cameras: {}, go2rtc: { streams: {} } }),
    );
    await this.page.route(/\/api\/event_ids\?/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const ids = new Set(params.get("ids")?.split(","));
      const matches = events.filter((item) => {
        const event = item as { id: string; camera: string };
        return ids.has(event.id) && canView(event.camera);
      });
      return route.fulfill({ json: matches });
    });
    await this.page.route("**/api/review/event/*", (route) => {
      const id = decodeURIComponent(
        new URL(route.request().url()).pathname.split("/").pop()!,
      );
      const review = reviews.find(
        (row) => canView(row.camera) && row.data.detections.includes(id),
      );
      return review
        ? route.fulfill({ json: review })
        : route.fulfill({
            status: 404,
            json: { success: false, message: "Review item not found" },
          });
    });

    await this.page.route("**/api/recordings/storage", adminOnly({}));
    await this.page.route("**/api/audio_labels", adminOnly({ 0: "speech" }));
    await this.page.route(
      "**/api/ffmpeg/presets",
      adminOnly({
        hwaccel_args: ["preset-vaapi"],
        input_args: ["preset-rtsp-generic", "preset-rtsp-restream"],
        output_args: { record: ["preset-record-generic"], detect: [] },
      }),
    );

    // Calendar and rolling counts must reflect the same writes as the list.
    await this.page.route(/\/api\/review\/summary/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const calendar = new Intl.DateTimeFormat("sv-SE", {
        timeZone: params.get("timezone") || "UTC",
      });
      const cameras = params.get("cameras");
      const cutoff = Date.now() / 1000 - 24 * 3600;
      const counts = () => ({
        total_alert: 0,
        reviewed_alert: 0,
        total_detection: 0,
        reviewed_detection: 0,
      });
      const last24Hours = counts();
      const days: Record<string, ReturnType<typeof counts> & { day: string }> =
        {};
      for (const row of reviews) {
        if (
          cameras &&
          cameras !== "all" &&
          !cameras.split(",").includes(row.camera)
        )
          continue;
        if (!canView(row.camera)) continue;
        const day = calendar.format(row.start_time * 1000);
        const daily = (days[day] ??= { day, ...counts() });
        const buckets =
          row.start_time > cutoff ? [daily, last24Hours] : [daily];
        for (const bucket of buckets) {
          if (row.severity === "alert") {
            bucket.total_alert++;
            if (row.has_been_reviewed) bucket.reviewed_alert++;
          } else if (row.severity === "detection") {
            bucket.total_detection++;
            if (row.has_been_reviewed) bucket.reviewed_detection++;
          }
        }
      }
      return route.fulfill({ json: { ...days, last24Hours } });
    });
    await this.page.route(/\/api\/review(\?|$)/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const reviewed = params.get("reviewed");
      const severity = params.get("severity");
      const cameras = params.get("cameras");
      const rows = reviews.filter(
        (row) =>
          canView(row.camera) &&
          (!severity || row.severity === severity) &&
          (!cameras ||
            cameras === "all" ||
            cameras.split(",").includes(row.camera)) &&
          (reviewed === null || row.has_been_reviewed === (reviewed === "1")),
      );
      return route.fulfill({
        json: rows.slice(0, Number(params.get("limit") ?? rows.length)),
      });
    });

    // Export jobs. The Exports page polls this every 2s while any export
    // is in_progress; without a mock route it falls through to the preview
    // server which returns 500 and makes the page flap between loading and
    // rendered state, breaking tests that navigate to /export.
    await this.page.route("**/api/jobs/export", (route) =>
      route.fulfill({ json: [] }),
    );

    await this.page.route(/\/api\/genai\/roles(\?|$)/, (route) =>
      route.fulfill({ json: {} }),
    );
    await this.page.route(/\/api\/review\/activity\/motion(\?|$)/, (route) =>
      route.fulfill({ json: [] }),
    );

    // The default fixture has no recorded segments. A gap must span the
    // entire requested window, even if a synthetic review thumbnail exists.
    await this.page.route(
      /\/api\/[^/]+\/recordings\/coverage(\?|$)/,
      (route) => {
        const params = new URL(route.request().url()).searchParams;
        const timelines = params.get("timelines");
        return route.fulfill({
          json: {
            spans: [],
            codecs_compatible: true,
            streams: {},
            ...(["true", "1"].includes(timelines ?? "")
              ? { timelines: { auto: [], main: [], sub: [] } }
              : {}),
          },
        });
      },
    );
    await this.page.route(/\/api\/recordings\/unavailable(\?|$)/, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const now = Date.now() / 1000;
      const after = Number(params.get("after") ?? now - 3600);
      const before = Number(params.get("before") ?? now);
      return route.fulfill({
        json:
          before > after
            ? [{ start_time: Math.trunc(after), end_time: Math.trunc(before) }]
            : [],
      });
    });

    // Recordings summary
    await this.page.route("**/api/recordings/summary**", (route) =>
      route.fulfill({ json: {} }),
    );

    // Previews (needed for review page event cards)
    await this.page.route("**/api/preview/**", (route) =>
      route.fulfill({ json: [] }),
    );

    // Sub-labels and attributes (for explore filters).
    // Use trailing ** so query-string variants (e.g. ?split_joined=1) match.
    await this.page.route("**/api/sub_labels**", (route) =>
      route.fulfill({ json: [] }),
    );
    await this.page.route("**/api/labels**", (route) =>
      route.fulfill({ json: ["person", "car"] }),
    );
    await this.page.route("**/api/*/attributes", (route) =>
      route.fulfill({ json: [] }),
    );
    await this.page.route("**/api/recognized_license_plates", (route) =>
      route.fulfill({ json: [] }),
    );

    // Events / search
    await this.page.route("**/api/events**", (route) =>
      route.fulfill({ json: events }),
    );

    // Exports
    await this.page.route("**/api/export**", (route) =>
      route.fulfill({ json: exports }),
    );

    // Cases
    await this.page.route("**/api/cases", (route) =>
      route.fulfill({ json: cases }),
    );

    // Faces
    await this.page.route("**/api/faces", (route) =>
      route.fulfill({ json: overrides?.faces ?? {} }),
    );

    // Logs
    await this.page.route("**/api/logs/**", (route) =>
      route.fulfill({
        contentType: "text/plain",
        body: "[2026-04-06 10:00:00] INFO: Frigate started\n[2026-04-06 10:00:01] INFO: Cameras loaded\n",
      }),
    );

    // Config raw
    await this.page.route("**/api/config/raw", (route) =>
      route.fulfill({
        contentType: "text/plain",
        body:
          overrides?.configRaw ??
          "mqtt:\n  host: mqtt\ncameras:\n  front_door:\n    enabled: true\n",
      }),
    );

    // Config schema
    await this.page.route("**/api/config/schema.json", (route) =>
      route.fulfill({
        json: overrides?.configSchema ?? { type: "object", properties: {} },
      }),
    );

    // Config set (mutation)
    await this.page.route("**/api/config/set", (route) =>
      route.fulfill({ json: { success: true, require_restart: false } }),
    );

    // Detection hardware discovery
    await this.page.route("**/api/hardware/probe**", (route) =>
      route.fulfill({ json: overrides?.hardware ?? DETECTION_HARDWARE }),
    );

    // Hwaccel preset recommendation
    await this.page.route("**/api/hardware/hwaccel**", (route) =>
      route.fulfill({
        json: {
          recommended: "",
          available: [],
          ...(overrides?.hwaccel ?? {}),
        },
      }),
    );

    // ffprobe. The Health tab's stream checks probe `camera:<name>`; the
    // wizard probes raw URLs. Both get a healthy h264 + aac answer by default.
    await this.page.route("**/api/ffprobe**", (route) => {
      const url = new URL(route.request().url());
      const paths = url.searchParams.get("paths") ?? "";
      const camera = paths.startsWith("camera:") ? paths.slice(7) : undefined;
      const entries = (camera && overrides?.ffprobe?.[camera]) || FFPROBE_OK;
      return route.fulfill({ json: entries });
    });

    // Notices
    await this.page.route("**/api/notices", (route) =>
      route.fulfill({ json: overrides?.notices ?? [] }),
    );
    await this.page.route("**/api/notices/muted_checks", (route) =>
      route.fulfill({ json: overrides?.mutedChecks ?? [] }),
    );

    // Users. GET lists them; POST/PUT (create, password) just succeed, so
    // tests assert on the intercepted request body instead of a response.
    await this.page.route("**/api/users**", (route) =>
      route.request().method() === "GET"
        ? route.fulfill({
            json: overrides?.users ?? [{ username: "admin", role: "admin" }],
          })
        : route.fulfill({ json: { message: "ok" } }),
    );

    // Go2RTC streams
    await this.page.route("**/api/go2rtc/streams**", (route) =>
      route.fulfill({ json: {} }),
    );

    // Profiles
    await this.page.route("**/api/profiles**", (route) =>
      route.fulfill({
        json: { profiles: [], active_profile: null, last_activated: {} },
      }),
    );

    // Motion search
    await this.page.route("**/api/motion_search**", (route) =>
      route.fulfill({ json: { job_id: "test-job" } }),
    );

    // Region grid
    await this.page.route("**/api/*/region_grid", (route) =>
      route.fulfill({ json: {} }),
    );

    // Debug replay
    await this.page.route("**/api/debug_replay/**", (route) =>
      route.fulfill({ json: {} }),
    );

    // Generic mutation catch-all for remaining endpoints.
    // Uses route.fallback() to defer to more specific routes registered above.
    // Playwright matches routes in reverse registration order (last wins),
    // so this catch-all must use fallback() to let specific routes take precedence.
    await this.page.route("**/api/**", (route) => {
      const method = route.request().method();
      if (
        method === "POST" ||
        method === "PUT" ||
        method === "PATCH" ||
        method === "DELETE"
      ) {
        return route.fulfill({ json: { success: true } });
      }
      // Fall through to more specific routes for GET requests
      return route.fallback();
    });
    // Playwright tries the last registration first. Keep this above the
    // generic acknowledgement in priority, and preserve per-test overrides.
    await this.page.route("**/api/reviews/viewed", (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      // ReviewModifyMultipleBody defaults to marking items reviewed.
      // Both the live and recording cards send only the list of IDs.
      const { ids, reviewed = true } = route.request().postDataJSON() ?? {};
      if (
        !Array.isArray(ids) ||
        ids.length === 0 ||
        ids.some((id) => typeof id !== "string" || !id.length) ||
        typeof reviewed !== "boolean"
      ) {
        return route.fulfill({ status: 422, json: { success: false } });
      }
      const submitted = new Set(ids);
      if (
        reviews.some((row) => submitted.has(row.id) && !canView(row.camera))
      ) {
        return route.fulfill({ status: 403, json: { success: false } });
      }
      for (const row of reviews) {
        if (submitted.delete(row.id)) row.has_been_reviewed = reviewed;
      }
      return route.fulfill({
        json: { success: true, confirmed: submitted.size === 0 },
      });
    });
  }
}

export class MediaMocker {
  private page: Page;

  constructor(page: Page) {
    this.page = page;
  }

  async install() {
    // Synthetic 320x180 clip with a moving square, eight frames at 4 fps.
    await this.page.route(
      /\/api\/review\/[^/]+\/preview\?format=mp4$/,
      (route) =>
        route.fulfill({
          contentType: "video/mp4",
          path: resolve(MOCK_DATA_DIR, "alert.mp4"),
        }),
    );

    // CameraImage uses WebP even when JPEG snapshots are available.
    await this.page.route("**/api/*/latest.webp**", (route) =>
      route.fulfill({ contentType: "image/webp", body: CAMERA_WEBP }),
    );

    await this.page.route("**/api/*/latest.jpg**", (route) =>
      route.fulfill({
        contentType: "image/png",
        body: PLACEHOLDER_PNG,
      }),
    );

    // Clips and thumbnails
    await this.page.route("**/clips/**", (route) =>
      route.fulfill({
        contentType: "image/png",
        body: PLACEHOLDER_PNG,
      }),
    );

    // Event thumbnails. The explore grid and detail dialog request .webp,
    // everything else requests .jpg.
    await this.page.route("**/api/events/*/thumbnail.{jpg,webp}**", (route) =>
      route.fulfill({
        contentType: "image/png",
        body: PLACEHOLDER_PNG,
      }),
    );

    // Event snapshots
    await this.page.route("**/api/events/*/snapshot.jpg**", (route) =>
      route.fulfill({
        contentType: "image/png",
        body: PLACEHOLDER_PNG,
      }),
    );

    // VOD / recordings
    await this.page.route("**/vod/**", (route) =>
      route.fulfill({
        contentType: "application/vnd.apple.mpegurl",
        body: "#EXTM3U\n#EXT-X-ENDLIST\n",
      }),
    );

    // Live streams
    await this.page.route("**/live/**", (route) =>
      route.fulfill({
        contentType: "application/vnd.apple.mpegurl",
        body: "#EXTM3U\n#EXT-X-ENDLIST\n",
      }),
    );
  }
}
