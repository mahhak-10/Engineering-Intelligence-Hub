import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000001";

declare global {
  interface Window {
    __eihStreamHarness?: {
      controller: ReadableStreamDefaultController<Uint8Array> | null;
      requestCount: number;
      aborted: boolean;
      cancelled: boolean;
    };
  }
}

async function installMockStream(page: Page, abortBody = true) {
  await page.addInitScript((abortBodyOnSignal) => {
    const harness = {
      controller: null as ReadableStreamDefaultController<Uint8Array> | null,
      requestCount: 0,
      aborted: false,
      cancelled: false,
    };
    window.__eihStreamHarness = harness;
    const originalFetch = window.fetch.bind(window);
    window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string"
        ? input
        : input instanceof Request
          ? input.url
          : input.toString();
      if (new URL(url, window.location.href).pathname === "/chat/stream") {
        harness.requestCount += 1;
        init?.signal?.addEventListener("abort", () => {
          harness.aborted = true;
          if (abortBodyOnSignal) {
            try { harness.controller?.error(new DOMException("Aborted", "AbortError")); }
            catch { /* The stream may already be closed. */ }
          }
        }, { once: true });
        return new Response(new ReadableStream<Uint8Array>({
          start(controller) { harness.controller = controller; },
          cancel() { harness.cancelled = true; },
        }), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      return originalFetch(input, init);
    }) as typeof window.fetch;
  }, abortBody);
}

async function mockApi(page: Page) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: [
        { id: conversationId, title: "Saved thread", preview: "A saved question", updated_at: "2026-11-16T00:00:00Z" },
      ] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: conversationId, messages: [
        { role: "user", content: "A saved question" },
        { role: "assistant", content: "Saved answer remains here.", citations: { indices: [], sources: [], retrieval_mode: "vector", insufficient_evidence: false } },
      ] } });
      return;
    }
    if (/^\/(conversations|documents|chat|sources)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected mocked API request." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected mocked API request." } });
  });
}

async function startStream(page: Page, question = "Explain the behavior") {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByRole("button", { name: "Cancel" })).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.__eihStreamHarness?.requestCount ?? 0)).toBe(1);
}

async function enqueue(page: Page, text: string) {
  await page.evaluate((chunk) => {
    const controller = window.__eihStreamHarness?.controller;
    if (!controller) throw new Error("The mocked stream has not started.");
    controller.enqueue(new TextEncoder().encode(chunk));
  }, text);
}

async function closeStream(page: Page) {
  await page.evaluate(() => {
    const harness = window.__eihStreamHarness;
    if (!harness?.controller || harness.cancelled) return;
    try { harness.controller.close(); }
    catch (cause) {
      if (!(cause instanceof TypeError)) throw cause;
      // Parser failure may have errored the mocked stream before this helper runs.
    }
  });
}

function frame(event: string, data: unknown, delimiter = "\n\n") {
  return `event: ${event}\ndata: ${JSON.stringify(data)}${delimiter}`;
}

function finalData(overrides: Record<string, unknown> = {}) {
  return {
    citations: [1],
    insufficient_evidence: true,
    sources: [{
      id: "chunk-stream", path: "src/stream.py", heading: "Streaming", start_line: 1,
      end_line: 3, page_number: null, score: 0.93, snippet: "Streamed source excerpt.",
    }],
    latency_ms: 10,
    context_truncated: false,
    conversation_id: conversationId,
    config: { mode: "vector", top_k: 5, model: "mock-model" },
    ...overrides,
  };
}

test.beforeEach(async ({ page }) => {
  await installMockStream(page);
  await mockApi(page);
});

