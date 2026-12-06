import { expect, test } from "@playwright/test";

function isApiRequestUrl(value: string) {
  return /^\/(conversations|documents|chat|sources)(\/|$)/.test(new URL(value).pathname);
}
const conversationId = "00000000-0000-0000-0000-000000000001";
const secondConversationId = "00000000-0000-0000-0000-000000000002";
const libraryFixture = [
  { document_id: "doc-beta", source_path: "uploads/beta-notes.txt", status: "queued", error_message: null, page_count: null, updated_at: "2026-11-16T12:00:00Z" },
  { document_id: "doc-delta", source_path: "uploads/delta-indexing.md", status: "indexing", error_message: null, page_count: null, updated_at: "2026-11-14T12:00:00Z" },
  { document_id: "doc-alpha", source_path: "uploads/Alpha-Guide.md", status: "ready", error_message: null, page_count: null, updated_at: "2026-11-17T12:00:00Z" },
  { document_id: "doc-gamma", source_path: "uploads/Gamma-Error.pdf", status: "failed", error_message: "Parse failed", page_count: null, updated_at: "2026-11-15T12:00:00Z" },
];

test.beforeEach(async ({ page }) => {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/conversations" && route.request().method() === "GET") {
      await route.fulfill({ json: { conversations: [{ id: conversationId, title: "Requests chat", preview: "How do timeouts work?", updated_at: "2026-11-16T00:00:00Z" }] } });
      return;
    }
    if (url.pathname === `/conversations/${conversationId}` && route.request().method() === "GET") {
      await route.fulfill({ json: { conversation_id: conversationId, messages: [{ role: "user", content: "How do timeouts work?" }, { role: "assistant", content: "Stored answer from the selected conversation.", citations: { indices: [], sources: [] } }] } });
      return;
    }
    if (url.pathname === "/documents" && route.request().method() === "GET") {
      await route.fulfill({ json: { documents: [] } });
      return;
    }
    if (isApiRequestUrl(route.request().url())) {
      await route.fulfill({ status: 404, json: { detail: "Unexpected API request in UI smoke test." } });
      return;
    }
    if (["localhost", "127.0.0.1"].includes(url.hostname) && ["3000", "3200", "3399", "3417"].includes(url.port)) {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 404, json: { detail: "Unexpected API request in UI smoke test." } });
  });
});

