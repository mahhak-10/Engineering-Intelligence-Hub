import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000096";
const secondConversationId = "00000000-0000-0000-0000-000000000097";

type ExportSource = {
  id: string;
  path: string;
  repo?: unknown;
  type?: unknown;
  symbol?: unknown;
  heading: string | null;
  start_line: number | null;
  end_line: number | null;
  page_number: number | null;
  score: number;
  snippet: string;
};

const sourceA: ExportSource = {
  id: "source-a",
  path: "src/retry.ts",
  repo: "axios",
  type: "code",
  symbol: "RetryPolicy.apply",
  heading: "Retry > Apply",
  start_line: 10,
  end_line: 24,
  page_number: null,
  score: 0.91,
  snippet: "Saved evidence A.",
};

const sourceC: ExportSource = {
  id: "source-c",
  path: "docs/retries.md",
  repo: "axios-docs",
  type: "doc",
  symbol: null,
  heading: "Retry policy",
  start_line: null,
  end_line: null,
  page_number: 3,
  score: 0.82,
  snippet: "Saved evidence C.",
};

const sourceD: ExportSource = {
  id: "source-d",
  path: "docs/background.md",
  repo: "axios-docs",
  type: "doc",
  symbol: null,
  heading: "Background",
  start_line: 4,
  end_line: 8,
  page_number: null,
  score: 0.77,
  snippet: "Additional retrieved evidence.",
};

const rawAnswer = [
  "# Retry behavior",
  "",
  "The policy uses `retry_count` and $n$ [1].",
  "",
  "## Steps",
  "",
  "1. Inspect the response.",
  "2. Apply the delay.",
  "",
  "- Preserve headers.",
  "- Stop after the limit.",
  "",
  "| Attempt | Delay |",
  "| --- | ---: |",
  "| 1 | 100ms |",
  "",
  "```python",
  "def retry(request):",
  "    return request()",
  "```",
  "",
  "Display math: $$R(n)=2^n$$.",
].join("\n");

const malformedFenceAnswer = "# Unclosed\n\n```typescript\nconst retry = true;\n\nClaim [1].";

function finalPayload(answer = rawAnswer, sources: ExportSource[] = [sourceA, sourceC, sourceD], citations = [1]) {
  return {
    answer,
    citations,
    insufficient_evidence: false,
    sources,
    latency_ms: 8,
    context_truncated: false,
    conversation_id: conversationId,
    config: { mode: "hybrid", top_k: 5, model: "mock-export", filters: { repo: "axios", doc_type: "code" } },
  };
}

