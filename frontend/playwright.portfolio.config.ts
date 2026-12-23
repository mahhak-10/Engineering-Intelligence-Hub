import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:3215";
const password = "eih-local-browser-fixture-invitation-only";

export default defineConfig({
  testDir: "./tests/portfolio",
  workers: 1,
  reporter: "list",
  timeout: 45_000,
  use: {
    ...devices["Desktop Chrome"],
    baseURL,
    channel: process.env.EIH_BROWSER_CHANNEL,
    httpCredentials: { username: "visitor", password, origin: baseURL },
  },
  webServer: {
    command: "npm run dev -- --webpack --hostname 127.0.0.1 --port 3215",
    port: 3215,
    timeout: 60_000,
    env: { EIH_DEMO_MODE: "1", DEMO_VISITOR_PASSWORD: password },
  },
});
