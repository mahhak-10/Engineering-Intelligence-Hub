"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent, SetStateAction } from "react";
import { listPathFilterOptions, listRepositoryFilterOptions, MAX_REPOSITORY_FILTER_LENGTH, MAX_SOURCE_PATH_FILTER_LENGTH } from "../lib/api";
import type { FilterOptionPage, SearchFilters } from "../lib/api";

const PAGE_SIZE = 20;
const SEARCH_LIMIT = 128;
const debounceMs = 160;

type ResearchScopeProps = {
  filters: SearchFilters;
  setFilters: (update: SetStateAction<SearchFilters>) => void;
  resetKey: number;
};

type DiscoveryState = {
  items: string[];
  cursor: string | null;
  hasMore: boolean;
  loading: boolean;
  loadingMore: boolean;
  error: string;
};

const emptyDiscovery = (): DiscoveryState => ({
  items: [], cursor: null, hasMore: false, loading: false, loadingMore: false, error: "",
});

const documentTypes = [
  { value: "doc", label: "Documentation" },
  { value: "code", label: "Source code" },
  { value: "issue", label: "Issues" },
  { value: "incident", label: "Incidents" },
] as const;

function uniqueItems(previous: string[], incoming: string[]): string[] {
  const seen = new Set(previous);
  return [...previous, ...incoming.filter((item) => !seen.has(item) && Boolean(seen.add(item)))];
}

function isProgressingPage(page: FilterOptionPage, cursor: string | null, seenCursors: Set<string>): boolean {
  return !page.has_more || (page.next_cursor !== cursor && !seenCursors.has(page.next_cursor!));
}

