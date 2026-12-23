"use client";

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import AppShell from "../../components/app-shell";
import MarkdownAnswer from "../../components/markdown-answer";
import AnswerExport from "../../components/answer-export";
import { useDemoMessages, type DemoMessage } from "../../components/demo-workspace";
import { ChatStreamHttpError, streamChat } from "../../lib/api";
import { formatSourceReference } from "../../lib/source-reference";

const insufficientEvidence = "The approved Beacon documents do not contain enough evidence to answer this question.";

const suggestions = [
  {
    title: "Worker retries",
    prompt: "What is the Beacon worker's retry policy?",
  },
  {
    title: "Maintenance policy",
    prompt: "What happens during Beacon maintenance?",
  },
  {
    title: "Receipt retention",
    prompt: "How long are Beacon receipts retained?",
  },
];

export default function Demo() {
  const [messages, setMessages] = useDemoMessages();
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");
  const active = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      const controller = active.current;
      active.current = null;
      if (controller) {
        controller.abort();
        setMessages(items => items.map(item => item.role === "assistant" && !item.response
          ? { ...item, incomplete: true }
          : item));
      }
    };
  }, [setMessages]);

  function resetChat() {
    const controller = active.current;
    active.current = null;
    controller?.abort();
    setMessages([]);
    setQuestion("");
    setBusy(false);
    setError("");
    setFeedback("");
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    const text = question.trim();
    if (!text || text.length > 600 || active.current) return;

    const controller = new AbortController();
    active.current = controller;

    const id = crypto.randomUUID();
    const assistantId = `assistant-${id}`;

    setMessages(items => [
      ...items.slice(-58),
      { id: `user-${id}`, role: "user", text },
      {
        id: assistantId,
        role: "assistant",
        text: "",
        question: text,
      },
    ]);

    setQuestion("");
    setError("");
    setFeedback("");
    setBusy(true);

    try {
      const response = await streamChat(
        { question: text },
        controller.signal,
        answer => {
          if (active.current !== controller) return;
          setMessages(items => items.map(item =>
            item.id === assistantId
              ? { ...item, text: answer }
              : item
          ));
        },
        "/api/demo/chat"
      );

      if (active.current !== controller) return;

      setMessages(items => items.map(item =>
        item.id === assistantId
          ? { ...item, text: response.insufficient_evidence ? insufficientEvidence : response.answer, response }
          : item
      ));
    } catch (cause) {
      if (active.current !== controller) return;

      setMessages(items => items.map(item =>
        item.id === assistantId
          ? { ...item, incomplete: true }
          : item
      ));

      if (controller.signal.aborted) {
        setError("Response cancelled.");
      } else if (cause instanceof ChatStreamHttpError && cause.status === 429) {
        if (cause.demoLimit === "busy") {
          setError("Another visitor is using chat. Try again once their request finishes.");
        } else if (cause.demoLimit === "quota") {
          setError("The demo shares 3 requests per minute and 30 per UTC day. Try again in a minute. If the daily allowance is used up, it resets at midnight UTC.");
        } else {
          setError("Chat is temporarily rate limited. Try again in a minute.");
        }
        setQuestion(current => current || text);
      } else {
        setError("The request could not be completed. Please try again later.");
      }
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  function openSource(message: DemoMessage, sourceId: string) {
    const index = message.response?.sources.findIndex(
      source => source.id === sourceId
    ) ?? -1;

    if (index < 0) return;

    const card = document.getElementById(
      `source-${message.id}-${index}`
    );

    const details = card?.closest("details");
    if (details) details.open = true;

    card?.scrollIntoView({
      behavior: "smooth",
      block: "center",
    });
    card?.focus({ preventScroll: true });
  }

  const sidebar = (
    <div className="mt-8 space-y-4">
      <h2 className="text-xs font-semibold uppercase tracking-[0.14em] text-text-secondary">
        Portfolio workspace
      </h2>

      <div className="rounded-xl border border-border bg-surface p-3">
        <p className="text-sm font-medium text-accent">
          Beacon knowledge base
        </p>
        <p className="mt-2 text-xs leading-5 text-text-secondary">
          Three fictional engineering documents.
          Answers are grounded in retrieved passages.
        </p>
      </div>

      <div className="rounded-xl border border-border p-3 text-xs leading-5 text-text-secondary">
        <p>Retrieval: Vector</p>
        <p>Shared limit: 3 requests/minute</p>
        <p>Daily allowance: 30 reservations</p>
      </div>

      <h2 className="text-xs font-semibold uppercase tracking-[0.14em] text-text-secondary">
        Current session
      </h2>

      <ul className="max-h-48 space-y-1 overflow-y-auto">
        {messages.filter(item => item.role === "user").map(item => (
          <li key={item.id}>
            <button
              type="button"
              data-close-navigation="true"
              onClick={() => document.getElementById(item.id)
                ?.scrollIntoView({ behavior: "smooth" })}
              className="w-full truncate rounded-lg px-2 py-2 text-left text-xs text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
            >
              {item.text}
            </button>
          </li>
        ))}
      </ul>

      <p className="text-xs leading-5 text-text-secondary">
        Questions are independent. Session history is cleared
        when you refresh or start a new chat. Saved research
        conversations and retrieval filters are unavailable here.
      </p>
    </div>
  );

  return (
    <AppShell
      demoMode
      action={{ label: "New chat", onClick: resetChat }}
      sidebarContent={sidebar}
    >
      <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-app-bg text-text-primary">

        <header className="border-b border-border pb-6">
          <p className="mb-2 text-xs font-semibold uppercase tracking-[0.16em] text-accent">
            Invitation-only portfolio
          </p>

          <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
            Ask your engineering corpus
          </h1>

          <p className="mt-2 max-w-2xl text-sm leading-6 text-text-secondary">
            Explore engineering knowledge with answers grounded
            in retrieved documentation.
          </p>

          <p className="mt-2 text-xs leading-5 text-text-secondary">
            This demonstration uses fictional Beacon documents.
            Questions and retrieved context are sent to Groq.
            Please use public information only.
          </p>
        </header>

        <section aria-live="polite" className="flex flex-1 flex-col gap-5 py-6">

          {messages.length === 0 && (
            <div data-testid="welcome-panel" className="rounded-2xl border border-border bg-surface p-6 shadow-lg shadow-black/10 sm:p-8">
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent">
                Start a research thread
              </p>

              <h2 className="mt-3 text-2xl font-semibold tracking-tight">
                What would you like to understand?
              </h2>

              <p className="mt-2 text-sm leading-6 text-text-secondary">
                Ask a focused question about the Beacon engineering
                knowledge base.
              </p>

              <div className="mt-6 grid gap-3 md:grid-cols-3">
                {suggestions.map(suggestion => (
                  <button
                    key={suggestion.title}
                    type="button"
                    onClick={() => setQuestion(suggestion.prompt)}
                    className="group rounded-xl border border-border bg-surface-elevated p-4 text-left transition-colors hover:border-accent hover:bg-[#332820]"
                  >
                    <span className="text-sm font-semibold group-hover:text-accent-soft">
                      {suggestion.title}
                    </span>
                    <span className="mt-2 block text-sm leading-5 text-text-secondary">
                      {suggestion.prompt}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map(message => (
            <article
              id={message.id}
              key={message.id}
              className={
                message.role === "user"
                  ? "ml-auto max-w-[90%] rounded-2xl bg-accent px-4 py-3 text-app-bg"
                  : "max-w-full rounded-2xl border border-border bg-surface px-4 py-3"
              }
            >
              <p className={
                `mb-2 text-[11px] font-semibold uppercase tracking-[0.16em] ${
                  message.role === "user" ? "text-app-bg/70" : "text-accent"
                }`
              }>
                {message.role === "user" ? "You" : "Engineering Hub"}
              </p>

              {message.response ? (
                <>
                  <p className="mb-2 text-xs text-text-secondary">
                    Retrieval mode: Vector
                  </p>

                  <MarkdownAnswer
                    disableLinks
                    answer={message.text}
                    sources={message.response.sources}
                    citations={message.response.citations}
                    onCitationClick={id => openSource(message, id)}
                  />

                  <AnswerExport
                    messageId={message.id}
                    inertMarkdownAnswer
                    input={{
                      question: message.question,
                      answer: message.text,
                      completionState: "completed",
                      retrievalMode: "vector",
                      filters: {},
                      insufficientEvidence: message.response.insufficient_evidence,
                      citations: message.response.citations,
                      sources: message.response.sources,
                    }}
                  />

                  {message.response.sources.length > 0 && (
                    <details className="mt-4 border-t border-border pt-3">
                      <summary className="cursor-pointer text-xs font-medium">
                        Sources ({message.response.sources.length})
                      </summary>

                      <ul className="mt-3 space-y-3">
                        {message.response.sources.map((source, index) => (
                          <li
                            id={`source-${message.id}-${index}`}
                            key={`${source.id}-${index}`}
                            tabIndex={-1}
                            className="rounded-lg border border-border bg-app-bg p-3 text-xs focus-visible:ring-2 focus-visible:ring-accent"
                          >
                            <p className="break-words font-mono text-accent">
                              [{source.citation_index ?? index + 1}] {source.path}
                            </p>

                            <p className="mt-2 whitespace-pre-wrap break-words leading-5 text-text-secondary">
                              {source.snippet}
                            </p>

                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  await navigator.clipboard.writeText(
                                    formatSourceReference(
                                      source,
                                      source.citation_index ?? index + 1
                                    )
                                  );
                                  setFeedback("Source reference copied.");
                                } catch {
                                  setFeedback("Could not copy source reference.");
                                }
                              }}
                              className="mt-3 rounded-md border border-border px-2 py-1 text-accent hover:bg-surface-elevated"
                            >
                              Copy reference
                            </button>
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                </>
              ) : (
                <p className="whitespace-pre-wrap break-words text-sm leading-6">
                  {message.text || (
                    message.incomplete
                      ? "Response incomplete."
                      : "Searching sources and drafting an answer..."
                  )}
                </p>
              )}

              {message.incomplete && message.text && (
                <p className="mt-3 text-xs text-amber-200">
                  This response is incomplete.
                </p>
              )}
            </article>
          ))}

          {busy && (
            <p role="status" className="animate-pulse text-sm text-text-secondary">
              Working on your question...
            </p>
          )}

          {error && (
            <div role="alert" className="rounded-lg border border-red-700/60 bg-red-950/40 p-3 text-sm text-red-200">
              {error}
            </div>
          )}

          {feedback && (
            <p role="status" className="text-xs text-text-secondary">
              {feedback}
            </p>
          )}
        </section>

        <form
          onSubmit={send}
          aria-label="Question composer"
          className="sticky bottom-0 rounded-2xl border border-border bg-surface p-3 shadow-lg shadow-black/20 sm:p-4"
        >
          <label htmlFor="question" className="sr-only">
            Your question
          </label>

          <textarea
            id="question"
            value={question}
            onChange={event => setQuestion(event.target.value)}
            maxLength={600}
            rows={3}
            placeholder="Ask about Beacon retries, maintenance, or receipt retention..."
            className="min-h-24 w-full resize-y bg-transparent px-2 py-1 text-sm leading-6 outline-none placeholder:text-text-secondary"
          />

          <div className="flex flex-wrap items-center gap-3 border-t border-border pt-3">
            <span className="text-xs text-text-secondary">
              Retrieval: Vector
            </span>

            <span className="mr-auto text-xs text-text-secondary">
              {question.length}/600
            </span>

            <button
              type="submit"
              disabled={busy || !question.trim()}
              className="rounded-lg bg-accent px-5 py-2 text-sm font-medium text-app-bg hover:bg-accent-soft disabled:cursor-not-allowed disabled:opacity-50"
            >
              {busy ? "Working..." : "Ask"}
            </button>

            {busy && (
              <button
                type="button"
                onClick={() => active.current?.abort()}
                className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-surface-elevated"
              >
                Cancel
              </button>
            )}
          </div>
        </form>
      </main>
    </AppShell>
  );
}