test("homepage renders the chat controls and expected content without browser/API errors", async ({ page }) => {
  const consoleErrors: string[] = [];
  const failedRequests: string[] = [];
  const badApiResponses: string[] = [];
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => consoleErrors.push(error.message));
  page.on("requestfailed", (request) => {
    if (isApiRequestUrl(request.url())) failedRequests.push(`${request.method()} ${request.url()}`);
  });
  page.on("response", (response) => {
    if (isApiRequestUrl(response.url()) && response.status() >= 400) {
      badApiResponses.push(`${response.status()} ${response.url()}`);
    }
  });

  await page.goto("/");
  await expect(page).toHaveTitle("Engineering Intelligence Hub");
  await expect(page.getByRole("heading", { name: "Ask your engineering corpus" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Your question" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Retrieval" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Ask" })).toBeDisabled();
  await expect(page.getByText("What would you like to understand?")).toBeVisible();
  await expect.poll(() => page.evaluate(() => performance.getEntriesByType("resource").filter((entry) => { try { return /^\/(conversations|documents)(\/|$)/.test(new URL(entry.name).pathname); } catch { return false; } }).length)).toBeGreaterThan(0);

  expect(consoleErrors).toEqual([]);
  expect(failedRequests).toEqual([]);
  expect(badApiResponses).toEqual([]);
});

test("saved answers retain their own historical retrieval modes when the selector changes", async ({ page }) => {
  const source = { id: "chunk-history", path: "src/history.py", repo: "eih", type: "code", heading: "History", page_number: null, start_line: 1, end_line: 2, score: 0.91, snippet: "Saved source" };
  await page.route(`**/conversations/${conversationId}`, async (route) => route.fulfill({ json: {
    conversation_id: conversationId,
    messages: [
      { role: "user", content: "What is saved?" },
      { role: "assistant", content: "Vector answer [1].", citations: { indices: [1], sources: [source], retrieval_mode: "vector", insufficient_evidence: true } },
      { role: "assistant", content: "Identifier answer.", citations: { indices: [], sources: [], retrieval_mode: "keyword_identifier", insufficient_evidence: false } },
      { role: "assistant", content: "Legacy answer.", citations: { indices: [], sources: [] } },
    ],
  } }));
  const mutations: string[] = [];
  page.on("request", (request) => {
    if (["POST", "PATCH", "DELETE"].includes(request.method())) mutations.push(`${request.method()} ${new URL(request.url()).pathname}`);
  });

  await page.goto(`/?conversation=${conversationId}`);
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
  await expect(page.getByText("Retrieval mode: keyword_identifier")).toBeVisible();
  await expect(page.getByText("Retrieval mode: Historical mode unavailable")).toBeVisible();
  const abstainedMessage = page.locator("article").filter({ hasText: "Vector answer" });
  const sufficientMessage = page.locator("article").filter({ hasText: "Identifier answer" });
  const legacyMessage = page.locator("article").filter({ hasText: "Legacy answer" });
  await expect(abstainedMessage.getByText("No sufficient evidence was found in the retrieved sources.")).toBeVisible();
  await expect(sufficientMessage.getByText("No sufficient evidence was found in the retrieved sources.")).toHaveCount(0);
  await expect(legacyMessage.getByText("Evidence status unavailable.")).toBeVisible();
  await expect(page.getByRole("button", { name: "[1]" })).toBeVisible();
  await page.getByRole("combobox", { name: "Retrieval" }).selectOption("hybrid");
  await expect(page.getByText("Retrieval mode: vector")).toBeVisible();
  await expect(page.getByText("Retrieval mode: keyword_identifier")).toBeVisible();
  await expect(page.getByText("Retrieval mode: hybrid")).toHaveCount(0);
  expect(mutations).toEqual([]);
});

test("suggested questions populate the composer without submitting", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let chatRequests = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/chat/stream") chatRequests += 1;
  });

  await page.goto("/");
  await page.getByRole("button", { name: /Request timeouts/ }).click();
  await expect(page.getByRole("textbox", { name: "Your question" })).toHaveValue("How does Requests handle timeouts?");
  await expect(page.getByRole("button", { name: "Ask" })).toBeEnabled();
  await expect.poll(() => chatRequests).toBe(0);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("welcome cards are not covered by the composer", async ({ page }) => {
  for (const viewport of [{ width: 1440, height: 700 }, { width: 390, height: 500 }]) {
    await page.setViewportSize(viewport);
    await page.goto("/");

    const welcomeBox = await page.getByTestId("welcome-panel").boundingBox();
    const composerBox = await page.getByTestId("question-composer").boundingBox();
    expect(welcomeBox).not.toBeNull();
    expect(composerBox).not.toBeNull();
    if (!welcomeBox || !composerBox) throw new Error("Could not measure welcome panel and composer.");
    expect(welcomeBox.y + welcomeBox.height).toBeLessThanOrEqual(composerBox.y);
  }
});

test("library page renders upload and empty-state controls without browser/API errors", async ({ page }) => {
  const consoleErrors: string[] = [];
  const failedRequests: string[] = [];
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => consoleErrors.push(error.message));
  page.on("requestfailed", (request) => {
    if (isApiRequestUrl(request.url())) failedRequests.push(`${request.method()} ${request.url()}`);
  });

  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Document library" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Document Library" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("link", { name: "Dashboard" })).toBeVisible();
  await expect(page.getByRole("link", { name: "AI Chat" })).toBeVisible();
  await expect(page.getByLabel("Document file")).toBeVisible();
  await expect(page.getByRole("button", { name: "Upload document" })).toBeVisible();
  await expect(page.getByText("No documents have been added yet.")).toBeVisible();
  await expect.poll(() => page.evaluate(() => performance.getEntriesByType("resource").filter((entry) => { try { return /^\/(conversations|documents)(\/|$)/.test(new URL(entry.name).pathname); } catch { return false; } }).length)).toBeGreaterThan(0);

  expect(consoleErrors).toEqual([]);
  expect(failedRequests).toEqual([]);
});

test("library keeps its loading state visible until the initial documents request resolves", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 600));
    await route.fulfill({ json: { documents: [] } });
  });

  await page.goto("/library");
  await expect(page.getByRole("status").filter({ hasText: "Loading documents" })).toBeVisible();
  expect(await page.getByText("No documents have been added yet.").count()).toBe(0);
  await expect(page.getByText("No documents have been added yet.")).toBeVisible();
});

test("library search trims whitespace, ignores filename case, and makes no request per keystroke", async ({ page }) => {
  let documentRequests = 0;
  await page.route(`**/documents`, async (route) => {
    documentRequests += 1;
    await route.fulfill({ json: { documents: libraryFixture } });
  });

  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Alpha-Guide.md" })).toBeVisible();
  const requestsBeforeSearch = documentRequests;
  await page.getByRole("searchbox", { name: "Search filenames" }).fill("  alpha-GUIDE.MD  ");
  await expect(page.getByRole("heading", { name: "Alpha-Guide.md" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "beta-notes.txt" })).toHaveCount(0);
  await expect(page.getByText("1 matching document of 4")).toBeVisible();
  expect(documentRequests).toBe(requestsBeforeSearch);
});

