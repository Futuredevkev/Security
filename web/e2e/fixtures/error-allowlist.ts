/**
 * Global allowlist of regex patterns that the error collector ignores.
 *
 * Each entry MUST include a comment explaining what it silences and why.
 * The allowlist is filtered at collection time, so failure messages list
 * only unfiltered errors.
 *
 * Per-spec additions go through the `expectedErrors` test fixture parameter
 * (see error-collector.ts), not by editing this file. That keeps allowlist
 * drift visible per-PR rather than buried in shared infrastructure.
 */

export const GLOBAL_ALLOWLIST: RegExp[] = [
  // -------------------------------------------------------------------------
  // Canceled lazy-loaded chunk aborts during navigation.
  //
  // When a test navigates away from a page while the browser is still
  // fetching lazily-split JS/CSS asset chunks, the in-flight fetch is
  // cancelled (net::ERR_ABORTED). This is normal browser behaviour on
  // navigation and does not indicate a real error; the assets load fine
  // on a stable connection.
  // -------------------------------------------------------------------------
  /failed: net::ERR_ABORTED.*\/assets\//,

  // -------------------------------------------------------------------------
  // Canceled static i18n locale bundle aborts during navigation/redirect.
  //
  // i18next-http-backend eagerly fetches all 28 /locales/<lng>/*.json files
  // at app bootstrap. Fast redirects (such as unauthenticated -> /login) or
  // rapid route transitions cancel in-flight locale JSON fetches with
  // net::ERR_ABORTED while 4xx/5xx failures remain strictly reported.
  // -------------------------------------------------------------------------
  /failed: net::ERR_ABORTED.*\/locales\//,
];
