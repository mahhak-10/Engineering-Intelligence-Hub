import { expect, test, type Page, type Route } from "@playwright/test";

const conversationA = "00000000-0000-0000-0000-000000000001";
const conversationB = "00000000-0000-0000-0000-000000000002";
const repos = ["axios", "requests", "repository-with-a-long-name"];
const paths = ["lib/adapters/http.js", "src/Client/File_Name.ts", "docs/guide.md"];

type DiscoveryResponse = {
  items: string[];
  has_more: boolean;
  next_cursor: string | null;
};

type MockOptions = {
  repoPage?: (url: URL, call: number) => DiscoveryResponse | Promise<DiscoveryResponse>;
  pathPage?: (url: URL, call: number) => DiscoveryResponse | Promise<DiscoveryResponse>;
  conversations?: Array<{ id: string; title: string; preview: string; updated_at: string }>;
  history?: Record<string, unknown[]>;
  noHit?: boolean;
  appliedFilters?: unknown;
};

async function mockApi(page: Page, options: MockOptions = {}) {
  const discoveryRequests: Array<{ path: string; url: string }> = [];
  const chatRequests: Array<Record<string, unknown>> = [];
  const calls = { repos: 0, paths: 0 };

  await page.route("**/*", async (route: Route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    if (url.pathname === "/conversations" && method === "GET") {
      await route.fulfill({ json: { conversations: options.conversations ?? [] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationA}` && method === "GET") {
      await route.fulfill({ json: { conversation_id: conversationA, messages: options.history?.[conversationA] ?? [] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationB}` && method === "GET") {
      await route.fulfill({ json: { conversation_id: conversationB, messages: options.history?.[conversationB] ?? [] } });
      return;
    }
    if (url.pathname === "/filter-options/repos" && method === "GET") {
      calls.repos += 1;
      discoveryRequests.push({ path: "repos", url: url.toString() });
      let result: DiscoveryResponse;
      try {
        result = await (options.repoPage?.(url, calls.repos)
          ?? { items: repos, has_more: false, next_cursor: null });
      } catch {
        await route.abort();
        return;
      }
      await route.fulfill({ json: result });
      return;
    }
    if (url.pathname === "/filter-options/paths" && method === "GET") {
      calls.paths += 1;
      discoveryRequests.push({ path: "paths", url: url.toString() });
      let result: DiscoveryResponse;
      try {
        result = await (options.pathPage?.(url, calls.paths)
          ?? { items: paths, has_more: false, next_cursor: null });
      } catch {
        await route.abort();
        return;
      }
      await route.fulfill({ json: result });
      return;
    }
    if (url.pathname === "/chat/stream" && method === "POST") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      chatRequests.push(body);
      const filters = body.filters as Record<string, string> | undefined;
      const noHit = options.noHit && Boolean(filters && Object.keys(filters).length);
      const final = {
        citations: [],
        insufficient_evidence: Boolean(noHit),
        sources: [],
        latency_ms: 3,
        context_truncated: false,
        conversation_id: conversationA,
        config: {
          mode: body.mode ?? "vector",
          top_k: body.top_k ?? 5,
          model: "mock-model",
          ...(Object.hasOwn(options, "appliedFilters") ? { filters: options.appliedFilters } : filters ? { filters } : {}),
        },
      };
      const answer = noHit
        ? "No matching evidence was found within the selected source filters. Try changing or clearing the filters to broaden your search."
        : "Mock answer.";
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: `event: token\ndata: ${JSON.stringify({ token: answer })}\n\nevent: final\ndata: ${JSON.stringify(final)}\n\n`,
      });
      return;
    }
    if (/^\/(conversations|documents|chat|sources)(\/|$)/.test(url.pathname)) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected mocked API request." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && url.port === "3399") {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected external or unmocked request." } });
  });

  return { discoveryRequests, chatRequests, calls };
}

async function openScope(page: Page) {
  await page.getByRole("button", { name: "Research scope" }).click();
  await expect(page.getByRole("region", { name: "Research scope" })).toBeVisible();
}

