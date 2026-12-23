export type RetrievalMode =
  | "vector" | "hybrid" | "keyword" | "keyword_or"
  | "keyword_identifier" | "keyword_combined";

// Keep in sync with backend.main.SearchFilters. Values beyond these bounds
// remain visible in discovery but cannot be used as active chat filters.
export const MAX_REPOSITORY_FILTER_LENGTH = 1024;
export const MAX_SOURCE_PATH_FILTER_LENGTH = 4096;

export type SearchFilters = {
  repo?: string;
  doc_type?: "doc" | "code" | "issue" | "incident";
  source_path?: string;
};

export type ChatRequest = {
  question: string;
  mode?: RetrievalMode;
  top_k?: number;
  filters?: SearchFilters;
  conversation_id?: string;
};

export type SourceScoreMetric =
  | "cosine_similarity"
  | "ts_rank"
  | "ts_rank_cd"
  | "weighted_ts_rank_cd"
  | "reciprocal_rank_fusion"
  | "unknown";

export type SourceScoreMetadata = {
  retrieval_mode: RetrievalMode | null;
  value: number | null;
  metric: SourceScoreMetric;
  ranking_metric: SourceScoreMetric;
  ranking_value: number | null;
};

export type ChatSource = {
  id: string;
  path: string;
  repo?: string;
  type?: "code" | "doc" | "issue" | "incident";
  symbol?: string;
  heading: string | null;
  start_line: number | null;
  end_line: number | null;
  page_number: number | null;
  score: number;
  // Optional persisted/API metadata is untrusted at runtime and is validated
  // at the rendering boundary so malformed metadata cannot discard a source.
  score_metadata?: unknown;
  snippet: string;
  citation_index?: number;
};

export type FullSource = {
  id: string; path: string; repo?: string; type?: "code" | "doc" | "issue" | "incident"; heading: string | null; page_number: number | null;
  symbol?: string; start_line: number | null; end_line: number | null; text: string;
};

export type ChatResponse = {
  answer: string;
  citations: number[];
  insufficient_evidence: boolean;
  sources: ChatSource[];
  latency_ms: number;
  conversation_id: string;
  rewritten_query?: string | null;
  context_truncated: boolean;
  abstention?: {
    enabled: boolean;
    threshold: number | null;
    threshold_rejected: boolean;
    model_insufficient_evidence: boolean | null;
    final_abstained: boolean;
  };
  config: { mode?: RetrievalMode; top_k: number; model: string; filters?: unknown };
};

export type FilterOptionPage = {
  items: string[];
  has_more: boolean;
  next_cursor: string | null;
};

export type FilterOptionRequest = {
  limit?: number;
  search?: string;
  cursor?: string;
};

export type PathFilterOptionRequest = FilterOptionRequest & {
  repo?: string;
  doc_type?: SearchFilters["doc_type"];
};

function isFilterOptionPage(value: unknown): value is FilterOptionPage {
  if (!isRecord(value) || !Array.isArray(value.items) || !value.items.every((item) => typeof item === "string" && item.trim().length > 0)) return false;
  if (typeof value.has_more !== "boolean") return false;
  if (value.next_cursor !== null && (typeof value.next_cursor !== "string" || value.next_cursor.trim().length === 0)) return false;
  if (value.has_more) return value.items.length > 0 && typeof value.next_cursor === "string";
  return value.next_cursor === null;
}

function discoveryQuery(parameters: FilterOptionRequest): string {
  const query = new URLSearchParams();
  const limit = parameters.limit ?? 20;
  if (!Number.isInteger(limit) || limit < 1 || limit > 100) throw new Error("Invalid filter option page size.");
  query.set("limit", String(limit));
  if (typeof parameters.search === "string" && parameters.search.trim()) {
    query.set("search", parameters.search.slice(0, 128));
  }
  if (parameters.cursor !== undefined) {
    if (!parameters.cursor.trim()) throw new Error("Invalid filter option cursor.");
    query.set("cursor", parameters.cursor);
  }
  return query.toString();
}

