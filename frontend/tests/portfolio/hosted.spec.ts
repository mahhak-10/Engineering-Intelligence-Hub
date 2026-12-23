import { readFile } from "node:fs/promises";
import { devices, expect, test } from "@playwright/test";

const source = {
  id: "demo/retention.md",
  path: "demo/retention.md",
  heading: null,
  start_line: null,
  end_line: null,
  page_number: null,
  score: 0.8,
  snippet: "Beacon retains synthetic delivery receipts for seven days.",
};

function answerStream(answer: string, abstains = false) {
  const metadata = {
    sources: [source],
    citations: abstains ? [] : [1],
    insufficient_evidence: abstains,
    context_truncated: false,
    latency_ms: 1,
    conversation_id: "fixture",
    config: { mode: "vector", model: "fixture", top_k: 2 },
  };
  return `event: token\ndata: ${JSON.stringify({ token: answer })}\n\nevent: final\ndata: ${JSON.stringify(metadata)}\n\n`;
}

test("desktop restores dashboard, source previews and memory-only chat", async ({ page }) => {
  await page.route("**/api/demo/chat", route => route.fulfill({
    contentType: "text/event-stream",
    body: answerStream("**Seven days** [1]. [External link](https://example.invalid)"),
  }));
  await page.goto("/demo/dashboard");
  await expect(page.getByRole("heading", { name: "Knowledge overview" })).toBeVisible();
  await expect(page.getByText("87.88%", { exact: true })).toBeVisible();
  await expect(page.getByText("77.27%", { exact: true })).toBeVisible();
  const navigation = page.getByRole("navigation", { name: "Primary navigation", exact: true });
  await navigation.getByRole("link", { name: "AI Chat", exact: true }).click();
  await page.getByRole("button", { name: "Receipt retention" }).click();
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.locator("strong").getByText("Seven days", { exact: true })).toBeVisible();
  await expect(page.getByText("External link", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "External link" })).toHaveCount(0);
  await page.getByRole("button", { name: "[1]", exact: true }).click();
  await expect(page.getByText(source.snippet, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Export research answer" }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download Markdown" }).click();
  const file = await (await download).path();
  expect(await readFile(file, "utf8")).toContain("    **Seven days** [1]. [External link]");

  await navigation.getByRole("link", { name: "Document Library" }).click();
  await expect(page.getByRole("heading", { name: "Document Library" })).toBeVisible();
  const previews = [
    ["retries.md", "Each retry uses the same delivery identifier"],
    ["maintenance.md", "queued deliveries resume after the pause is lifted"],
    ["retention.md", "The nightly retention job discards expired receipts."],
  ];
  for (const [filename, text] of previews) {
    await page.getByLabel(`Preview ${filename}`).click();
    await expect(page.getByText(text, { exact: false })).toBeVisible();
  }
  await expect(page.getByRole("button", { name: /upload|delete/i })).toHaveCount(0);
  await navigation.getByRole("link", { name: "AI Chat", exact: true }).click();
  await expect(page.getByText("Seven days", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("welcome-panel")).toBeVisible();
  await expect(page.getByText("Seven days", { exact: true })).toHaveCount(0);
});

test("mobile drawer, quota feedback, abstention and cancellation", async ({ page }) => {
  await page.setViewportSize(devices["iPhone 13"].viewport);
  let calls = 0;
  let releaseCancelled: (() => void) | undefined;
  await page.route("**/api/demo/chat", async route => {
    calls++;
    if (calls === 1) {
      await route.fulfill({ status: 429, headers: { "X-EIH-Demo-Limit": "quota" } });
    } else if (calls === 2) {
      await route.fulfill({ contentType: "text/event-stream", body: answerStream("Insufficient evidence.", true) });
    } else {
      await new Promise<void>(resolve => { releaseCancelled = resolve; });
      await route.abort().catch(() => {});
    }
  });
  await page.goto("/demo/dashboard");
  for (const [name, path] of [["Document Library", "/demo/library"], ["AI Chat", "/demo"]]) {
    await page.getByRole("button", { name: "Open navigation" }).click();
    const drawer = page.getByRole("dialog", { name: "Navigation" });
    await drawer.getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(url => url.pathname === path, { timeout: 15_000 });
    await expect(drawer).toHaveCount(0);
  }
  await expect(page.getByTestId("welcome-panel")).toBeVisible();
  await page.getByRole("button", { name: "Worker retries" }).click();
  const ask = page.getByRole("button", { name: "Ask", exact: true });
  const alert = page.getByRole("main").getByRole("alert");
  await ask.click();
  await expect(alert).toContainText("resets at midnight UTC");
  await expect(page.getByRole("textbox", { name: "Your question" })).not.toBeEmpty();
  await ask.click();
  await expect(page.getByText("The approved Beacon documents do not contain enough evidence to answer this question.", { exact: true })).toHaveCount(1);
  await expect(page.getByText("Insufficient evidence.", { exact: true })).toHaveCount(0);
  await page.getByRole("textbox", { name: "Your question" }).fill("Cancel this question");
  await ask.click();
  await expect.poll(() => calls).toBe(3);
  try {
    await page.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(alert).toHaveText("Response cancelled.");
  } finally {
    releaseCancelled?.();
  }
  expect(await page.locator("body").evaluate(body => body.scrollWidth)).toBeLessThanOrEqual(390);
});