test("library status filter groups queued with indexing and separates ready and failed", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: libraryFixture } });
  });

  await page.goto("/library");
  const filters = page.getByRole("group", { name: "Filter documents by status" });
  await filters.getByRole("button", { name: "Indexing / queued" }).click();
  await expect(page.getByRole("heading", { name: "beta-notes.txt" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "delta-indexing.md" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Alpha-Guide.md" })).toHaveCount(0);
  await expect(page.getByText("2 matching documents of 4")).toBeVisible();

  await filters.getByRole("button", { name: "Ready" }).click();
  await expect(page.getByRole("heading", { name: "Alpha-Guide.md" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "beta-notes.txt" })).toHaveCount(0);
  await filters.getByRole("button", { name: "Failed" }).click();
  await expect(page.getByRole("heading", { name: "Gamma-Error.pdf" })).toBeVisible();
});

test("library sorts by updated timestamp and filename in both directions", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: libraryFixture } });
  });

  await page.goto("/library");
  const filenames = () => page.locator('section[aria-labelledby="documents-heading"] > ul h3').allTextContents();
  await expect.poll(filenames).toEqual(["Alpha-Guide.md", "beta-notes.txt", "Gamma-Error.pdf", "delta-indexing.md"]);

  const sort = page.getByRole("combobox", { name: "Sort documents" });
  await sort.selectOption("oldest");
  await expect.poll(filenames).toEqual(["delta-indexing.md", "Gamma-Error.pdf", "beta-notes.txt", "Alpha-Guide.md"]);
  await sort.selectOption("filename_asc");
  await expect.poll(filenames).toEqual(["Alpha-Guide.md", "beta-notes.txt", "delta-indexing.md", "Gamma-Error.pdf"]);
  await sort.selectOption("filename_desc");
  await expect.poll(filenames).toEqual(["Gamma-Error.pdf", "delta-indexing.md", "beta-notes.txt", "Alpha-Guide.md"]);
});

test("library shows a no-matches state and Clear filters restores the list", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: libraryFixture } });
  });

  await page.goto("/library");
  await page.getByRole("searchbox", { name: "Search filenames" }).fill("missing-file");
  await expect(page.getByText("No documents match these filters.")).toBeVisible();
  await expect(page.getByText("0 matching documents of 4")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByRole("heading", { name: "Alpha-Guide.md" })).toBeVisible();
  await expect(page.getByText("4 matching documents of 4")).toBeVisible();
});

test("library distinguishes an empty collection from a documents API error", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ status: 503, json: { detail: "Document service unavailable" } });
  });

  await page.goto("/library");
  await expect(page.getByRole("alert").filter({ hasText: "Could not load library (503)." })).toBeVisible();
  await expect(page.getByText("Documents could not be loaded.")).toBeVisible();
  await expect(page.getByText("No documents have been added yet.")).toHaveCount(0);
  await expect(page.getByText("Your knowledge base is ready for its first source.")).toHaveCount(0);
});

test("dashboard renders derived knowledge counts and recent conversations", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: [
      { document_id: "doc-ready-1", source_path: "uploads/ready-one.md", status: "ready", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-ready-2", source_path: "uploads/ready-two.md", status: "indexed", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-indexing", source_path: "uploads/indexing.md", status: "indexing", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-queued", source_path: "uploads/queued.md", status: "queued", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-failed", source_path: "uploads/failed.md", status: "failed", error_message: "Parse failed", page_count: null, updated_at: "2026-11-17T00:00:00Z" },
    ] } });
  });
  await page.route(`**/conversations`, async (route) => {
    await route.fulfill({ json: { conversations: [
      { id: conversationId, title: "Timeout patterns", preview: "How do timeouts work?", updated_at: "2026-11-17T00:00:00Z" },
      { id: secondConversationId, title: "Retry guidance", preview: "When should retries be used?", updated_at: "2026-11-16T00:00:00Z" },
    ] } });
  });

  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Knowledge overview" })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Total documents" }).getByText("5", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Ready documents" }).getByText("2", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Indexing documents" }).getByText("2", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Recent conversations" }).getByText("2", { exact: true })).toBeVisible();
  await expect(page.getByText("Timeout patterns")).toBeVisible();
});

