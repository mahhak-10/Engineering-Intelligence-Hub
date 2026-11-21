import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";

// In managed Windows environments LOCALAPPDATA may be redirected to a sandbox
// folder while Chromium was installed in the normal per-user cache.
const userBrowserCache = join(homedir(), "AppData", "Local", "ms-playwright");
if (!process.env.PLAYWRIGHT_BROWSERS_PATH && existsSync(userBrowserCache)) {
  process.env.PLAYWRIGHT_BROWSERS_PATH = userBrowserCache;
}

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  reporter: "list",
  timeout: 30_000,
  expect: { timeout: 5_000 },
  use: {
    baseURL: "http://127.0.0.1:3200",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    ...devices["Desktop Chrome"],
  },
  webServer: {
    command: "npm run dev -- --webpack --hostname 127.0.0.1 --port 3200",
    url: "http://127.0.0.1:3200",
    // A stale local server can mask a port conflict and make this suite hang
    // against the wrong build. Fail explicitly; never terminate other processes.
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
    env: {
      ...process.env,
      NEXT_PUBLIC_API_URL: "http://localhost:8000",
    },
  },
});