async function mockApi(page: Page, historyMessages: unknown[] = [], stream = finalPayload()) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: historyMessages.length ? [
        { id: conversationId, title: "Export history", preview: "Saved export question", updated_at: "2026-11-27T00:00:00Z" },
        { id: secondConversationId, title: "Second history", preview: "Other question", updated_at: "2026-11-26T00:00:00Z" },
      ] : [] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: conversationId, messages: historyMessages } });
      return;
    }
    if (url.pathname === `/conversations/${secondConversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: secondConversationId, messages: [
        { role: "user", content: "Question from the other conversation." },
        { role: "assistant", content: "Other answer [1].", citations: { indices: [1], sources: [sourceD], retrieval_mode: "keyword", insufficient_evidence: false, filters: {} } },
      ] } });
      return;
    }
    if (url.pathname === "/chat/stream" && route.request().method() === "POST") {
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: `event: token\ndata: ${JSON.stringify({ token: stream.answer })}\n\nevent: final\ndata: ${JSON.stringify(stream)}\n\n`,
      });
      return;
    }
    if (url.pathname.startsWith("/sources/") && route.request().method() === "GET") {
      const id = decodeURIComponent(url.pathname.slice("/sources/".length));
      await route.fulfill({ json: {
        id, path: "current/expanded.ts", repo: "current-repo", type: "code", heading: "Current expansion",
        page_number: null, symbol: "Current.expanded", start_line: 1, end_line: 2,
        text: "CURRENT EXPANDED CHUNK MUST NOT BE EXPORTED",
      } });
      return;
    }
    if (/^\/(documents|search)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected request in export test." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected external request blocked by export test." } });
  });
}

async function submitQuestion(page: Page, question = "How does retry work?", expectedAnswer = "Retry behavior") {
  await page.getByRole("textbox", { name: "Your question" }).fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.locator("article").filter({ hasText: expectedAnswer })).toBeVisible();
}

async function openExportMenu(page: Page, answerText: string) {
  const answer = page.locator("article").filter({ hasText: answerText });
  const exportButton = answer.getByRole("button", { name: "Export research answer" });
  await expect(exportButton).toHaveCount(1);
  await exportButton.click();
  return answer;
}

async function readDownload(download: import("@playwright/test").Download) {
  const path = await download.path();
  if (!path) throw new Error("Download path was unavailable.");
  return readFile(path, "utf8");
}

test("downloads the selected completed answer as Markdown without rewriting raw Markdown", async ({ page }) => {
  await mockApi(page, [], finalPayload());
  await page.goto("/");
  await submitQuestion(page);
  const answer = await openExportMenu(page, "Retry behavior");
  const downloadPromise = page.waitForEvent("download");
  await answer.getByRole("button", { name: "Download Markdown" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^eih-research-answer-\d{4}-\d{2}-\d{2}\.md$/);
  const contents = await readDownload(download);
  expect(contents).toContain("# Engineering Research Answer");
  expect(contents).toContain("## Question\n\nHow does retry work?");
  expect(contents).toContain(`## Answer\n\n${rawAnswer}`);
  expect(contents).toContain("| Attempt | Delay |");
  expect(contents).toContain("```python");
  expect(contents).toContain("$$R(n)=2^n$$");
  expect(contents).toContain("Source [1]");
  expect(contents).not.toContain("CURRENT EXPANDED CHUNK MUST NOT BE EXPORTED");
});

test("downloads lossless plain text and copies the same selected-answer payload", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  await mockApi(page, [], finalPayload());
  await page.goto("/");
  await submitQuestion(page);
  const answer = await openExportMenu(page, "Retry behavior");
  const downloadPromise = page.waitForEvent("download");
  await answer.getByRole("button", { name: "Download plain text" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.txt$/);
  const contents = await readDownload(download);
  expect(contents).toContain("ENGINEERING RESEARCH ANSWER");
  expect(contents).toContain(rawAnswer);
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await expect(answer.getByRole("status")).toContainText("Copied");
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText().then((text) => text.replace(/\r\n/g, "\n")))).toContain(rawAnswer);
});

test("scopes export to the selected answer and never uses composer or another conversation text", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  const history = [
    { role: "user", content: "First saved question." },
    { role: "assistant", content: "First saved answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false, filters: {} } },
    { role: "user", content: "Second saved question." },
    { role: "assistant", content: "Second saved answer.", citations: { indices: [], sources: [], retrieval_mode: "keyword", insufficient_evidence: false, filters: {} } },
  ];
  await mockApi(page, history);
  await page.goto(`/?conversation=${conversationId}`);
  const composer = page.getByRole("textbox", { name: "Your question" });
  await composer.fill("Unrelated current composer text.");
  const answer = await openExportMenu(page, "First saved answer");
  await expect(answer.getByText("Original question unavailable")).toHaveCount(0);
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await expect(answer.getByRole("status")).toContainText("Copied");
  await page.locator('button[title="Second history"]').click();
  const other = page.locator("article").filter({ hasText: "Other answer" });
  await other.getByRole("button", { name: "Export research answer" }).click();
  await expect(other).toContainText("Question from the other conversation.");
});