test("dashboard shows accessible loading placeholders while data is pending", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 800));
    await route.fulfill({ json: { documents: [] } });
  });
  await page.route(`**/conversations`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 800));
    await route.fulfill({ json: { conversations: [] } });
  });

  await page.goto("/dashboard");
  await expect(page.getByTestId("metric-skeleton")).toHaveCount(4);
  await expect(page.getByTestId("conversation-skeleton")).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "Loading conversation history" })).toBeVisible();
});

test("dashboard shows zero counts and an empty conversation state for successful empty data", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: [] } });
  });
  await page.route(`**/conversations`, async (route) => {
    await route.fulfill({ json: { conversations: [] } });
  });

  await page.goto("/dashboard");
  await expect(page.getByRole("article").filter({ hasText: "Total documents" }).getByText("0", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Ready documents" }).getByText("0", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Indexing documents" }).getByText("0", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Recent conversations" }).getByText("0", { exact: true })).toBeVisible();
  await expect(page.getByText("No saved conversations yet.")).toBeVisible();
});

test("dashboard marks failed API data unavailable instead of showing zero", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ status: 500, json: { detail: "Document service unavailable" } });
  });
  await page.route(`**/conversations`, async (route) => {
    await route.fulfill({ status: 503, json: { detail: "Conversation service unavailable" } });
  });

  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Knowledge overview" })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Total documents" }).getByText("—", { exact: true })).toBeVisible();
  await expect(page.getByRole("article").filter({ hasText: "Total documents" })).toContainText("Data unavailable");
  await expect(page.getByRole("article").filter({ hasText: "Recent conversations" }).getByText("—", { exact: true })).toBeVisible();
  await expect(page.getByRole("status")).toContainText("temporarily unavailable");
  await expect(page.getByRole("alert").filter({ hasText: "Conversation history unavailable" })).toBeVisible();
  await expect(page.getByText("No saved conversations yet.")).toHaveCount(0);
});

test("dashboard navigation works from desktop and mobile chat navigation", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  await page.getByRole("link", { name: "Dashboard" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Knowledge overview" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("link", { name: "AI Chat" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Document Library" })).toBeVisible();

  await page.goto("/");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("dialog", { name: "Navigation" }).getByRole("link", { name: "Dashboard" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
});

test("dashboard mobile navigation traps focus and closes safely", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 500 });
  await page.goto("/dashboard");
  const trigger = page.getByRole("button", { name: "Open navigation" });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Navigation" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
  await expect(dialog.getByRole("button", { name: "Close navigation" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialog.getByRole("link", { name: "New research" })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(dialog.getByRole("button", { name: "Close navigation" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();

  await trigger.click();
  await dialog.getByRole("button", { name: "Close navigation" }).click();
  await expect(dialog).toBeHidden();
});

test("dashboard stays usable on a narrow mobile viewport", async ({ page }) => {
  for (const height of [844, 500]) {
    await page.setViewportSize({ width: 390, height });
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Knowledge overview" })).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
});

test("library upload accepts a document and reports background indexing", async ({ page }) => {
  let uploadRequests = 0;
  await page.route(`**/documents/upload`, async (route) => {
    uploadRequests += 1;
    await route.fulfill({ json: { id: "doc-new", status: "queued", duplicate: false } });
  });
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: [{ document_id: "doc-new", source_path: "uploads/guide.md", status: "queued", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" }] } });
  });

  await page.goto("/library");
  await page.getByLabel("Document file").setInputFiles({ name: "guide.md", mimeType: "text/markdown", buffer: Buffer.from("# Engineering guide") });
  await page.getByRole("button", { name: "Upload document" }).click();
  await expect(page.getByRole("status")).toContainText("Indexing will continue in the background");
    await expect(page.getByRole("heading", { name: "guide.md" })).toBeVisible();
  expect(uploadRequests).toBe(1);
});

test("library explains duplicate uploads without claiming a new document", async ({ page }) => {
  await page.route(`**/documents/upload`, async (route) => {
    await route.fulfill({ json: { id: "doc-existing", status: "ready", duplicate: true } });
  });
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: [{ document_id: "doc-existing", source_path: "uploads/guide.md", status: "ready", error_message: null, page_count: 2, updated_at: "2026-11-17T00:00:00Z" }] } });
  });

  await page.goto("/library");
  await page.getByLabel("Document file").setInputFiles({ name: "guide.md", mimeType: "text/markdown", buffer: Buffer.from("# Duplicate guide") });
  await page.getByRole("button", { name: "Upload document" }).click();
  await expect(page.getByRole("status")).toHaveText("This document is already in the library. No new document was created.");
});

