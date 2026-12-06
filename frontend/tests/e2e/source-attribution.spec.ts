import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000095";

type AttributionSource = {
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
  score_metadata?: unknown;
  snippet: string;
};

function source(
  id: string,
  path: string,
  type: string,
  repo = `repo-${id}`,
  symbol: unknown = `${id}.run`,
): AttributionSource {
  return {
    id, path, repo, type, symbol,
    heading: "Reference > Operation",
    start_line: 8,
    end_line: 16,
    page_number: null,
    score: 0.82,
    score_metadata: {
      retrieval_mode: "vector", value: 0.82, metric: "cosine_similarity",
      ranking_metric: "cosine_similarity", ranking_value: 0.82,
    },
    snippet: `Evidence excerpt for ${id}.`,
  };
}

function finalPayload(sources: AttributionSource[], answer = "Evidence [1].", filters?: unknown, citations?: number[]) {
  return {
    answer,
    citations: citations ?? (answer.includes("[1]") ? [1] : []),
    insufficient_evidence: false,
    sources,
    latency_ms: 8,
    context_truncated: false,
    conversation_id: conversationId,
    config: { mode: "vector", top_k: 5, model: "mock-attribution", ...(filters !== undefined ? { filters } : {}) },
  };
}

async function mockApi(page: Page, historyMessages: unknown[] = [], failingSourceIds: string[] = []) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: historyMessages.length ? [
        { id: conversationId, title: "Attribution history", preview: "Saved source reference", updated_at: "2026-11-27T00:00:00Z" },
      ] : [] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: conversationId, messages: historyMessages } });
      return;
    }
    if (url.pathname.startsWith("/sources/") && route.request().method() === "GET") {
      const id = decodeURIComponent(url.pathname.slice("/sources/".length));
      if (failingSourceIds.includes(id)) {
        await route.fulfill({ status: 404, json: { detail: "Source chunk no longer exists." } });
        return;
      }
      await route.fulfill({ json: {
        id, path: `current/${id}`, repo: "current-corpus", type: "code", heading: "Current chunk",
        page_number: null, symbol: "Current.run", start_line: 1, end_line: 3,
        text: `Expanded source text for ${id}.`,
      } });
      return;
    }
    if (url.pathname === "/chat/stream" && route.request().method() === "POST") {
      await route.fulfill({ status: 500, json: { detail: "The stream must be explicitly mocked by this test." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected request blocked by source-attribution test." } });
  });
}

async function streamAnswer(page: Page, sources: AttributionSource[], answer = "Evidence [1].", filters?: unknown, citations?: number[]) {
  const payload = finalPayload(sources, answer, filters, citations);
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    body: `event: token\ndata: ${JSON.stringify({ token: answer })}\n\nevent: final\ndata: ${JSON.stringify(payload)}\n\n`,
  }));
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain the evidence");
  await page.getByRole("button", { name: "Ask" }).click();
}

