"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useSearchParams } from "next/navigation";
import AppShell from "../components/app-shell";
import { deleteConversation, fetchConversation, fetchSource, listConversations, renameConversation, streamChat } from "../lib/api";
import type { ConversationItem } from "../lib/api";
import type { ChatResponse, FullSource, RetrievalMode } from "../lib/api";

type Message = {
  role: "user" | "assistant";
  text: string;
  response?: ChatResponse | HistoricalChatResponse;
  incomplete?: "cancelled" | "interrupted";
};

type HistoricalChatResponse = Omit<ChatResponse, "insufficient_evidence"> & {
  insufficient_evidence?: boolean;
};

const suggestedQuestions = [
  { title: "Request timeouts", prompt: "How does Requests handle timeouts?" },
  { title: "Axios configuration", prompt: "How does Axios merge configuration?" },
  { title: "Incident patterns", prompt: "What recurring failure patterns appear in the engineering documentation?" },
];

function ChatPage() {
  const searchParams = useSearchParams();
  const conversationParams = searchParams.getAll("conversation");
  const requestedConversationId = conversationParams[0] ?? null;
  const queryIsAmbiguous = conversationParams.length > 1;
  const [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<RetrievalMode>("vector");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [expandedSources, setExpandedSources] = useState<Record<string, FullSource>>({});
  const [activeSource, setActiveSource] = useState("");
  const [controller, setController] = useState<AbortController | null>(null);
  const [conversationId, setConversationId] = useState<string | undefined>();
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [retryQuestion, setRetryQuestion] = useState("");
  const [loadingConversation, setLoadingConversation] = useState(false);
  const requestGeneration = useRef(0);
  const streamGeneration = useRef(0);
  const activeStream = useRef<{ id: number; controller: AbortController; conversationId?: string } | null>(null);
  const conversationRequests = useRef(new Map<string, ReturnType<typeof fetchConversation>>());
  useEffect(() => { void listConversations().then(setConversations).catch(() => undefined); }, []);

  const abortActiveStream = useCallback(() => {
    const current = activeStream.current;
    activeStream.current = null;
    if (current) current.controller.abort();
  }, []);

  const invalidateActiveStream = useCallback(() => {
    abortActiveStream();
    setController(null);
    setLoading(false);
  }, [abortActiveStream]);

  function resetChat() {
    requestGeneration.current += 1;
    invalidateActiveStream();
    setLoadingConversation(false);
    setError("");
    setMessages([]);
    setConversationId(undefined);
    if (window.location.pathname !== "/" || window.location.search) window.history.pushState(null, "", "/");
  }

  const loadConversation = useCallback((item: ConversationItem) => {
    invalidateActiveStream();
    const target = `/?conversation=${encodeURIComponent(item.id)}`;
    if (`${window.location.pathname}${window.location.search}` !== target) window.history.pushState(null, "", target);
  }, [invalidateActiveStream]);

  useEffect(() => {
    abortActiveStream();
    const generation = ++requestGeneration.current;
    let active = true;
    const load = async () => {
      await Promise.resolve();
      if (!active || requestGeneration.current !== generation) return;
      setController(null);
      setLoading(false);
      if (!requestedConversationId) {
        setConversationId(undefined);
        setMessages([]);
        setError("");
        setLoadingConversation(false);
        return;
      }

      setMessages([]);
      setConversationId(undefined);
      setError("");
      if (queryIsAmbiguous || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(requestedConversationId)) {
        setLoadingConversation(false);
        setError("This conversation link is invalid. Choose a saved conversation or start a new chat.");
        return;
      }

      setLoadingConversation(true);
      let request = conversationRequests.current.get(requestedConversationId);
      if (!request) {
        request = fetchConversation(requestedConversationId);
        conversationRequests.current.set(requestedConversationId, request);
        void request.then(
          () => { if (conversationRequests.current.get(requestedConversationId) === request) conversationRequests.current.delete(requestedConversationId); },
          () => { if (conversationRequests.current.get(requestedConversationId) === request) conversationRequests.current.delete(requestedConversationId); },
        );
      }

      try {
        const stored = await request;
        if (!active || requestGeneration.current !== generation) return;
        setConversationId(requestedConversationId);
        setMessages(stored.map((message) => {
          const sources = message.citations?.sources ?? [];
          const response = message.role === "assistant" ? ({ answer: message.content, citations: message.citations?.indices ?? [], ...(typeof message.citations?.insufficient_evidence === "boolean" ? { insufficient_evidence: message.citations.insufficient_evidence } : {}), sources, latency_ms: 0, context_truncated: false, conversation_id: requestedConversationId, config: { ...(message.citations?.retrieval_mode ? { mode: message.citations.retrieval_mode } : {}), top_k: 5, model: "stored" } } as HistoricalChatResponse) : undefined;
          return { role: message.role, text: message.content, response } as Message;
        }));
        setLoadingConversation(false);
      } catch (cause) {
        if (!active || requestGeneration.current !== generation) return;
        setConversationId(undefined);
        setMessages([]);
        setLoadingConversation(false);
        setError(cause instanceof Error ? cause.message : "Could not load conversation.");
      }
    };
    void load();
    return () => { active = false; requestGeneration.current += 1; };
  }, [requestedConversationId, queryIsAmbiguous, abortActiveStream]);

  async function removeHistory(id: string) {
    try { await deleteConversation(id); setConversations((items) => items.filter((item) => item.id !== id)); if (conversationId === id) { setConversationId(undefined); setMessages([]); } }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Could not delete conversation."); }
  }

  async function renameHistory(item: ConversationItem) {
    const title = window.prompt("Conversation name", item.title ?? "");
    if (!title?.trim()) return;
    try { await renameConversation(item.id, title.trim()); setConversations(await listConversations()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Could not rename conversation."); }
  }

  async function openSource(id: string) {
    setActiveSource(id);
    if (!expandedSources[id]) {
      try {
        const source = await fetchSource(id);
        setExpandedSources((items) => ({ ...items, [id]: source }));
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Could not load source text.");
      }
    }
    const card = document.getElementById(`source-${id}`);
    const details = card?.closest("details");
    if (details) details.open = true;
    card?.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function renderAnswer(text: string, sources: ChatResponse["sources"], citations: ChatResponse["citations"]) {
    const byIndex = new Map(sources.map((source, index) => [index + 1, source]));
    const declaredCitations = new Set(citations);
    return text.split(/(\[\d+\])/g).map((part, index) => {
      const match = /^\[(\d+)\]$/.exec(part);
      const citationIndex = match ? Number(match[1]) : undefined;
      const source = citationIndex !== undefined && declaredCitations.has(citationIndex)
        ? byIndex.get(citationIndex)
        : undefined;
      return source ? (
        <button key={`${part}-${index}`} type="button" onClick={() => void openSource(source.id)} className="font-medium text-accent underline underline-offset-2 hover:text-accent-soft">{part}</button>
      ) : <span key={`${part}-${index}`}>{part}</span>;
    });
  }

  async function sendQuestion(text: string) {
    text = text.trim();
    if (!text || loading || activeStream.current) return;

    setMessages((items) => [...items, { role: "user", text }]);
    setQuestion("");
    setError("");
    setLoading(true);
    const abortController = new AbortController();
    const streamIdentity = {
      id: ++streamGeneration.current,
      controller: abortController,
      conversationId,
    };
    activeStream.current = streamIdentity;
    setController(abortController);
    setMessages((items) => [...items, { role: "assistant", text: "" }]);
    try {
      const response = await streamChat({ question: text, mode, top_k: 5, conversation_id: conversationId }, abortController.signal, (answer) => {
        if (activeStream.current !== streamIdentity) return;
        setMessages((items) => items.map((item, index) => index === items.length - 1 ? { ...item, text: answer } : item));
      });
      if (activeStream.current !== streamIdentity) return;
      setMessages((items) => items.map((item, index) => index === items.length - 1 ? { ...item, text: response.answer, response } : item));
      setConversationId(response.conversation_id);
      setRetryQuestion("");
      void listConversations().then(setConversations).catch(() => undefined);
    } catch (cause) {
      if (activeStream.current !== streamIdentity) return;
      const wasCancelled = cause instanceof DOMException && cause.name === "AbortError";
      setMessages((items) => items.map((item, index) =>
        index === items.length - 1 && item.role === "assistant" && item.text
          ? { ...item, incomplete: wasCancelled ? "cancelled" : "interrupted" }
          : item,
      ));
      if (wasCancelled) {
        setError("The response was cancelled.");
      } else {
        setError(cause instanceof Error ? cause.message : "The request failed.");
        setRetryQuestion(text);
      }
    } finally {
      if (activeStream.current === streamIdentity) {
        activeStream.current = null;
        setLoading(false);
        setController(null);
      }
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    setQuestion("");
    await sendQuestion(text);
  }

  function recentConversations() {
    return <div className="mt-8 flex min-h-0 flex-1 flex-col">
      <div className="flex items-center justify-between px-1">
        <h2 className="text-xs font-semibold uppercase tracking-[0.14em] text-text-secondary">Recent conversations</h2>
        <span className="rounded-full bg-surface-elevated px-2 py-0.5 text-[11px] text-text-secondary">{conversations.length}</span>
      </div>
      <ul className="mt-3 min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">{conversations.map((item) => {
        const selected = conversationId === item.id;
        const title = item.title || item.preview || "Conversation";
        return <li key={item.id} className="group rounded-xl">
          <div className={`flex items-start gap-1 rounded-xl ${selected ? "bg-surface-elevated" : "hover:bg-surface-elevated"}`}>
            <button data-close-navigation="true" className="min-w-0 flex-1 rounded-xl px-3 py-2.5 text-left text-sm" title={title} aria-current={selected ? "page" : undefined} onClick={() => void loadConversation(item)}>
              <span className={`block truncate font-medium ${selected ? "text-text-primary" : "text-text-secondary group-hover:text-text-primary"}`}>{title}</span>
              {item.preview && item.title && <span className="mt-1 block truncate text-xs text-text-secondary">{item.preview}</span>}
            </button>
            <div className="flex shrink-0 gap-1 px-2 pt-2.5">
              <button aria-label={`Rename ${title}`} title="Rename conversation" onClick={() => void renameHistory(item)} className="rounded-md px-1.5 py-1 text-[11px] text-text-secondary hover:bg-border hover:text-text-primary">Rename</button>
              <button aria-label={`Delete ${title}`} title="Delete conversation" onClick={() => void removeHistory(item.id)} className="rounded-md px-1.5 py-1 text-[11px] text-text-secondary hover:bg-red-950/50 hover:text-red-200">Delete</button>
            </div>
          </div>
        </li>;
      })}</ul>
    </div>;
  }

  return (
    <AppShell action={{ label: "New chat", onClick: resetChat }} sidebarContent={recentConversations()}>
      <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-app-bg text-text-primary">
      <header className="border-b border-border pb-6">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">Ask your engineering corpus</h1>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-text-secondary">Explore your engineering knowledge base with answers grounded in retrieved documentation and code.</p>
      </header>

      <section aria-live="polite" className="flex flex-1 flex-col gap-5 py-6">
        {loadingConversation && <p role="status" className="text-sm text-text-secondary">Loading saved conversation...</p>}
        {!loadingConversation && messages.length === 0 && !error && (
          <div data-testid="welcome-panel" className="rounded-2xl border border-border bg-surface p-6 shadow-lg shadow-black/10 sm:p-8">
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent">Start a research thread</p>
            <h2 className="mt-3 text-2xl font-semibold tracking-tight text-text-primary">What would you like to understand?</h2>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-text-secondary">Ask a focused question and we’ll ground the response in your engineering documentation.</p>
            <div className="mt-6 grid gap-3 md:grid-cols-3">
              {suggestedQuestions.map((suggestion) => (
                <button
                  key={suggestion.title}
                  type="button"
                  onClick={() => setQuestion(suggestion.prompt)}
                  className="group rounded-xl border border-border bg-surface-elevated p-4 text-left transition-colors hover:border-accent hover:bg-[#332820]"
                >
                  <span className="text-sm font-semibold text-text-primary group-hover:text-accent-soft">{suggestion.title}</span>
                  <span className="mt-2 block text-sm leading-5 text-text-secondary">{suggestion.prompt}</span>
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message, index) => message.role === "assistant" && !message.text && !message.response ? null : (
          <article key={`${message.role}-${index}`} className={message.role === "user" ? "ml-auto max-w-[90%] rounded-2xl bg-accent px-4 py-3 text-app-bg" : "max-w-full rounded-2xl border border-border bg-surface px-4 py-3"}>
            <p className={`mb-2 text-[11px] font-semibold uppercase tracking-[0.16em] ${message.role === "user" ? "text-app-bg/70" : "text-accent"}`}>{message.role === "user" ? "You" : "Engineering Hub"}</p>
            {message.role === "assistant" && <p className="mb-2 text-xs text-text-secondary">Retrieval mode: {message.response?.config.mode ?? "Historical mode unavailable"}</p>}
            <p className="whitespace-pre-wrap text-sm leading-6">{message.response ? renderAnswer(message.text, message.response.sources, message.response.citations) : message.text}</p>
            {message.incomplete && <p role="status" className="mt-3 rounded-lg border border-amber-700/50 bg-amber-950/40 px-3 py-2 text-sm text-amber-200">Response incomplete — generation was {message.incomplete === "cancelled" ? "cancelled" : "interrupted"}.</p>}
            {message.response?.insufficient_evidence && (
              <p className="mt-3 rounded-lg border border-amber-700/50 bg-amber-950/40 px-3 py-2 text-sm font-medium text-amber-200">No sufficient evidence was found in the retrieved sources.</p>
            )}
            {message.response && message.response.insufficient_evidence === undefined && (
              <p className="mt-3 rounded-lg border border-border bg-app-bg px-3 py-2 text-sm text-text-secondary">Evidence status unavailable.</p>
            )}
              {message.response?.rewritten_query && <p className="mt-2 text-xs text-text-secondary">Rewritten query: {message.response.rewritten_query}</p>}
            {message.response?.context_truncated && (
              <p className="mt-3 text-xs text-text-secondary">Some retrieved sources were omitted to fit the context limit.</p>
            )}
            {message.response && message.response.sources.length > 0 && (
              <details className="mt-4 border-t border-border pt-3">
                <summary className="cursor-pointer text-xs font-medium">Sources ({message.response.sources.length})</summary>
                <ul className="mt-3 space-y-3">
                  {message.response.sources.map((source, sourceIndex) => (
                    <li id={`source-${source.id}`} key={source.id} className={`rounded-lg border border-border p-3 text-xs transition-colors ${activeSource === source.id ? "bg-surface-elevated ring-2 ring-accent" : "bg-app-bg"}`}>
                      <button type="button" onClick={() => void openSource(source.id)} className="font-mono text-left text-accent underline hover:text-accent-soft">[{sourceIndex + 1}] {source.path}</button>
                      {source.heading && <p className="mt-1 text-text-secondary">{source.heading}</p>}
                      <p className="mt-1 text-text-secondary">{source.page_number != null ? `Page ${source.page_number}` : source.start_line != null ? `Lines ${source.start_line}${source.end_line != null ? `–${source.end_line}` : ""}` : ""} · score {source.score.toFixed(3)}</p>
                      <p className="mt-2 whitespace-pre-wrap text-text-secondary">{expandedSources[source.id]?.text ?? source.snippet}</p>
                      {!expandedSources[source.id] && <button type="button" onClick={() => void openSource(source.id)} className="mt-2 text-accent underline hover:text-accent-soft">Load full chunk</button>}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </article>
        ))}
        {loading && <p className="text-sm text-text-secondary">Searching sources and drafting an answer…</p>}
        {error && <div role="alert" className="rounded-lg border border-red-700/60 bg-red-950/40 p-3 text-sm text-red-200">{error}</div>}
        {retryQuestion && !loading && <button type="button" onClick={() => void sendQuestion(retryQuestion)} className="self-start rounded-lg border border-border bg-surface px-3 py-2 text-sm hover:bg-surface-elevated">Retry last question</button>}
      </section>

      <form data-testid="question-composer" aria-label="Question composer" onSubmit={submit} className={`${messages.length === 0 ? "relative" : "sticky bottom-0"} rounded-2xl border border-border bg-surface p-3 shadow-lg shadow-black/20 sm:p-4`}>
        <label htmlFor="question" className="sr-only">Your question</label>
        <textarea id="question" value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={2000} rows={3} placeholder="Ask a question about Requests, Axios, or an incident…" className="min-h-24 w-full resize-y bg-transparent px-2 py-1 text-sm leading-6 outline-none placeholder:text-text-secondary" />
        <div className="flex flex-col gap-3 border-t border-border pt-3 sm:flex-row sm:items-center">
          <label htmlFor="retrieval-mode" className="flex items-center gap-2 text-xs text-text-secondary sm:mr-auto">
            Retrieval
            <select id="retrieval-mode" value={mode} onChange={(event) => setMode(event.target.value as RetrievalMode)} className="rounded-md border border-border bg-surface-elevated px-2 py-1 text-text-primary">
              <option value="vector">Vector</option><option value="hybrid">Hybrid</option>
              <option value="keyword">Keyword (legacy)</option><option value="keyword_or">Keyword OR</option>
              <option value="keyword_identifier">Identifiers</option><option value="keyword_combined">Keyword combined</option>
            </select>
          </label>
          <button type="submit" disabled={loading || !question.trim()} className="w-full rounded-lg bg-accent px-4 py-2 text-sm font-medium text-app-bg hover:bg-accent-soft disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto sm:px-5">
            {loading ? "Working…" : "Ask"}
          </button>
          {loading && <button type="button" onClick={() => controller?.abort()} className="w-full rounded-lg border border-border px-4 py-2 text-sm text-text-primary hover:bg-surface-elevated sm:w-auto">Cancel</button>}
        </div>
      </form>
      </main>
    </AppShell>
  );
}

export default function Home() {
  return <Suspense fallback={<main role="status" className="p-6 text-sm text-text-secondary">Loading chat...</main>}><ChatPage /></Suspense>;
}
