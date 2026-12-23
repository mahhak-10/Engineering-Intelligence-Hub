"use client";

import { useState } from "react";
import { streamChat, type ChatSource } from "../../lib/api";

export default function Demo() {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [sources, setSources] = useState<ChatSource[]>([]);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  return <main className="mx-auto max-w-2xl space-y-4 p-6">
    <h1 className="text-2xl font-semibold">Engineering Intelligence Hub</h1>
    <p>Ask about the fictional Beacon worker’s retries, maintenance, or receipt retention.
      Each question stands alone and is sent to Groq with synthetic passages. Use public information only.</p>
    <form className="space-y-3" onSubmit={async event => {
      event.preventDefault();
      if (busy || !question.trim()) return;
      setBusy(true); setStatus(""); setAnswer(""); setSources([]);
      try {
        const result = await streamChat({ question }, new AbortController().signal, setAnswer, "/api/demo/chat");
        setSources(result.sources);
        if (result.insufficient_evidence) setStatus("Insufficient evidence.");
      } catch (error) {
        setAnswer("");
        setStatus(error instanceof Error ? error.message : "Request failed.");
      } finally { setBusy(false); }
    }}>
      <label className="block">Question<textarea className="block w-full rounded border p-2" required
        value={question} maxLength={600} onChange={e => setQuestion(e.target.value)} /></label>
      <button className="rounded border px-4 py-2" disabled={busy}>{busy ? "Answering…" : "Ask"}</button>
    </form>
    <p role="status">{status}</p><p className="whitespace-pre-wrap">{answer}</p>
    {sources.map((s, i) => <details key={s.id}><summary>[{i + 1}] {s.path}</summary>{s.snippet}</details>)}
  </main>;
}