function SearchablePicker({
  label,
  searchLabel,
  selectedValue,
  searchValue,
  placeholder,
  items,
  discovery,
  open,
  onToggle,
  onSelect,
  onSearch,
  onLoadMore,
  onRetry,
  optionId,
  maxOptionLength,
}: {
  label: "Repository" | "File path";
  searchLabel: "Search repositories" | "Search file paths";
  selectedValue?: string;
  searchValue: string;
  placeholder: string;
  items: string[];
  discovery: DiscoveryState;
  open: boolean;
  onToggle: () => void;
  onSelect: (value: string) => void;
  onSearch: (value: string) => void;
  onLoadMore: () => void;
  onRetry: () => void;
  optionId: (index: number) => string;
  maxOptionLength: number;
}) {
  const [activeIndex, setActiveIndex] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (open) {
      requestAnimationFrame(() => searchRef.current?.focus());
    }
  }, [open]);

  function onSearchKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      togglePicker();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((index) => Math.min(index + 1, Math.max(0, items.length - 1)));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((index) => Math.max(0, index - 1));
      return;
    }
    if (event.key === "Enter" && items[activeIndex] && [...items[activeIndex]].length <= maxOptionLength) {
      event.preventDefault();
      onSelect(items[activeIndex]);
    }
  }

  function togglePicker() {
    setActiveIndex(0);
    if (open) requestAnimationFrame(() => triggerRef.current?.focus());
    onToggle();
  }

  return <div className="relative min-w-0">
    <button
      type="button"
      ref={triggerRef}
      role="combobox"
      aria-label={label}
      aria-expanded={open}
      aria-controls={`${label.toLowerCase().replaceAll(" ", "-")}-options`}
      aria-haspopup="listbox"
      onClick={togglePicker}
      className="flex min-h-10 w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-border bg-app-bg px-3 py-2 text-left text-sm text-text-primary hover:bg-surface-elevated focus-visible:outline-none"
    >
      <span className="min-w-0 break-all">{selectedValue ?? placeholder}</span>
      <span aria-hidden="true" className="shrink-0 text-text-secondary">⌄</span>
    </button>
    {open && <div className="relative z-10 mt-1 w-full min-w-0 rounded-xl border border-border bg-surface p-2 shadow-xl">
      <label className="sr-only" htmlFor={`${label.toLowerCase().replaceAll(" ", "-")}-search`}>{searchLabel}</label>
      <input
        ref={searchRef}
        id={`${label.toLowerCase().replaceAll(" ", "-")}-search`}
        type="text"
        role="textbox"
        aria-label={searchLabel}
        aria-controls={`${label.toLowerCase().replaceAll(" ", "-")}-options`}
        aria-autocomplete="list"
        aria-activedescendant={items[activeIndex] && [...items[activeIndex]].length <= maxOptionLength ? optionId(activeIndex) : undefined}
        value={searchValue}
        maxLength={SEARCH_LIMIT}
        onChange={(event) => { onSearch(event.currentTarget.value.slice(0, SEARCH_LIMIT)); setActiveIndex(0); }}
        onKeyDown={onSearchKeyDown}
        placeholder={searchLabel}
        className="w-full rounded-lg border border-border bg-app-bg px-3 py-2 text-sm text-text-primary placeholder:text-text-secondary focus-visible:outline-none"
      />
      {discovery.loading && <p role="status" className="px-2 py-2 text-xs text-text-secondary">Loading {label.toLowerCase()} options…</p>}
      {discovery.error && <div className="px-2 py-2" role="alert"><p className="text-xs text-red-200">{label} options could not be loaded. {discovery.error}</p><button type="button" aria-label={`Retry ${label === "Repository" ? "repositories" : "paths"}`} onClick={onRetry} className="mt-2 rounded-md border border-border px-2 py-1 text-xs text-text-primary hover:bg-surface-elevated">Retry {label === "Repository" ? "repositories" : "paths"}</button></div>}
      {!discovery.loading && !discovery.error && items.length === 0 && <p className="px-2 py-3 text-xs text-text-secondary">{label === "Repository" ? "No repositories found." : "No file paths found."}</p>}
      <ul id={`${label.toLowerCase().replaceAll(" ", "-")}-options`} role="listbox" aria-label={`${label} options`} className="mt-1 max-h-48 overflow-y-auto">
        {items.map((item, index) => {
          const selectable = [...item].length <= maxOptionLength;
          return <li key={item}>
            <button
              id={optionId(index)}
              type="button"
              role="option"
              aria-selected={item === selectedValue}
              aria-disabled={!selectable}
              disabled={!selectable}
              tabIndex={-1}
              onMouseEnter={() => { if (selectable) setActiveIndex(index); }}
              onClick={() => { if (selectable) { onSelect(item); requestAnimationFrame(() => triggerRef.current?.focus()); } }}
              className={`w-full break-all rounded-md px-2 py-2 text-left text-sm text-text-primary hover:bg-surface-elevated focus-visible:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-60 ${index === activeIndex ? "bg-surface-elevated" : ""}`}
            >{selectable ? item : `${item} — too long to use as a filter`}</button>
          </li>;
        })}
      </ul>
      {discovery.hasMore && !discovery.error && <button type="button" aria-label={`Load more ${label === "Repository" ? "repositories" : "paths"}`} disabled={discovery.loading || discovery.loadingMore} onClick={onLoadMore} className="mt-2 w-full rounded-md border border-border px-2 py-2 text-xs text-text-primary hover:bg-surface-elevated disabled:opacity-50">{discovery.loadingMore ? "Loading…" : "Load more"}</button>}
    </div>}
  </div>;
}

export default function ResearchScope(props: ResearchScopeProps) {
  return <ResearchScopePanel key={props.resetKey} filters={props.filters} setFilters={props.setFilters} />;
}

