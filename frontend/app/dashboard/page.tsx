"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import AppShell from "../../components/app-shell";
import { listConversations, listDocuments } from "../../lib/api";
import type { ConversationItem, DocumentItem } from "../../lib/api";

type ResourceState<T> = { status: "loading" } | { status: "ready"; data: T } | { status: "error" };
type IconName = "dashboard" | "chat" | "library";

function Icon({ name, className = "h-4 w-4" }: { name: IconName; className?: string }) {
  if (name === "dashboard") return <svg aria-hidden="true" viewBox="0 0 20 20" className={className} fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="3.5" y="3.5" width="5" height="5" rx="1" /><rect x="11.5" y="3.5" width="5" height="5" rx="1" /><rect x="3.5" y="11.5" width="5" height="5" rx="1" /><rect x="11.5" y="11.5" width="5" height="5" rx="1" /></svg>;
  if (name === "chat") return <svg aria-hidden="true" viewBox="0 0 20 20" className={className} fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5v5a2.5 2.5 0 0 1-2.5 2.5H9l-3.5 3v-3.1A2.5 2.5 0 0 1 4 10.5v-5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M7 7.5h6M7 10h3" strokeLinecap="round" /></svg>;
  return <svg aria-hidden="true" viewBox="0 0 20 20" className={className} fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H16v11.5A1.5 1.5 0 0 0 14.5 14H4V5.5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M4 14V16h10.5A1.5 1.5 0 0 0 16 14.5" strokeLinecap="round" /></svg>;
}

function PlusIcon() {
  return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M10 4v12M4 10h12" strokeLinecap="round" /></svg>;
}

function statusValue(status: string) {
  const value = status.trim().toLowerCase();
  if (["ready", "complete", "completed", "indexed", "success"].includes(value)) return "ready";
  if (["queued", "indexing", "pending", "uploaded"].includes(value)) return "indexing";
  return "other";
}

function SummaryIcon({ kind }: { kind: "documents" | "ready" | "indexing" | "conversations" }) {
  if (kind === "conversations") return <Icon name="chat" className="h-5 w-5" />;
  if (kind === "ready") return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="m4 10 4 4 8-8" strokeLinecap="round" strokeLinejoin="round" /></svg>;
  if (kind === "indexing") return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M10 4v6l3.5 2" strokeLinecap="round" strokeLinejoin="round" /><circle cx="10" cy="10" r="6.5" /></svg>;
  return <Icon name="library" className="h-5 w-5" />;
}

function SummaryCard({ label, value, detail, kind, accent, state }: { label: string; value: string; detail: string; kind: "documents" | "ready" | "indexing" | "conversations"; accent: string; state: ResourceState<unknown> }) {
  const loading = state.status === "loading";
  const unavailable = state.status === "error";
  return <article className="group rounded-2xl border border-border bg-surface p-5 shadow-lg shadow-black/10 transition-colors hover:border-accent/40" aria-busy={loading}>
    <div className="flex items-start justify-between gap-4"><p className="text-xs font-semibold uppercase tracking-[0.14em] text-text-secondary">{label}</p><span className={`flex h-9 w-9 items-center justify-center rounded-xl bg-surface-elevated ${accent}`}><SummaryIcon kind={kind} /></span></div>
    <p className={`mt-5 text-3xl font-semibold tracking-tight ${unavailable ? "text-text-primary" : accent}`}>
      {loading ? <span data-testid="metric-skeleton" role="status" aria-label={`Loading ${label.toLowerCase()}`} className="motion-safe:animate-pulse"><span aria-hidden="true" className="block h-9 w-16 rounded-md bg-surface-elevated" /></span> : unavailable ? <span aria-label={`${label} data unavailable`}>—</span> : value}
    </p>
    <p className="mt-2 text-sm text-text-secondary">{loading ? "Loading current data" : unavailable ? "Data unavailable" : detail}</p>
  </article>;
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
