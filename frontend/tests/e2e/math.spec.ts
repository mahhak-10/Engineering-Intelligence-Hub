import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000092";
const source = {
  id: "chunk-math-source",
  path: "docs/equations.md",
  heading: "Equation reference",
  start_line: 4,
  end_line: 12,
  page_number: null,
  score: 0.91,
  snippet: "A mocked equation source.",
};

declare global {
  interface Window {
    __modelHtmlExecuted?: boolean;
    __mathStreamHarness?: {
      controller: ReadableStreamDefaultController<Uint8Array> | null;
      requestCount: number;
    };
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
    config: { mode: "vector", top_k: 5, model: "math-test" },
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

async function mockApi(page: Page) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: [
        { id: conversationId, title: "Math history", preview: "Saved equation", updated_at: "2026-11-20T00:00:00Z" },
      ] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: conversationId, messages: [
        { role: "user", content: "Restore equation" },
        { role: "assistant", content: String.raw`Saved relation: $5x$ [1].`, citations: { indices: [1], sources: [source], retrieval_mode: "vector", insufficient_evidence: false } },
      ] } });
      return;
    }
    if (url.pathname === `/sources/${source.id}` && route.request().method() === "GET") {
      await route.fulfill({ json: { ...source, repo: "eih", type: "doc", symbol: null, text: "Expanded mocked equation source." } });
      return;
    }
    if (/^\/(conversations|documents|chat|sources)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected API request in math test." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3200"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected request in isolated math test." } });
  });
}

async function ask(page: Page, answer: string, overrides: Record<string, unknown> = {}) {
  await mockAnswer(page, answer, overrides);
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain this equation");
  await page.getByRole("button", { name: "Ask" }).click();
}

async function installManualStream(page: Page) {
  await page.addInitScript(() => {
    const harness = { controller: null as ReadableStreamDefaultController<Uint8Array> | null, requestCount: 0 };
    window.__mathStreamHarness = harness;
    const originalFetch = window.fetch.bind(window);
    window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof Request ? input.url : input.toString();
      if (new URL(url, window.location.href).pathname === "/chat/stream") {
        harness.requestCount += 1;
        return new Response(new ReadableStream<Uint8Array>({ start(controller) { harness.controller = controller; } }), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      return originalFetch(input, init);
    }) as typeof window.fetch;
  });
}

async function enqueue(page: Page, event: string, data: unknown) {
  await page.evaluate(({ eventName, eventData }) => {
    const controller = window.__mathStreamHarness?.controller;
    if (!controller) throw new Error("The mocked math stream has not started.");
    const frame = `event: ${eventName}\ndata: ${JSON.stringify(eventData)}\n\n`;
    controller.enqueue(new TextEncoder().encode(frame));
  }, { eventName: event, eventData: data });
}

async function closeStream(page: Page) {
  await page.evaluate(() => window.__mathStreamHarness?.controller?.close());
}

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test("inline LaTeX renders as semantic mathematical notation", async ({ page }) => {
  await ask(page, String.raw`Einstein's relation is $E = mc^2$.`);
  const answer = page.locator("article").filter({ hasText: "Einstein's relation" });
  const math = answer.getByRole("math");
  await expect(math).toBeVisible();
  await expect(math.locator("msup")).toHaveCount(1);
});

test("display equations render as block mathematical notation", async ({ page }) => {
  const answerText = ["The result follows:", "", "$$", String.raw`\int_0^1 x\,dx = \frac{1}{2}`, "$$"].join("\n");
  await ask(page, answerText);
  const answer = page.locator("article").filter({ hasText: "The result follows" });
  const math = answer.getByRole("math");
  await expect(math).toBeVisible();
  await expect(math).toHaveAttribute("display", "block");
  await expect(math.locator("mfrac")).toHaveCount(1);
});

