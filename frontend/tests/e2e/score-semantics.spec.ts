import { expect, test, type Page } from "@playwright/test";

const conversationId = "00000000-0000-0000-0000-000000000093";
const sourceOne = {
  id: "score-source-one",
  path: "docs/first.md",
  heading: "First source",
  start_line: 4,
  end_line: 8,
  page_number: null,
  score: 0.81,
  snippet: "First source excerpt.",
  score_metadata: {
    retrieval_mode: "vector",
    value: 0.81,
    metric: "cosine_similarity",
    ranking_metric: "cosine_similarity",
    ranking_value: 0.81,
  },
};

type ScoreSource = Omit<typeof sourceOne, "score_metadata"> & {
  score_metadata?: unknown;
};

declare global {
  interface Window {
    __scoreHistory?: { sources: ScoreSource[]; retrievalMode?: string };
  }
}

function finalPayload(mode: string, sources: unknown[], answer = "Supported claims [1] and [2].") {
  return {
    citations: sources.length > 1 ? [1, 2] : [1],
    insufficient_evidence: false,
    sources,
    latency_ms: 7,
    context_truncated: false,
    conversation_id: conversationId,
    config: { mode, top_k: 5, model: "mock-score-contract" },
    answer,
  };
}

async function mockBaseApi(page: Page) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: [
        { id: conversationId, title: "Score history", preview: "Inspect score labels", updated_at: "2026-11-20T00:00:00Z" },
      ] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      const history = await page.evaluate(() => window.__scoreHistory);
      await route.fulfill({ json: { conversation_id: conversationId, messages: [
        { role: "user", content: "Restore score history" },
        { role: "assistant", content: "Saved claim [1].", citations: {
          indices: [1], sources: history?.sources ?? [], retrieval_mode: history?.retrievalMode ?? "vector",
          insufficient_evidence: false,
        } },
      ] } });
      return;
    }
    if (url.pathname.startsWith("/sources/") && route.request().method() === "GET") {
      const id = decodeURIComponent(url.pathname.slice("/sources/".length));
      await route.fulfill({ json: {
        id, path: `docs/${id}.md`, repo: "eih", type: "doc", heading: null,
        page_number: null, symbol: null, start_line: null, end_line: null,
        text: `Expanded content for ${id}.`,
      } });
      return;
    }
    if (/^\/(conversations|documents|chat|sources)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected API request in score test." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected request in score test." } });
  });
}

async function streamAnswer(page: Page, mode: string, sources: unknown[], answer?: string) {
  const payload = finalPayload(mode, sources, answer);
  const sse = `event: token\ndata: ${JSON.stringify({ token: payload.answer })}\n\nevent: final\ndata: ${JSON.stringify(payload)}\n\n`;
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    body: sse,
  }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Retrieval" }).selectOption(mode);
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain source ranking");
  await page.getByRole("button", { name: "Ask" }).click();
}