async function chooseRepo(page: Page, value: string) {
  await page.getByRole("textbox", { name: "Search repositories" }).fill(value);
  await page.getByRole("option", { name: value, exact: true }).click();
}

async function choosePath(page: Page, search: string, exactPath: string) {
  await page.getByRole("textbox", { name: "Search file paths" }).fill(search);
  await page.getByRole("option", { name: exactPath, exact: true }).click();
}

async function submitQuestion(page: Page, expectedAnswer = "Mock answer.") {
  await page.getByRole("textbox", { name: "Your question" }).fill("How does the adapter work?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText(expectedAnswer)).toBeVisible();
}

test("default request omits filters and keeps the existing retrieval settings", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await submitQuestion(page);
  expect(mocks.chatRequests).toHaveLength(1);
  expect(mocks.chatRequests[0]).not.toHaveProperty("filters");
  expect(mocks.chatRequests[0]).toMatchObject({ mode: "vector", top_k: 5 });
});

test("scope panel exposes accessible controls without submitting chat", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await openScope(page);
  await expect(page.getByRole("combobox", { name: "Repository" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Document type" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "File path" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Clear all filters" })).toBeVisible();
  expect(mocks.chatRequests).toEqual([]);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("repository-only scope is discovered from the API and sent exactly", async ({ page }) => {
  const mocks = await mockApi(page, { repoPage: async () => ({ items: ["repo-from-discovery"], has_more: false, next_cursor: null }) });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "repo-from-discovery");
  expect(mocks.discoveryRequests.some(({ path }) => path === "repos")).toBe(true);
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ repo: "repo-from-discovery" });
});

test("document type alone sends the supported enum value", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await page.getByRole("combobox", { name: "Document type" }).selectOption("incident");
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ doc_type: "incident" });
});

test("document type selector exposes exactly the fixed supported enum", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await openScope(page);
  const options = await page.getByRole("combobox", { name: "Document type" }).locator("option").evaluateAll(
    (items) => items.map((item) => (item as HTMLOptionElement).value),
  );
  expect(options).toEqual(["", "doc", "code", "issue", "incident"]);
});

test("path discovery selection submits the exact stored path, not the search text", async ({ page }) => {
  const exactPath = "src/Client/File_Name.ts";
  const mocks = await mockApi(page, { pathPage: async () => ({ items: [exactPath], has_more: false, next_cursor: null }) });
  await page.goto("/");
  await openScope(page);
  await choosePath(page, "File", exactPath);
  expect(mocks.discoveryRequests.some(({ path }) => path === "paths")).toBe(true);
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ source_path: exactPath });
});

test("combined filters, retrieval mode, and top_k are preserved in the submitted request", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("combobox", { name: "Document type" }).selectOption("code");
  await choosePath(page, "http.js", "lib/adapters/http.js");
  await page.getByRole("combobox", { name: "Retrieval" }).selectOption("hybrid");
  await submitQuestion(page);
  expect(mocks.chatRequests[0]).toMatchObject({
    mode: "hybrid",
    top_k: 5,
    filters: { repo: "axios", doc_type: "code", source_path: "lib/adapters/http.js" },
  });
});

test("removing repository scope also clears a path selected within that repository", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await choosePath(page, "http.js", "lib/adapters/http.js");
  await page.getByRole("button", { name: "Remove repository filter" }).click();
  await expect(page.getByText("lib/adapters/http.js")).toHaveCount(0);
  const chatRequestPromise = page.waitForRequest((request) => new URL(request.url()).pathname === "/chat/stream");
  await submitQuestion(page);
  const chatRequest = await chatRequestPromise;
  expect(chatRequest.postDataJSON()).not.toHaveProperty("filters");
});

test("removing one active filter preserves the other scope values", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("combobox", { name: "Document type" }).selectOption("code");
  await page.getByRole("button", { name: "Remove repository filter" }).click();
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ doc_type: "code" });
});