test("library shows document statuses and errors without horizontal overflow", async ({ page }) => {
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: [
      { document_id: "doc-queued", source_path: "uploads/queued.pdf", status: "queued", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-indexing", source_path: "uploads/indexing.txt", status: "indexing", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-ready", source_path: "uploads/ready.md", status: "ready", error_message: null, page_count: 4, updated_at: "2026-11-17T00:00:00Z" },
      { document_id: "doc-failed", source_path: "uploads/failed.md", status: "failed", error_message: "Could not parse document.", page_count: null, updated_at: "2026-11-17T00:00:00Z" },
    ] } });
  });

  for (const height of [844, 500]) {
    await page.setViewportSize({ width: 390, height });
    await page.goto("/library");
    await expect(page.getByRole("list").getByText("Queued", { exact: true })).toBeVisible();
    await expect(page.getByRole("list").getByText("Indexing", { exact: true })).toBeVisible();
    await expect(page.getByRole("list").getByText("Ready", { exact: true })).toBeVisible();
    await expect(page.getByRole("list").getByText("Failed", { exact: true })).toBeVisible();
    await expect(page.getByText("Could not parse document.")).toBeVisible();
    await expect(page.getByRole("searchbox", { name: "Search filenames" })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "Sort documents" })).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
});

test("library deletion requires confirmation and cancel does not call the API", async ({ page }) => {
  let deleteRequests = 0;
  await page.route(`**/documents`, async (route) => {
    await route.fulfill({ json: { documents: [{ document_id: "doc-delete", source_path: "uploads/remove-me.txt", status: "ready", error_message: null, page_count: null, updated_at: "2026-11-17T00:00:00Z" }] } });
  });
  await page.route(`**/documents/doc-delete`, async (route) => {
    if (route.request().method() === "DELETE") {
      deleteRequests += 1;
      await route.fulfill({ status: 204 });
      return;
    }
    await route.fulfill({ status: 404 });
  });

  await page.goto("/library");
  await page.getByRole("button", { name: "Delete remove-me.txt" }).click();
  await expect(page.getByRole("dialog", { name: "Delete this document?" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(deleteRequests).toBe(0);

  await page.getByRole("button", { name: "Delete remove-me.txt" }).click();
  await page.getByRole("button", { name: "Confirm delete" }).click();
  await expect.poll(() => deleteRequests).toBe(1);
});

test("navigation works between chat and library", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Document Library" }).click();
  await expect(page).toHaveURL(/\/library$/);
  await expect(page.getByRole("heading", { name: "Document library" })).toBeVisible();
  await page.getByRole("link", { name: /Chat/ }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "Ask your engineering corpus" })).toBeVisible();
});

test("desktop sidebar shows branded navigation and selected conversation actions", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");

  await expect(page.getByText("Engineering Hub", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "New chat" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Document Library" })).toBeVisible();
  await expect(page.getByText("Recent conversations", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Rename Requests chat" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Delete Requests chat" })).toBeVisible();

  const conversation = page.getByRole("button", { name: "Requests chat How do timeouts work?" });
  await conversation.click();
  await expect(conversation).toHaveAttribute("aria-current", "page");
});