async function openSourceCards(page: Page) {
  await page.getByText(/^Sources \(/).click();
}

test.beforeEach(async ({ page }) => {
  await mockBaseApi(page);
});

test("vector source card names cosine similarity and does not imply confidence", async ({ page }) => {
  await streamAnswer(page, "vector", [{ ...sourceOne, score_metadata: {
    retrieval_mode: "vector", value: 0.81, metric: "cosine_similarity",
    ranking_metric: "cosine_similarity", ranking_value: 0.81,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Cosine similarity: 0.810");
  await expect(article).not.toContainText(/confidence|%/i);
});

test("keyword source card identifies text rank rather than vector similarity", async ({ page }) => {
  await streamAnswer(page, "keyword", [{ ...sourceOne, score: 0.12, score_metadata: {
    retrieval_mode: "keyword", value: 0.12, metric: "ts_rank",
    ranking_metric: "ts_rank", ranking_value: 0.12,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Text rank (ts_rank): 0.120");
  await expect(article).not.toContainText(/cosine similarity|confidence|%/i);
});

test("hybrid source card distinguishes cosine similarity from RRF ordering", async ({ page }) => {
  await streamAnswer(page, "hybrid", [{ ...sourceOne, score_metadata: {
    retrieval_mode: "hybrid", value: 0.81, metric: "cosine_similarity",
    ranking_metric: "reciprocal_rank_fusion", ranking_value: 0.031,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Cosine similarity: 0.810");
  await expect(article).toContainText("Ranked by reciprocal rank fusion: 0.031");
  await expect(article).not.toContainText(/confidence|%/i);
});

test("missing or null score metadata is shown as unavailable", async ({ page }) => {
  await streamAnswer(page, "hybrid", [{ ...sourceOne, score: 0, score_metadata: {
    retrieval_mode: "hybrid", value: null, metric: "cosine_similarity",
    ranking_metric: "reciprocal_rank_fusion", ranking_value: null,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Score unavailable");
  await expect(article).not.toContainText(/confidence|%/i);
});

test("restored history keeps the explicit score metadata labels", async ({ page }) => {
  const hybridSource = { ...sourceOne, score_metadata: {
    retrieval_mode: "hybrid", value: 0.81, metric: "cosine_similarity",
    ranking_metric: "reciprocal_rank_fusion", ranking_value: 0.031,
  } };
  await page.addInitScript((source) => {
    window.__scoreHistory = { sources: [source], retrievalMode: "hybrid" };
  }, hybridSource);
  await page.goto(`/?conversation=${conversationId}`);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Saved claim" });
  await expect(article).toContainText("Cosine similarity: 0.810");
  await expect(article).toContainText("Ranked by reciprocal rank fusion: 0.031");
  await expect(article).not.toContainText(/confidence|%/i);
});

test("legacy saved sources with only a number do not get an invented metric", async ({ page }) => {
  await page.addInitScript((source) => {
    window.__scoreHistory = { sources: [source], retrievalMode: "hybrid" };
  }, { id: sourceOne.id, path: sourceOne.path, heading: sourceOne.heading, start_line: sourceOne.start_line,
    end_line: sourceOne.end_line, page_number: sourceOne.page_number, score: 0.91, snippet: sourceOne.snippet });
  await page.goto(`/?conversation=${conversationId}`);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Saved claim" });
  await expect(article).toContainText("Score metric unavailable: 0.910");
  await expect(article).not.toContainText(/cosine|rank|confidence|%/i);
});

test("invalid score semantics remain unavailable while citation order and source navigation stay intact", async ({ page }) => {
  const first = { ...sourceOne, id: "source-first", path: "docs/first.md", score_metadata: {
    retrieval_mode: "hybrid", value: null, metric: "unknown", ranking_metric: "unknown", ranking_value: null,
  } };
  const second = { ...sourceOne, id: "source-second", path: "docs/second.md", score: 0.7, score_metadata: {
    retrieval_mode: "hybrid", value: 0.7, metric: "cosine_similarity",
    ranking_metric: "reciprocal_rank_fusion", ranking_value: 0.02,
  } };
  await streamAnswer(page, "hybrid", [first, second]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  const cards = article.locator("details ul > li");
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0)).toContainText("docs/first.md");
  await expect(cards.nth(1)).toContainText("docs/second.md");
  await article.getByRole("button", { name: "[1]", exact: true }).click();
  await expect(cards.nth(0)).toContainText("Expanded content for source-first.");
  await expect(cards.nth(1)).not.toContainText("Expanded content");
  await expect(article).not.toContainText(/confidence|%/i);
});

test("incompatible mode and metric pairs are never presented as valid score semantics", async ({ page }) => {
  await streamAnswer(page, "keyword", [{ ...sourceOne, score_metadata: {
    retrieval_mode: "keyword", value: 0.81, metric: "cosine_similarity",
    ranking_metric: "ts_rank", ranking_value: 0.81,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Supported claims");
  await expect(article).toContainText("Score metric unavailable: 0.810");
  await expect(article).not.toContainText("Cosine similarity");
  await expect(article.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
});

test("vector metadata cannot claim a keyword or RRF metric", async ({ page }) => {
  await streamAnswer(page, "vector", [{ ...sourceOne, score_metadata: {
    retrieval_mode: "vector", value: 0.81, metric: "ts_rank",
    ranking_metric: "reciprocal_rank_fusion", ranking_value: 0.04,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Score metric unavailable: 0.810");
  await expect(article).not.toContainText(/Text rank|Ranked by reciprocal rank fusion/);
});

test("hybrid metadata with an incompatible ranking metric keeps valid cosine value only", async ({ page }) => {
  await streamAnswer(page, "hybrid", [{ ...sourceOne, score_metadata: {
    retrieval_mode: "hybrid", value: 0.81, metric: "cosine_similarity",
    ranking_metric: "ts_rank", ranking_value: 0.04,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Cosine similarity: 0.810");
  await expect(article).not.toContainText("Ranked by reciprocal rank fusion");
  await expect(article).not.toContainText("Text rank");
});

test("unknown mode or metric metadata stays neutral without dropping the answer or source", async ({ page }) => {
  await streamAnswer(page, "vector", [{ ...sourceOne, score_metadata: {
    retrieval_mode: "semantic_magic", value: 0.81, metric: "mystery_score",
    ranking_metric: "unknown_rank", ranking_value: 0.12,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Supported claims");
  await expect(article).toContainText("Score metric unavailable: 0.810");
  await expect(article).not.toContainText(/Cosine similarity|Text rank|confidence|%/i);
  await expect(article.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
});

test("malformed score metadata shapes do not invalidate streamed answers or sources", async ({ page }) => {
  await streamAnswer(page, "vector", [
    { ...sourceOne, id: "array-metadata", score_metadata: [] },
    { ...sourceOne, id: "string-metadata", score_metadata: "cosine_similarity" },
    { ...sourceOne, id: "object-metadata", score_metadata: { retrieval_mode: "vector", value: "0.81", metric: "cosine_similarity", ranking_metric: "cosine_similarity", ranking_value: true } },
  ]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Supported claims");
  const cards = article.locator("details ul > li");
  await expect(cards).toHaveCount(3);
  for (const card of await cards.all()) {
    await expect(card).toContainText("Score unavailable");
    await expect(card).not.toContainText("Cosine similarity");
  }
});

test("unknown historical retrieval mode does not get inferred from its conversation", async ({ page }) => {
  await page.addInitScript((source) => {
    window.__scoreHistory = { sources: [source], retrievalMode: "vector" };
  }, { ...sourceOne, score_metadata: {
    retrieval_mode: "old_mode", value: 0.81, metric: "cosine_similarity",
    ranking_metric: "cosine_similarity", ranking_value: 0.81,
  } });
  await page.goto(`/?conversation=${conversationId}`);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Saved claim" });
  await expect(article).toContainText("Saved claim");
  await expect(article).toContainText("Score metric unavailable: 0.810");
  await expect(article).not.toContainText("Cosine similarity");
});

test("numeric strings and booleans are rejected while finite zero and negative similarities remain valid", async ({ page }) => {
  await streamAnswer(page, "vector", [
    { ...sourceOne, id: "numeric-string", score_metadata: { retrieval_mode: "vector", value: "0.81", metric: "cosine_similarity", ranking_metric: "cosine_similarity", ranking_value: "0.81" } },
    { ...sourceOne, id: "boolean-value", score_metadata: { retrieval_mode: "vector", value: true, metric: "cosine_similarity", ranking_metric: "cosine_similarity", ranking_value: false } },
    { ...sourceOne, id: "zero-value", score_metadata: { retrieval_mode: "vector", value: 0, metric: "cosine_similarity", ranking_metric: "cosine_similarity", ranking_value: 0 } },
    { ...sourceOne, id: "negative-value", score_metadata: { retrieval_mode: "vector", value: -0.2, metric: "cosine_similarity", ranking_metric: "cosine_similarity", ranking_value: -0.2 } },
  ]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  const cards = article.locator("details ul > li");
  await expect(cards).toHaveCount(4);
  await expect(cards.nth(0)).toContainText("Score unavailable");
  await expect(cards.nth(1)).toContainText("Score unavailable");
  await expect(cards.nth(2)).toContainText("Cosine similarity: 0.000");
  await expect(cards.nth(3)).toContainText("Cosine similarity: -0.200");
});

test("hybrid RRF ranking remains visible when vector similarity is unavailable", async ({ page }) => {
  await streamAnswer(page, "hybrid", [{ ...sourceOne, score: 0, score_metadata: {
    retrieval_mode: "hybrid", value: null, metric: "cosine_similarity",
    ranking_metric: "reciprocal_rank_fusion", ranking_value: 0.02,
  } }]);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Supported claims" });
  await expect(article).toContainText("Score unavailable");
  await expect(article).toContainText("Ranked by reciprocal rank fusion: 0.020");
});

test("malformed score metadata restored from history preserves citation navigation", async ({ page }) => {
  await page.addInitScript((source) => {
    window.__scoreHistory = { sources: [source], retrievalMode: "hybrid" };
  }, { ...sourceOne, score_metadata: ["hybrid", "cosine_similarity"] });
  await page.goto(`/?conversation=${conversationId}`);
  await openSourceCards(page);

  const article = page.locator("article").filter({ hasText: "Saved claim" });
  await expect(article).toContainText("Saved claim");
  await expect(article).toContainText("Score unavailable");
  await article.getByRole("button", { name: "[1]", exact: true }).click();
  await expect(article).toContainText(`Expanded content for ${sourceOne.id}.`);
});