test("SSE parser handles split chunks, multiple events, and defers metadata until final", async ({ page }) => {
  await startStream(page);
  const tokenOne = frame("token", { token: "A streamed answer [1]" });
  const tokenTwo = frame("token", { token: " is grounded." });
  const firstCut = tokenOne.indexOf("data:") + 4;
  await enqueue(page, tokenOne.slice(0, firstCut));
  await enqueue(page, tokenOne.slice(firstCut) + tokenTwo + frame("unknown", { ignored: true }));

  await expect(page.getByText("A streamed answer [1] is grounded.")).toBeVisible();
  await expect(page.getByRole("button", { name: "[1]" })).toHaveCount(0);
  await expect(page.getByText("Retrieval mode: vector")).toHaveCount(0);
  await expect(page.getByText("No sufficient evidence was found in the retrieved sources.")).toHaveCount(0);

  await enqueue(page, frame("final", finalData()));
  await closeStream(page);
  await expect(page.getByRole("button", { name: "[1]" })).toBeVisible();
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
  await expect(page.getByText("No sufficient evidence was found in the retrieved sources.")).toBeVisible();
  await page.getByText("Sources (1)").click();
  await expect(page.getByText("src/stream.py")).toBeVisible();
});

test("SSE parser accepts CRLF event delimiters", async ({ page }) => {
  await startStream(page);
  await enqueue(page,
    `event: token\r\ndata: ${JSON.stringify({ token: "CRLF answer." })}\r\n\r\n` +
    `event: final\r\ndata: ${JSON.stringify(finalData({ citations: [], insufficient_evidence: false }))}\r\n\r\n`,
  );
  await closeStream(page);

  await expect(page.getByText("CRLF answer.")).toBeVisible();
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
});

test("SSE parser handles CRLF delimiters split across network chunks", async ({ page }) => {
  await startStream(page);
  const tokenEvent = `event: token\r\ndata: ${JSON.stringify({ token: "Split CRLF answer." })}\r\n\r\n`;
  const finalEvent = `event: final\r\ndata: ${JSON.stringify(finalData({ citations: [], insufficient_evidence: false }))}\r\n\r\n`;
  const boundary = tokenEvent.indexOf("\r\n\r\n") + 1;
  await enqueue(page, tokenEvent.slice(0, boundary));
  await enqueue(page, tokenEvent.slice(boundary) + finalEvent);
  await closeStream(page);

  await expect(page.getByText("Split CRLF answer.")).toBeVisible();
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
});

test("SSE parser joins multiline data fields", async ({ page }) => {
  await startStream(page);
  await enqueue(page,
    'event: token\ndata: {"token":\ndata: "Multiline payload."}\n\n' +
    frame("final", finalData({ citations: [], insufficient_evidence: false })),
  );
  await closeStream(page);

  await expect(page.getByText("Multiline payload.")).toBeVisible();
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
});

test("SSE parser dispatches a final event terminated by EOF", async ({ page }) => {
  await startStream(page);
  await enqueue(page,
    frame("token", { token: "EOF framed answer." }) +
    frame("final", finalData({ citations: [], insufficient_evidence: false }), ""),
  );
  await closeStream(page);

  await expect(page.getByText("EOF framed answer.")).toBeVisible();
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
  await expect(page.locator('main [role="alert"]')).toHaveCount(0);
});

test("malformed JSON reports a stream error and cancels the unread body", async ({ page }) => {
  await startStream(page);
  await enqueue(page, frame("token", { token: "Partial before malformed data." }));
  await enqueue(page, "event: token\ndata: {not-json}\n\n");

  await expect(page.locator('main [role="alert"]')).toBeVisible();
  await expect(page.getByText("Partial before malformed data.")).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.__eihStreamHarness?.cancelled ?? false)).toBe(true);
});

test("invalid final metadata is rejected without crashing the chat", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await startStream(page);
  await enqueue(page,
    frame("token", { token: "Answer with bad metadata [1]." }) +
    frame("final", { citations: [1], insufficient_evidence: false, latency_ms: 5 }),
  );
  await expect(page.locator('main [role="alert"]')).toBeVisible();
  await closeStream(page);
  await page.waitForLoadState("networkidle");

  expect(pageErrors).toEqual([]);
  await expect(page.locator('main [role="alert"]')).toBeVisible();
  await expect(page.getByRole("button", { name: "[1]" })).toHaveCount(0);
});

