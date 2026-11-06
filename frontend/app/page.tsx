"use client";

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import Link from "next/link";
import { deleteConversation, fetchConversation, fetchSource, listConversations, renameConversation, streamChat } from "../lib/api";
import type { ConversationItem } from "../lib/api";
import type { ChatResponse, FullSource, RetrievalMode } from "../lib/api";

type Message = {
  role: "user" | "assistant";
  text: string;
  response?: ChatResponse;
};

export default function Home() {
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

  useEffect(() => { void listConversations().then(setConversations).catch(() => undefined); }, []);

  async function loadConversation(item: ConversationItem) {
    setError("");
    try {
      const stored = await fetchConversation(item.id);
      setConversationId(item.id);
      setMessages(stored.map((message) => {
        const sources = message.citations?.sources ?? [];
        const response = message.role === "assistant" ? ({ answer: message.content, citations: message.citations?.indices ?? [], insufficient_evidence: false, sources, latency_ms: 0, context_truncated: false, conversation_id: item.id, config: { mode, top_k: 5, model: "stored" } } as ChatResponse) : undefined;
        return { role: message.role, text: message.content, response } as Message;
      }));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not load conversation."); }
  }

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

  function renderAnswer(text: string, sources: ChatResponse["sources"]) {
    const byIndex = new Map(sources.map((source, index) => [index + 1, source]));
    return text.split(/(\[\d+\])/g).map((part, index) => {
      const match = /^\[(\d+)\]$/.exec(part);
      const source = match ? byIndex.get(Number(match[1])) : undefined;
      return source ? (
        <button key={`${part}-${index}`} type="button" onClick={() => void openSource(source.id)} className="font-medium text-blue-700 underline underline-offset-2 dark:text-blue-300">{part}</button>
      ) : <span key={`${part}-${index}`}>{part}</span>;
    });
  }

  async function sendQuestion(text: string) {
    text = text.trim();
    if (!text || loading) return;

    setMessages((items) => [...items, { role: "user", text }]);
    setQuestion("");
    setError("");
    setLoading(true);
    const abortController = new AbortController();
    setController(abortController);
    setMessages((items) => [...items, { role: "assistant", text: "" }]);
    try {
      const response = await streamChat({ question: text, mode, top_k: 5, conversation_id: conversationId }, abortController.signal, (answer) => {
        setMessages((items) => items.map((item, index) => index === items.length - 1 ? { ...item, text: answer } : item));
      });
      setMessages((items) => items.map((item, index) => index === items.length - 1 ? { ...item, text: response.answer, response } : item));
      setConversationId(response.conversation_id);
      setRetryQuestion("");
      void listConversations().then(setConversations).catch(() => undefined);
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") {
        setError("The response was cancelled.");
      } else {
        setError(cause instanceof Error ? cause.message : "The request failed.");
        setRetryQuestion(text);
      }
    } finally {
      setLoading(false);
      setController(null);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    setQuestion("");
    await sendQuestion(text);
  }

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-6xl gap-6 px-5 py-8 sm:px-8">
      <aside className="hidden w-60 shrink-0 border-r border-zinc-200 pr-4 md:block dark:border-zinc-800">
        <Link href="/library" className="text-sm font-medium text-blue-700 underline">Document library</Link>
        <button className="my-4 block text-sm underline" onClick={() => { setMessages([]); setConversationId(undefined); }}>New chat</button>
        <h2 className="text-xs font-semibold uppercase text-zinc-500">Recent chats</h2>
        <ul className="mt-2 space-y-2">{conversations.map((item) => <li key={item.id} className="rounded-lg p-2 hover:bg-zinc-100 dark:hover:bg-zinc-900">
          <button className="w-full truncate text-left text-sm" title={item.title} onClick={() => void loadConversation(item)}>{item.title || item.preview || "Conversation"}</button>
          <div className="mt-1 flex gap-2 text-xs"><button onClick={() => void renameHistory(item)} className="underline">Rename</button><button onClick={() => void removeHistory(item.id)} className="underline">Delete</button></div>
        </li>)}</ul>
      </aside>
      <div className="flex min-h-screen min-w-0 flex-1 flex-col">
      <header className="border-b border-zinc-200 pb-5 dark:border-zinc-800">
        <p className="text-sm font-medium uppercase tracking-[0.16em] text-blue-600">Engineering Intelligence Hub</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight">Ask your engineering corpus</h1>
        <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">Answers are grounded in retrieved documentation and code.</p>
      </header>

      <section aria-live="polite" className="flex flex-1 flex-col gap-5 py-6">
        {messages.length === 0 && (
          <div className="rounded-xl border border-dashed border-zinc-300 p-6 text-sm text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
            Try asking how Requests handles timeouts or how Axios merges configuration.
          </div>
        )}
        {messages.map((message, index) => (
          <article key={`${message.role}-${index}`} className={message.role === "user" ? "ml-auto max-w-[90%] rounded-2xl bg-blue-600 px-4 py-3 text-white" : "max-w-full rounded-2xl bg-zinc-100 px-4 py-3 dark:bg-zinc-900"}>
            <p className="whitespace-pre-wrap text-sm leading-6">{message.response ? renderAnswer(message.text, message.response.sources) : message.text}</p>
            {message.response?.insufficient_evidence && (
              <p className="mt-3 rounded-lg bg-amber-100 px-3 py-2 text-sm font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">No sufficient evidence was found in the retrieved sources.</p>
            )}
            {message.response?.rewritten_query && <p className="mt-2 text-xs text-zinc-500">Rewritten query: {message.response.rewritten_query}</p>}
            {message.response?.context_truncated && (
              <p className="mt-3 text-xs text-zinc-500">Some retrieved sources were omitted to fit the context limit.</p>
            )}
            {message.response && message.response.sources.length > 0 && (
              <details className="mt-4 border-t border-zinc-300 pt-3 dark:border-zinc-700">
                <summary className="cursor-pointer text-xs font-medium">Sources ({message.response.sources.length})</summary>
                <ul className="mt-3 space-y-3">
                  {message.response.sources.map((source, sourceIndex) => (
                    <li id={`source-${source.id}`} key={source.id} className={`rounded-lg p-3 text-xs transition-colors ${activeSource === source.id ? "bg-blue-50 ring-2 ring-blue-500 dark:bg-blue-950" : "bg-white dark:bg-black"}`}>
                      <button type="button" onClick={() => void openSource(source.id)} className="font-mono text-left text-blue-700 underline dark:text-blue-300">[{sourceIndex + 1}] {source.path}</button>
                      {source.heading && <p className="mt-1 text-zinc-500">{source.heading}</p>}
                      <p className="mt-1 text-zinc-500">{source.page_number != null ? `Page ${source.page_number}` : source.start_line != null ? `Lines ${source.start_line}${source.end_line != null ? `–${source.end_line}` : ""}` : ""} · score {source.score.toFixed(3)}</p>
                      <p className="mt-2 whitespace-pre-wrap text-zinc-700 dark:text-zinc-300">{expandedSources[source.id]?.text ?? source.snippet}</p>
                      {!expandedSources[source.id] && <button type="button" onClick={() => void openSource(source.id)} className="mt-2 text-blue-700 underline dark:text-blue-300">Load full chunk</button>}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </article>
        ))}
        {loading && <p className="text-sm text-zinc-500">Searching sources and drafting an answer…</p>}
        {error && <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">{error}</div>}
        {retryQuestion && !loading && <button type="button" onClick={() => void sendQuestion(retryQuestion)} className="self-start rounded border px-3 py-2 text-sm">Retry last question</button>}
      </section>

      <form onSubmit={submit} className="sticky bottom-0 rounded-2xl border border-zinc-200 bg-white p-3 shadow-lg dark:border-zinc-800 dark:bg-black">
        <label htmlFor="question" className="sr-only">Your question</label>
        <textarea id="question" value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={2000} rows={3} placeholder="Ask a question about Requests, Axios, or an incident…" className="w-full resize-y bg-transparent px-2 py-1 text-sm outline-none placeholder:text-zinc-400" />
        <div className="flex items-center justify-between gap-3 border-t border-zinc-200 pt-3 dark:border-zinc-800">
          <label className="flex items-center gap-2 text-xs text-zinc-500">
            Retrieval
            <select value={mode} onChange={(event) => setMode(event.target.value as RetrievalMode)} className="rounded-md border border-zinc-300 bg-white px-2 py-1 text-zinc-800 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100">
              <option value="vector">Vector</option><option value="hybrid">Hybrid</option>
              <option value="keyword">Keyword (legacy)</option><option value="keyword_or">Keyword OR</option>
              <option value="keyword_identifier">Identifiers</option><option value="keyword_combined">Keyword combined</option>
            </select>
          </label>
          <button type="submit" disabled={loading || !question.trim()} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50">
            {loading ? "Working…" : "Ask"}
          </button>
          {loading && <button type="button" onClick={() => controller?.abort()} className="rounded-lg border border-zinc-300 px-4 py-2 text-sm dark:border-zinc-700">Cancel</button>}
        </div>
      </form>
      </div>
    </main>
  );
}