test("keeps historical duplicate and missing message ids locally unique", async ({ page }) => {
  await mockApi(page, [
    { id: "duplicate-message", role: "user", content: "First distinct question." },
    { id: "duplicate-message", role: "assistant", content: "Same historical answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false, filters: {} } },
    { role: "user", content: "Second distinct question." },
    { id: "duplicate-message", role: "assistant", content: "Same historical answer.", citations: { indices: [], sources: [], retrieval_mode: "keyword", insufficient_evidence: false, filters: {} } },
  ]);
  await page.goto(`/?conversation=${conversationId}`);
  const exports = page.locator("[data-answer-export]");
  await expect(exports).toHaveCount(2);
  const ids = await exports.evaluateAll((items) => items.map((item) => item.getAttribute("data-answer-export")));
  expect(new Set(ids).size).toBe(2);
  const first = page.locator("article").filter({ hasText: "Same historical answer" }).nth(0);
  const second = page.locator("article").filter({ hasText: "Same historical answer" }).nth(1);
  await first.getByRole("button", { name: "Export research answer" }).click();
  await expect(first).toContainText("First distinct question.");
  await first.getByRole("button", { name: "Export research answer" }).press("Escape");
  await second.scrollIntoViewIfNeeded();
  await expect(second.getByRole("button", { name: "Export research answer" })).toHaveCount(1);
  await second.getByRole("button", { name: "Export research answer" }).click();
  await expect(second).toContainText("Second distinct question.");
});

test("labels ambiguous and missing historical question associations instead of guessing", async ({ page }) => {
  await mockApi(page, [
    { role: "assistant", content: "Orphan assistant answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false } },
    { role: "assistant", content: "Consecutive assistant answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false } },
    { role: "user", content: "Only one user question." },
    { role: "user", content: "Consecutive user question." },
    { role: "assistant", content: malformedFenceAnswer, citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false } },
  ]);
  await page.goto(`/?conversation=${conversationId}`);
  const orphan = page.locator("article").filter({ hasText: "Orphan assistant answer" });
  await orphan.getByRole("button", { name: "Export research answer" }).click();
  await expect(orphan).toContainText("Original question unavailable");
});

test("exposes export only for completed answers and discloses source-free evidence limitations", async ({ page }) => {
  await mockApi(page, [
    { role: "user", content: "Completed question." },
    { role: "assistant", content: "Completed answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false, filters: {} } },
    { role: "assistant", content: "Insufficient answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: true, filters: {} } },
  ]);
  await page.goto(`/?conversation=${conversationId}`);
  await expect(page.locator("article").filter({ hasText: "Completed answer" }).getByRole("button", { name: "Export research answer" })).toBeVisible();
  await expect(page.locator("article").filter({ hasText: "Insufficient answer" }).getByRole("button", { name: "Export research answer" })).toBeVisible();
});

test("preserves original citation identity and separates cited from additional retrieved sources", async ({ page }) => {
  const malformed = { malformed: true };
  await mockApi(page, [], { ...finalPayload("Claims [1], missing [2], and claim [3].", [sourceA, malformed as unknown as ExportSource, sourceC, sourceD], [1, 2, 3]) });
  await page.goto("/");
  await submitQuestion(page, "Which retry sources apply?", "Claims [1]");
  const answer = await openExportMenu(page, "Claims [1]");
  const markdownDownload = page.waitForEvent("download");
  await answer.getByRole("button", { name: "Download Markdown" }).click();
  const markdown = await readDownload(await markdownDownload);
  expect(markdown).toContain("Source [1]");
  expect(markdown).toContain("Source [3]");
  expect(markdown).not.toContain("Source [2]");
  expect(markdown).not.toContain("Source [4]");
  await answer.getByRole("checkbox", { name: "Include additional retrieved sources" }).check();
  await expect(answer).toContainText("Source [4]");
});

test("does not expose export for unfinished or interrupted answers", async ({ page }) => {
  await mockApi(page, [], finalPayload());
  await page.route("**/chat/stream", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: `event: token\ndata: ${JSON.stringify({ token: "Partial only" })}\n\n`,
    });
  });

  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("What is unfinished?");
  await page.getByRole("button", { name: "Ask" }).click();

  const partialAnswer = page.locator("article").filter({ hasText: "Partial only" });
  await expect(partialAnswer).toBeVisible();
  await expect(partialAnswer.getByRole("button", { name: "Export research answer" })).toHaveCount(0);
});

test("keeps historical saved references and scope unchanged after chunk expansion", async ({ page }) => {
  await mockApi(page, [
    { role: "user", content: "Historical source question." },
    { role: "assistant", content: "Historical answer [1].", citations: { indices: [1], sources: [sourceA], retrieval_mode: "hybrid", insufficient_evidence: false, filters: { repo: "axios" } } },
  ]);
  await page.goto(`/?conversation=${conversationId}`);
  const answer = page.locator("article").filter({ hasText: "Historical answer" });
  await answer.getByRole("button", { name: /\[1\]/ }).click();
  await expect(answer).toContainText("CURRENT EXPANDED CHUNK MUST NOT BE EXPORTED");
  await answer.getByRole("button", { name: "Export research answer" }).click();
  await expect(answer).toContainText("Repository: axios");
  await expect(answer).not.toContainText("current-repo");
  await expect(answer).not.toContainText("All sources");
});

test("preserves actual context and evidence status across all retrieval modes and legacy metadata", async ({ page }) => {
  const modes = ["vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined"];
  for (const mode of modes) {
    await mockApi(page, [
      { role: "user", content: `${mode} question.` },
      { role: "assistant", content: `${mode} answer.`, citations: { indices: [], sources: [], retrieval_mode: mode, insufficient_evidence: false, filters: {} } },
    ]);
    await page.goto(`/?conversation=${conversationId}`);
    const answer = page.locator("article").filter({ hasText: `${mode} answer.` });
    await answer.getByRole("button", { name: "Export research answer" }).click();
    await expect(answer).toContainText(`Retrieval mode: ${mode}`);
    await page.getByRole("button", { name: "New chat" }).click();
  }
});

test("keeps research context and evidence limitations when optional source sections are disabled", async ({ page }) => {
  await mockApi(page, [], { ...finalPayload("Insufficient claim.", [], []), insufficient_evidence: true });
  await page.goto("/");
  await submitQuestion(page, "A scoped no-hit question.", "Insufficient claim");
  const answer = await openExportMenu(page, "Insufficient claim");
  await answer.getByRole("checkbox", { name: "Include research context" }).uncheck();
  await answer.getByRole("checkbox", { name: "Include cited source references" }).uncheck();
  await expect(answer).toContainText("Insufficient evidence");
  await expect(answer).not.toContainText("Cited sources");
  await expect(answer).not.toContainText("Additional retrieved sources");
});

test("uses deterministic deferred clipboard handling for repeated and switched-message exports", async ({ page }) => {
  await page.addInitScript(() => {
    type Operation = { resolve: () => void; reject: () => void };
    const operations: Operation[] = [];
    Object.defineProperty(window, "__answerExportClipboard", { configurable: true, value: operations });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: () => new Promise<void>((resolve, reject) => operations.push({ resolve, reject })) },
    });
  });
  await mockApi(page, [], finalPayload());
  await page.goto("/");
  await submitQuestion(page);
  const answer = await openExportMenu(page, "Retry behavior");
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportClipboard: unknown[] }).__answerExportClipboard.length)).toBe(2);
  await page.evaluate(() => {
    const operations = (window as unknown as { __answerExportClipboard: Array<{ resolve: () => void; reject: () => void }> }).__answerExportClipboard;
    operations[1].resolve();
    operations[0].reject();
  });
  await expect(answer.getByRole("status")).toContainText("Copied");
});