async function openSources(page: Page) {
  const summary = page.getByText(/^Sources \(/);
  const details = summary.locator("xpath=ancestor::details");
  await details.evaluate((element) => { (element as HTMLDetailsElement).open = true; });
}

test("completed source cards show repository, readable type, symbol, and exact indexed path", async ({ page }) => {
  const types = [
    source("code", "src/transport.ts", "code", "axios", "Client.request"),
    source("docs", "docs/guide.md", "doc", "axios-docs", null),
    source("issue", "issues/issue-42.md", "issue", "axios-issues", "Issue 42"),
    source("incident", "incidents/incident-7.md", "incident", "internal", null),
  ];
  await mockApi(page);
  await streamAnswer(page, types, "Four sources.");
  await openSources(page);

  const expectedLabels = ["Source code", "Documentation", "Issue", "Incident"];
  for (let index = 0; index < types.length; index += 1) {
    const item = page.getByRole("listitem").filter({ has: page.getByText(`Repository: ${types[index].repo}`, { exact: true }) });
    await expect(item).toContainText(expectedLabels[index]);
    await expect(item).toContainText(`Indexed path: ${types[index].path}`);
    await expect(item).toContainText(`Lines ${types[index].start_line}–${types[index].end_line}`);
    if (typeof types[index].symbol === "string") await expect(item).toContainText(`Symbol: ${types[index].symbol}`);
    await expect(item).toContainText(types[index].snippet);
    await expect(item).toContainText("Cosine similarity: 0.820");
  }
  await expect(page.getByRole("listitem").nth(0)).toContainText("[1]");
  await expect(page.getByRole("listitem").nth(1)).toContainText("[2]");
});

test("optional malformed provenance stays inert while valid source and citation remain usable", async ({ page }) => {
  const legacy = source("legacy", "legacy/source.py", "code", "discarded", null);
  delete legacy.repo;
  delete legacy.type;
  delete legacy.symbol;
  const sources = [
    legacy,
    { ...source("bad", "bad/source.py", "unknown", " ", " "), type: { raw: "value" }, symbol: false },
    { ...source("text", "text/source.md", "doc"), repo: "<img src=x onerror=alert(1)>" },
  ];
  await mockApi(page);
  await streamAnswer(page, sources, "Supported [1] and [2].");

  const answer = page.locator("article").filter({ hasText: "Supported" });
  const citation = answer.getByRole("button", { name: "[1]", exact: true });
  await citation.focus();
  await expect(citation).toBeFocused();
  await citation.press("Enter");
  await expect(page.getByRole("listitem").filter({ hasText: "legacy/source.py" })).toBeVisible();
  await expect(page.getByText("<img src=x onerror=alert(1)>", { exact: true })).toBeVisible();
  await expect(page.locator("img")).toHaveCount(0);
  await expect(answer.getByText("[2]", { exact: true })).toHaveCount(0);
  await openSources(page);
  const badCard = page.getByRole("listitem").filter({ hasText: "bad/source.py" });
  await expect(badCard).toBeVisible();
  await expect(badCard.getByText(/Source code|Documentation|Issue|Incident/)).toHaveCount(0);
  await expect(badCard).toContainText("Evidence excerpt for bad.");
});

test("source positions, citation identity, and source expansion remain aligned", async ({ page }) => {
  const sources = [
    source("first", "indexed/first.py", "code", "first-repo", "First.call"),
    source("second", "indexed/second.py", "code", "second-repo", "Second.call"),
  ];
  const expandedRequests: string[] = [];
  await mockApi(page);
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/sources/")) expandedRequests.push(url.pathname);
  });
  await streamAnswer(page, sources, "First claim [1]; second claim [2].", undefined, [1, 2]);
  const answer = page.locator("article").filter({ hasText: "First claim" });
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
  await expect(answer.getByRole("button", { name: "[2]", exact: true })).toBeVisible();
  await answer.getByRole("button", { name: "[2]", exact: true }).click();
  await openSources(page);
  const secondCard = page.getByRole("listitem").filter({ has: page.getByText("Repository: second-repo", { exact: true }) });
  await expect(secondCard).toContainText("indexed/second.py");
  await expect(secondCard).toContainText("Expanded source text for second.");
  expect(expandedRequests).toEqual(["/sources/second"]);
});

