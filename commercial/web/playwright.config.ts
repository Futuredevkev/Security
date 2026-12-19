import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 45000,
  projects: [
    {
      name: "desktop",
      use: { viewport: { width: 1366, height: 768 }, colorScheme: "light" },
    },
    {
      name: "tablet",
      use: { viewport: { width: 820, height: 1024 } },
    },
    {
      name: "mobile",
      use: {
        viewport: { width: 375, height: 812 },
        isMobile: true,
        hasTouch: true,
        colorScheme: "dark",
      },
    },
  ],
  use: { locale: "en-US" },
});
