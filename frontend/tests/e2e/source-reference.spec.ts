import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000096";

type ReferenceSource = {
  id: string;
  path: string;
  repo?: unknown;
  type?: unknown;
  symbol?: unknown;
  heading?: unknown;
  start_line?: unknown;
  end_line?: unknown;
  page_number?: unknown;
  score: number;
  snippet: string;
};

function source(overrides: Partial<ReferenceSource> = {}): ReferenceSource {
  return {
    id: "reference",
    path: "src/transport.ts",
    repo: "axios",
    type: "code",
    symbol: "Client.request",
    heading: "Transport > Request",
    start_line: 10,
    end_line: 24,
    page_number: null,
    score: 0.82,
    snippet: "Reference excerpt.",
    ...overrides,
  };
}

async function mockAnswer(page: Page, sourceValue: ReferenceSource, sourceValues: ReferenceSource[] = [sourceValue]) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: [] } });
      return;
    }
    if (url.pathname === "/chat/stream" && route.request().method() === "POST") {
      const payload = {
        answer: "Evidence [1].",
        citations: sourceValues.map((_, index) => index + 1),
        insufficient_evidence: false,
        sources: sourceValues,
        latency_ms: 8,
        context_truncated: false,
        conversation_id: conversationId,
        config: { mode: "vector", top_k: 5, model: "mock-reference" },
      };
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: `event: token\ndata: ${JSON.stringify({ token: payload.answer })}\n\nevent: final\ndata: ${JSON.stringify(payload)}\n\n`,
      });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected request blocked by source-reference test." } });
  });
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain the evidence");
  await page.getByRole("button", { name: "Ask" }).click();
  const answer = page.locator("article").filter({ hasText: "Evidence [1]." });
  const summary = answer.getByText(/^Sources \(/).locator("xpath=ancestor::details");
  await summary.evaluate((element) => { (element as HTMLDetailsElement).open = true; });
  return answer.getByRole("listitem");
}

async function clipboardText(page: Page) {
  return page.evaluate(() => navigator.clipboard.readText().then((text) => text.replace(/\r\n/g, "\n")));
}

async function installDeferredClipboard(page: Page) {
  await page.addInitScript(() => {
    type Operation = { text: string; resolve: () => void; reject: () => void };
    const operations: Operation[] = [];
    Object.defineProperty(window, "__sourceReferenceClipboard", { configurable: true, value: operations });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: (text: string) => new Promise<void>((resolve, reject) => operations.push({ text, resolve, reject })),
      },
    });
  });
}

test("copies a deterministic reference with provenance and valid location", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  const card = await mockAnswer(page, source());
  await card.getByRole("button", { name: /Copy reference/i }).click();
  await expect(card.getByRole("status")).toHaveText("Copied");
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText().then((text) => text.replace(/\r\n/g, "\n")))).toBe([
    "Source [1]",
    "Repository: axios",
    "Document type: Source code",
    "Indexed path: src/transport.ts",
    "Symbol: Client.request",
    "Heading: Transport > Request",
    "Indexed lines: 10–24",
  ].join("\n"));
});

test("omits malformed optional provenance and escapes structural control characters", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  const card = await mockAnswer(page, source({
    repo: "repo\nforged: value",
    type: "unknown",
    symbol: "bad\t symbol",
    heading: "Heading\r\nNext",
    start_line: 24,
    end_line: 10,
    page_number: 0,
  }));
  await card.getByRole("button", { name: /Copy reference/i }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText().then((text) => text.replace(/\r\n/g, "\n")))).toBe([
    "Source [1]",
    "Repository: repo\\nforged: value",
    "Indexed path: src/transport.ts",
    "Symbol: bad\\t symbol",
    "Heading: Heading\\r\\nNext",
  ].join("\n"));
});

test("offers selectable fallback text when clipboard writing fails", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: () => Promise.reject(new Error("blocked")) } });
  });
  const card = await mockAnswer(page, source());
  await card.getByRole("button", { name: /Copy reference/i }).click();
  await expect(card.getByRole("alert")).toContainText("Could not copy reference");
  const fallback = card.locator("textarea");
  await expect(fallback).toBeVisible();
  await expect(fallback).toHaveValue(/Source \[1\][\s\S]*Indexed lines: 10–24/);
});

