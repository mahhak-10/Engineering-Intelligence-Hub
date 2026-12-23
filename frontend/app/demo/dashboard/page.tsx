import Link from "next/link";
import { DemoShell } from "../../../components/demo-workspace";
import { PlusIcon, SummaryCard } from "../../../components/dashboard-summary";
import { loadDemoDocuments } from "../../../lib/demo-corpus";

export const dynamic = "force-static";

const ready = { status: "ready", data: null } as const;
const reportUrl = "https://github.com/mahhak-10/Engineering-Intelligence-Hub/blob/main/evaluation/summaries/isolated_retrieval_release.md";

export default function DemoDashboard() {
  const documents = loadDemoDocuments();
  const sourceCount = String(documents.length);

  return <DemoShell>
    <main className="min-w-0 flex-1 bg-app-bg text-text-primary">
      <section className="mt-6 overflow-hidden rounded-3xl border border-accent/30 bg-gradient-to-br from-[#3b2417] via-surface to-surface-elevated p-6 shadow-xl shadow-black/20 sm:mt-8 sm:p-8">
        <div className="max-w-3xl">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent-soft">Invitation-only portfolio</p>
          <h1 className="mt-3 text-3xl font-semibold tracking-tight sm:text-4xl">Knowledge overview</h1>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-text-secondary sm:text-base">Explore the fictional Beacon engineering knowledge base and the separate retrieval research behind Engineering Hub.</p>
          <Link href="/demo" className="mt-6 inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-app-bg transition-colors hover:bg-accent-soft"><PlusIcon />Open AI Chat</Link>
        </div>
      </section>

      <section aria-labelledby="demo-pulse" className="mt-8">
        <h2 id="demo-pulse" className="text-xl font-semibold">Workspace pulse</h2>
        <p className="mt-1 text-sm text-text-secondary">Hosted demo statistics from the approved synthetic Beacon corpus.</p>
        <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <SummaryCard label="Total documents" value={sourceCount} detail="Synthetic sources in the library" kind="documents" accent="text-accent" state={ready} />
          <SummaryCard label="Ready documents" value={sourceCount} detail="Available for grounded answers" kind="ready" accent="text-emerald-300" state={ready} />
          <SummaryCard label="Indexed passages" value={sourceCount} detail="One passage per approved document" kind="indexing" accent="text-accent-soft" state={ready} />
          <SummaryCard label="Saved conversations" value="0" detail="Chat stays in browser memory" kind="conversations" accent="text-text-primary" state={ready} />
        </div>
        <Link href="/demo/library" className="mt-4 inline-block text-sm font-medium text-accent underline underline-offset-4">Browse the Document Library</Link>
      </section>

      <section aria-labelledby="benchmark-heading" className="mt-10 pb-8">
        <h2 id="benchmark-heading" className="text-xl font-semibold">Isolated research benchmark</h2>
        <p className="mt-1 text-sm leading-6 text-text-secondary">Published retrieval results for a separate frozen research corpus. The 28 runs reused the same 45 questions for 1,260 question evaluations.</p>
        <div className="mt-5 grid gap-4 sm:grid-cols-2">
          <SummaryCard label="Best Hit@5" value="87.88%" detail="29 of 33 answerable questions · vector, 500-token chunks, 50-token overlap, headers on, cap 1" kind="ready" accent="text-accent" state={ready} />
          <SummaryCard label="Best source recall" value="77.27%" detail="Original vector baseline · k=10, cap 2" kind="documents" accent="text-accent-soft" state={ready} />
        </div>
        <p className="mt-4 text-sm text-text-secondary">End-to-end answer correctness, citation support, abstention recall and latency targets remain unmeasured in this benchmark release.</p>
        <a href={reportUrl} className="mt-3 inline-block text-sm font-medium text-accent underline underline-offset-4">Read the published benchmark and methodology</a>
      </section>
    </main>
  </DemoShell>;
}
