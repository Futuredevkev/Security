import type { FrigateApp } from "../fixtures/frigate-test";

export async function openRecordingView(frigateApp: FrigateApp) {
  // The recording view seeds the multi-camera range around the playback
  // position, so the deep link has to land close to the live edge for the
  // seeded end to run past the end of the timeline.
  const playbackTime = Math.floor(Date.now() / 1000) - 300;

  // The recording view pulls these while the timeline renders; the preview
  // server 500s on them, which the error collector would flag.
  await frigateApp.page.route("**/api/*/recordings**", (route) =>
    route.fulfill({ json: [] }),
  );
  await frigateApp.page.route("**/api/recordings/unavailable**", (route) =>
    route.fulfill({ json: [] }),
  );
  // registered after the broad recordings route so it wins the match;
  // coverage is an object, and the array above crashes the player
  await frigateApp.page.route("**/api/*/recordings/coverage**", (route) =>
    route.fulfill({
      json: {
        spans: [
          {
            start_time: playbackTime - 3600,
            end_time: playbackTime + 600,
            streams: ["main"],
          },
        ],
        codecs_compatible: true,
        streams: {
          main: {
            video_codec: "h264",
            audio_rate: null,
            audio_codec: null,
            has_audio: false,
            bitrate: 2_000_000,
          },
        },
      },
    }),
  );

  await frigateApp.goto(`/review?timestamp=front_door_${playbackTime}`);
}