test("Clear all filters restores unfiltered requests", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("combobox", { name: "Document type" }).selectOption("issue");
  await page.getByRole("button", { name: "Clear all filters" }).click();
  await submitQuestion(page);
  expect(mocks.chatRequests[0]).not.toHaveProperty("filters");
});

test("manual blank path is not an active filter and changing scope does not submit", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Search file paths" }).fill("   ");
  await page.getByRole("combobox", { name: "Document type" }).selectOption("code");
  expect(mocks.chatRequests).toEqual([]);
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ doc_type: "code" });
});

test("manual exact path entry preserves case and special characters", async ({ page }) => {
  const exactPath = "Repo_X/src/Part%_Name\\File.py";
  const mocks = await mockApi(page, { pathPage: async () => ({ items: [], has_more: false, next_cursor: null }) });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Exact file path" }).fill(exactPath);
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ source_path: exactPath });
});

test("repository search is bounded, blank search is omitted, and discovery uses a bounded page size", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  const search = page.getByRole("textbox", { name: "Search repositories" });
  await search.fill("   ");
  await search.fill("x".repeat(160));
  await expect.poll(() => mocks.discoveryRequests.some(({ path }) => path === "repos")).toBe(true);
  const url = new URL(mocks.discoveryRequests.filter(({ path }) => path === "repos").at(-1)!.url);
  expect((url.searchParams.get("search") ?? "").length).toBeLessThanOrEqual(128);
  expect(Number(url.searchParams.get("limit"))).toBeGreaterThanOrEqual(1);
  expect(Number(url.searchParams.get("limit"))).toBeLessThanOrEqual(100);
  expect(url.searchParams.get("search")).not.toBe("");
});

