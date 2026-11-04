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
};

export type ChatSource = {
  id: string;
  path: string;
  heading: string | null;
  start_line: number | null;
  end_line: number | null;
  score: number;
  snippet: string;
};

export type FullSource = {
  id: string; path: string; repo: string; type: string; heading: string | null;
  symbol: string | null; start_line: number | null; end_line: number | null; text: string;
};

export type ChatResponse = {
  answer: string;
  citations: number[];
  insufficient_evidence: boolean;
  sources: ChatSource[];
  latency_ms: number;
  context_truncated: boolean;
  abstention?: {
    enabled: boolean;
    threshold: number | null;
    threshold_rejected: boolean;
    model_insufficient_evidence: boolean | null;
    final_abstained: boolean;
  };
  config: { mode: RetrievalMode; top_k: number; model: string };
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
