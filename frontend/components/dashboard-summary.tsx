export type ResourceState<T> = { status: "loading" } | { status: "ready"; data: T } | { status: "error" };
type IconName = "dashboard" | "chat" | "library";

function Icon({ name, className = "h-4 w-4" }: { name: IconName; className?: string }) {
  if (name === "dashboard") return <svg aria-hidden="true" viewBox="0 0 20 20" className={className} fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="3.5" y="3.5" width="5" height="5" rx="1" /><rect x="11.5" y="3.5" width="5" height="5" rx="1" /><rect x="3.5" y="11.5" width="5" height="5" rx="1" /><rect x="11.5" y="11.5" width="5" height="5" rx="1" /></svg>;
  if (name === "chat") return <svg aria-hidden="true" viewBox="0 0 20 20" className={className} fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5v5a2.5 2.5 0 0 1-2.5 2.5H9l-3.5 3v-3.1A2.5 2.5 0 0 1 4 10.5v-5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M7 7.5h6M7 10h3" strokeLinecap="round" /></svg>;
  return <svg aria-hidden="true" viewBox="0 0 20 20" className={className} fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H16v11.5A1.5 1.5 0 0 0 14.5 14H4V5.5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M4 14V16h10.5A1.5 1.5 0 0 0 16 14.5" strokeLinecap="round" /></svg>;
}

export function PlusIcon() {
  return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M10 4v12M4 10h12" strokeLinecap="round" /></svg>;
}

function SummaryIcon({ kind }: { kind: "documents" | "ready" | "indexing" | "conversations" }) {
  if (kind === "conversations") return <Icon name="chat" className="h-5 w-5" />;
  if (kind === "ready") return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="m4 10 4 4 8-8" strokeLinecap="round" strokeLinejoin="round" /></svg>;
  if (kind === "indexing") return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M10 4v6l3.5 2" strokeLinecap="round" strokeLinejoin="round" /><circle cx="10" cy="10" r="6.5" /></svg>;
  return <Icon name="library" className="h-5 w-5" />;
}

export function SummaryCard({ label, value, detail, kind, accent, state }: { label: string; value: string; detail: string; kind: "documents" | "ready" | "indexing" | "conversations"; accent: string; state: ResourceState<unknown> }) {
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