test("mobile navigation opens, closes with Escape, and restores focus", async ({ page }) => {
  await page.setViewportSize({ width: 500, height: 800 });
  await page.goto("/");

  const trigger = page.getByRole("button", { name: "Open navigation" });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Navigation" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("link", { name: "Document Library" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "New chat" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Close navigation" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialog.getByRole("button", { name: "New chat" })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(dialog.getByRole("button", { name: "Close navigation" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
});

test("mobile navigation provides access to the document library", async ({ page }) => {
  await page.setViewportSize({ width: 500, height: 800 });
  await page.goto("/");
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("dialog", { name: "Navigation" }).getByRole("link", { name: "Document Library" }).click();
  await expect(page).toHaveURL(/\/library$/);
});

test("shared mobile navigation marks the active route and restores focus on every page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const activeLinks = [
    { path: "/", name: "AI Chat" },
    { path: "/dashboard", name: "Dashboard" },
    { path: "/library", name: "Document Library" },
  ];

  for (const route of activeLinks) {
    await page.goto(route.path);
    const trigger = page.getByRole("button", { name: "Open navigation" });
    await trigger.click();
    const dialog = page.getByRole("dialog", { name: "Navigation" });
    await expect(dialog.getByRole("link", { name: route.name })).toHaveAttribute("aria-current", "page");
    await expect(dialog.getByRole("button", { name: "Close navigation" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  }
});

test("mobile navigation loads a selected recent conversation and closes", async ({ page }) => {
  await page.setViewportSize({ width: 500, height: 800 });
  await page.goto("/");
  const dialog = page.getByRole("dialog", { name: "Navigation" });
  await page.getByRole("button", { name: "Open navigation" }).click();
  await dialog.getByRole("button", { name: "Requests chat How do timeouts work?" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Stored answer from the selected conversation.")).toBeVisible();
});

test("desktop navigation remains visible without the mobile drawer", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Open navigation" })).toBeHidden();
  await expect(page.getByRole("link", { name: "Document Library" })).toBeVisible();
  await expect(page.getByRole("dialog", { name: "Navigation" })).toHaveCount(0);
});

test("New chat resets the current chat without navigating away", async ({ page }) => {
  await page.route(`**/chat/stream`, (route) => route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    body: [
      `event: token\ndata: ${JSON.stringify({ token: "A grounded response is ready." })}\n\n`,
      `event: final\ndata: ${JSON.stringify({ citations: [], insufficient_evidence: false, sources: [], latency_ms: 8, context_truncated: false, conversation_id: conversationId, config: { mode: "vector", top_k: 5, model: "ui-test" } })}\n\n`,
    ].join(""),
  }));

  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Explain the retry policy");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("A grounded response is ready.")).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText("What would you like to understand?")).toBeVisible();
  await expect(page.getByText("A grounded response is ready.")).toHaveCount(0);
});

test("dashboard conversation card opens its exact saved chat without mutations", async ({ page }) => {
  const mutations: string[] = [];
  page.on("request", (request) => {
    if (isApiRequestUrl(request.url()) && ["POST", "PATCH", "DELETE"].includes(request.method())) mutations.push(request.method());
  });
  await page.route(`**/conversations`, async (route) => {
    await route.fulfill({ json: { conversations: [
      { id: conversationId, title: "Timeout patterns", preview: "How do timeouts work?", updated_at: "2026-11-17T00:00:00Z" },
      { id: secondConversationId, title: "Retry guidance", preview: "When should retries be used?", updated_at: "2026-11-16T00:00:00Z" },
    ] } });
  });
  await page.route(`**/conversations/${secondConversationId}`, async (route) => {
    await route.fulfill({ json: { conversation_id: secondConversationId, messages: [
      { role: "user", content: "When should retries be used?" },
      { role: "assistant", content: "Saved retry guidance." },
    ] } });
  });

  await page.goto("/dashboard");
  await page.getByRole("link", { name: /Retry guidance/ }).click();
  await expect(page).toHaveURL(new RegExp(`\\?conversation=${secondConversationId}$`));
  await expect(page.getByText("Saved retry guidance.")).toBeVisible();
  await expect(page.locator('button[aria-current="page"]')).toContainText("Retry guidance");
  expect(mutations).toEqual([]);
});

test("direct chat deep link and refresh restore the selected saved conversation", async ({ page }) => {
  let detailRequests = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === `/conversations/${conversationId}` && request.method() === "GET") detailRequests += 1;
  });

  await page.goto(`/?conversation=${conversationId}`);
  await expect(page.getByText("Stored answer from the selected conversation.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Requests chat How do timeouts work?" })).toHaveAttribute("aria-current", "page");
  await page.reload();
  await expect(page.getByText("Stored answer from the selected conversation.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Requests chat How do timeouts work?" })).toHaveAttribute("aria-current", "page");
  expect(detailRequests).toBe(2);
});

test("missing and malformed conversation links are safe and do not mutate data", async ({ page }) => {
  let detailRequests = 0;
  let mutations = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.startsWith("/conversations/") && request.method() === "GET") detailRequests += 1;
    if (isApiRequestUrl(request.url()) && ["POST", "PATCH", "DELETE"].includes(request.method())) mutations += 1;
  });

  await page.goto("/?conversation=not-a-valid-id");
  await expect(page.getByText(/This conversation link is invalid/)).toBeVisible();
  expect(detailRequests).toBe(0);
  expect(mutations).toBe(0);
});

test("New Chat clears the deep link without creating a conversation", async ({ page }) => {
  let mutations = 0;
  page.on("request", (request) => {
    if (isApiRequestUrl(request.url()) && ["POST", "PATCH", "DELETE"].includes(request.method())) mutations += 1;
  });

  await page.goto(`/?conversation=${conversationId}`);
  await expect(page.getByText("Stored answer from the selected conversation.")).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page).toHaveURL("/");
  await expect(page.getByText("What would you like to understand?")).toBeVisible();
  await expect(page.getByText("Stored answer from the selected conversation.")).toHaveCount(0);
  expect(mutations).toBe(0);
});