function ResearchScopePanel({ filters, setFilters }: Omit<ResearchScopeProps, "resetKey">) {
  const [panelOpen, setPanelOpen] = useState(false);
  const [repoOpen, setRepoOpen] = useState(false);
  const [pathOpen, setPathOpen] = useState(false);
  const [pathDiscoveryEnabled, setPathDiscoveryEnabled] = useState(false);
  const [repoSearch, setRepoSearch] = useState("");
  const [repoQuery, setRepoQuery] = useState("");
  const [pathSearch, setPathSearch] = useState("");
  const [pathQuery, setPathQuery] = useState("");
  const [repoDiscovery, setRepoDiscovery] = useState<DiscoveryState>(emptyDiscovery);
  const [pathDiscovery, setPathDiscovery] = useState<DiscoveryState>(emptyDiscovery);
  const repoGeneration = useRef(0);
  const pathGeneration = useRef(0);
  const repoController = useRef<AbortController | null>(null);
  const pathController = useRef<AbortController | null>(null);
  const repoLoadingMore = useRef(false);
  const pathLoadingMore = useRef(false);
  const repoCursors = useRef(new Set<string>());
  const pathCursors = useRef(new Set<string>());

  const abortRepositoryRequest = useCallback(() => {
    repoGeneration.current += 1;
    repoController.current?.abort();
    repoController.current = null;
    repoLoadingMore.current = false;
  }, []);
  const abortPathRequest = useCallback(() => {
    pathGeneration.current += 1;
    pathController.current?.abort();
    pathController.current = null;
    pathLoadingMore.current = false;
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setRepoQuery(repoSearch.trim() ? repoSearch.slice(0, SEARCH_LIMIT) : ""), debounceMs);
    return () => window.clearTimeout(timer);
  }, [repoSearch]);
  useEffect(() => {
    const timer = window.setTimeout(() => setPathQuery(pathSearch.trim() ? pathSearch.slice(0, SEARCH_LIMIT) : ""), debounceMs);
    return () => window.clearTimeout(timer);
  }, [pathSearch]);

  const appendRepositoryPage = useCallback((page: FilterOptionPage, cursor: string | null, generation: number) => {
    if (generation !== repoGeneration.current) return;
    if (!isProgressingPage(page, cursor, repoCursors.current)) {
      setRepoDiscovery((state) => ({ ...state, loading: false, loadingMore: false, error: "Pagination did not advance. Change the search and try again." }));
      return;
    }
    if (page.has_more && page.next_cursor) repoCursors.current.add(page.next_cursor);
    setRepoDiscovery((state) => ({ ...state, items: uniqueItems(cursor ? state.items : [], page.items), cursor: page.next_cursor, hasMore: page.has_more, loading: false, loadingMore: false, error: "" }));
  }, []);

  const appendPathPage = useCallback((page: FilterOptionPage, cursor: string | null, generation: number) => {
    if (generation !== pathGeneration.current) return;
    if (!isProgressingPage(page, cursor, pathCursors.current)) {
      setPathDiscovery((state) => ({ ...state, loading: false, loadingMore: false, error: "Pagination did not advance. Change the search and try again." }));
      return;
    }
    if (page.has_more && page.next_cursor) pathCursors.current.add(page.next_cursor);
    setPathDiscovery((state) => ({ ...state, items: uniqueItems(cursor ? state.items : [], page.items), cursor: page.next_cursor, hasMore: page.has_more, loading: false, loadingMore: false, error: "" }));
  }, []);

  const loadRepositories = useCallback(async (cursor: string | null, append: boolean, generation = repoGeneration.current) => {
    const controller = new AbortController();
    repoController.current = controller;
    setRepoDiscovery((state) => ({ ...state, loading: !append, loadingMore: append, error: "" }));
    try {
      const page = await listRepositoryFilterOptions({ limit: PAGE_SIZE, ...(repoQuery ? { search: repoQuery } : {}), ...(cursor ? { cursor } : {}) }, controller.signal);
      appendRepositoryPage(page, cursor, generation);
    } catch (cause) {
      if (controller.signal.aborted || generation !== repoGeneration.current) return;
      setRepoDiscovery((state) => ({ ...state, loading: false, loadingMore: false, error: cause instanceof Error ? cause.message : "Please try again." }));
    } finally {
      if (repoController.current === controller) repoController.current = null;
      if (append) repoLoadingMore.current = false;
    }
  }, [appendRepositoryPage, repoQuery]);

  const loadPaths = useCallback(async (cursor: string | null, append: boolean, generation = pathGeneration.current) => {
    const controller = new AbortController();
    pathController.current = controller;
    setPathDiscovery((state) => ({ ...state, loading: !append, loadingMore: append, error: "" }));
    try {
      const page = await listPathFilterOptions({
        limit: PAGE_SIZE,
        ...(pathQuery ? { search: pathQuery } : {}),
        ...(cursor ? { cursor } : {}),
        ...(filters.repo ? { repo: filters.repo } : {}),
        ...(filters.doc_type ? { doc_type: filters.doc_type } : {}),
      }, controller.signal);
      appendPathPage(page, cursor, generation);
    } catch (cause) {
      if (controller.signal.aborted || generation !== pathGeneration.current) return;
      setPathDiscovery((state) => ({ ...state, loading: false, loadingMore: false, error: cause instanceof Error ? cause.message : "Please try again." }));
    } finally {
      if (pathController.current === controller) pathController.current = null;
      if (append) pathLoadingMore.current = false;
    }
  }, [appendPathPage, filters.doc_type, filters.repo, pathQuery]);

  useEffect(() => {
    if (!panelOpen || !repoOpen) { abortRepositoryRequest(); return; }
    abortRepositoryRequest();
    const generation = repoGeneration.current;
    repoCursors.current.clear();
    setRepoDiscovery({ ...emptyDiscovery(), loading: true });
    void loadRepositories(null, false, generation);
    return abortRepositoryRequest;
  }, [abortRepositoryRequest, loadRepositories, panelOpen, repoOpen, repoQuery]);

  useEffect(() => {
    if (!panelOpen || !pathDiscoveryEnabled) { abortPathRequest(); return; }
    abortPathRequest();
    const generation = pathGeneration.current;
    pathCursors.current.clear();
    setPathDiscovery({ ...emptyDiscovery(), loading: true });
    void loadPaths(null, false, generation);
    return abortPathRequest;
  }, [abortPathRequest, filters.doc_type, filters.repo, loadPaths, panelOpen, pathDiscoveryEnabled, pathQuery]);

  function clearDependentPath() {
    setFilters((current) => {
      const next = { ...current };
      delete next.source_path;
      return next;
    });
    setPathSearch("");
    setPathQuery("");
    pathCursors.current.clear();
    abortPathRequest();
  }

  function selectRepository(value: string) {
    setFilters((current) => ({ ...current, repo: value, source_path: undefined }));
    clearDependentPath();
  }

  function selectPath(value: string) {
    setFilters((current) => ({ ...current, source_path: value }));
    setPathOpen(false);
  }

  function setManualPath(value: string) {
    setFilters((current) => ({ ...current, source_path: value.trim() ? value : undefined }));
  }

  function clearAll() {
    abortRepositoryRequest();
    abortPathRequest();
    repoCursors.current.clear();
    pathCursors.current.clear();
    setFilters({});
    setRepoSearch("");
    setRepoQuery("");
    setPathSearch("");
    setPathQuery("");
    setRepoDiscovery(emptyDiscovery());
    setPathDiscovery(emptyDiscovery());
  }

  async function loadMoreRepositories() {
    if (repoLoadingMore.current || repoDiscovery.loading || !repoDiscovery.hasMore || !repoDiscovery.cursor) return;
    repoLoadingMore.current = true;
    await loadRepositories(repoDiscovery.cursor, true, repoGeneration.current);
  }

  async function loadMorePaths() {
    if (pathLoadingMore.current || pathDiscovery.loading || !pathDiscovery.hasMore || !pathDiscovery.cursor) return;
    pathLoadingMore.current = true;
    await loadPaths(pathDiscovery.cursor, true, pathGeneration.current);
  }

  function pickerToggle(which: "repo" | "path") {
    if (which === "repo") {
      const next = !repoOpen;
      setRepoOpen(next);
      setPathOpen(false);
      return;
    }
    const next = !pathOpen;
    setPathOpen(next);
    setRepoOpen(false);
    if (next) setPathDiscoveryEnabled(true);
  }

  const count = Number(Boolean(filters.repo)) + Number(Boolean(filters.doc_type)) + Number(Boolean(filters.source_path?.trim()));

  return <div className="mb-5 rounded-xl border border-border bg-surface p-3 sm:p-4">
    <button
      type="button"
      aria-label="Research scope"
      aria-expanded={panelOpen}
      aria-controls="research-scope-region"
      onClick={() => {
        const nextOpen = !panelOpen;
        setPanelOpen(nextOpen);
        setRepoOpen(nextOpen);
        setPathOpen(nextOpen);
        if (nextOpen) setPathDiscoveryEnabled(true);
      }}
      className="flex w-full items-center justify-between gap-3 rounded-lg px-1 py-1 text-left text-sm font-semibold text-text-primary focus-visible:outline-none"
    >
      <span>Research scope</span>
      <span className="text-xs font-medium text-text-secondary">{count ? `${count} active filter${count === 1 ? "" : "s"}` : "All sources"} <span aria-hidden="true">{panelOpen ? "−" : "+"}</span></span>
    </button>
    {panelOpen && <section id="research-scope-region" role="region" aria-label="Research scope" className="mt-3 border-t border-border pt-3">
      <div className="grid min-w-0 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="min-w-0">
          <span className="mb-1 block text-xs font-medium text-text-secondary">Repository</span>
          <SearchablePicker label="Repository" searchLabel="Search repositories" searchValue={repoSearch} selectedValue={filters.repo} placeholder="All repositories" items={repoDiscovery.items} discovery={repoDiscovery} open={repoOpen} onToggle={() => pickerToggle("repo")} onSelect={selectRepository} onSearch={setRepoSearch} onLoadMore={() => void loadMoreRepositories()} onRetry={() => { abortRepositoryRequest(); repoCursors.current.clear(); const generation = repoGeneration.current; setRepoDiscovery({ ...emptyDiscovery(), loading: true }); void loadRepositories(null, false, generation); }} optionId={(index) => `repo-option-${index}`} maxOptionLength={MAX_REPOSITORY_FILTER_LENGTH} />
        </div>
        <label className="block min-w-0 text-xs font-medium text-text-secondary">
          <span className="mb-1 block">Document type</span>
          <select aria-label="Document type" value={filters.doc_type ?? ""} onChange={(event) => {
            const value = event.target.value as SearchFilters["doc_type"] | "";
            setFilters((current) => ({ ...current, doc_type: value || undefined, source_path: undefined }));
            clearDependentPath();
          }} className="min-h-10 w-full rounded-lg border border-border bg-app-bg px-3 py-2 text-sm text-text-primary focus-visible:outline-none">
            <option value="">All document types</option>
            {documentTypes.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <div className="min-w-0">
          <span className="mb-1 block text-xs font-medium text-text-secondary">File path</span>
          <SearchablePicker label="File path" searchLabel="Search file paths" searchValue={pathSearch} selectedValue={filters.source_path} placeholder="All file paths" items={pathDiscovery.items} discovery={pathDiscovery} open={pathOpen} onToggle={() => pickerToggle("path")} onSelect={selectPath} onSearch={setPathSearch} onLoadMore={() => void loadMorePaths()} onRetry={() => { abortPathRequest(); pathCursors.current.clear(); const generation = pathGeneration.current; setPathDiscovery({ ...emptyDiscovery(), loading: true }); void loadPaths(null, false, generation); }} optionId={(index) => `path-option-${index}`} maxOptionLength={MAX_SOURCE_PATH_FILTER_LENGTH} />
          <label htmlFor="exact-file-path" className="mt-2 block text-[11px] text-text-secondary">Or enter an exact path</label>
          <input id="exact-file-path" type="text" aria-label="Exact file path" value={filters.source_path ?? ""} onChange={(event) => setManualPath(event.currentTarget.value)} placeholder="Exact file path" className="mt-1 min-h-9 w-full min-w-0 rounded-lg border border-border bg-app-bg px-3 py-2 text-xs text-text-primary placeholder:text-text-secondary focus-visible:outline-none" />
          {filters.source_path && [...filters.source_path].length > MAX_SOURCE_PATH_FILTER_LENGTH && <p role="alert" className="mt-1 text-xs text-amber-200">This exact path exceeds {MAX_SOURCE_PATH_FILTER_LENGTH.toLocaleString()} characters and cannot be used as a filter.</p>}
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="text-xs text-text-secondary">Active scope</span>
        {filters.repo && <span className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-app-bg px-2.5 py-1 text-xs text-text-primary"><span className="max-w-56 break-all">Repository: {filters.repo}</span><button type="button" aria-label="Remove repository filter" onClick={() => { setFilters((current) => { const next = { ...current }; delete next.repo; delete next.source_path; return next; }); clearDependentPath(); setRepoSearch(""); }} className="rounded-full px-1 text-text-secondary hover:text-accent focus-visible:outline-none">×</button></span>}
        {filters.doc_type && <span className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-app-bg px-2.5 py-1 text-xs text-text-primary"><span>Document type: {documentTypes.find(({ value }) => value === filters.doc_type)?.label}</span><button type="button" aria-label="Remove document type filter" onClick={() => { setFilters((current) => { const next = { ...current }; delete next.doc_type; delete next.source_path; return next; }); clearDependentPath(); }} className="rounded-full px-1 text-text-secondary hover:text-accent focus-visible:outline-none">×</button></span>}
        {filters.source_path?.trim() && <span className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-app-bg px-2.5 py-1 text-xs text-text-primary"><span className="max-w-64 break-all">File path: {filters.source_path}</span><button type="button" aria-label="Remove file path filter" onClick={clearDependentPath} className="rounded-full px-1 text-text-secondary hover:text-accent focus-visible:outline-none">×</button></span>}
        {count === 0 && <span className="text-xs text-text-secondary">All sources</span>}
        <button type="button" aria-label="Clear all filters" onClick={clearAll} className="ml-auto rounded-lg border border-border px-2.5 py-1.5 text-xs text-text-secondary hover:bg-surface-elevated hover:text-text-primary">Clear all filters</button>
      </div>
    </section>}
  </div>;
}