test("fractions, superscripts, subscripts, summations, and integrals retain MathML structure", async ({ page }) => {
  const equation = String.raw`$\frac{a_1}{b^2} + \sum_{i=1}^{n} \int_0^1 f(x)\,dx$`;
  await ask(page, equation);
  const math = page.locator("article").last().getByRole("math");
  await expect(math).toBeVisible();
  await expect(math.locator("mfrac")).toHaveCount(1);
  await expect(math.locator("msub")).toHaveCount(1);
  await expect(math.locator("msup")).toHaveCount(1);
  await expect(math.locator("mo").filter({ hasText: "∑" })).toHaveCount(1);
  await expect(math.locator("mo").filter({ hasText: "∫" })).toHaveCount(1);
});

test("numeric-leading inline equations render as math", async ({ page }) => {
  const equations = [String.raw`$5x$`, String.raw`$5 \cdot x$`, String.raw`$2 + 3$`, String.raw`$100/4$`, String.raw`$5x^2$`];
  await ask(page, equations.join(" and "));

  const maths = page.locator("article").last().getByRole("math");
  await expect(maths).toHaveCount(equations.length);
  await expect(maths.nth(0).locator("mn").first()).toHaveText("5");
  await expect(maths.nth(0).locator("mi").last()).toHaveText("x");
  await expect(maths.nth(4).locator("msup")).toHaveCount(1);
});

test("ordinary dollar amounts remain prose instead of becoming equations", async ({ page }) => {
  const text = "The repair costs $25,000 and the monthly service cap is $1,200.";
  await ask(page, text);
  const answer = page.locator("article").filter({ hasText: "repair costs" });
  await expect(answer).toContainText(text);
  await expect(answer.getByRole("math")).toHaveCount(0);
});

test("standalone dollar amounts and currency near punctuation remain prose", async ({ page }) => {
  const text = "Budget: $5; the cap is $100. The price is $50. Paid $5 and $10, then $7.50, in normal prose.";
  await ask(page, text);

  const answer = page.locator("article").last();
  await expect(answer).toContainText(text);
  await expect(answer.getByRole("math")).toHaveCount(0);
});

test("an earlier currency amount does not consume a later numeric equation", async ({ page }) => {
  const text = "The amount is $5. The expression $5x$ and the price is $10.";
  await ask(page, text);

  const answer = page.locator("article").last();
  await expect(answer).toContainText("The amount is $5. The expression");
  await expect(answer).toContainText("and the price is $10.");
  await expect(answer.getByRole("math")).toHaveCount(1);
});

test("LaTeX-like text inside inline and fenced code remains literal", async ({ page }) => {
  const answerText = [
    "Use `$x^2$` as the sample input.",
    "",
    "```tex",
    String.raw`\frac{a}{b} + \sum_i x_i`,
    "```",
  ].join("\n");
  await ask(page, answerText);
  const answer = page.locator("article").filter({ hasText: "sample input" });
  await expect(answer.locator("code").filter({ hasText: "$x^2$" })).toHaveCount(1);
  await expect(answer.locator("pre code")).toContainText(String.raw`\frac{a}{b} + \sum_i x_i`);
  await expect(answer.getByRole("math")).toHaveCount(0);
});

test("currency and numeric math inside inline code, fenced code, and Markdown links stay literal", async ({ page }) => {
  const answerText = [
    "Inline `price $5; equation $5x$` remains code.",
    "",
    "[price $5](https://docs.example/pricing)",
    "",
    "```text",
    "$5 and $5x$",
    "```",
  ].join("\n");
  await ask(page, answerText);

  const answer = page.locator("article").last();
  await expect(answer.locator("code").filter({ hasText: "price $5; equation $5x$" })).toHaveCount(1);
  await expect(answer.getByRole("link", { name: "price $5" })).toHaveAttribute("href", "https://docs.example/pricing");
  await expect(answer.locator("pre code")).toContainText("$5 and $5x$");
  await expect(answer.getByRole("math")).toHaveCount(0);
});