test("sidebar selection updates the URL and rapid changes ignore stale responses", async ({ page }) => {
  await page.route(`**/conversations`, async (route) => {
    await route.fulfill({ json: { conversations: [
      { id: conversationId, title: "Slow thread", preview: "Older request", updated_at: "2026-11-17T00:00:00Z" },
      { id: secondConversationId, title: "Fast thread", preview: "Current request", updated_at: "2026-11-16T00:00:00Z" },
    ] } });
  });
  await page.route(`**/conversations/${conversationId}`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 500));
    await route.fulfill({ json: { conversation_id: conversationId, messages: [{ role: "assistant", content: "Stale slow response." }] } });
  });
  await page.route(`**/conversations/${secondConversationId}`, async (route) => {
    await route.fulfill({ json: { conversation_id: secondConversationId, messages: [{ role: "assistant", content: "Current fast response." }] } });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Slow thread Older request" }).click();
  await page.getByRole("button", { name: "Fast thread Current request" }).click();
  await expect(page).toHaveURL(new RegExp(`\\?conversation=${secondConversationId}$`));
  await expect(page.getByText("Current fast response.")).toBeVisible();
  await expect(page.getByText("Stale slow response.")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Fast thread Current request" })).toHaveAttribute("aria-current", "page");
});

test("nonexistent deep links show a load error and New Chat recovers", async ({ page }) => {
  const missingId = "00000000-0000-0000-0000-000000000099";
  await page.route(`**/conversations/${missingId}`, async (route) => {
    await route.fulfill({ status: 404, json: { detail: "Conversation not found" } });
  });

  await page.goto(`/?conversation=${missingId}`);
  await expect(page.getByText("Could not load conversation (404)")).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page).toHaveURL("/");
  await expect(page.getByText("What would you like to understand?")).toBeVisible();
});

test("browser back and forward restore the previously selected conversation", async ({ page }) => {
  await page.route(`**/conversations`, async (route) => {
    await route.fulfill({ json: { conversations: [
      { id: conversationId, title: "First thread", preview: "First preview", updated_at: "2026-11-17T00:00:00Z" },
      { id: secondConversationId, title: "Second thread", preview: "Second preview", updated_at: "2026-11-16T00:00:00Z" },
    ] } });
  });
  await page.route(`**/conversations/${conversationId}`, async (route) => {
    await route.fulfill({ json: { messages: [{ role: "assistant", content: "First saved response." }] } });
  });
  await page.route(`**/conversations/${secondConversationId}`, async (route) => {
    await route.fulfill({ json: { messages: [{ role: "assistant", content: "Second saved response." }] } });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "First thread First preview" }).click();
  await expect(page.getByText("First saved response.")).toBeVisible();
  await page.getByRole("button", { name: "Second thread Second preview" }).click();
  await expect(page.getByText("Second saved response.")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`\\?conversation=${conversationId}$`));
  await expect(page.getByText("First saved response.")).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(new RegExp(`\\?conversation=${secondConversationId}$`));
  await expect(page.getByText("Second saved response.")).toBeVisible();
});

test("inline citation markers absent from citations metadata stay plain text", async ({ page }) => {
  const source = { id: "chunk-undeclared", path: "src/undeclared.py", heading: "Undeclared", start_line: 1, end_line: 2, page_number: null, score: 0.8, snippet: "Source exists but is not cited." };
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200, contentType: "text/event-stream",
    body: [
      `event: token\ndata: ${JSON.stringify({ token: "Undeclared marker [1]." })}\n\n`,
      `event: final\ndata: ${JSON.stringify({ citations: [], insufficient_evidence: false, sources: [source], latency_ms: 8, context_truncated: false, conversation_id: conversationId, config: { mode: "vector", top_k: 5, model: "ui-test" } })}\n\n`,
    ].join(""),
  }));
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Check citation metadata");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("Undeclared marker [1].")).toBeVisible();
  await expect(page.getByRole("button", { name: "[1]", exact: true })).toHaveCount(0);
});

test("inline citation marker without a source position stays plain text", async ({ page }) => {
  const source = { id: "chunk-one", path: "src/one.py", heading: "Only source", start_line: 1, end_line: 2, page_number: null, score: 0.8, snippet: "Only source excerpt." };
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200, contentType: "text/event-stream",
    body: [
      `event: token\ndata: ${JSON.stringify({ token: "No source two [2]." })}\n\n`,
      `event: final\ndata: ${JSON.stringify({ citations: [1], insufficient_evidence: false, sources: [source], latency_ms: 8, context_truncated: false, conversation_id: conversationId, config: { mode: "vector", top_k: 5, model: "ui-test" } })}\n\n`,
    ].join(""),
  }));
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Check missing source mapping");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("No source two [2].")).toBeVisible();
  await expect(page.getByRole("button", { name: "[2]", exact: true })).toHaveCount(0);
});