test("stream ending without final shows an error and no successful metadata", async ({ page }) => {
  await startStream(page);
  await enqueue(page, frame("token", { token: "Incomplete answer [1]." }));
  await closeStream(page);

  await expect(page.locator('main [role="alert"]')).toContainText("ended before its final event");
  await expect(page.getByRole("button", { name: "[1]" })).toHaveCount(0);
  await expect(page.getByText("Retrieval mode: vector")).toHaveCount(0);
});

test("Cancel aborts after partial output and never attaches final metadata", async ({ page }) => {
  await startStream(page);
  await enqueue(page, frame("token", { token: "Cancelled partial [1]." }));
  await expect(page.getByText("Cancelled partial [1].")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();

  await expect(page.locator('main [role="alert"]')).toContainText("response was cancelled");
  await expect.poll(() => page.evaluate(() => window.__eihStreamHarness?.aborted ?? false)).toBe(true);
  await expect(page.getByRole("button", { name: "[1]" })).toHaveCount(0);
  await expect(page.getByText("Retrieval mode: vector")).toHaveCount(0);
});

test("network failure after partial output shows an error without final metadata", async ({ page }) => {
  await startStream(page);
  await enqueue(page, frame("token", { token: "Network interrupted [1]." }));
  await expect(page.getByText("Network interrupted [1].")).toBeVisible();
  await page.evaluate(() => window.__eihStreamHarness?.controller?.error(new TypeError("mock network disconnect")));

  await expect(page.locator('main [role="alert"]')).toBeVisible();
  await expect(page.getByRole("button", { name: "Retry last question" })).toBeVisible();
  await expect(page.getByRole("button", { name: "[1]" })).toHaveCount(0);
  await expect(page.getByText("Retrieval mode: vector")).toHaveCount(0);
});

test("New Chat during streaming aborts the old request and clears loading state", async ({ page }) => {
  await startStream(page);
  await enqueue(page, frame("token", { token: "Old chat partial." }));
  await page.getByRole("button", { name: "New chat" }).click();

  await expect(page).toHaveURL("/");
  await expect(page.getByText("What would you like to understand?")).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.__eihStreamHarness?.aborted ?? false)).toBe(true);
  await expect(page.getByRole("button", { name: "Cancel" })).toHaveCount(0);
  await page.getByRole("textbox", { name: "Your question" }).fill("A fresh question");
  await expect(page.getByRole("button", { name: "Ask" })).toBeEnabled();
});

test("switching saved conversation aborts the active stream", async ({ page }) => {
  await startStream(page);
  await enqueue(page, frame("token", { token: "Old thread partial." }));
  await page.getByRole("button", { name: "Saved thread A saved question" }).click();
  await expect(page.getByText("Saved answer remains here.")).toBeVisible();

  await expect.poll(() => page.evaluate(() => window.__eihStreamHarness?.aborted ?? false)).toBe(true);
  await expect(page.getByText("Saved answer remains here.")).toBeVisible();
});

test("late events from an old stream cannot replace the selected conversation", async ({ page }) => {
  await installMockStream(page, false);
  await startStream(page);
  await enqueue(page, frame("token", { token: "Old thread partial." }));
  await page.getByRole("button", { name: "Saved thread A saved question" }).click();
  await expect(page.getByText("Saved answer remains here.")).toBeVisible();

  await enqueue(page, frame("token", { token: " Late old-thread token." }));
  await enqueue(page, frame("final", finalData({ insufficient_evidence: false })));
  await closeStream(page);

  await expect(page.getByText("Saved answer remains here.")).toBeVisible();
  await expect(page.getByText("Old thread partial. Late old-thread token.")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "[1]" })).toHaveCount(0);
});

test("duplicate submit attempts during active generation create one request", async ({ page }) => {
  await startStream(page, "Only one generation should run");
  await page.evaluate(() => {
    const form = document.querySelector<HTMLFormElement>('[data-testid="question-composer"]');
    if (!form) throw new Error("Question form is missing.");
    form.requestSubmit();
  });
  await expect.poll(() => page.evaluate(() => window.__eihStreamHarness?.requestCount ?? 0)).toBe(1);
  await expect(page.getByRole("button", { name: "Cancel" })).toBeVisible();
});