async function getFilterOptionPage(path: string, query: URLSearchParams, signal?: AbortSignal): Promise<FilterOptionPage> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}?${query.toString()}`, { signal });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new Error("Could not load source filter options.");
  }
  if (!response.ok) throw new Error(`Filter options could not be loaded (${response.status}).`);
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new Error("Filter options returned an invalid response.");
  }
  const limit = Number(query.get("limit"));
  if (!isFilterOptionPage(payload) || payload.items.length > limit) throw new Error("Filter options returned an invalid response.");
  return payload;
}

export async function listRepositoryFilterOptions(
  parameters: FilterOptionRequest = {},
  signal?: AbortSignal,
): Promise<FilterOptionPage> {
  const query = new URLSearchParams(discoveryQuery(parameters));
  return getFilterOptionPage("/filter-options/repos", query, signal);
}

export async function listPathFilterOptions(
  parameters: PathFilterOptionRequest = {},
  signal?: AbortSignal,
): Promise<FilterOptionPage> {
  const query = new URLSearchParams(discoveryQuery(parameters));
  if (parameters.repo !== undefined) {
    if (!parameters.repo.trim()) throw new Error("Invalid repository scope.");
    query.set("repo", parameters.repo);
  }
  if (parameters.doc_type !== undefined) {
    if (!["doc", "code", "issue", "incident"].includes(parameters.doc_type)) throw new Error("Invalid document type scope.");
    query.set("doc_type", parameters.doc_type);
  }
  return getFilterOptionPage("/filter-options/paths", query, signal);
}

const retrievalModes: readonly RetrievalMode[] = [
  "vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined",
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNullableFiniteNumber(value: unknown): value is number | null {
  return value === null || isFiniteNumber(value);
}

const sourceTypes = ["code", "doc", "issue", "incident"] as const;

function optionalSourceString(value: unknown): string | undefined {
  return typeof value === "string" && value.trim().length > 0 ? value : undefined;
}

export function normalizeChatSource(value: unknown): ChatSource | null {
  if (!isRecord(value)) return null;
  if (!(typeof value.id === "string"
    && typeof value.path === "string"
    && (typeof value.heading === "string" || value.heading === null)
    && isNullableFiniteNumber(value.start_line)
    && isNullableFiniteNumber(value.end_line)
    && isNullableFiniteNumber(value.page_number)
    && isFiniteNumber(value.score)
    && typeof value.snippet === "string")) return null;
  const type = typeof value.type === "string" && sourceTypes.includes(value.type as typeof sourceTypes[number])
    ? value.type as ChatSource["type"] : undefined;
  return {
    id: value.id,
    path: value.path,
    heading: value.heading,
    start_line: value.start_line,
    end_line: value.end_line,
    page_number: value.page_number,
    score: value.score,
    snippet: value.snippet,
    ...(optionalSourceString(value.repo) !== undefined ? { repo: optionalSourceString(value.repo) } : {}),
    ...(type !== undefined ? { type } : {}),
    ...(optionalSourceString(value.symbol) !== undefined ? { symbol: optionalSourceString(value.symbol) } : {}),
    ...(value.score_metadata !== undefined ? { score_metadata: value.score_metadata } : {}),
  };
}

function normalizeSourceArray(value: unknown[]): ChatSource[] {
  return value.flatMap((item, index) => {
    const source = normalizeChatSource(item);
    return source ? [{ ...source, citation_index: index + 1 }] : [];
  });
}

function normalizeFinalChatResponse(value: unknown): Omit<ChatResponse, "answer"> | null {
  if (!isRecord(value)) return null;
  const normalizedSources = Array.isArray(value.sources) ? normalizeSourceArray(value.sources) : null;
  const sourceCount = Array.isArray(value.sources) ? value.sources.length : 0;
  if (!normalizedSources) return null;
  const citations = value.citations;
  const config = value.config;
  if (!Array.isArray(citations)
    || !citations.every((citation) => typeof citation === "number"
      && Number.isSafeInteger(citation) && citation > 0 && citation <= sourceCount)) return null;
  if (typeof value.insufficient_evidence !== "boolean"
    || !isFiniteNumber(value.latency_ms) || value.latency_ms < 0
    || typeof value.context_truncated !== "boolean"
    || typeof value.conversation_id !== "string" || value.conversation_id.length === 0
    || !isRecord(config)
    || !Number.isSafeInteger(config.top_k) || (config.top_k as number) < 1
    || typeof config.model !== "string") return null;
  if (config.mode !== undefined && !(typeof config.mode === "string" && retrievalModes.includes(config.mode as RetrievalMode))) return null;
  return { ...value, sources: normalizedSources, citations } as Omit<ChatResponse, "answer">;
}

export type SearchRequest = {
  query: string;
  match_count?: number;
  mode?: RetrievalMode;
  debug?: boolean;
  filters?: SearchFilters;
};

export type SearchResponse = {
  query: string;
  count: number;
  results: Array<Record<string, unknown>>;
  debug?: { mode: RetrievalMode; text_search_config: string | null };
};

const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
export { API_URL };

async function postJson<TRequest, TResponse>(path: string, body: TRequest): Promise<TResponse> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Could not reach the Engineering Intelligence API.");
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status}).`;
    try {
      const payload = (await response.json()) as { detail?: string };
      detail = payload.detail ?? detail;
    } catch {
      // Keep the readable status message when the server has no JSON body.
    }
    throw new Error(detail);
  }
  return (await response.json()) as TResponse;
}