test("newer clipboard failure cannot be overwritten by an older success", async ({ page }) => {
  await page.addInitScript(() => {
    type Operation = { resolve: () => void; reject: () => void };
    const operations: Operation[] = [];
    Object.defineProperty(window, "__answerExportClipboard", { configurable: true, value: operations });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: () => new Promise<void>((resolve, reject) => operations.push({ resolve, reject })) },
    });
  });
  await mockApi(page, [], finalPayload());
  await page.goto("/");
  await submitQuestion(page);
  const answer = await openExportMenu(page, "Retry behavior");
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportClipboard: unknown[] }).__answerExportClipboard.length)).toBe(2);
  await page.evaluate(() => {
    const operations = (window as unknown as { __answerExportClipboard: Array<{ resolve: () => void; reject: () => void }> }).__answerExportClipboard;
    operations[1].reject();
    operations[0].resolve();
  });
  await expect(answer.getByRole("alert")).toContainText("Could not copy");
  await expect(answer.getByRole("status")).toHaveCount(0);
});

test("discards pending clipboard feedback when switching conversations", async ({ page }) => {
  await page.addInitScript(() => {
    type Operation = { resolve: () => void; reject: () => void };
    const operations: Operation[] = [];
    Object.defineProperty(window, "__answerExportClipboard", { configurable: true, value: operations });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: () => new Promise<void>((resolve, reject) => operations.push({ resolve, reject })) },
    });
  });
  await mockApi(page, [
    { role: "user", content: "Saved question." },
    { role: "assistant", content: "Saved answer.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false, filters: {} } },
  ]);
  await page.goto(`/?conversation=${conversationId}`);
  const answer = await openExportMenu(page, "Saved answer");
  await answer.getByRole("button", { name: "Copy complete answer" }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportClipboard: unknown[] }).__answerExportClipboard.length)).toBe(1);
  await page.locator('button[title="Second history"]').click();
  const other = page.locator("article").filter({ hasText: "Other answer" });
  await expect(other).toBeVisible();
  await page.evaluate(() => {
    const operation = (window as unknown as { __answerExportClipboard: Array<{ resolve: () => void }> }).__answerExportClipboard[0];
    operation.resolve();
  });
  await expect(other.getByRole("status")).toHaveCount(0);
  await expect(page.getByText("Copied")).toHaveCount(0);
});

