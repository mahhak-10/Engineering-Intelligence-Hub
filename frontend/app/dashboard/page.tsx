"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import AppShell from "../../components/app-shell";
import { listConversations, listDocuments } from "../../lib/api";
import type { ConversationItem, DocumentItem } from "../../lib/api";

import { PlusIcon, SummaryCard, type ResourceState } from "../../components/dashboard-summary";

function statusValue(status: string) {
  const value = status.trim().toLowerCase();
  if (["ready", "complete", "completed", "indexed", "success"].includes(value)) return "ready";
  if (["queued", "indexing", "pending", "uploaded"].includes(value)) return "indexing";
  return "other";
}

function formatDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Recently updated" : `Updated ${date.toLocaleDateString()}`;
}

export default function DashboardPage() {
  const [documents, setDocuments] = useState<ResourceState<DocumentItem[]>>({ status: "loading" });
  const [conversations, setConversations] = useState<ResourceState<ConversationItem[]>>({ status: "loading" });
  useEffect(() => {
    void listDocuments().then((data) => setDocuments({ status: "ready", data })).catch(() => setDocuments({ status: "error" }));
    void listConversations().then((data) => setConversations({ status: "ready", data })).catch(() => setConversations({ status: "error" }));
  }, []);

  const documentData = documents.status === "ready" ? documents.data : [];
  const readyCount = documentData.filter((item) => statusValue(item.status) === "ready").length;
  const indexingCount = documentData.filter((item) => statusValue(item.status) === "indexing").length;
  const documentValue = String(documentData.length);
  const readyValue = String(readyCount);
  const indexingValue = String(indexingCount);
  const conversationValue = conversations.status === "ready" ? String(conversations.data.length) : "0";

  return <AppShell action={{ label: "New research", href: "/" }}>
    <main className="min-w-0 flex-1 bg-app-bg text-text-primary">
      <section className="mt-6 overflow-hidden rounded-3xl border border-accent/30 bg-gradient-to-br from-[#3b2417] via-surface to-surface-elevated p-6 shadow-xl shadow-black/20 sm:mt-8 sm:p-8"><div className="max-w-3xl"><p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent-soft">Good to have you back</p><h1 className="mt-3 text-3xl font-semibold tracking-tight sm:text-4xl">Knowledge overview</h1><p className="mt-3 max-w-2xl text-sm leading-6 text-text-secondary sm:text-base">A calm, clear view of the engineering sources and research threads powering your workspace.</p><Link href="/" className="mt-6 inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-app-bg transition-colors hover:bg-accent-soft"><PlusIcon />New research</Link></div></section>
      <section aria-labelledby="summary-heading" className="mt-8"><div><h2 id="summary-heading" className="text-xl font-semibold">Workspace pulse</h2><p className="mt-1 text-sm text-text-secondary">Derived from the records currently available to the workspace.</p></div><div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4"><SummaryCard label="Total documents" value={documentValue} detail="Sources in the library" kind="documents" accent="text-accent" state={documents} /><SummaryCard label="Ready documents" value={readyValue} detail="Available for grounded answers" kind="ready" accent="text-emerald-300" state={documents} /><SummaryCard label="Indexing documents" value={indexingValue} detail="Queued or being prepared" kind="indexing" accent="text-accent-soft" state={documents} /><SummaryCard label="Recent conversations" value={conversationValue} detail="Saved conversations" kind="conversations" accent="text-text-primary" state={conversations} /></div></section>
      {documents.status === "error" || conversations.status === "error" ? <div role="status" className="mt-5 flex items-start gap-3 rounded-xl border border-border bg-surface/80 px-4 py-3 text-sm text-text-secondary"><span aria-hidden="true" className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-amber-700/70 text-xs font-semibold text-amber-200">!</span><div><p className="font-medium text-text-primary">Some workspace data is temporarily unavailable.</p><p className="mt-1">Unavailable values are shown as an em dash and are not estimates.</p></div></div> : null}
      <section aria-labelledby="conversations-heading" className="mt-10 pb-8"><div className="flex items-end justify-between gap-4"><div><h2 id="conversations-heading" className="text-xl font-semibold">Recent conversations</h2><p className="mt-1 text-sm text-text-secondary">Continue a saved line of engineering research.</p></div><Link href="/" className="text-sm font-medium text-accent underline underline-offset-4 hover:text-accent-soft">Open chat</Link></div>{conversations.status === "loading" ? <div role="status" aria-busy="true" className="mt-5 rounded-2xl border border-border bg-surface p-6"><span data-testid="conversation-skeleton" aria-hidden="true" className="motion-safe:animate-pulse block h-5 w-2/5 rounded bg-surface-elevated" /><p className="mt-3 text-sm text-text-secondary">Loading conversation history...</p></div> : conversations.status === "error" ? <div role="alert" className="mt-5 rounded-2xl border border-border bg-surface p-6"><p className="font-medium text-text-primary">Conversation history unavailable.</p><p className="mt-2 text-sm text-text-secondary">Saved conversation data could not be loaded.</p></div> : conversations.data.length === 0 ? <div className="mt-5 rounded-2xl border border-dashed border-border bg-surface/60 p-8 text-center"><span aria-hidden="true" className="mx-auto flex h-9 w-9 items-center justify-center rounded-full border border-border text-text-secondary">—</span><p className="mt-4 text-sm font-medium">No saved conversations yet.</p><p className="mt-2 text-sm text-text-secondary">Start a chat to create your first research thread.</p></div> : <ul className="mt-5 grid gap-3 md:grid-cols-2">{conversations.data.slice(0, 6).map((item) => <li key={item.id}><a href={`/?conversation=${encodeURIComponent(item.id)}`} className="block rounded-2xl border border-border bg-surface p-4 transition-colors hover:border-accent/60 hover:bg-surface-elevated"><div className="flex items-start justify-between gap-4"><p className="min-w-0 truncate font-medium text-text-primary">{item.title || item.preview || "Untitled conversation"}</p><span className="shrink-0 text-xs text-text-secondary">{formatDate(item.updated_at)}</span></div>{item.preview && <p className="mt-2 truncate text-sm text-text-secondary">{item.preview}</p>}</a></li>)}</ul>}</section>
    </main>
  </AppShell>;
}
