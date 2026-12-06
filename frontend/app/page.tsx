"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useSearchParams } from "next/navigation";
import AppShell from "../components/app-shell";
import MarkdownAnswer from "../components/markdown-answer";
import AnswerExport from "../components/answer-export";
import ResearchScope from "../components/research-scope";
import { deleteConversation, fetchConversation, fetchSource, listConversations, renameConversation, streamChat, MAX_REPOSITORY_FILTER_LENGTH, MAX_SOURCE_PATH_FILTER_LENGTH } from "../lib/api";
import type { ConversationItem } from "../lib/api";
import type { ChatResponse, RetrievalMode, SearchFilters } from "../lib/api";
import { associateHistoricalQuestion } from "../lib/answer-export";
import { formatSourceReference, sourceLocation, sourceTypeLabel } from "../lib/source-reference";

type Message = {
  id: string;
  role: "user" | "assistant";
  text: string;
  question?: string;
  createdAt?: string;
  response?: ChatResponse | HistoricalChatResponse;
  incomplete?: "cancelled" | "interrupted";
};

type HistoricalChatResponse = Omit<ChatResponse, "insufficient_evidence"> & {
  insufficient_evidence?: boolean;
};

function finiteScore(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isScoreRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function validatedAppliedFilters(value: unknown): SearchFilters | null {
  if (!isScoreRecord(value)) return null;
  const allowedKeys = new Set(["repo", "doc_type", "source_path"]);
  if (Object.keys(value).some((key) => !allowedKeys.has(key))) return null;
  if (value.repo !== undefined && (typeof value.repo !== "string" || !value.repo.trim())) return null;
  if (value.source_path !== undefined && (typeof value.source_path !== "string" || !value.source_path.trim())) return null;
  if (value.doc_type !== undefined && !["doc", "code", "issue", "incident"].includes(value.doc_type as string)) return null;
  return {
    ...(typeof value.repo === "string" ? { repo: value.repo } : {}),
    ...(typeof value.doc_type === "string" ? { doc_type: value.doc_type as SearchFilters["doc_type"] } : {}),
    ...(typeof value.source_path === "string" ? { source_path: value.source_path } : {}),
  };
}

function appliedScopeLabel(value: unknown): string | null {
  const filters = validatedAppliedFilters(value);
  if (filters === null) return null;
  const labels = [
    filters.repo ? `Repository: ${filters.repo}` : null,
    filters.doc_type ? `Document type: ${filters.doc_type}` : null,
    filters.source_path ? `File path: ${filters.source_path}` : null,
  ].filter((item): item is string => item !== null);
  return labels.length ? labels.join(" · ") : "All sources";
}

const scoreSemantics: Record<RetrievalMode, { metric: string; rankingMetric: string; label: string }> = {
  vector: { metric: "cosine_similarity", rankingMetric: "cosine_similarity", label: "Cosine similarity" },
  keyword: { metric: "ts_rank", rankingMetric: "ts_rank", label: "Text rank (ts_rank)" },
  keyword_or: { metric: "ts_rank_cd", rankingMetric: "ts_rank_cd", label: "Text rank (ts_rank_cd)" },
  keyword_identifier: { metric: "ts_rank_cd", rankingMetric: "ts_rank_cd", label: "Text rank (ts_rank_cd)" },
  keyword_combined: { metric: "weighted_ts_rank_cd", rankingMetric: "weighted_ts_rank_cd", label: "Weighted text rank" },
  hybrid: { metric: "cosine_similarity", rankingMetric: "reciprocal_rank_fusion", label: "Cosine similarity" },
};

function sourceScoreLabels(source: ChatResponse["sources"][number]): string[] {
  const metadata = source.score_metadata;
  if (metadata === undefined) {
    return finiteScore(source.score)
      ? [`Score metric unavailable: ${source.score.toFixed(3)}`]
      : ["Score unavailable"];
  }

  if (!isScoreRecord(metadata)) return ["Score unavailable"];

  const value = metadata.value;
  const mode = metadata.retrieval_mode;
  const semantics = typeof mode === "string" && Object.hasOwn(scoreSemantics, mode)
    ? scoreSemantics[mode as RetrievalMode]
    : undefined;
  const displayMetricValid = semantics !== undefined && metadata.metric === semantics.metric;
  const result = displayMetricValid && finiteScore(value)
    ? [`${semantics.label}: ${value.toFixed(3)}`]
    : [finiteScore(value) ? `Score metric unavailable: ${value.toFixed(3)}` : "Score unavailable"];

  const rankingValue = metadata.ranking_value;
  const rankingMetricValid = semantics !== undefined
    && metadata.ranking_metric === semantics.rankingMetric;
  if (mode === "hybrid" && rankingMetricValid && finiteScore(rankingValue)) {
    result.push(`Ranked by reciprocal rank fusion: ${rankingValue.toFixed(3)}`);
  }
  return result;
}

function sourceFilename(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

function validHistoricalMessageId(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0 && value.length <= 256 && !/[\u0000-\u001f\u007f]/.test(value);
}

function validHistoricalTimestamp(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0 && value.length <= 128 && !/[\u0000-\u001f\u007f]/.test(value);
}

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
  const [scopeFilters, setScopeFilters] = useState<SearchFilters>({});
  const [scopeResetKey, setScopeResetKey] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [expandedSources, setExpandedSources] = useState<Record<string, string>>({});
  const [activeSource, setActiveSource] = useState("");
  const [controller, setController] = useState<AbortController | null>(null);
  const [conversationId, setConversationId] = useState<string | undefined>();
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [retryQuestion, setRetryQuestion] = useState("");
  const copyScope = requestedConversationId ?? "new";
  const [copyFeedback, setCopyFeedback] = useState<{ scope: string; items: Record<string, "copied" | "failed"> }>({ scope: "new", items: {} });
  const [loadingConversation, setLoadingConversation] = useState(false);
  const requestGeneration = useRef(0);
  const streamGeneration = useRef(0);
  const messageIdentitySequence = useRef(0);
  const activeStream = useRef<{ id: number; controller: AbortController; conversationId?: string; assistantMessageId: string } | null>(null);
  const conversationRequests = useRef(new Map<string, ReturnType<typeof fetchConversation>>());
  const previousScopeConversation = useRef(requestedConversationId);
  const copyTimers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const copyOperations = useRef(new Map<string, number>());
  const copySequence = useRef(0);
  const copyScopeRef = useRef(copyScope);
  function nextMessageId(role: Message["role"]): string {
    messageIdentitySequence.current += 1;
    return `local-${role}-${messageIdentitySequence.current}`;
  }
  useEffect(() => { void listConversations().then(setConversations).catch(() => undefined); }, []);
  useEffect(() => { copyScopeRef.current = copyScope; }, [copyScope]);
  useEffect(() => {
    for (const timer of copyTimers.current.values()) clearTimeout(timer);
    copyTimers.current.clear();
    copyOperations.current.clear();
  }, [requestedConversationId]);
  useEffect(() => () => {
    for (const timer of copyTimers.current.values()) clearTimeout(timer);
    copyOperations.current.clear();
  }, []);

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
    setCopyFeedback({ scope: "new", items: {} });
    copyOperations.current.clear();
    setConversationId(undefined);
    setScopeFilters({});
    setScopeResetKey((key) => key + 1);
    if (window.location.pathname !== "/" || window.location.search) window.history.pushState(null, "", "/");
  }

  const loadConversation = useCallback((item: ConversationItem) => {
    invalidateActiveStream();
    const target = `/?conversation=${encodeURIComponent(item.id)}`;
    if (`${window.location.pathname}${window.location.search}` !== target) window.history.pushState(null, "", target);
  }, [invalidateActiveStream]);

  useEffect(() => {
    if (previousScopeConversation.current !== requestedConversationId) {
      previousScopeConversation.current = requestedConversationId;
      setScopeFilters({});
      setScopeResetKey((key) => key + 1);
    }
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
        const usedMessageIds = new Set<string>();
        setMessages(stored.map((message, index) => {
          const sources = message.citations?.sources ?? [];
          const response = message.role === "assistant" ? ({ answer: message.content, citations: message.citations?.indices ?? [], ...(typeof message.citations?.insufficient_evidence === "boolean" ? { insufficient_evidence: message.citations.insufficient_evidence } : {}), sources, latency_ms: 0, context_truncated: false, conversation_id: requestedConversationId, config: { ...(message.citations?.retrieval_mode ? { mode: message.citations.retrieval_mode } : {}), top_k: 5, model: "stored", filters: message.citations?.filters } } as HistoricalChatResponse) : undefined;
          let id = validHistoricalMessageId(message.id) && !usedMessageIds.has(message.id) ? message.id : nextMessageId(message.role);
          while (usedMessageIds.has(id)) id = nextMessageId(message.role);
          usedMessageIds.add(id);
          return {
            id,
            role: message.role,
            text: message.content,
            ...(message.role === "assistant" ? { question: associateHistoricalQuestion(stored, index) ?? undefined } : {}),
            ...(validHistoricalTimestamp(message.created_at) ? { createdAt: message.created_at } : {}),
            response,
          } as Message;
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
        setExpandedSources((items) => ({ ...items, [id]: source.text }));
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Could not load source text.");
      }
    }
    const card = document.getElementById(`source-${id}`);
    const details = card?.closest("details");
    if (details) details.open = true;
    card?.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  async function copySourceReference(source: ChatResponse["sources"][number], sourceNumber: number, key: string) {
    const operation = copySequence.current + 1;
    copySequence.current = operation;
    copyOperations.current.set(key, operation);
    const isCurrentOperation = () => copyOperations.current.get(key) === operation && copyScopeRef.current === copyScope;
    const updateFeedback = (status: "copied" | "failed") => {
      if (!isCurrentOperation()) return;
      setCopyFeedback((current) => ({ scope: copyScope, items: { ...(current.scope === copyScope ? current.items : {}), [key]: status } }));
    };
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable.");
      await navigator.clipboard.writeText(formatSourceReference(source, sourceNumber));
      updateFeedback("copied");
    } catch {
      updateFeedback("failed");
    }
    if (!isCurrentOperation()) return;
    const currentTimer = copyTimers.current.get(key);
    if (currentTimer) clearTimeout(currentTimer);
    const timer = setTimeout(() => {
      if (!isCurrentOperation()) return;
      setCopyFeedback((current) => {
        if (current.scope !== copyScope) return current;
        const next = { ...current.items };
        delete next[key];
        return { scope: current.scope, items: next };
      });
      copyTimers.current.delete(key);
    }, 2500);
    copyTimers.current.set(key, timer);
  }

  async function sendQuestion(text: string) {
    text = text.trim();
    if (!text || loading || activeStream.current) return;
    if (scopeFilters.repo && [...scopeFilters.repo].length > MAX_REPOSITORY_FILTER_LENGTH) {
      setError(`Repository filter exceeds ${MAX_REPOSITORY_FILTER_LENGTH.toLocaleString()} characters and cannot be submitted.`);
      return;
    }
    if (scopeFilters.source_path && [...scopeFilters.source_path].length > MAX_SOURCE_PATH_FILTER_LENGTH) {
      setError(`File path filter exceeds ${MAX_SOURCE_PATH_FILTER_LENGTH.toLocaleString()} characters and cannot be submitted.`);
      return;
    }

    setQuestion("");
    const userMessageId = nextMessageId("user");
    const assistantMessageId = nextMessageId("assistant");
    setMessages((items) => [...items, { id: userMessageId, role: "user", text }, { id: assistantMessageId, role: "assistant", text: "", question: text }]);
    setError("");
    setLoading(true);
    const abortController = new AbortController();
    const streamIdentity = {
      id: ++streamGeneration.current,
      controller: abortController,
      conversationId,
      assistantMessageId,
    };
    activeStream.current = streamIdentity;
    setController(abortController);
    const submittedFilters: SearchFilters = {
      ...(scopeFilters.repo?.trim() ? { repo: scopeFilters.repo } : {}),
      ...(scopeFilters.doc_type ? { doc_type: scopeFilters.doc_type } : {}),
      ...(scopeFilters.source_path?.trim() ? { source_path: scopeFilters.source_path } : {}),
    };
    const request = {
      question: text,
      mode,
      top_k: 5,
      conversation_id: conversationId,
      ...(Object.keys(submittedFilters).length > 0 ? { filters: submittedFilters } : {}),
    };
    try {
      const response = await streamChat(request, abortController.signal, (answer) => {
        if (activeStream.current !== streamIdentity) return;
        setMessages((items) => items.map((item) => item.id === streamIdentity.assistantMessageId ? { ...item, text: answer } : item));
      });
      if (activeStream.current !== streamIdentity) return;
      setMessages((items) => items.map((item) => item.id === streamIdentity.assistantMessageId ? { ...item, text: response.answer, response } : item));
      setConversationId(response.conversation_id);
      setRetryQuestion("");
      void listConversations().then(setConversations).catch(() => undefined);
    } catch (cause) {
      if (activeStream.current !== streamIdentity) return;
      const wasCancelled = cause instanceof DOMException && cause.name === "AbortError";
      setMessages((items) => items.map((item) =>
        item.id === streamIdentity.assistantMessageId && item.role === "assistant" && item.text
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

      <ResearchScope filters={scopeFilters} setFilters={setScopeFilters} resetKey={scopeResetKey} />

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
        {messages.map((message) => message.role === "assistant" && !message.text && !message.response ? null : (
          <article key={message.id} className={message.role === "user" ? "ml-auto max-w-[90%] rounded-2xl bg-accent px-4 py-3 text-app-bg" : "max-w-full rounded-2xl border border-border bg-surface px-4 py-3"}>
            <p className={`mb-2 text-[11px] font-semibold uppercase tracking-[0.16em] ${message.role === "user" ? "text-app-bg/70" : "text-accent"}`}>{message.role === "user" ? "You" : "Engineering Hub"}</p>
            {message.role === "assistant" && <p className="mb-2 text-xs text-text-secondary">Retrieval mode: {message.response?.config.mode ?? "Historical mode unavailable"}</p>}
            {message.response
              ? <MarkdownAnswer answer={message.text} sources={message.response.sources} citations={message.response.citations} onCitationClick={(sourceId) => void openSource(sourceId)} />
              : <p className="whitespace-pre-wrap text-sm leading-6">{message.text}</p>}
            {message.incomplete && <p role="status" className="mt-3 rounded-lg border border-amber-700/50 bg-amber-950/40 px-3 py-2 text-sm text-amber-200">Response incomplete — generation was {message.incomplete === "cancelled" ? "cancelled" : "interrupted"}.</p>}
            {message.response?.insufficient_evidence && (
              <p className="mt-3 rounded-lg border border-amber-700/50 bg-amber-950/40 px-3 py-2 text-sm font-medium text-amber-200">No sufficient evidence was found in the retrieved sources.</p>
            )}
            {message.response && message.response.insufficient_evidence === undefined && (
              <p className="mt-3 rounded-lg border border-border bg-app-bg px-3 py-2 text-sm text-text-secondary">Evidence status unavailable.</p>
            )}
            {message.response && !message.incomplete && appliedScopeLabel(message.response.config.filters) !== null && (
              <p className="mt-2 text-xs text-text-secondary">Applied scope: {appliedScopeLabel(message.response.config.filters)}</p>
            )}
              {message.response?.rewritten_query && <p className="mt-2 text-xs text-text-secondary">Rewritten query: {message.response.rewritten_query}</p>}
            {message.response?.context_truncated && (
              <p className="mt-3 text-xs text-text-secondary">Some retrieved sources were omitted to fit the context limit.</p>
            )}
            {message.role === "assistant" && message.response && !message.incomplete && (
              <AnswerExport
                messageId={message.id}
                input={{
                  question: message.question,
                  answer: message.text,
                  completionState: "completed",
                  retrievalMode: message.response.config.mode,
                  filters: message.response.config.filters,
                  insufficientEvidence: message.response.insufficient_evidence,
                  citations: message.response.citations,
                  sources: message.response.sources.map((source, sourceIndex) => ({ ...source, citation_index: source.citation_index ?? sourceIndex + 1 })),
                }}
              />
            )}
            {message.response && message.response.sources.length > 0 && (
              <details className="mt-4 border-t border-border pt-3">
                <summary className="cursor-pointer text-xs font-medium">Sources ({message.response.sources.length})</summary>
                <ul className="mt-3 space-y-3">
                  {message.response.sources.map((source, sourceIndex) => {
                    const displayIndex = source.citation_index ?? sourceIndex + 1;
                    const referenceKey = `${message.id}:${source.id}`;
                    const reference = formatSourceReference(source, displayIndex);
                    const feedback = copyFeedback.scope === copyScope ? copyFeedback.items[referenceKey] : undefined;
                    return <li id={`source-${source.id}`} key={source.id} className={`rounded-lg border border-border p-3 text-xs transition-colors ${activeSource === source.id ? "bg-surface-elevated ring-2 ring-accent" : "bg-app-bg"}`}>
                      <button type="button" onClick={() => void openSource(source.id)} className="min-w-0 max-w-full break-words font-mono text-left text-accent underline hover:text-accent-soft">[{displayIndex}] {sourceFilename(source.path)}</button>
                      <p className="mt-1 break-words text-text-secondary">Filename: {sourceFilename(source.path)}</p>
                      {source.repo && <p className="mt-1 break-words text-text-secondary"><span>Repository: </span><span>{source.repo}</span></p>}
                      {sourceTypeLabel(source.type) && <p className="mt-1 break-words text-text-secondary"><span>{sourceTypeLabel(source.type)}</span></p>}
                      {source.symbol && <p className="mt-1 break-words text-text-secondary"><span>Symbol: </span><span>{source.symbol}</span></p>}
                      {source.heading && <p className="mt-1 break-words text-text-secondary">{source.heading}</p>}
                      <p className="mt-1 break-words text-text-secondary"><span>Indexed path: </span><span>{source.path}</span></p>
                      <p className="mt-1 break-words text-text-secondary">{[sourceLocation(source), ...sourceScoreLabels(source)].filter(Boolean).join(" · ")}</p>
                      <p className="mt-2 max-w-full break-words whitespace-pre-wrap text-text-secondary">{expandedSources[source.id] ?? source.snippet}</p>
                      {!expandedSources[source.id] && <button type="button" onClick={() => void openSource(source.id)} className="mt-2 text-accent underline hover:text-accent-soft">Load full chunk</button>}
                      <div className="mt-3 flex flex-wrap items-center gap-2">
                        <button type="button" onClick={() => void copySourceReference(source, displayIndex, referenceKey)} className="rounded-md border border-border px-2 py-1 text-accent hover:bg-surface-elevated" aria-label={`Copy reference for source ${displayIndex}`}>Copy reference</button>
                        {feedback === "copied" && <span role="status" className="text-text-secondary">Copied</span>}
                        {feedback === "failed" && <span role="alert" className="text-amber-200">Could not copy reference. Select and copy the text below.</span>}
                      </div>
                      {feedback === "failed" && <textarea aria-label="Source reference fallback" readOnly value={reference} rows={reference.split("\n").length} className="mt-2 min-h-24 w-full resize-y overflow-x-auto whitespace-pre border border-border bg-surface-elevated p-2 font-mono text-[11px] text-text-secondary" />}
                    </li>;
                  })}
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