test("copy feedback is cleared when the composer starts a new conversation", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  const card = await mockAnswer(page, source());
  await card.getByRole("button", { name: /Copy reference/i }).click();
  await expect(card.getByRole("status")).toHaveText("Copied");
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByRole("status")).toHaveCount(0);
});

test("escapes structural characters without changing ordinary Unicode metadata", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  const card = await mockAnswer(page, source({
    repo: "literal\\n literal\\r literal\\t \\\\",
    path: "C:\\repo\\src\\file.ts",
    symbol: "actual\nactual\ractual\tactual\0actual\u0001actual\u0085actual\u2028actual\u2029",
    heading: "Field: value\r\nRepository: forged",
  }));
  await card.getByRole("button", { name: /Copy reference/i }).click();
  await expect.poll(() => clipboardText(page)).toBe([
    "Source [1]",
    "Repository: literal\\\\n literal\\\\r literal\\\\t \\\\\\\\",
    "Document type: Source code",
    "Indexed path: C:\\\\repo\\\\src\\\\file.ts",
    "Symbol: actual\\nactual\\ractual\\tactual\\u0000actual\\u0001actual\\u0085actual\\u2028actual\\u2029",
    "Heading: Field: value\\r\\nRepository: forged",
    "Indexed lines: 10–24",
  ].join("\n"));
});

test("distinguishes literal escape text from actual line breaks and preserves document labels", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "http://127.0.0.1:3399" });
  const values = [
    source({ id: "literal", path: "folder\\n", type: "code" }),
    source({ id: "newline", path: "folder\n", type: "doc" }),
    source({ id: "issue", path: "folder\\\\issue.md", type: "issue" }),
    source({ id: "incident", path: "folder\\incident.md", type: "incident" }),
  ];
  const cards = await mockAnswer(page, values[0], values);
  const firstButton = cards.nth(0).getByRole("button", { name: /Copy reference/i });
  await firstButton.click();
  const literal = await clipboardText(page);
  await cards.nth(1).getByRole("button", { name: /Copy reference/i }).click();
  const newline = await clipboardText(page);
  expect(literal).not.toBe(newline);
  expect(literal).toContain("Indexed path: folder\\\\n");
  expect(newline).toContain("Indexed path: folder\\n");
  await expect(cards.nth(1)).toContainText("Documentation");
  await expect(cards.nth(2)).toContainText("Issue");
  await expect(cards.nth(3)).toContainText("Incident");
});

test("uses latest same-source clipboard completion and keeps independent source feedback", async ({ page }) => {
  await installDeferredClipboard(page);
  const values = [source({ id: "first" }), source({ id: "second", path: "src/second.ts" })];
  const cards = await mockAnswer(page, values[0], values);
  const firstButton = cards.nth(0).getByRole("button", { name: /Copy reference/i });
  await firstButton.click();
  await firstButton.click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __sourceReferenceClipboard: unknown[] }).__sourceReferenceClipboard.length)).toBe(2);
  await page.evaluate(() => {
    const operations = (window as unknown as { __sourceReferenceClipboard: Array<{ resolve: () => void; reject: () => void }> }).__sourceReferenceClipboard;
    operations[1].resolve();
    operations[0].reject();
  });
  await expect(cards.nth(0).getByRole("status")).toHaveText("Copied");

  await cards.nth(1).getByRole("button", { name: /Copy reference/i }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __sourceReferenceClipboard: unknown[] }).__sourceReferenceClipboard.length)).toBe(3);
  await page.evaluate(() => {
    const operations = (window as unknown as { __sourceReferenceClipboard: Array<{ resolve: () => void; reject: () => void }> }).__sourceReferenceClipboard;
    operations[2].resolve();
  });
  await expect(cards.nth(1).getByRole("status")).toHaveText("Copied");
});

test("clipboard API absence provides a selectable fallback", async ({ page }) => {
  await page.addInitScript(() => { Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined }); });
  const card = await mockAnswer(page, source());
  await card.getByRole("button", { name: /Copy reference/i }).click();
  await expect(card.getByRole("alert")).toContainText("Could not copy reference");
  await expect(card.locator("textarea")).toBeVisible();
});