test("repository load more passes its cursor and appends options without duplicates", async ({ page }) => {
  const mocks = await mockApi(page, {
    repoPage: async (_url, call) => call === 1
      ? { items: ["repo-a", "repo-b"], has_more: true, next_cursor: "cursor / with?chars" }
      : { items: ["repo-b", "repo-c"], has_more: false, next_cursor: null },
  });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Search repositories" }).focus();
  await expect(page.getByRole("option", { name: "repo-a", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Load more repositories" }).click();
  await expect(page.getByRole("option", { name: "repo-c", exact: true })).toBeVisible();
  await expect(page.getByRole("option", { name: "repo-b", exact: true })).toHaveCount(1);
  const lastUrl = new URL(mocks.discoveryRequests.filter(({ path }) => path === "repos").at(-1)!.url);
  expect(lastUrl.searchParams.get("cursor")).toBe("cursor / with?chars");
});

test("path options are scoped by repository and type and reset on scope changes", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("combobox", { name: "Document type" }).selectOption("code");
  await page.getByRole("textbox", { name: "Search file paths" }).fill("adapter");
  await expect.poll(() => mocks.discoveryRequests.some(({ path, url }) => path === "paths" && new URL(url).searchParams.get("search") === "adapter")).toBe(true);
  const pathUrl = new URL(mocks.discoveryRequests.filter(({ path }) => path === "paths").at(-1)!.url);
  expect(pathUrl.searchParams.get("repo")).toBe("axios");
  expect(pathUrl.searchParams.get("doc_type")).toBe("code");
  expect(pathUrl.searchParams.get("search")).toBe("adapter");
  await page.getByRole("combobox", { name: "Document type" }).selectOption("issue");
  await expect(page.getByRole("textbox", { name: "Search file paths" })).toHaveValue("");
  expect(mocks.discoveryRequests.filter(({ path }) => path === "paths").length).toBeGreaterThan(1);
});

test("changing only path search resets its cursor and omits blank search", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  const search = page.getByRole("textbox", { name: "Search file paths" });
  await search.fill("alpha");
  await expect.poll(() => mocks.discoveryRequests.some(({ path }) => path === "paths")).toBe(true);
  await search.fill("   ");
  const pathRequests = mocks.discoveryRequests.filter(({ path }) => path === "paths");
  expect(pathRequests.some(({ url }) => new URL(url).searchParams.get("search") === "")).toBe(false);
  await search.fill("beta");
  await expect.poll(() => mocks.discoveryRequests.filter(({ path }) => path === "paths").length).toBeGreaterThanOrEqual(2);
  const latest = new URL(mocks.discoveryRequests.filter(({ path }) => path === "paths").at(-1)!.url);
  expect(latest.searchParams.get("search")).toBe("beta");
  expect(latest.searchParams.has("cursor")).toBe(false);
});

test("load more paths uses a long encoded cursor and does not duplicate suggestions", async ({ page }) => {
  const cursor = `folder/${"long-segment".repeat(60)}?x=%_\\`;
  const mocks = await mockApi(page, {
    pathPage: async (_url, call) => call === 1
      ? { items: ["src/a.ts", "src/b.ts"], has_more: true, next_cursor: cursor }
      : { items: ["src/b.ts", "src/c.ts"], has_more: false, next_cursor: null },
  });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Search file paths" }).focus();
  await expect(page.getByRole("option", { name: "src/a.ts", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Load more paths" }).click();
  await expect(page.getByRole("option", { name: "src/c.ts", exact: true })).toBeVisible();
  await expect(page.getByRole("option", { name: "src/b.ts", exact: true })).toHaveCount(1);
  const url = new URL(mocks.discoveryRequests.filter(({ path }) => path === "paths").at(-1)!.url);
  expect(url.searchParams.get("cursor")).toBe(cursor);
});

test("empty discovery options and malformed discovery payloads show recoverable states", async ({ page }) => {
  let fail = true;
  const mocks = await mockApi(page, {
    repoPage: async () => {
      if (fail) throw new Error("mock discovery failure");
      return { items: [], has_more: false, next_cursor: null };
    },
  });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Search repositories" }).focus();
  await expect(page.getByRole("alert").filter({ hasText: /repository/i })).toBeVisible();
  fail = false;
  await page.getByRole("button", { name: "Retry repositories" }).click();
  await expect(page.getByText(/no repositories/i)).toBeVisible();
  expect(mocks.calls.repos).toBeGreaterThanOrEqual(2);
});

test("malformed discovery response shows an error without crashing the chat", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await mockApi(page, {
    repoPage: async () => ({ items: "not-an-array", has_more: "yes", next_cursor: 7 } as unknown as DiscoveryResponse),
  });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Search repositories" }).focus();
  await expect(page.getByRole("alert").filter({ hasText: /repository/i })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Ask your engineering corpus" })).toBeVisible();
  expect(pageErrors).toEqual([]);
});

test("stale repository search results cannot replace a newer search", async ({ page }) => {
  let releaseOld!: () => void;
  let releaseNew!: () => void;
  const oldGate = new Promise<void>((resolve) => { releaseOld = resolve; });
  const newGate = new Promise<void>((resolve) => { releaseNew = resolve; });
  const mocks = await mockApi(page, {
    repoPage: async (url) => {
      const query = url.searchParams.get("search");
      if (query === "old") await oldGate;
      if (query === "new") await newGate;
      return { items: [query === "old" ? "old-result" : "new-result"], has_more: false, next_cursor: null };
    },
  });
  await page.goto("/");
  await openScope(page);
  const search = page.getByRole("textbox", { name: "Search repositories" });
  await search.fill("old");
  await page.waitForRequest((request) => new URL(request.url()).searchParams.get("search") === "old");
  await search.fill("new");
  await page.waitForRequest((request) => new URL(request.url()).searchParams.get("search") === "new");
  releaseNew();
  await expect(page.getByRole("option", { name: "new-result", exact: true })).toBeVisible();
  releaseOld();
  await expect(page.getByRole("option", { name: "old-result", exact: true })).toHaveCount(0);
  expect(mocks.calls.repos).toBeGreaterThanOrEqual(2);
});

test("stale path responses cannot restore suggestions after repository changes or Clear all", async ({ page }) => {
  let releaseOld!: () => void;
  const oldGate = new Promise<void>((resolve) => { releaseOld = resolve; });
  await mockApi(page, {
    pathPage: async (url) => {
      const repo = url.searchParams.get("repo");
      if (repo === "axios") await oldGate;
      return { items: [repo === "axios" ? "axios-old.ts" : "requests-new.ts"], has_more: false, next_cursor: null };
    },
  });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("textbox", { name: "Search file paths" }).fill("old");
  await page.waitForRequest((request) => new URL(request.url()).pathname === "/filter-options/paths"
    && new URL(request.url()).searchParams.get("repo") === "axios");
  await page.getByRole("button", { name: "Clear all filters" }).click();
  releaseOld();
  await expect(page.getByRole("option", { name: "axios-old.ts", exact: true })).toHaveCount(0);
});

test("stale path results for an old document type are ignored", async ({ page }) => {
  let releaseOld!: () => void;
  const oldGate = new Promise<void>((resolve) => { releaseOld = resolve; });
  await mockApi(page, {
    pathPage: async (url) => {
      const type = url.searchParams.get("doc_type");
      if (type === "code") await oldGate;
      return { items: [type === "code" ? "code-old.py" : "incident-new.md"], has_more: false, next_cursor: null };
    },
  });
  await page.goto("/");
  await openScope(page);
  const docType = page.getByRole("combobox", { name: "Document type" });
  await docType.selectOption("code");
  await page.getByRole("textbox", { name: "Search file paths" }).fill("file");
  await page.waitForRequest((request) => new URL(request.url()).pathname === "/filter-options/paths"
    && new URL(request.url()).searchParams.get("doc_type") === "code");
  await docType.selectOption("incident");
  await expect(page.getByRole("option", { name: "incident-new.md", exact: true })).toBeVisible();
  releaseOld();
  await expect(page.getByRole("option", { name: "code-old.py", exact: true })).toHaveCount(0);
});

test("repeated load more activation cannot duplicate requests or options", async ({ page }) => {
  const mocks = await mockApi(page, {
    repoPage: async (_url, call) => call === 1
      ? { items: ["repo-a"], has_more: true, next_cursor: "repo-a" }
      : { items: ["repo-b"], has_more: false, next_cursor: null },
  });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Search repositories" }).focus();
  await expect(page.getByRole("option", { name: "repo-a", exact: true })).toBeVisible();
  const loadMore = page.getByRole("button", { name: "Load more repositories" });
  await loadMore.dblclick();
  await expect(page.getByRole("option", { name: "repo-b", exact: true })).toBeVisible();
  expect(mocks.calls.repos).toBe(2);
  await expect(page.getByRole("option", { name: "repo-b", exact: true })).toHaveCount(1);
});

test("non-progressing discovery cursors stop pagination and show a recoverable error", async ({ page }) => {
  const mocks = await mockApi(page, {
    repoPage: async (_url, call) => call === 1
      ? { items: ["repo-a"], has_more: true, next_cursor: "cursor-a" }
      : { items: ["repo-b"], has_more: true, next_cursor: "cursor-a" },
  });
  await page.goto("/");
  await openScope(page);
  await expect(page.getByRole("option", { name: "repo-a", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Load more repositories" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /pagination did not advance/i })).toBeVisible();
  await expect(page.getByRole("button", { name: "Load more repositories" })).toHaveCount(0);
  expect(mocks.calls.repos).toBe(2);
});

test("failed refresh does not remove a previously selected scope", async ({ page }) => {
  let fail = false;
  const mocks = await mockApi(page, {
    repoPage: async () => {
      if (fail) throw new Error("temporary repository discovery failure");
      return { items: ["axios"], has_more: false, next_cursor: null };
    },
  });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  fail = true;
  await page.getByRole("textbox", { name: "Search repositories" }).fill("axios ");
  await expect(page.getByRole("alert").filter({ hasText: /repository/i })).toBeVisible();
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ repo: "axios" });
});

test("new chat and saved-conversation switching reset composer scope", async ({ page }) => {
  const mocks = await mockApi(page, {
    conversations: [
      { id: conversationA, title: "Thread A", preview: "Question A", updated_at: "2026-11-20T00:00:00Z" },
      { id: conversationB, title: "Thread B", preview: "Question B", updated_at: "2026-11-19T00:00:00Z" },
    ],
    history: { [conversationA]: [{ role: "user", content: "Question A" }], [conversationB]: [{ role: "user", content: "Question B" }] },
  });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByText("axios", { exact: true })).toHaveCount(0);
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("button", { name: "Thread B Question B", exact: true }).click();
  await expect(page.getByRole("article").getByText("Question B")).toBeVisible();
  await expect(page.getByText("axios", { exact: true })).toHaveCount(0);
  expect(mocks.chatRequests).toEqual([]);
});

test("filters remain selected for follow-ups within the same conversation", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await submitQuestion(page);
  await page.getByRole("textbox", { name: "Your question" }).fill("What about retries?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("Mock answer.")).toHaveCount(2);
  expect(mocks.chatRequests[0].filters).toEqual({ repo: "axios" });
  expect(mocks.chatRequests[1].filters).toEqual({ repo: "axios" });
});

test("filters are captured at submission and composer changes do not rewrite an active request", async ({ page }) => {
  let finishStream!: () => void;
  const gate = new Promise<void>((resolve) => { finishStream = resolve; });
  const mocks = await mockApi(page);
  await page.unrouteAll();
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/chat/stream" && route.request().method() === "POST") {
      mocks.chatRequests.push(route.request().postDataJSON() as Record<string, unknown>);
      await gate;
      const body = route.request().postDataJSON() as Record<string, unknown>;
      await route.fulfill({ status: 200, contentType: "text/event-stream", body: `event: token\ndata: ${JSON.stringify({ token: "Mock answer." })}\n\nevent: final\ndata: ${JSON.stringify({ citations: [], insufficient_evidence: false, sources: [], latency_ms: 1, context_truncated: false, conversation_id: conversationA, config: { mode: body.mode ?? "vector", top_k: body.top_k ?? 5, model: "mock" } })}\n\n` });
      return;
    }
    if (url.pathname === "/conversations") {
      await route.fulfill({ json: { conversations: [] } });
      return;
    }
    if (url.pathname === "/filter-options/repos" || url.pathname === "/filter-options/paths") {
      await route.fulfill({ json: { items: url.pathname.endsWith("/repos") ? ["axios"] : paths, has_more: false, next_cursor: null } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && url.port === "3399") return route.continue();
    await route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain adapters");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect.poll(() => mocks.chatRequests.length).toBe(1);
  await page.getByRole("button", { name: "Remove repository filter" }).click();
  expect(mocks.chatRequests[0].filters).toEqual({ repo: "axios" });
  finishStream();
  await expect(page.getByText("Mock answer.")).toBeVisible();
});

test("completed answer displays the applied request scope, not later composer selections", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await submitQuestion(page);
  await chooseRepo(page, "requests");
  const answer = page.locator("article").filter({ hasText: "Mock answer." });
  await expect(answer.getByText("Repository: axios")).toBeVisible();
  await expect(answer.getByText("Repository: requests")).toHaveCount(0);
  expect(mocks.chatRequests[0].filters).toEqual({ repo: "axios" });
});

test("malformed applied-scope metadata does not discard an otherwise valid answer", async ({ page }) => {
  await mockApi(page, { appliedFilters: { repo: ["invalid"] } });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, "axios");
  await submitQuestion(page);
  const answer = page.locator("article").filter({ hasText: "Mock answer." });
  await expect(answer).toBeVisible();
  await expect(answer.getByText(/Applied scope:/)).toHaveCount(0);
  await expect(answer.getByText("All sources")).toHaveCount(0);
});

test("scoped no-hit response displays abstention without an unfiltered retry", async ({ page }) => {
  const mocks = await mockApi(page, { noHit: true });
  await page.goto("/");
  await openScope(page);
  await page.getByRole("combobox", { name: "Document type" }).selectOption("incident");
  await submitQuestion(page, "No matching evidence was found within the selected source filters. Try changing or clearing the filters to broaden your search.");
  await expect(page.getByText("No sufficient evidence was found in the retrieved sources.")).toBeVisible();
  expect(mocks.chatRequests).toHaveLength(1);
  expect(mocks.chatRequests[0].filters).toEqual({ doc_type: "incident" });
});

test("scope selectors and chips remain keyboard operable and mobile content does not overflow", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.setViewportSize({ width: 320, height: 650 });
  await page.goto("/");
  await page.getByRole("button", { name: "Research scope" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("region", { name: "Research scope" })).toBeVisible();
  await page.getByRole("combobox", { name: "Document type" }).focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("combobox", { name: "Document type" })).toHaveValue("doc");
  await expect(page.getByRole("button", { name: "Remove document type filter" })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(mocks.chatRequests).toEqual([]);
});

test("Escape closes a selector and restores focus to its trigger", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await openScope(page);
  const repository = page.getByRole("combobox", { name: "Repository" });
  const search = page.getByRole("textbox", { name: "Search repositories" });
  await search.focus();
  await page.keyboard.press("Escape");
  await expect(repository).toHaveAttribute("aria-expanded", "false");
  await expect(repository).toBeFocused();
});

test("long exact discovery values remain usable across request filters", async ({ page }) => {
  const longRepo = `Repo_${"r".repeat(60)}`;
  const longPath = `src/${"segment/".repeat(100)}Keep_Case.ts`;
  const mocks = await mockApi(page, {
    repoPage: () => ({ items: [longRepo], has_more: false, next_cursor: null }),
    pathPage: () => ({ items: [longPath], has_more: false, next_cursor: null }),
  });
  await page.goto("/");
  await openScope(page);
  await chooseRepo(page, longRepo);
  await choosePath(page, "Keep_Case", longPath);
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ repo: longRepo, source_path: longPath });
});