test("malformed and unfinished equations remain inert readable text", async ({ page }) => {
  const text = [String.raw`Unfinished inline $\frac{a}{b and unfinished block:`, "", "$$", "x + y"].join("\n");
  await ask(page, text);
  const answer = page.locator("article").filter({ hasText: "Unfinished inline" });
  await expect(answer).toContainText("Unfinished inline");
  await expect(answer).toContainText("and unfinished block:");
  await expect(answer).toContainText("x + y");
  await expect(answer.getByRole("math")).toHaveCount(0);
  await expect(answer.locator("img, script, iframe, object")).toHaveCount(0);
});

test("declared citation adjacent to an equation remains a source button", async ({ page }) => {
  await ask(page, String.raw`The relation $E=mc^2+[1]$ is documented [1].`, { citations: [1], sources: [source] });
  const answer = page.locator("article").filter({ hasText: "The relation" });
  await expect(answer.getByRole("math")).toContainText("[1]");
  const citation = answer.getByRole("button", { name: "[1]", exact: true });
  await expect(citation).toBeVisible();
  await citation.click();
  await expect(answer.getByText("Expanded mocked equation source.")).toBeVisible();
  await expect(answer.getByRole("math")).toBeVisible();
});

test("numeric-leading equation followed by a declared citation links to its source", async ({ page }) => {
  await ask(page, String.raw`The value $5x$ follows this source [1].`, { citations: [1], sources: [source] });
  const answer = page.locator("article").last();
  await expect(answer.getByRole("math")).toBeVisible();
  const citation = answer.getByRole("button", { name: "[1]", exact: true });
  await expect(citation).toBeVisible();
  await citation.click();
  await expect(answer.getByText("Expanded mocked equation source.")).toBeVisible();
});

test("partial streaming math stays plain until the valid final event arrives", async ({ page }) => {
  await installManualStream(page);
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Stream an equation");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect.poll(() => page.evaluate(() => window.__mathStreamHarness?.requestCount ?? 0)).toBe(1);
  const partial = String.raw`Energy scales as $5x$ [1].`;
  await enqueue(page, "token", { token: partial });
  const answer = page.locator("article").filter({ hasText: "Energy scales" });
  await expect(answer).toContainText(partial);
  await expect(answer.getByRole("math")).toHaveCount(0);
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toHaveCount(0);
  await enqueue(page, "final", finalData({ citations: [1], sources: [source] }));
  await closeStream(page);
  await expect(answer.getByRole("math")).toBeVisible();
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
});

test("saved conversation history renders equations and declared citations", async ({ page }) => {
  await page.goto(`/?conversation=${conversationId}`);
  const answer = page.locator("article").filter({ hasText: "Saved relation" });
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
  await expect(answer.getByRole("math")).toBeVisible();
});

test("long equations remain usable on mobile without horizontal page overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 500 });
  const longEquation = String.raw`$x_1+x_2+x_3+x_4+x_5+x_6+x_7+x_8+x_9+x_{10}+x_{11}+x_{12}+x_{13}+x_{14}+x_{15}+x_{16}+x_{17}+x_{18}+x_{19}+x_{20}+x_{21}+x_{22}+x_{23}+x_{24}+x_{25}+x_{26}+x_{27}+x_{28}+x_{29}+x_{30}+x_{31}+x_{32}+x_{33}+x_{34}+x_{35}+x_{36}+x_{37}+x_{38}+x_{39}+x_{40}+x_{41}+x_{42}+x_{43}+x_{44}+x_{45}+x_{46}+x_{47}+x_{48}+x_{49}+x_{50}$`;
  await ask(page, longEquation);
  const math = page.locator("article").getByRole("math");
  await expect(math).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("raw HTML and unsafe equation-adjacent content remain inert", async ({ page }) => {
  await page.addInitScript(() => { window.__modelHtmlExecuted = false; });
  const text = `<img src="x" onerror="window.__modelHtmlExecuted = true"> [run](javascript:alert(1)) and $x^2$.`;
  await ask(page, text);
  const answer = page.locator("article").filter({ hasText: "Engineering Hub" });
  await expect(answer).toContainText("<img");
  await expect(answer.locator("img, script, iframe, object")).toHaveCount(0);
  await expect(answer.locator('a[href^="javascript:"], a[href^="data:"]')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.__modelHtmlExecuted)).toBe(false);
});
