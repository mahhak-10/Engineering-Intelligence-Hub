"use client";

import React from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import type { ChatResponse } from "../lib/api";

type MarkdownAnswerProps = {
  answer: string;
  disableLinks?: boolean;
  sources: ChatResponse["sources"];
  citations: ChatResponse["citations"];
  onCitationClick: (sourceId: string) => void;
};

type MarkdownAstNode = {
  type: string;
  value?: string;
  children?: MarkdownAstNode[];
  data?: { hName?: string; hProperties?: Record<string, unknown> };
};

function looksLikeMath(expression: string): boolean {
  const value = expression.trim();
  if (!value) return false;
  if (/\\[A-Za-z]+/.test(value) || /[=+*/^_<>]/.test(value)) return true;
  if (/^\d+(?:[.,]\d+)*\s*[A-Za-z](?:\s|$|[0-9^_{])/.test(value)) return true;
  if (/^[A-Za-z](?:\s|$|[0-9^_{])/.test(value)) return true;
  return /^\d+(?:[.,]\d+)*$/.test(value);
}

function protectCurrencyInText(text: string): string {
  const dollars = [...text.matchAll(/(?<!\\)(?<!\$)\$(?!\$)/g)].map((match) => match.index ?? 0);
  if (dollars.length === 0) return text;

  let output = "";
  let cursor = 0;
  for (let index = 0; index < dollars.length;) {
    const opening = dollars[index];
    const closing = dollars[index + 1];
    if (opening > cursor) output += text.slice(cursor, opening);
    if (closing !== undefined && looksLikeMath(text.slice(opening + 1, closing))) {
      output += text.slice(opening, closing + 1);
      cursor = closing + 1;
      index += 2;
    } else {
      output += "\\$";
      cursor = opening + 1;
      index += 1;
    }
  }
  return output + text.slice(cursor);
}

function protectCurrencyDelimiters(answer: string): string {
  let inFence = false;
  let fenceMarker = "";
  let displayCount = 0;
  let firstDisplay: { line: number; segment: number } | undefined;
  const lines = answer.split(/(?<=\n)/);
  lines.forEach((line, lineIndex) => {
    const fence = line.match(/^\s*(`{3,}|~{3,})/);
    if (fence && (!inFence || fence[1][0] === fenceMarker[0])) {
      inFence = !inFence;
      fenceMarker = inFence ? fence[1] : "";
      return;
    }
    if (inFence) return;
    for (const [segmentIndex, segment] of line.split(/(`+[^`]*`+|!?\[[^\]]*\]\([^)]*\))/g).entries()) {
      if (segment.startsWith("`") || /^!?\[[^\]]*\]\([^)]*\)$/.test(segment)) continue;
      const matches = [...segment.matchAll(/(?<!\\)\$\$/g)];
      displayCount += matches.length;
      if (!firstDisplay && matches.length) {
        firstDisplay = { line: lineIndex, segment: segmentIndex };
      }
    }
  });

  let inRenderFence = false;
  let renderFenceMarker = "";
  return lines.map((line, lineIndex) => {
    const fence = line.match(/^\s*(`{3,}|~{3,})/);
    if (fence && (!inRenderFence || fence[1][0] === renderFenceMarker[0])) {
      inRenderFence = !inRenderFence;
      renderFenceMarker = inRenderFence ? fence[1] : "";
      return line;
    }
    if (inRenderFence) return line;

    const segments = line.split(/(`+[^`]*`+|!?\[[^\]]*\]\([^)]*\))/g);
    return segments.map((segment, segmentIndex) => {
      if (segment.startsWith("`") || /^!?\[[^\]]*\]\([^)]*\)$/.test(segment)) return segment;
      const unmatched = displayCount % 2 === 1 && firstDisplay?.line === lineIndex && firstDisplay.segment === segmentIndex;
      const safeSegment = unmatched ? segment.replace(/(?<!\\)\$\$/, "\\$\\$") : segment;
      return protectCurrencyInText(safeSegment);
    }).join("");
  }).join("");
}

