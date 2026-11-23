import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000091";
const source = {
  id: "chunk-markdown-source",
  path: "src/markdown-guide.py",
  heading: "Markdown source",
  start_line: 12,
  end_line: 24,
  page_number: null,
  score: 0.94,
  snippet: "A source snippet for citation tests.",
};

declare global {
  interface Window {
    __markdownStreamHarness?: {
      controller: ReadableStreamDefaultController<Uint8Array> | null;
      requestCount: number;
    };
    __modelHtmlExecuted?: boolean;
  }
}

function finalData(overrides: Record<string, unknown> = {}) {
  return {
    citations: [],
    insufficient_evidence: false,
    sources: [],
    latency_ms: 8,
    context_truncated: false,
    conversation_id: conversationId,
    config: { mode: "vector", top_k: 5, model: "markdown-test" },
    ...overrides,
  };
}

function frame(event: string, data: unknown) {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

async function mockAnswer(page: Page, answer: string, overrides: Record<string, unknown> = {}) {
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    body: frame("token", { token: answer }) + frame("final", finalData(overrides)),
  }));
}

async function ask(page: Page, question = "Render this answer") {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
}

async function installManualStream(page: Page) {
  await page.addInitScript(() => {
    const harness = { controller: null as ReadableStreamDefaultController<Uint8Array> | null, requestCount: 0 };
    window.__markdownStreamHarness = harness;
    const originalFetch = window.fetch.bind(window);
    window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof Request ? input.url : input.toString();
      if (new URL(url, window.location.href).pathname === "/chat/stream") {
        harness.requestCount += 1;
        return new Response(new ReadableStream<Uint8Array>({
          start(controller) { harness.controller = controller; },
        }), { status: 200, headers: { "Content-Type": "text/event-stream" } });
      }
      return originalFetch(input, init);
    }) as typeof window.fetch;
  });
}

async function enqueue(page: Page, chunk: string) {
  await page.evaluate((value) => {
    const controller = window.__markdownStreamHarness?.controller;
    if (!controller) throw new Error("The mocked Markdown stream has not started.");
    controller.enqueue(new TextEncoder().encode(value));
  }, chunk);
}

async function closeStream(page: Page) {
  await page.evaluate(() => window.__markdownStreamHarness?.controller?.close());
}

async function mockApi(page: Page) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: [
        { id: conversationId, title: "Markdown history", preview: "Saved Markdown answer", updated_at: "2026-11-20T00:00:00Z" },
      ] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: conversationId, messages: [
        { role: "user", content: "Restore Markdown" },
        { role: "assistant", content: "### Saved heading\n\nSaved **bold** text [1].", citations: { indices: [1], sources: [source], retrieval_mode: "vector", insufficient_evidence: false } },
      ] } });
      return;
    }
    if (url.pathname === `/sources/${source.id}` && route.request().method() === "GET") {
      await route.fulfill({ json: { ...source, repo: "eih", type: "code", symbol: null, text: "Expanded Markdown source content." } });
      return;
    }
    if (/^\/(conversations|documents|chat|sources)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected API request in Markdown test." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected request in isolated Markdown test." } });
  });
}

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test("basic Markdown renders semantic headings, paragraphs, lists, bold, and italic text", async ({ page }) => {
  const answerText = [
    "### Request lifecycle",
    "",
    "First paragraph.",
    "",
    "Second paragraph with **bold text** and *italic text*.",
    "",
    "1. First ordered item",
    "2. Second ordered item",
    "",
    "- Alpha item",
    "- Beta item",
  ].join("\n");
  await mockAnswer(page, answerText);
  await ask(page);

  const answer = page.locator("article").filter({ hasText: "First paragraph." });
  await expect(answer.getByRole("heading", { name: "Request lifecycle", level: 3 })).toBeVisible();
  await expect(answer.locator("p").filter({ hasText: "First paragraph." })).toHaveCount(1);
  await expect(answer.locator("p").filter({ hasText: "Second paragraph" })).toHaveCount(1);
  await expect(answer.locator("ol")).toHaveCount(1);
  await expect(answer.locator("ul")).toHaveCount(1);
  await expect(answer.locator("strong")).toHaveText("bold text");
  await expect(answer.locator("em")).toHaveText("italic text");
  await expect(answer.getByRole("listitem")).toHaveCount(4);
});

test("inline and fenced code render literally without turning citation-like text into links", async ({ page }) => {
  const answerText = [
    "Use `client [1]` for the example.",
    "",
    "```python",
    'print("[1]")',
    "```",
  ].join("\n");
  await mockAnswer(page, answerText, { citations: [1], sources: [source] });
  await ask(page);

  const answer = page.locator("article").filter({ hasText: "client [1]" });
  await expect(answer.locator("code").filter({ hasText: "client [1]" })).toHaveCount(1);
  await expect(answer.locator("pre code").filter({ hasText: 'print("[1]")' })).toHaveCount(1);
  await expect(answer.locator("p").getByRole("button", { name: "[1]", exact: true })).toHaveCount(0);
});

test("GFM table renders as an accessible semantic table", async ({ page }) => {
  const table = [
    "| Component | Evidence |",
    "| --- | --- |",
    "| Cache | local index |",
    "| Retry | bounded |",
  ].join("\n");
  await mockAnswer(page, table);
  await ask(page);

  const renderedTable = page.getByRole("table");
  await expect(renderedTable).toBeVisible();
  await expect(renderedTable.getByRole("columnheader", { name: "Component" })).toBeVisible();
  await expect(renderedTable.getByRole("row")).toHaveCount(3);
  await expect(renderedTable.getByRole("cell", { name: "Retry" })).toBeVisible();
});

