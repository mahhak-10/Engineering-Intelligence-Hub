import { expect, test, type Page, type Route } from "@playwright/test";

const conversationA = "00000000-0000-0000-0000-000000000001";
const conversationB = "00000000-0000-0000-0000-000000000002";
const exactPath = "Src/HTTP Client/Keep_Case.ts";
const source = {
  id: "chunk-history",
  path: exactPath,
  heading: "HTTP Client",
  start_line: 10,
  end_line: 14,
  page_number: null,
  score: 0.73,
  score_metadata: {
    retrieval_mode: "hybrid",
    value: 0.73,
    metric: "cosine_similarity",
    ranking_metric: "reciprocal_rank_fusion",
    ranking_value: 0.031,
  },
  snippet: "Saved source passage.",
};

type SavedMessage = {
  role: "user" | "assistant";
  content: string;
  citations?: Record<string, unknown>;
};

type HistoryFixtures = Record<string, SavedMessage[]>;

async function mockApi(page: Page, history: HistoryFixtures = {}) {
  const chatRequests: Array<Record<string, unknown>> = [];
  await page.route("**/*", async (route: Route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    if (url.pathname === "/conversations" && method === "GET") {
      await route.fulfill({ json: { conversations: [
        { id: conversationA, title: "Thread A", preview: "First question", updated_at: "2026-11-20T00:00:00Z" },
        { id: conversationB, title: "Thread B", preview: "Second question", updated_at: "2026-11-19T00:00:00Z" },
      ] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationA}` || url.pathname === `/conversations/${conversationB}`) {
      const id = url.pathname.endsWith(conversationA) ? conversationA : conversationB;
      await route.fulfill({ json: { conversation_id: id, messages: history[id] ?? [] } });
      return;
    }
    if (url.pathname === "/filter-options/repos" || url.pathname === "/filter-options/paths") {
      await route.fulfill({ json: { items: ["axios", "requests"], has_more: false, next_cursor: null } });
      return;
    }
    if (url.pathname === "/chat/stream" && method === "POST") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      chatRequests.push(body);
      await route.fulfill({ status: 200, contentType: "text/event-stream", body:
        `event: token\ndata: ${JSON.stringify({ token: "New answer." })}\n\nevent: final\ndata: ${JSON.stringify({ citations: [], insufficient_evidence: false, sources: [], latency_ms: 1, context_truncated: false, conversation_id: conversationA, config: { mode: body.mode ?? "vector", top_k: body.top_k ?? 5, model: "mock", ...(body.filters ? { filters: body.filters } : { filters: {} }) } })}\n\n`,
      });
      return;
    }
    if (url.pathname.startsWith("/sources/") && method === "GET") {
      await route.fulfill({ json: { ...source, repo: "axios", type: "code", symbol: null, text: "Saved source passage." } });
      return;
    }
    if (/^\/(conversations|documents|chat|sources)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected mocked API request." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected external request." } });
  });
  return { chatRequests };
}

function scopedHistory(filters: unknown, extras: Record<string, unknown> = {}): SavedMessage[] {
  return [
    { role: "user", content: "How does the HTTP client work?" },
    { role: "assistant", content: "Saved answer [1].\n\n**Validated detail.**", citations: {
      indices: [1], sources: [source], retrieval_mode: "hybrid", insufficient_evidence: false,
      filters, ...extras,
    } },
  ];
}

test("restored answer shows exact historical scope while composer remains unfiltered", async ({ page }) => {
  const { chatRequests } = await mockApi(page, {
    [conversationA]: scopedHistory({ repo: "axios", doc_type: "code", source_path: exactPath }),
  });
  await page.goto(`/?conversation=${conversationA}`);
  const answer = page.locator("article").filter({ hasText: "Saved answer" });
  await expect(answer).toBeVisible();
  await expect(answer.getByRole("button", { name: "[1]" })).toBeVisible();
  await answer.getByRole("button", { name: "[1]" }).click();
  await expect(answer.getByText("Saved source passage.")).toBeVisible();
  await expect(answer.getByText("Cosine similarity: 0.730")).toBeVisible();
  await expect(answer.getByText("Ranked by reciprocal rank fusion: 0.031")).toBeVisible();
  await expect(answer.getByText("Validated detail.")).toBeVisible();
  await page.getByRole("button", { name: "Research scope" }).click();
  await expect(page.getByRole("region", { name: "Research scope" }).getByText("All sources")).toBeVisible();
  expect(chatRequests).toEqual([]);
  await expect(answer.getByText(new RegExp(`Applied scope: Repository: axios.*Document type: code.*${exactPath}`))).toBeVisible();
});

test("each restored answer retains its own scope and explicit empty scope means All sources", async ({ page }) => {
  const messages: SavedMessage[] = [
    ...scopedHistory({ repo: "axios" }),
    ...scopedHistory({}),
    ...scopedHistory({ source_path: exactPath }),
  ];
  const { chatRequests } = await mockApi(page, { [conversationA]: messages });
  await page.goto(`/?conversation=${conversationA}`);
  const articles = page.locator("article");
  await expect(articles.nth(1).getByText("Applied scope: Repository: axios")).toBeVisible();
  await expect(articles.nth(3).getByText("Applied scope: All sources")).toBeVisible();
  await expect(articles.nth(5).getByText(`Applied scope: File path: ${exactPath}`)).toBeVisible();
  expect(chatRequests).toEqual([]);
});

test("legacy missing scope remains unknown instead of being labeled All sources", async ({ page }) => {
  const legacy = scopedHistory(undefined);
  delete legacy[1].citations?.filters;
  const { chatRequests } = await mockApi(page, { [conversationA]: legacy });
  await page.goto(`/?conversation=${conversationA}`);
  const answer = page.locator("article").filter({ hasText: "Saved answer" });
  await expect(answer).toBeVisible();
  await expect(answer.getByText(/Applied scope:/)).toHaveCount(0);
  await expect(answer.getByText("Applied scope: All sources")).toHaveCount(0);
  expect(chatRequests).toEqual([]);
});

test.describe("malformed historical filters remain unknown", () => {
  for (const [label, filters] of [
    ["array", ["axios"]],
    ["string", "axios"],
    ["unknown document type", { doc_type: "binary" }],
    ["blank repository", { repo: "  " }],
    ["unknown key", { project: "axios" }],
  ] as const) {
    test(`${label} metadata does not discard the answer or claim unfiltered scope`, async ({ page }) => {
      const { chatRequests } = await mockApi(page, { [conversationA]: scopedHistory(filters) });
      await page.goto(`/?conversation=${conversationA}`);
      const answer = page.locator("article").filter({ hasText: "Saved answer" });
      await expect(answer).toBeVisible();
      await expect(answer.getByRole("button", { name: "[1]" })).toBeVisible();
      await expect(answer.getByText(/Applied scope:/)).toHaveCount(0);
      expect(chatRequests).toEqual([]);
    });
  }
});

test("scoped no-hit history keeps its abstention, source navigation, and historical scope", async ({ page }) => {
  const scoped = scopedHistory({ repo: "axios", source_path: exactPath });
  scoped[1].content = "No matching evidence was found within the selected source filters. [1]";
  scoped[1].citations = { ...scoped[1].citations, insufficient_evidence: true };
  const { chatRequests } = await mockApi(page, { [conversationA]: scoped });
  await page.goto(`/?conversation=${conversationA}`);
  const answer = page.locator("article").filter({ hasText: "No matching evidence" });
  await expect(answer.getByText("No sufficient evidence was found in the retrieved sources.")).toBeVisible();
  await answer.getByRole("button", { name: "[1]" }).click();
  await expect(answer.getByText("Saved source passage.")).toBeVisible();
  expect(chatRequests).toEqual([]);
  await expect(answer.getByText(/Applied scope: Repository: axios.*File path:/)).toBeVisible();
});

test("changing or clearing composer scope does not rewrite historical answer scope", async ({ page }) => {
  const { chatRequests } = await mockApi(page, { [conversationA]: scopedHistory({ repo: "axios" }) });
  await page.goto(`/?conversation=${conversationA}`);
  const answer = page.locator("article").filter({ hasText: "Saved answer" });
  await expect(answer).toBeVisible();
  await page.getByRole("button", { name: "Research scope" }).click();
  await page.getByRole("textbox", { name: "Search repositories" }).fill("requests");
  await page.getByRole("listbox", { name: "Repository options" }).getByRole("option", { name: "requests", exact: true }).click();
  await expect(answer.getByText("Applied scope: Repository: axios")).toBeVisible();
  await page.getByRole("button", { name: "Remove repository filter" }).click();
  await expect(answer.getByText("Applied scope: Repository: axios")).toBeVisible();
  expect(chatRequests).toEqual([]);
});

test("new unfiltered question after opening scoped history omits filters", async ({ page }) => {
  const { chatRequests } = await mockApi(page, { [conversationA]: scopedHistory({ repo: "axios" }) });
  await page.goto(`/?conversation=${conversationA}`);
  await expect(page.getByText("Saved answer [1].")).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("A new unfiltered follow-up");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("New answer.")).toBeVisible();
  expect(chatRequests).toHaveLength(1);
  expect(chatRequests[0]).not.toHaveProperty("filters");
  await expect(page.locator("article").filter({ hasText: "Saved answer" }).getByText("Applied scope: Repository: axios")).toBeVisible();
});

test("late history response cannot restore scope after switching conversations", async ({ page }) => {
  let releaseA!: () => void;
  const gateA = new Promise<void>((resolve) => { releaseA = resolve; });
  const historyA = scopedHistory({ repo: "axios" });
  historyA[1].content = "Thread A answer.";
  const historyB = scopedHistory({ repo: "requests" });
  historyB[1].content = "Thread B answer.";
  const { chatRequests } = await mockApi(page);
  await page.unrouteAll();
  await page.route("**/*", async (route: Route) => {
    const url = new URL(route.request().url());
    if (url.pathname === `/conversations/${conversationA}`) {
      await gateA;
      await route.fulfill({ json: { conversation_id: conversationA, messages: historyA } });
    } else if (url.pathname === `/conversations/${conversationB}`) {
      await route.fulfill({ json: { conversation_id: conversationB, messages: historyB } });
    } else if (url.pathname === "/conversations") {
      await route.fulfill({ json: { conversations: [
        { id: conversationA, title: "Thread A", preview: "First question", updated_at: "2026-11-20T00:00:00Z" },
        { id: conversationB, title: "Thread B", preview: "Second question", updated_at: "2026-11-19T00:00:00Z" },
      ] } });
    } else if (url.pathname.startsWith("/filter-options/")) {
      await route.fulfill({ json: { items: ["axios", "requests"], has_more: false, next_cursor: null } });
    } else if (url.pathname.startsWith("/chat/") || url.pathname.startsWith("/sources/")) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected API request." } });
    } else if (["localhost", "127.0.0.1"].includes(url.hostname)) await route.continue();
    else await route.fulfill({ status: 404 });
  });
  await page.goto(`/?conversation=${conversationA}`);
  await page.getByRole("button", { name: "Thread B Second question", exact: true }).click();
  await expect(page.getByText("Thread B answer.")).toBeVisible();
  releaseA();
  await expect(page.getByText("Thread A answer.")).toHaveCount(0);
  await expect(page.getByText("Thread B answer.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Research scope" })).toHaveCount(0);
  expect(chatRequests).toEqual([]);
});