function keepRawHtmlAsText() {
  return (tree: MarkdownAstNode) => {
    const visit = (node: MarkdownAstNode) => {
      if (!node.children) return;
      node.children = node.children.map((child) => {
        if (child.type === "html") return { type: "text", value: child.value ?? "" };
        visit(child);
        return child;
      });
    };
    visit(tree);
  };
}

function withoutMarkdownNode<T extends { node?: unknown }>(props: T): Omit<T, "node"> {
  const { node, ...htmlProps } = props;
  void node;
  return htmlProps;
}

function safeMarkdownHref(href: string | undefined): string | undefined {
  if (!href) return undefined;
  const trimmed = href.trim();
  if (/^(https?:|mailto:)/i.test(trimmed)) return trimmed;
  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) return trimmed;
  if (trimmed.startsWith("#")) return trimmed;
  return undefined;
}

export default function MarkdownAnswer({ answer, sources, citations, onCitationClick, disableLinks = false }: MarkdownAnswerProps) {
  const sourceByIndex = new Map(sources.map((source, index) => [source.citation_index ?? index + 1, source]));
  const declaredCitations = new Set(citations);
  const citationPlugin = () => (tree: MarkdownAstNode) => {
    const visit = (node: MarkdownAstNode) => {
      if (["link", "linkReference", "image", "imageReference", "inlineCode", "code", "inlineMath", "math"].includes(node.type) || !node.children) return;
      node.children = node.children.flatMap((child) => {
        if (child.type !== "text" || !child.value) {
          visit(child);
          return [child];
        }
        const transformed: MarkdownAstNode[] = [];
        const pattern = /\[(\d+)\]/g;
        let lastIndex = 0;
        for (const match of child.value.matchAll(pattern)) {
          const matchIndex = match.index ?? 0;
          const citationIndex = Number(match[1]);
          const source = sourceByIndex.get(citationIndex);
          if (!declaredCitations.has(citationIndex) || !source) continue;
          if (matchIndex > lastIndex) transformed.push({ type: "text", value: child.value.slice(lastIndex, matchIndex) });
          transformed.push({
            type: "citationMarker",
            data: { hName: "eih-citation", hProperties: { citationIndex, sourceId: source.id } },
          });
          lastIndex = matchIndex + match[0].length;
        }
        if (lastIndex === 0) return [child];
        if (lastIndex < child.value.length) transformed.push({ type: "text", value: child.value.slice(lastIndex) });
        return transformed;
      });
    };
    visit(tree);
  };
  const withCitations = (children: React.ReactNode) => children;
  const components: Components & {
    "eih-citation": (props: { node?: { properties?: Record<string, unknown> } }) => React.ReactNode;
  } = {
    p: ({ children, ...props }) => <p {...withoutMarkdownNode(props)} className="my-3 text-sm leading-6 text-text-primary">{withCitations(children)}</p>,
    h1: ({ children, ...props }) => <h1 {...withoutMarkdownNode(props)} className="mb-3 mt-5 text-2xl font-semibold tracking-tight text-text-primary">{withCitations(children)}</h1>,
    h2: ({ children, ...props }) => <h2 {...withoutMarkdownNode(props)} className="mb-3 mt-5 text-xl font-semibold tracking-tight text-text-primary">{withCitations(children)}</h2>,
    h3: ({ children, ...props }) => <h3 {...withoutMarkdownNode(props)} className="mb-2 mt-4 text-lg font-semibold text-text-primary">{withCitations(children)}</h3>,
    h4: ({ children, ...props }) => <h4 {...withoutMarkdownNode(props)} className="mb-2 mt-4 font-semibold text-text-primary">{withCitations(children)}</h4>,
    h5: ({ children, ...props }) => <h5 {...withoutMarkdownNode(props)} className="mb-2 mt-4 text-sm font-semibold text-text-primary">{withCitations(children)}</h5>,
    h6: ({ children, ...props }) => <h6 {...withoutMarkdownNode(props)} className="mb-2 mt-4 text-xs font-semibold uppercase tracking-wide text-text-secondary">{withCitations(children)}</h6>,
    ul: ({ children, ...props }) => <ul {...withoutMarkdownNode(props)} className="my-3 list-disc space-y-1 pl-6 text-sm leading-6">{children}</ul>,
    ol: ({ children, ...props }) => <ol {...withoutMarkdownNode(props)} className="my-3 list-decimal space-y-1 pl-6 text-sm leading-6">{children}</ol>,
    li: ({ children, ...props }) => <li {...withoutMarkdownNode(props)} className="pl-1">{withCitations(children)}</li>,
    strong: ({ children, ...props }) => <strong {...withoutMarkdownNode(props)} className="font-semibold text-text-primary">{children}</strong>,
    em: ({ children, ...props }) => <em {...withoutMarkdownNode(props)} className="italic">{children}</em>,
    code: ({ children, ...props }) => <code {...withoutMarkdownNode(props)} className="rounded bg-app-bg px-1.5 py-0.5 font-mono text-[0.9em] text-accent-soft">{children}</code>,
    pre: ({ children, ...props }) => <pre {...withoutMarkdownNode(props)} className="my-3 max-w-full overflow-x-auto rounded-lg border border-border bg-app-bg p-3 text-xs leading-5">{children}</pre>,
    table: ({ children, ...props }) => <div className="my-3 max-w-full overflow-x-auto rounded-lg border border-border"><table {...withoutMarkdownNode(props)} className="min-w-full border-collapse text-left text-sm">{children}</table></div>,
    thead: ({ children, ...props }) => <thead {...withoutMarkdownNode(props)} className="bg-surface-elevated">{children}</thead>,
    th: ({ children, ...props }) => <th {...withoutMarkdownNode(props)} className="border-b border-border px-3 py-2 font-semibold text-text-primary">{withCitations(children)}</th>,
    td: ({ children, ...props }) => <td {...withoutMarkdownNode(props)} className="border-b border-border px-3 py-2 align-top text-text-secondary">{withCitations(children)}</td>,
    a: ({ href, children, ...props }) => {
      const safeHref = disableLinks ? undefined : safeMarkdownHref(href);
      const label = typeof children === "string" && /^\d+$/.test(children) ? <>[{children}]</> : children;
      return safeHref
        ? <a {...withoutMarkdownNode(props)} href={safeHref} rel="noreferrer noopener" className="text-accent underline underline-offset-2 hover:text-accent-soft">{label}</a>
        : <span>{children}</span>;
    },
    img: () => null,
    "eih-citation": ({ node }: { node?: { properties?: Record<string, unknown> } }) => {
      const index = Number(node?.properties?.citationIndex);
      const sourceId = String(node?.properties?.sourceId ?? "");
      if (!Number.isInteger(index) || !sourceId || sourceByIndex.get(index)?.id !== sourceId || !declaredCitations.has(index)) return <span>[{index}]</span>;
      return <button type="button" data-source-id={sourceId} aria-label={`[${index}]`} className="font-medium text-accent underline underline-offset-2 hover:text-accent-soft">[{index}]</button>;
    },
    blockquote: ({ children, ...props }) => <blockquote {...withoutMarkdownNode(props)} className="my-3 border-l-2 border-accent pl-4 text-text-secondary">{withCitations(children)}</blockquote>,
  };

  return (
    <div
      className="markdown-answer min-w-0 max-w-full overflow-hidden break-words"
      onClick={(event) => {
        const button = (event.target as HTMLElement).closest<HTMLButtonElement>("button[data-source-id]");
        if (button?.dataset.sourceId) onCitationClick(button.dataset.sourceId);
      }}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath, citationPlugin, keepRawHtmlAsText]}
        rehypePlugins={[[rehypeKatex, { trust: false, strict: "warn" }]]}
        components={components}
        skipHtml
      >
        {protectCurrencyDelimiters(answer)}
      </ReactMarkdown>
    </div>
  );
}