test("wide GFM tables do not create horizontal page overflow on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 500 });
  const table = [
    "| Component | Long engineering explanation |",
    "| --- | --- |",
    "| Transport retry policy | A deliberately long cell containing a request lifecycle explanation and implementation details |",
  ].join("\n");
  await mockAnswer(page, table);
  await ask(page);

  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("declared citations in Markdown table cells link to and expand the matching source", async ({ page }) => {
  const table = [
    "| Component | Source |",
    "| --- | --- |",
    "| Cache | [1] |",
  ].join("\n");
  await mockAnswer(page, table, { citations: [1], sources: [source] });
  await ask(page);

  const answer = page.locator("article").filter({ hasText: "Cache" });
  await expect(answer.getByRole("table")).toBeVisible();
  const citation = answer.getByRole("cell", { name: "[1]" }).getByRole("button", { name: "[1]", exact: true });
  await expect(citation).toBeVisible();
  await citation.click();
  await expect(answer.getByText("Expanded Markdown source content.")).toBeVisible();
});

test("declared prose citations are keyboard accessible while undeclared markers stay plain", async ({ page }) => {
  await mockAnswer(page, "Claim supported by [1]. Undeclared [2] and out-of-range [3].", {
    citations: [1], sources: [source],
  });
  await ask(page);

  const answer = page.locator("article").filter({ hasText: "Claim supported by" });
  const citation = answer.locator("p").getByRole("button", { name: "[1]", exact: true });
  await expect(citation).toBeVisible();
  await citation.focus();
  await expect(citation).toBeFocused();
  await citation.press("Enter");
  await expect(answer.getByText("Expanded Markdown source content.")).toBeVisible();
  await expect(answer.getByRole("button", { name: "[2]", exact: true })).toHaveCount(0);
  await expect(answer.getByRole("button", { name: "[3]", exact: true })).toHaveCount(0);
  await expect(answer).toContainText("Undeclared [2] and out-of-range [3].");
});

test("citation-like Markdown link labels remain links rather than EIH citations", async ({ page }) => {
  await mockAnswer(page, "Reference [1](https://docs.example/spec).", { citations: [1], sources: [source] });
  await ask(page);

  const answer = page.locator("article").filter({ hasText: "Reference" });
  await expect(answer.getByRole("link", { name: "[1]" })).toHaveAttribute("href", "https://docs.example/spec");
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toHaveCount(0);
});

test("raw HTML-like output and unsafe Markdown URLs remain inert", async ({ page }) => {
  const output = '<img src="invalid:" onerror="document.body.dataset.modelHtmlExecuted = \'yes\'"> [run](javascript:alert(1))';
  await mockAnswer(page, output);
  await ask(page);

  const answer = page.locator("article").filter({ hasText: "Engineering Hub" });
  await expect(answer).toContainText("<img");
  await expect(answer.locator("img, script")).toHaveCount(0);
  await expect(answer.locator('a[href^="javascript:"]')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => document.body.dataset.modelHtmlExecuted ?? "")).toBe("");
});

test("streaming stays plain until final metadata, then renders Markdown and trusted citations", async ({ page }) => {
  await installManualStream(page);
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Stream Markdown");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect.poll(() => page.evaluate(() => window.__markdownStreamHarness?.requestCount ?? 0)).toBe(1);
  const partial = "### Live heading\n\nSupported claim [1].";
  await enqueue(page, frame("token", { token: partial }));

  const answer = page.locator("article").filter({ hasText: "Supported claim" });
  await expect(answer).toContainText(partial);
  await expect(answer.getByRole("heading", { name: "Live heading", level: 3 })).toHaveCount(0);
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toHaveCount(0);

  await enqueue(page, frame("final", finalData({ citations: [1], sources: [source] })));
  await closeStream(page);
  await expect(answer.getByRole("heading", { name: "Live heading", level: 3 })).toBeVisible();
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
});

test("restored conversation history uses Markdown and citation rendering", async ({ page }) => {
  await page.goto(`/?conversation=${conversationId}`);

  const answer = page.locator("article").filter({ hasText: "Saved heading" });
  await expect(answer.getByRole("heading", { name: "Saved heading", level: 3 })).toBeVisible();
  await expect(answer.locator("strong")).toHaveText("bold");
  const citation = answer.locator("p").getByRole("button", { name: "[1]", exact: true });
  await expect(citation).toBeVisible();
  await citation.click();
  await expect(answer.getByText("Expanded Markdown source content.")).toBeVisible();
});

test("interrupted Markdown remains safe and visibly incomplete", async ({ page }) => {
  await installManualStream(page);
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Interrupt Markdown");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect.poll(() => page.evaluate(() => window.__markdownStreamHarness?.requestCount ?? 0)).toBe(1);
  const partial = "### Interrupted heading\n\nPartial answer [1].";
  await enqueue(page, frame("token", { token: partial }));
  await page.evaluate(() => {
    window.__markdownStreamHarness?.controller?.error(new TypeError("mock stream interruption"));
  });

  const answer = page.locator("article").filter({ hasText: "Partial answer [1]." });
  await expect(answer.getByRole("status")).toContainText("Response incomplete");
  await expect(answer).toContainText(partial);
  await expect(answer.getByRole("heading", { name: "Interrupted heading", level: 3 })).toHaveCount(0);
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toHaveCount(0);
});
