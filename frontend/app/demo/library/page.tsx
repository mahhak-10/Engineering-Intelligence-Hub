import { AppIcon } from "../../../components/app-shell";
import { DemoShell } from "../../../components/demo-workspace";
import { loadDemoDocuments } from "../../../lib/demo-corpus";

export const dynamic = "force-static";

export default function DemoLibrary() {
  const documents = loadDemoDocuments();

  return <DemoShell>
    <main className="mx-auto w-full max-w-5xl flex-1 bg-app-bg text-text-primary">
      <header className="mt-8 max-w-3xl">
        <div className="flex items-center gap-3 text-accent"><AppIcon name="library" /><span className="text-xs font-semibold uppercase tracking-[0.18em]">Knowledge base</span></div>
        <h1 className="mt-4 text-3xl font-semibold tracking-tight sm:text-4xl">Document Library</h1>
        <p className="mt-3 text-sm leading-6 text-text-secondary sm:text-base">Preview the three fictional engineering documents that ground answers about Beacon.</p>
      </header>

      <section aria-labelledby="library-scope" className="mt-8 rounded-2xl border border-border bg-surface p-5 shadow-lg shadow-black/10 sm:p-7">
        <h2 id="library-scope" className="text-lg font-semibold">Read-only library</h2>
        <p className="mt-2 text-sm leading-6 text-text-secondary">Uploads, deletion and corpus management are available in the research application only.</p>
      </section>

      <section aria-labelledby="demo-documents" className="mt-10 pb-8">
        <h2 id="demo-documents" className="text-xl font-semibold">Your sources</h2>
        <p className="mt-1 text-sm text-text-secondary">{documents.length} approved synthetic documents</p>
        <ul className="mt-5 grid gap-3">
          {documents.map(({ path, filename, id, text }) => (
            <li key={path} className="rounded-2xl border border-border bg-surface p-4 transition-colors hover:border-accent/50 sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h3 className="font-medium text-text-primary">{filename}</h3>
                  <p className="mt-1 break-all text-xs text-text-secondary">{path}</p>
                </div>
                <span className="inline-flex items-center gap-2 rounded-full border border-emerald-800/70 bg-emerald-950/40 px-3 py-1.5 text-xs font-medium text-emerald-300">
                  <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-400" /> Ready
                </span>
              </div>
              <details className="mt-4 border-t border-border pt-3">
                <summary className="cursor-pointer text-sm font-medium text-accent" aria-label={`Preview ${filename}`}>Preview document</summary>
                <p id={id} className="mt-3 scroll-mt-4 whitespace-pre-wrap rounded-lg border border-border bg-app-bg p-3 text-sm leading-6 text-text-secondary">{text}</p>
              </details>
            </li>
          ))}
        </ul>
      </section>
    </main>
  </DemoShell>;
}
