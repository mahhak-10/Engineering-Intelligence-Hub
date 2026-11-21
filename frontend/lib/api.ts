export type RetrievalMode =
  | "vector" | "hybrid" | "keyword" | "keyword_or"
  | "keyword_identifier" | "keyword_combined";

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

export type ChatSource = {
  id: string;
  path: string;
  heading: string | null;
  start_line: number | null;
  end_line: number | null;
  page_number: number | null;
  score: number;
  snippet: string;
};

export type FullSource = {
  id: string; path: string; repo: string; type: string; heading: string | null; page_number: number | null;
  symbol: string | null; start_line: number | null; end_line: number | null; text: string;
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
  config: { mode?: RetrievalMode; top_k: number; model: string };
};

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
  postJson<ChatRequest, ChatResponse>("/chat", request);

export async function streamChat(
  request: ChatRequest,
  signal: AbortSignal,
  onAnswer: (answer: string) => void,
): Promise<ChatResponse> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}/chat/stream`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request), signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new Error("Could not reach the Engineering Intelligence API.");
  }
  if (!response.ok || !response.body) throw new Error(`Chat stream failed (${response.status}).`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let answer = "";
  let final: Omit<ChatResponse, "answer"> | undefined;
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? "";
    for (const event of events) {
      const eventName = event.match(/^event: (.+)$/m)?.[1];
      const dataLine = event.match(/^data: (.+)$/m)?.[1];
      if (!eventName || !dataLine) continue;
      const data = JSON.parse(dataLine) as { token?: string; detail?: string } & Omit<ChatResponse, "answer">;
      if (eventName === "token") {
        answer += data.token ?? "";
        onAnswer(answer);
      } else if (eventName === "reset") {
        answer = (data as { answer?: string }).answer ?? "";
        onAnswer(answer);
      } else if (eventName === "final") final = data;
      else if (eventName === "error") throw new Error(data.detail ?? "Chat stream failed.");
    }
    if (done) break;
  }
  if (!final) throw new Error("The chat stream ended before its final event.");
  return { ...final, answer } as ChatResponse;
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
export async function fetchConversation(id: string): Promise<Array<{ role: "user" | "assistant"; content: string; citations?: { indices?: number[]; sources?: ChatSource[]; retrieval_mode?: RetrievalMode; insufficient_evidence?: boolean } }>> {
  const response = await fetch(`${API_URL}/conversations/${encodeURIComponent(id)}`);
  if (!response.ok) throw new Error(`Could not load conversation (${response.status}).`);
  return ((await response.json()) as { messages: Array<{ role: "user" | "assistant"; content: string; citations?: { indices?: number[]; sources?: ChatSource[]; retrieval_mode?: RetrievalMode; insufficient_evidence?: boolean } }> }).messages;
}
export async function renameConversation(id: string, title: string): Promise<void> {
  const response = await fetch(`${API_URL}/conversations/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) });
  if (!response.ok) throw new Error(`Rename failed (${response.status}).`);
}
export async function deleteConversation(id: string): Promise<void> {
  const response = await fetch(`${API_URL}/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!response.ok) throw new Error(`Delete failed (${response.status}).`);
}