test("manual exact paths above the old limit retain exact characters in the request", async ({ page }) => {
  const mocks = await mockApi(page);
  const path = `Src/Keep_Case_${"folder/".repeat(120)}file.ts`;
  await page.goto("/");
  await openScope(page);
  await page.getByRole("textbox", { name: "Exact file path" }).fill(path);
  await submitQuestion(page);
  expect(mocks.chatRequests[0].filters).toEqual({ source_path: path });
});

test("discovery values above the request bound are visibly disabled", async ({ page }) => {
  const unsupportedRepo = `Repo_${"r".repeat(1025)}`;
  const unsupportedPath = `src/${"segment/".repeat(2100)}`;
  await mockApi(page, {
    repoPage: () => ({ items: [unsupportedRepo], has_more: false, next_cursor: null }),
    pathPage: () => ({ items: [unsupportedPath], has_more: false, next_cursor: null }),
  });
  await page.goto("/");
  await openScope(page);
  const repoOption = page.getByRole("listbox", { name: "Repository options" }).getByRole("option", { name: /too long to use as a filter/ });
  const pathOption = page.getByRole("listbox", { name: "File path options" }).getByRole("option", { name: /too long to use as a filter/ });
  await expect(repoOption).toBeDisabled();
  await expect(repoOption).toHaveAttribute("aria-disabled", "true");
  await expect(pathOption).toBeDisabled();
  await expect(pathOption).toHaveAttribute("aria-disabled", "true");
});

test("manual path beyond the request bound blocks chat with an explicit error", async ({ page }) => {
  const mocks = await mockApi(page);
  await page.goto("/");
  await openScope(page);
  const tooLong = `src/${"segment/".repeat(2100)}`;
  await page.getByRole("textbox", { name: "Exact file path" }).fill(tooLong);
  await expect(page.getByText("This exact path exceeds 4,096 characters and cannot be used as a filter.")).toBeVisible();
  await page.getByRole("textbox", { name: "Your question" }).fill("Question?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("File path filter exceeds 4,096 characters and cannot be submitted.")).toBeVisible();
  expect(mocks.chatRequests).toEqual([]);
});

