import { defineConfig } from "@playwright/test";

/** End-to-end tests against the real backend + built UI, using SYNTHETIC fixtures and the
 *  MOCK provider/transcriber. Run `npm run build` first; `npm run e2e` does both. */
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  fullyParallel: false,
  timeout: 90_000,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:8799",
    viewport: { width: 1400, height: 900 },
    trace: "off",
    permissions: ["microphone"],
    launchOptions: { args: ["--autoplay-policy=no-user-gesture-required", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
  },
  webServer: { command: "node e2e/serve.mjs", url: "http://127.0.0.1:8799/api/session", reuseExistingServer: false, timeout: 60_000 },
});
