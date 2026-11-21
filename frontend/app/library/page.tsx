"use client";

import { useCallback, useEffect, useState } from "react";
import AppShell from "../../components/app-shell";
import { deleteDocument, listDocuments, uploadDocument } from "../../lib/api";
import type { DocumentItem } from "../../lib/api";

type DocumentStatus = "queued" | "indexing" | "ready" | "failed";
type StatusFilter = "all" | "ready" | "in_progress" | "failed";
type DocumentSort = "newest" | "oldest" | "filename_asc" | "filename_desc";

const statusDetails: Record<DocumentStatus, { label: string; description: string; dot: string; badge: string }> = {
  queued: { label: "Queued", description: "Waiting to be indexed", dot: "bg-amber-300", badge: "border-amber-700/50 bg-amber-950/40 text-amber-200" },
  indexing: { label: "Indexing", description: "Preparing searchable chunks", dot: "bg-accent-soft", badge: "border-accent/40 bg-accent/10 text-accent-soft" },
  ready: { label: "Ready", description: "Available for grounded answers", dot: "bg-emerald-300", badge: "border-emerald-700/50 bg-emerald-950/40 text-emerald-200" },
  failed: { label: "Failed", description: "Needs attention", dot: "bg-red-300", badge: "border-red-700/50 bg-red-950/40 text-red-200" },
};

function normalizeStatus(status: string): DocumentStatus | null {
  const value = status.trim().toLowerCase();
  if (value === "ready") return "ready";
  if (value === "failed") return "failed";
  if (value === "queued") return "queued";
  if (value === "indexing") return "indexing";
  return null;
}

function filenameFromPath(sourcePath: string) {
  return sourcePath.split(/[\\/]/).at(-1) ?? sourcePath;
}

function matchesStatus(status: string, filter: StatusFilter) {
  if (filter === "all") return true;
  const normalized = normalizeStatus(status);
  if (filter === "in_progress") return normalized === "queued" || normalized === "indexing";
  return normalized === filter;
}

function LibraryIcon() {
  return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H16v11.5A1.5 1.5 0 0 0 14.5 14H4V5.5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M4 14V16h10.5A1.5 1.5 0 0 0 16 14.5" strokeLinecap="round" /></svg>;
}

