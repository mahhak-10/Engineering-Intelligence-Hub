"use client";

import { useEffect, useRef, useState } from "react";
import {
  DEFAULT_ANSWER_EXPORT_OPTIONS,
  classifySources,
  formatAnswerAsMarkdown,
  formatAnswerAsPlainText,
  generateExportFilename,
  type AnswerExportInput,
  type AnswerExportOptions,
  validateExportEligibility,
} from "../lib/answer-export";
import { formatSourceReference } from "../lib/source-reference";
import type { ChatSource } from "../lib/api";

type AnswerExportProps = {
  messageId: string;
  input: AnswerExportInput;
  inertMarkdownAnswer?: boolean;
};

type Feedback = "copied" | "copy-failed" | "download-started" | "download-failed" | null;

function downloadText(content: string, filename: string, mimeType: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: mimeType }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

export default function AnswerExport({ messageId, input, inertMarkdownAnswer = false }: AnswerExportProps) {
  const eligibility = validateExportEligibility(input);
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<Required<AnswerExportOptions>>(DEFAULT_ANSWER_EXPORT_OPTIONS);
  const [feedback, setFeedback] = useState<Feedback>(null);
  const [fallback, setFallback] = useState("");
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const operation = useRef(0);
  const feedbackTimer = useRef<number | null>(null);

  useEffect(() => () => {
    operation.current += 1;
    if (feedbackTimer.current !== null) window.clearTimeout(feedbackTimer.current);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    const focusFirstControl = window.requestAnimationFrame(() => menuRef.current?.querySelector<HTMLElement>("input:not([disabled]), button")?.focus());
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => { window.cancelAnimationFrame(focusFirstControl); document.removeEventListener("keydown", onKeyDown); };
  }, [open]);

  if (!eligibility.eligible) return null;

  const setTransientFeedback = (value: Feedback) => {
    setFeedback(value);
    if (feedbackTimer.current !== null) window.clearTimeout(feedbackTimer.current);
    feedbackTimer.current = window.setTimeout(() => setFeedback(null), 3000);
  };

  const content = (format: "markdown" | "plain-text") => format === "markdown"
    ? formatAnswerAsMarkdown(input, options, inertMarkdownAnswer)
    : formatAnswerAsPlainText(input, options);
  const classification = classifySources(input);
  const filterRecord = input.filters && typeof input.filters === "object" && !Array.isArray(input.filters)
    ? input.filters as Record<string, unknown>
    : null;
  const scope = filterRecord && Object.keys(filterRecord).length > 0
    ? Object.entries(filterRecord).map(([key, value]) => `${key === "repo" ? "Repository" : key === "doc_type" ? "Document type" : "File path"}: ${String(value)}`).join(" · ")
    : filterRecord ? "All sources" : "Unknown";

  const download = (format: "markdown" | "plain-text") => {
    try {
      downloadText(
        content(format),
        generateExportFilename(new Date(), format),
        format === "markdown" ? "text/markdown;charset=utf-8" : "text/plain;charset=utf-8",
      );
      setTransientFeedback("download-started");
    } catch {
      setTransientFeedback("download-failed");
    }
  };

  const copy = async () => {
    const currentOperation = ++operation.current;
    const plainText = content("plain-text");
    setFallback("");
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable.");
      await navigator.clipboard.writeText(plainText);
      if (operation.current !== currentOperation) return;
      setTransientFeedback("copied");
    } catch {
      if (operation.current !== currentOperation) return;
      setFallback(plainText);
      setFeedback("copy-failed");
    }
  };

  const toggleCited = (checked: boolean) => {
    setOptions((current) => ({ ...current, includeCitedSourceReferences: checked, includeAdditionalRetrievedSources: checked && current.includeAdditionalRetrievedSources }));
  };

  return (
    <div className="relative mt-3" data-answer-export={messageId}>
      <button
        ref={buttonRef}
        type="button"
        aria-label="Export research answer"
        aria-expanded={open}
        aria-controls={`answer-export-panel-${messageId}`}
        onClick={() => setOpen((current) => !current)}
        className="rounded-md border border-border px-2.5 py-1.5 text-xs font-medium text-accent hover:bg-surface-elevated"
      >
        Export
      </button>
      {open && (
        <div
          ref={menuRef}
          id={`answer-export-panel-${messageId}`}
          role="menu"
          aria-label="Research answer export options"
          onKeyDown={(event) => {
            if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
            const controls = Array.from(menuRef.current?.querySelectorAll<HTMLElement>("input:not([disabled]), button") ?? []);
            if (!controls.length) return;
            const current = controls.indexOf(document.activeElement as HTMLElement);
            const next = event.key === "Home" ? 0 : event.key === "End" ? controls.length - 1 : (current + (event.key === "ArrowDown" ? 1 : -1) + controls.length) % controls.length;
            event.preventDefault();
            controls[next]?.focus();
          }}
          className="absolute left-0 z-20 mt-2 w-[min(24rem,calc(100vw-2rem))] rounded-xl border border-border bg-surface-elevated p-3 shadow-xl"
        >
          <fieldset className="space-y-2 text-xs text-text-secondary">
            <legend className="mb-2 text-sm font-semibold text-text-primary">Export options</legend>
            <label className="flex items-start gap-2"><input type="checkbox" checked={options.includeResearchContext} onChange={(event) => setOptions((current) => ({ ...current, includeResearchContext: event.target.checked }))} /> <span>Include research context</span></label>
            <label className="flex items-start gap-2"><input type="checkbox" checked={options.includeCitedSourceReferences} onChange={(event) => toggleCited(event.target.checked)} /> <span>Include cited source references</span></label>
            <label className="flex items-start gap-2"><input type="checkbox" disabled={!options.includeCitedSourceReferences} checked={options.includeAdditionalRetrievedSources} onChange={(event) => setOptions((current) => ({ ...current, includeAdditionalRetrievedSources: event.target.checked }))} /> <span>Include additional retrieved sources</span></label>
          </fieldset>

          <div className="mt-3 border-t border-border pt-3 text-xs text-text-secondary">
            <p>Question: {typeof input.question === "string" && input.question.trim() ? input.question : "Original question unavailable"}</p>
            {options.includeResearchContext && <p>Retrieval mode: {typeof input.retrievalMode === "string" ? input.retrievalMode : "Unknown"}</p>}
            {options.includeResearchContext && <p className="mt-1">Scope: {scope}</p>}
            <p className="mt-1">Evidence status: {input.insufficientEvidence === true ? "Insufficient evidence" : input.insufficientEvidence === false ? "Not flagged as insufficient" : "Unknown"}</p>
            {options.includeCitedSourceReferences && input.sources?.length ? <p className="mt-1">{options.includeAdditionalRetrievedSources ? "Cited and additional source references included." : "Cited source references included."}</p> : null}
            {options.includeCitedSourceReferences && (classification.cited.length > 0 || (options.includeAdditionalRetrievedSources && classification.additional.length > 0)) && (
              <ul className="mt-1 space-y-1">
                {classification.cited.map((source, index) => <li key={`cited-${source.id}`}>{formatSourceReference(source as ChatSource, typeof source.citation_index === "number" ? source.citation_index : index + 1)}</li>)}
                {options.includeAdditionalRetrievedSources && classification.additional.map((source, index) => <li key={`additional-${source.id}`}>{formatSourceReference(source as ChatSource, typeof source.citation_index === "number" ? source.citation_index : index + 1)}</li>)}
              </ul>
            )}
            <p className="mt-2">Exported content may contain internal repository names and indexed paths.</p>
          </div>

          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" onClick={() => download("markdown")} className="rounded-md border border-border px-2.5 py-1.5 text-xs text-accent hover:bg-surface">Download Markdown</button>
            <button type="button" onClick={() => download("plain-text")} className="rounded-md border border-border px-2.5 py-1.5 text-xs text-accent hover:bg-surface">Download plain text</button>
            <button type="button" onClick={() => void copy()} className="rounded-md border border-border px-2.5 py-1.5 text-xs text-accent hover:bg-surface">Copy complete answer</button>
          </div>
          {feedback === "copied" && <p role="status" className="mt-2 text-xs text-text-secondary">Copied</p>}
          {feedback === "download-started" && <p role="status" className="mt-2 text-xs text-text-secondary">Download started</p>}
          {feedback === "download-failed" && <p role="alert" className="mt-2 text-xs text-amber-200">Download failed. Please try again.</p>}
          {feedback === "copy-failed" && <p role="alert" className="mt-2 text-xs text-amber-200">Could not copy. Select and copy the fallback text below.</p>}
          {fallback && <textarea aria-label="Answer export fallback" readOnly value={fallback} rows={5} className="mt-2 min-h-24 w-full resize-y overflow-x-auto whitespace-pre border border-border bg-surface p-2 font-mono text-[11px] text-text-secondary" />}
        </div>
      )}
    </div>
  );
}