test("restored history displays saved provenance without activating composer scope", async ({ page }) => {
  const saved = source("saved", "knowledge_base/axios_corpus/code/Axios.js", "code", "axios", "Axios.request");
  await mockApi(page, [
    { role: "user", content: "What does Axios request do?" },
    { role: "assistant", content: "Saved claim [1].", citations: {
      indices: [1], sources: [saved], retrieval_mode: "vector", insufficient_evidence: false,
      filters: { repo: "axios", doc_type: "code" },
    } },
  ]);
  await page.goto(`/?conversation=${conversationId}`);
  await openSources(page);

  const card = page.getByRole("listitem").filter({ has: page.getByText("Repository: axios", { exact: true }) });
  await expect(card).toContainText("Source code");
  await expect(card).toContainText("Symbol: Axios.request");
  await expect(card).toContainText("Indexed path: knowledge_base/axios_corpus/code/Axios.js");
  await page.getByRole("button", { name: "Research scope" }).click();
  await expect(page.getByText("All sources", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Remove repository filter" })).toHaveCount(0);
});

test("historical snippet and provenance remain when current chunk expansion fails", async ({ page }) => {
  const saved = source("deleted", "archive/old-source.py", "code", "archive", "Old.call");
  await mockApi(page, [
    { role: "user", content: "Restore a saved answer" },
    { role: "assistant", content: "Snapshot [1].", citations: {
      indices: [1], sources: [saved], retrieval_mode: "vector", insufficient_evidence: false,
    } },
  ], ["deleted"]);
  await page.goto(`/?conversation=${conversationId}`);
  await openSources(page);
  const card = page.getByRole("listitem").filter({ hasText: "archive/old-source.py" });
  await expect(card).toContainText("Evidence excerpt for deleted.");
  await card.getByRole("button", { name: "Load full chunk" }).click();
  await expect(page.getByText(/Could not load source \(404\)\./)).toBeVisible();
  await expect(card).toContainText("Evidence excerpt for deleted.");
  await expect(card).toContainText("Repository: archive");
});

test("partial and interrupted output does not claim completed source provenance", async ({ page }) => {
  await mockApi(page);
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    body: `event: token\ndata: ${JSON.stringify({ token: "Partial answer only." })}\n\n`,
  }));
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain evidence");
  await page.getByRole("button", { name: "Ask" }).click();

  const answer = page.locator("article").filter({ hasText: "Partial answer only." });
  await expect(answer.getByRole("status")).toContainText("Response incomplete");
  await expect(answer.getByText(/^Sources \(/)).toHaveCount(0);
  await expect(answer.getByText(/Repository:|Source code|Indexed path:/)).toHaveCount(0);
});

test("long repository, symbol, and indexed path remain contained on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const longRepo = "repo" + "x".repeat(900);
  const longSymbol = "Symbol" + "y".repeat(500);
  const longPath = `indexed/${"segment".repeat(500)}.py`;
  await mockApi(page);
  await streamAnswer(page, [source("long", longPath, "code", longRepo, longSymbol)], "Long source [1].");
  await openSources(page);

  const card = page.getByRole("listitem").filter({ hasText: longRepo });
  await expect(card).toContainText(longPath);
  await expect(card).toContainText(longSymbol);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("source cards do not invent upstream links, downloads, or revision claims", async ({ page }) => {
  await mockApi(page);
  await streamAnswer(page, [source("no-url", "knowledge_base/example/code/example.py", "code")]);
  await openSources(page);
  const card = page.getByRole("listitem").filter({ hasText: "example.py" });
  await expect(card.getByRole("link")).toHaveCount(0);
  await expect(card.getByRole("button", { name: /download|github|revision|commit/i })).toHaveCount(0);
});

test("malformed historical source positions remain unmapped without shifting later citations", async ({ page }) => {
  const first = source("first", "archive/first.py", "code", "repo-a", "First.call");
  const third = source("third", "archive/third.py", "doc", "repo-c", null);
  await mockApi(page, [{ role: "user", content: "Compare evidence" }, {
    role: "assistant", content: "Evidence A [1]. Missing evidence [2]. Evidence C [3].", citations: {
      indices: [1, 2, 3], sources: [first, { malformed: true }, third], retrieval_mode: "vector", insufficient_evidence: false,
    },
  }]);
  await page.goto(`/?conversation=${conversationId}`);
  const answer = page.locator("article").filter({ hasText: "Evidence A" });
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
  await expect(answer).toContainText("[2]");
  await expect(answer.getByRole("button", { name: "[3]", exact: true })).toBeVisible();
  await openSources(page);
  const cards = page.locator("details").getByRole("listitem");
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0)).toContainText("archive/first.py");
  await expect(cards.nth(1)).toContainText("archive/third.py");
  await expect(cards.nth(1)).toContainText("[3]");
});