export const chat = (request: ChatRequest) =>
  postJson<ChatRequest, unknown>("/chat", request).then((payload) => {
    if (!isRecord(payload) || typeof payload.answer !== "string") throw new Error("The chat response was invalid.");
    const normalized = normalizeFinalChatResponse(payload);
    if (!normalized) throw new Error("The chat response was invalid.");
    return { ...normalized, answer: payload.answer };
  });

export class ChatStreamHttpError extends Error {
  constructor(public readonly status: number, public readonly demoLimit: string | null) {
    super(`Chat stream failed (${status}).`);
  }
}

export async function streamChat(
  request: ChatRequest,
  signal: AbortSignal,
  onAnswer: (answer: string) => void,
  endpoint = `${API_URL}/chat/stream`,
): Promise<ChatResponse> {
  let response: Response;
  try {
    response = await fetch(endpoint, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request), signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new Error("Could not reach the Engineering Intelligence API.");
  }
  if (!response.ok || !response.body) {
    throw new ChatStreamHttpError(response.status, response.headers.get("X-EIH-Demo-Limit"));
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let answer = "";
  let final: Omit<ChatResponse, "answer"> | undefined;
  let terminal = false;
  let eventName = "";
  let dataLines: string[] = [];

  const dispatchEvent = () => {
    const name = eventName;
    const lines = dataLines;
    eventName = "";
    dataLines = [];
    if (terminal) return;
    if (lines.length === 0 || !["token", "reset", "final", "error"].includes(name)) return;

    let data: unknown;
    try {
      data = JSON.parse(lines.join("\n"));
    } catch {
      throw new Error("The chat stream contained malformed event data.");
    }
    if (!isRecord(data)) throw new Error("The chat stream contained an invalid event.");

    if (name === "token") {
      if (typeof data.token !== "string") throw new Error("The chat stream contained an invalid token event.");
      answer += data.token;
      onAnswer(answer);
    } else if (name === "reset") {
      if (typeof data.answer !== "string") throw new Error("The chat stream contained an invalid reset event.");
      answer = data.answer;
      onAnswer(answer);
    } else if (name === "final") {
      const normalized = normalizeFinalChatResponse(data);
      if (!normalized) throw new Error("The chat stream returned an invalid final response.");
      final = normalized;
      terminal = true;
    } else {
      throw new Error(typeof data.detail === "string" ? data.detail : "Chat stream failed.");
    }
  };

  const processLine = (line: string) => {
    if (line === "") {
      dispatchEvent();
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") eventName = value;
    else if (field === "data") dataLines.push(value);
  };

  const processAvailableLines = (eof: boolean) => {
    while (true) {
      const delimiterIndex = buffer.search(/[\r\n]/);
      if (delimiterIndex < 0) break;
      const delimiter = buffer[delimiterIndex];
      if (delimiter === "\r" && delimiterIndex === buffer.length - 1 && !eof) break;
      const delimiterLength = delimiter === "\r" && buffer[delimiterIndex + 1] === "\n" ? 2 : 1;
      const line = buffer.slice(0, delimiterIndex);
      buffer = buffer.slice(delimiterIndex + delimiterLength);
      processLine(line);
    }
    if (eof) {
      if (buffer.length > 0) processLine(buffer);
      buffer = "";
      // SSE normally dispatches on a blank line. At EOF, dispatch a complete
      // pending event too, as required for a final event without a delimiter.
      dispatchEvent();
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      processAvailableLines(done);
      if (done) break;
    }
    if (!final) throw new Error("The chat stream ended before its final event.");
    return { ...final, answer };
  } catch (cause) {
    try { await reader.cancel(cause); } catch { /* Preserve the original parse, network, or abort error. */ }
    throw cause;
  } finally {
    try { reader.releaseLock(); } catch { /* A pending read can keep the lock until the stream settles. */ }
  }
}

export const search = (request: SearchRequest) =>
  postJson<SearchRequest, SearchResponse>("/search", request);

export async function fetchSource(id: string): Promise<FullSource> {
  const response = await fetch(`${API_URL}/sources/${encodeURIComponent(id)}`);
  if (!response.ok) throw new Error(`Could not load source (${response.status}).`);
  return (await response.json()) as FullSource;
}

export type DocumentItem = { document_id: string; source_path: string; status: string; error_message: string | null; page_count: number | null; updated_at: string };
export async function listDocuments(): Promise<DocumentItem[]> {
  const response = await fetch(`${API_URL}/documents`);
  if (!response.ok) throw new Error(`Could not load library (${response.status}).`);
  return ((await response.json()) as { documents: DocumentItem[] }).documents;
}
export async function uploadDocument(file: File): Promise<{ id: string; status: string; duplicate: boolean }> {
  const form = new FormData(); form.append("file", file);
  const response = await fetch(`${API_URL}/documents/upload`, { method: "POST", body: form });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail ?? `Upload failed (${response.status}).`);
  return payload;
}
export async function deleteDocument(id: string): Promise<void> {
  const response = await fetch(`${API_URL}/documents/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!response.ok) throw new Error(`Delete failed (${response.status}).`);
}
export type ConversationItem = { id: string; title: string; preview: string | null; updated_at: string };
export async function listConversations(): Promise<ConversationItem[]> {
  const response = await fetch(`${API_URL}/conversations`);
  if (!response.ok) throw new Error(`Could not load chat history (${response.status}).`);
  return ((await response.json()) as { conversations: ConversationItem[] }).conversations;
}
export type ConversationMessage = {
  id?: unknown;
  created_at?: unknown;
  role: "user" | "assistant";
  content: string;
  citations?: { indices?: number[]; sources?: ChatSource[]; retrieval_mode?: RetrievalMode; insufficient_evidence?: boolean; filters?: unknown };
};

export async function fetchConversation(id: string): Promise<ConversationMessage[]> {
  const response = await fetch(`${API_URL}/conversations/${encodeURIComponent(id)}`);
  if (!response.ok) throw new Error(`Could not load conversation (${response.status}).`);
  const payload = (await response.json()) as { messages: Array<{ id?: unknown; created_at?: unknown; role: "user" | "assistant"; content: string; citations?: { indices?: number[]; sources?: unknown[]; retrieval_mode?: RetrievalMode; insufficient_evidence?: boolean; filters?: unknown } }> };
  return payload.messages.map((message) => ({
    ...message,
    ...(message.citations ? {
      citations: {
        ...message.citations,
        ...(Array.isArray(message.citations.sources) ? { sources: normalizeSourceArray(message.citations.sources) } : {}),
      },
    } : {}),
  })) as ConversationMessage[];
}
export async function renameConversation(id: string, title: string): Promise<void> {
  const response = await fetch(`${API_URL}/conversations/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) });
  if (!response.ok) throw new Error(`Rename failed (${response.status}).`);
}
export async function deleteConversation(id: string): Promise<void> {
  const response = await fetch(`${API_URL}/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!response.ok) throw new Error(`Delete failed (${response.status}).`);
}
