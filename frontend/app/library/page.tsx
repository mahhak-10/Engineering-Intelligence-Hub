"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { deleteDocument, listDocuments, uploadDocument } from "../../lib/api";
import type { DocumentItem } from "../../lib/api";

export default function LibraryPage() {
  const [items, setItems] = useState<DocumentItem[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => { setItems(await listDocuments()); }, []);
  useEffect(() => { void listDocuments().then(setItems).catch((e) => setError(e instanceof Error ? e.message : "Library unavailable.")); }, []);
  useEffect(() => {
    const timer = window.setInterval(() => { void refresh().catch(() => undefined); }, 2000);
    return () => window.clearInterval(timer);
  }, [refresh]);
  async function onUpload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; const file = (form.elements.namedItem("file") as HTMLInputElement).files?.[0];
    if (!file) return; setBusy(true); setError("");
    try { await uploadDocument(file); form.reset(); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : "Upload failed."); }
    finally { setBusy(false); }
  }
  async function onDelete(id: string) {
    setError(""); try { await deleteDocument(id); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : "Delete failed."); }
  }
  return <main className="mx-auto min-h-screen max-w-4xl px-5 py-8 sm:px-8">
    <Link href="/" className="text-sm text-blue-700 underline">← Chat</Link>
    <h1 className="mt-4 text-3xl font-semibold">Document library</h1>
    <p className="mt-2 text-sm text-zinc-600">Upload PDF, TXT, or Markdown files up to 10 MB.</p>
    <form onSubmit={onUpload} className="mt-6 flex flex-wrap items-center gap-3 rounded-xl border p-4">
      <input aria-label="Document file" name="file" type="file" accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown" required />
      <button disabled={busy} className="rounded-lg bg-blue-600 px-4 py-2 text-white disabled:opacity-50">{busy ? "Uploading…" : "Upload"}</button>
    </form>
    {error && <p role="alert" className="mt-4 text-sm text-red-700">{error}</p>}
    {items.length === 0 ? <p className="mt-8 text-sm text-zinc-500">No documents in the library yet.</p> : <ul className="mt-6 divide-y rounded-xl border">
      {items.map((item) => <li key={item.document_id} className="flex flex-wrap items-center justify-between gap-4 p-4">
        <div><p className="break-all font-medium">{item.source_path.split("/").at(-1)}</p><p className="mt-1 text-xs text-zinc-500">{item.status}{item.page_count ? ` · ${item.page_count} pages` : ""}</p>{item.error_message && <p className="mt-1 text-xs text-red-700">{item.error_message}</p>}</div>
        <button onClick={() => void onDelete(item.document_id)} className="rounded border px-3 py-1.5 text-sm">Delete</button>
      </li>)}
    </ul>}
  </main>;
}