test("multiple declared citations link to their matching source positions", async ({ page }) => {
  const sources = [
    { id: "chunk-one", path: "src/one.py", heading: "First source", start_line: 1, end_line: 2, page_number: null, score: 0.8, snippet: "First excerpt." },
    { id: "chunk-two", path: "src/two.py", heading: "Second source", start_line: 3, end_line: 4, page_number: null, score: 0.7, snippet: "Second excerpt." },
  ];
  await page.route("**/chat/stream", (route) => route.fulfill({
    status: 200, contentType: "text/event-stream",
    body: [
      `event: token\ndata: ${JSON.stringify({ token: "First claim [1], second claim [2]." })}\n\n`,
      `event: final\ndata: ${JSON.stringify({ citations: [1, 2], insufficient_evidence: false, sources, latency_ms: 8, context_truncated: false, conversation_id: conversationId, config: { mode: "vector", top_k: 5, model: "ui-test" } })}\n\n`,
    ].join(""),
  }));
  for (const source of sources) {
    await page.route(`**/sources/${source.id}`, (route) => route.fulfill({
      json: { ...source, repo: "eih", type: "code", symbol: null, text: `Expanded ${source.heading}.` },
    }));
  }
  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("Compare two sources");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "[2]", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "[1]", exact: true }).click();
  await expect(page.getByText("Expanded First source.")).toBeVisible();
  await page.getByRole("button", { name: "[2]", exact: true }).click();
  await expect(page.getByText("Expanded Second source.")).toBeVisible();
});

test("saved citation metadata restores declared links and leaves undeclared markers plain", async ({ page }) => {
  const source = { id: "chunk-saved", path: "src/saved.py", heading: "Saved source", start_line: 5, end_line: 7, page_number: null, score: 0.9, snippet: "Saved excerpt." };
  const secondSource = { id: "chunk-saved-two", path: "src/other.py", heading: "Other source", start_line: 8, end_line: 9, page_number: null, score: 0.7, snippet: "Other excerpt." };
  await page.route(`**/conversations/${conversationId}`, (route) => route.fulfill({ json: {
    conversation_id: conversationId,
    messages: [
      { role: "user", content: "Restore citation links" },
      { role: "assistant", content: "Declared source [1]. Undeclared marker [2].", citations: { indices: [1], sources: [source, secondSource], retrieval_mode: "vector", insufficient_evidence: false } },
    ],
  } }));
  await page.route(`**/sources/${source.id}`, (route) => route.fulfill({
    json: { ...source, repo: "eih", type: "code", symbol: null, text: "Expanded saved source." },
  }));
  await page.goto(`/?conversation=${conversationId}`);
  const answer = page.locator("article").filter({ hasText: "Declared source [1]." });
  await expect(answer.getByRole("button", { name: "[1]", exact: true })).toBeVisible();
  await expect(answer.getByRole("button", { name: "[2]", exact: true })).toHaveCount(0);
  await answer.getByRole("button", { name: "[1]", exact: true }).click();
  await expect(page.getByText("Expanded saved source.")).toBeVisible();
});

test("asking streams an answer and clicking its citation opens the matching source", async ({ page }) => {
  const chunkId = "a".repeat(64);
  const source = {
    id: chunkId,
    path: "uploads/guide.pdf",
    heading: "Connection setup",
    start_line: null,
    end_line: null,
    page_number: 4,
    score: 0.91,
    snippet: "Short source preview.",
  };
  await page.route(`**/chat/stream`, (route) => route.fulfill({
    status: 200,
    contentType: "text/event-stream",
    body: [
      `event: token\ndata: ${JSON.stringify({ token: "Evidence says page four. [1]" })}\n\n`,
      `event: final\ndata: ${JSON.stringify({ citations: [1], insufficient_evidence: false, sources: [source], latency_ms: 12, context_truncated: false, conversation_id: "00000000-0000-0000-0000-000000000001", config: { mode: "vector", top_k: 5, model: "ui-test" } })}\n\n`,
    ].join(""),
  }));
  await page.route(`**/sources/${chunkId}`, (route) => route.fulfill({
    json: { ...source, repo: "uploads", type: "doc", symbol: null, text: "Expanded source body from PDF page four." },
  }));

  await page.goto("/");
  await page.getByRole("textbox", { name: "Your question" }).fill("What is on page four?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByRole("button", { name: "[1]" })).toBeVisible();
  await page.getByRole("button", { name: "[1]" }).click();
  await expect(page.getByText("Expanded source body from PDF page four.")).toBeVisible();
  await expect(page.getByText("Page 4 · Score metric unavailable: 0.910")).toBeVisible();
});