test("cleans up download object URLs after success and initiation failure", async ({ page }) => {
  await page.addInitScript(() => {
    const state = { created: 0, revoked: [] as string[], removed: 0, callbacks: [] as Array<() => void>, throwOnClick: false };
    Object.defineProperty(window, "__answerExportDownload", { configurable: true, value: state });
    const originalCreateObjectURL = URL.createObjectURL.bind(URL);
    const originalRevokeObjectURL = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = (value: Blob | MediaSource) => { state.created += 1; return originalCreateObjectURL(value); };
    URL.revokeObjectURL = (url: string) => { state.revoked.push(url); originalRevokeObjectURL(url); };
    const originalRemove = HTMLAnchorElement.prototype.remove;
    HTMLAnchorElement.prototype.remove = function () { state.removed += 1; originalRemove.call(this); };
    const originalClick = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () {
      if (state.throwOnClick) throw new Error("synthetic download initiation failure");
      originalClick.call(this);
    };
    const originalSetTimeout = window.setTimeout;
    window.setTimeout = ((handler: TimerHandler, timeout?: number, ...args: unknown[]) => {
      if (timeout === 1000 && typeof handler === "function") {
        state.callbacks.push(() => handler(...args));
        return 0;
      }
      return originalSetTimeout(handler, timeout, ...args);
    }) as typeof window.setTimeout;
  });
  await mockApi(page, [], finalPayload());
  await page.goto("/");
  await submitQuestion(page);
  const answer = await openExportMenu(page, "Retry behavior");
  const downloadPromise = page.waitForEvent("download");
  await answer.getByRole("button", { name: "Download Markdown" }).click();
  await downloadPromise;
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportDownload: { removed: number } }).__answerExportDownload.removed)).toBe(1);
  await page.evaluate(() => {
    const state = (window as unknown as { __answerExportDownload: { callbacks: Array<() => void>; revoked: string[] } }).__answerExportDownload;
    state.callbacks.shift()?.();
  });
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportDownload: { revoked: string[] } }).__answerExportDownload.revoked.length)).toBe(1);
  await page.evaluate(() => { (window as unknown as { __answerExportDownload: { throwOnClick: boolean } }).__answerExportDownload.throwOnClick = true; });
  await answer.getByRole("button", { name: "Download plain text" }).click();
  await expect(answer.getByRole("alert")).toContainText("Download failed");
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportDownload: { removed: number } }).__answerExportDownload.removed)).toBe(2);
  await page.evaluate(() => {
    const state = (window as unknown as { __answerExportDownload: { callbacks: Array<() => void>; revoked: string[] } }).__answerExportDownload;
    state.callbacks.shift()?.();
  });
  await expect.poll(() => page.evaluate(() => (window as unknown as { __answerExportDownload: { revoked: string[] } }).__answerExportDownload.revoked.length)).toBe(2);
});

test("keeps export controls keyboard accessible and usable on mobile without expanding sources", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page, [], finalPayload());
  await page.goto("/");
  await submitQuestion(page);
  const answer = page.locator("article").filter({ hasText: "Retry behavior" });
  const exportButton = answer.getByRole("button", { name: "Export research answer" });
  await exportButton.focus();
  await exportButton.press("Enter");
  await expect(answer.getByRole("menu")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(exportButton).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