export default function LibraryPage() {
  const [items, setItems] = useState<DocumentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<DocumentItem | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [sort, setSort] = useState<DocumentSort>("newest");
  const refresh = useCallback(async () => {
    const documents = await listDocuments();
    setItems(documents);
    setError("");
  }, []);

  useEffect(() => {
    void listDocuments()
      .then((documents) => { setItems(documents); setError(""); })
      .catch((e) => setError(e instanceof Error ? e.message : "Library unavailable."))
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => {
    const timer = window.setInterval(() => {
      void refresh().catch((e) => setError(e instanceof Error ? e.message : "Library unavailable."));
    }, 2000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const normalizedSearch = search.trim().toLowerCase();
  const visibleItems = items
    .map((item, index) => ({ item, index, filename: filenameFromPath(item.source_path) }))
    .filter(({ item, filename }) => filename.toLowerCase().includes(normalizedSearch) && matchesStatus(item.status, statusFilter))
    .sort((left, right) => {
      if (sort === "filename_asc" || sort === "filename_desc") {
        const direction = sort === "filename_asc" ? 1 : -1;
        return direction * left.filename.localeCompare(right.filename, undefined, { sensitivity: "base" }) || left.index - right.index;
      }
      const leftTimestamp = Date.parse(left.item.updated_at);
      const rightTimestamp = Date.parse(right.item.updated_at);
      const leftHasTimestamp = Number.isFinite(leftTimestamp);
      const rightHasTimestamp = Number.isFinite(rightTimestamp);
      if (leftHasTimestamp && rightHasTimestamp) {
        const direction = sort === "newest" ? -1 : 1;
        return direction * (leftTimestamp - rightTimestamp) || left.index - right.index;
      }
      if (leftHasTimestamp !== rightHasTimestamp) return leftHasTimestamp ? -1 : 1;
      return left.index - right.index;
    });

  function clearFilters() {
    setSearch("");
    setStatusFilter("all");
    setSort("newest");
  }

  async function onUpload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; const file = (form.elements.namedItem("file") as HTMLInputElement).files?.[0];
    if (!file) return; setBusy(true); setError(""); setNotice("");
    try {
      const result = await uploadDocument(file);
      form.reset();
      setNotice(result.duplicate ? "This document is already in the library. No new document was created." : "Upload accepted. Indexing will continue in the background.");
      await refresh();
      setLoading(false);
    } catch (e) { setError(e instanceof Error ? e.message : "Upload failed."); }
    finally { setBusy(false); }
  }

  async function onDelete(id: string) {
    setError(""); try { await deleteDocument(id); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : "Delete failed."); }
  }

  async function confirmDelete() {
    if (!pendingDelete) return;
    const documentId = pendingDelete.document_id;
    setPendingDelete(null);
    await onDelete(documentId);
  }

  return <AppShell action={{ label: "New research", href: "/" }}>
    <main className="mx-auto w-full max-w-5xl flex-1 bg-app-bg text-text-primary">
    <header className="mt-8 max-w-3xl">
      <div className="flex items-center gap-3 text-accent"><LibraryIcon /><span className="text-xs font-semibold uppercase tracking-[0.18em]">Knowledge base</span></div>
      <h1 className="mt-4 text-3xl font-semibold tracking-tight sm:text-4xl">Document library</h1>
      <p className="mt-3 text-sm leading-6 text-text-secondary sm:text-base">Manage the engineering documents that power grounded answers in Engineering Hub.</p>
    </header>

    <section aria-labelledby="upload-heading" className="mt-8 rounded-2xl border border-border bg-surface p-5 shadow-lg shadow-black/10 sm:p-7">
      <div className="flex flex-col justify-between gap-5 sm:flex-row sm:items-start">
        <div>
          <h2 id="upload-heading" className="text-lg font-semibold">Add a source</h2>
          <p className="mt-2 max-w-xl text-sm leading-6 text-text-secondary">Upload a small engineering reference to make it searchable. Supported formats:</p>
          <div className="mt-4 flex flex-wrap gap-2" aria-label="Supported file types">
            {["PDF", "TXT", "Markdown"].map((type) => <span key={type} className="rounded-full border border-border bg-surface-elevated px-3 py-1 text-xs font-medium text-text-secondary">{type}</span>)}
            <span className="rounded-full border border-border bg-surface-elevated px-3 py-1 text-xs font-medium text-text-secondary">Up to 10 MB</span>
          </div>
        </div>
        <span className="text-xs text-text-secondary">Files are indexed in the background</span>
      </div>
      <form onSubmit={onUpload} className="mt-6 flex flex-col gap-3 border-t border-border pt-5 sm:flex-row sm:items-center">
        <input aria-label="Document file" name="file" type="file" accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown" required className="min-w-0 flex-1 text-sm text-text-secondary file:mr-3 file:rounded-lg file:border-0 file:bg-surface-elevated file:px-3 file:py-2 file:text-sm file:font-medium file:text-text-primary hover:file:bg-border" />
        <button disabled={busy} className="w-full rounded-lg bg-accent px-5 py-2.5 text-sm font-semibold text-app-bg transition-colors hover:bg-accent-soft disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto">{busy ? "Uploading…" : "Upload document"}</button>
      </form>
    </section>

    {notice && <p role="status" className="mt-5 rounded-xl border border-accent/40 bg-accent/10 px-4 py-3 text-sm text-accent-soft">{notice}</p>}
    {error && <p role="alert" className="mt-5 rounded-xl border border-red-700/50 bg-red-950/40 px-4 py-3 text-sm text-red-200">{error}</p>}

    <section aria-labelledby="documents-heading" className="mt-10">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between sm:gap-4">
        <div>
          <h2 id="documents-heading" className="text-xl font-semibold">Your sources</h2>
          <p className="mt-1 text-sm text-text-secondary">{loading ? "Loading documents…" : error && items.length === 0 ? "Documents could not be loaded." : items.length === 0 ? "No documents have been added yet." : `${visibleItems.length} matching document${visibleItems.length === 1 ? "" : "s"} of ${items.length}`}</p>
        </div>
        {items.length > 0 && <span className="self-start rounded-full border border-border bg-surface px-3 py-1 text-xs text-text-secondary sm:self-auto">Auto-refreshing</span>}
      </div>

      {loading ? <div role="status" className="mt-5 rounded-2xl border border-border bg-surface p-6 text-sm text-text-secondary">Loading documents…</div> : error && items.length === 0 ? null : items.length === 0 ? <div className="mt-5 rounded-2xl border border-dashed border-border bg-surface/60 p-8 text-center sm:p-12">
        <p className="text-sm font-medium text-text-primary">Your knowledge base is ready for its first source.</p>
        <p className="mt-2 text-sm text-text-secondary">Upload a PDF, text file, or Markdown reference above to get started.</p>
      </div> : <>
        <div className="mt-5 flex min-w-0 flex-col gap-3 rounded-2xl border border-border bg-surface p-4 sm:p-5">
          <div className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-end">
            <label className="min-w-0 flex-1 text-xs font-medium text-text-secondary">
              Search filenames
              <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter by filename" className="mt-1.5 w-full min-w-0 rounded-lg border border-border bg-app-bg px-3 py-2 text-sm text-text-primary placeholder:text-text-secondary focus-visible:outline-accent" />
            </label>
            <label className="w-full text-xs font-medium text-text-secondary sm:w-auto">
              Sort documents
              <select value={sort} onChange={(event) => setSort(event.target.value as DocumentSort)} className="mt-1.5 w-full rounded-lg border border-border bg-app-bg px-3 py-2 text-sm text-text-primary sm:min-w-44">
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
                <option value="filename_asc">Filename A–Z</option>
                <option value="filename_desc">Filename Z–A</option>
              </select>
            </label>
          </div>
          <div role="group" aria-label="Filter documents by status" className="flex flex-wrap gap-2">
            {([
              ["all", "All"],
              ["ready", "Ready"],
              ["in_progress", "Indexing / queued"],
              ["failed", "Failed"],
            ] as const).map(([value, label]) => <button key={value} type="button" aria-pressed={statusFilter === value} onClick={() => setStatusFilter(value)} className={`rounded-lg border px-3 py-2 text-xs font-medium transition-colors focus-visible:outline-accent ${statusFilter === value ? "border-accent/60 bg-accent/10 text-accent-soft" : "border-border bg-app-bg text-text-secondary hover:bg-surface-elevated hover:text-text-primary"}`}>{label}</button>)}
          </div>
        </div>

        {visibleItems.length === 0 ? <div className="mt-5 rounded-2xl border border-dashed border-border bg-surface/60 p-6 text-center sm:p-10">
          <p className="text-sm font-medium text-text-primary">No documents match these filters.</p>
          <p className="mt-2 text-sm text-text-secondary">Try another filename or status, or clear the filters.</p>
          <button type="button" onClick={clearFilters} className="mt-4 rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium text-accent-soft hover:bg-surface-elevated">Clear filters</button>
        </div> : <ul className="mt-5 grid gap-3">{visibleItems.map(({ item, filename }) => {
        const normalizedStatus = normalizeStatus(item.status);
        const status = normalizedStatus ? statusDetails[normalizedStatus] : {
          label: item.status.trim() || "Status unavailable",
          description: "Status reported by the document service",
          dot: "bg-text-secondary",
          badge: "border-border bg-surface-elevated text-text-secondary",
        };
        return <li key={item.document_id} className="rounded-2xl border border-border bg-surface p-4 transition-colors hover:border-accent/50 sm:p-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <h3 className="truncate font-medium text-text-primary" title={filename}>{filename}</h3>
              <p className="mt-1 break-all text-xs text-text-secondary" title={item.source_path}>{item.source_path}</p>
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-text-secondary">
                {item.page_count != null && <span>{item.page_count} pages</span>}
                {item.page_count != null && <span aria-hidden="true">·</span>}
                <span>Updated {new Date(item.updated_at).toLocaleDateString()}</span>
              </div>
            </div>
            <div className="flex shrink-0 items-center justify-between gap-3 sm:flex-col sm:items-end">
              <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium ${status.badge}`}>
                <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${status.dot}`} />
                {status.label}
              </span>
              <button aria-label={`Delete ${filename}`} onClick={() => setPendingDelete(item)} className="rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-text-secondary transition-colors hover:border-red-700/60 hover:bg-red-950/40 hover:text-red-200">Delete</button>
            </div>
          </div>
          <p className="mt-4 border-t border-border pt-3 text-xs text-text-secondary">{status.description}</p>
          {item.error_message && <p className="mt-2 rounded-lg border border-red-700/40 bg-red-950/30 px-3 py-2 text-xs text-red-200">{item.error_message}</p>}
        </li>;
      })}</ul>}
      </>}
    </section>

    {pendingDelete && <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-5" role="presentation">
      <div role="dialog" aria-modal="true" aria-labelledby="delete-document-title" className="w-full max-w-md rounded-2xl border border-border bg-surface p-6 shadow-2xl">
        <h2 id="delete-document-title" className="text-lg font-semibold">Delete this document?</h2>
        <p className="mt-2 break-words text-sm leading-6 text-text-secondary">This will remove <span className="font-medium text-text-primary">{pendingDelete.source_path.split("/").at(-1) ?? pendingDelete.source_path}</span> from the library.</p>
        <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <button type="button" onClick={() => setPendingDelete(null)} className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-text-primary hover:bg-surface-elevated">Cancel</button>
          <button type="button" onClick={() => void confirmDelete()} className="rounded-lg bg-red-700 px-4 py-2 text-sm font-semibold text-white hover:bg-red-600">Confirm delete</button>
        </div>
      </div>
    </div>}
    </main>
  </AppShell>;
}
