import { expect, test } from "@playwright/test";
import { unified } from "unified";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import remarkParse from "remark-parse";
import {
  associateHistoricalQuestion,
  classifySources,
  formatAnswerAsMarkdown,
  formatAnswerAsPlainText,
  generateExportFilename,
  validateExportEligibility,
  type AnswerExportInput,
} from "../../lib/answer-export";

const sourceA = {
  id: "a",
  path: "src/retry.ts",
  repo: "axios",
  type: "code" as const,
  symbol: "Retry.apply",
  heading: "Retry",
  start_line: 10,
  end_line: 20,
  page_number: null,
  citation_index: 1,
};
const sourceC = { ...sourceA, id: "c", path: "docs/retry.md", citation_index: 3, page_number: 4 };
const sourceD = { ...sourceA, id: "d", path: "docs/background.md", citation_index: 4 };

function input(overrides: Partial<AnswerExportInput> = {}): AnswerExportInput {
  return {
    question: "How does retry work?",
    answer: "# Answer\n\nUse `retry_count` with $n$. [1]",
    completionState: "completed",
    retrievalMode: "hybrid",
    filters: { repo: "axios", doc_type: "code" },
    insufficientEvidence: false,
    citations: [1, 3],
    sources: [sourceA, sourceC, sourceD],
    ...overrides,
  };
}

function parsedHeadings(markdown: string): string[] {
  const tree = unified().use(remarkParse).use(remarkGfm).use(remarkMath).parse(markdown) as {
    children: Array<{ type: string; children?: Array<{ type: string; value?: string }> }>;
  };
  return tree.children
    .filter((node) => node.type === "heading")
    .map((node) => (node.children ?? []).filter((child) => child.type === "text").map((child) => child.value ?? "").join(""));
}

test("eligibility accepts completed and insufficient answers only", () => {
  expect(validateExportEligibility(input())).toEqual({ eligible: true });
  expect(validateExportEligibility(input({ insufficientEvidence: true }))).toEqual({ eligible: true });
  expect(validateExportEligibility(input({ completionState: "cancelled" }))).toEqual({ eligible: false, reason: "not-completed" });
  expect(validateExportEligibility(input({ answer: "  " }))).toEqual({ eligible: false, reason: "empty-answer" });
  expect(validateExportEligibility(input({ completionState: "legacy" }))).toEqual({ eligible: false, reason: "not-completed" });
});

test("associates only the immediately preceding valid user question", () => {
  const messages = [
    { role: "user" as const, content: "First" },
    { role: "assistant" as const, content: "One" },
    { role: "assistant" as const, content: "Two" },
    { role: "user" as const, content: "Third" },
    { role: "user" as const, content: "Fourth" },
    { role: "assistant" as const, content: "Five" },
  ];
  expect(associateHistoricalQuestion(messages, 1)).toBe("First");
  expect(associateHistoricalQuestion(messages, 2)).toBeNull();
  expect(associateHistoricalQuestion(messages, 5)).toBe("Fourth");
});

test("preserves citation identity across malformed source gaps", () => {
  const classification = classifySources({ citations: [1, 2, 3, 3], sources: [sourceA, { malformed: true } as never, sourceC, sourceD] });
  expect(classification.cited.map((source) => source.citation_index)).toEqual([1, 3]);
  expect(classification.additional.map((source) => source.citation_index)).toEqual([4]);
  expect(classification.unavailableDeclaredIndices).toEqual([2]);
});

test("distinguishes empty, missing, and malformed citation metadata", () => {
  expect(classifySources({ citations: [], sources: [sourceA] }).citationStatus).toBe("known");
  expect(classifySources({ sources: [sourceA] }).citationStatus).toBe("unavailable");
  expect(classifySources({ citations: [1, "2"], sources: [sourceA] }).citationStatus).toBe("malformed");
});

test("renders deterministic Markdown with raw answer content and safe source blocks", () => {
  const value = formatAnswerAsMarkdown(input({ question: "# literal [question]", answer: "| A | B |\n|---|---|\n| 1 | $x$ |\n\n```ts\nconst x = `y`;\n```" }));
  expect(value).toContain("# Engineering Research Answer");
  expect(value).toContain("## Answer\n\n| A | B |\n|---|---|\n| 1 | $x$ |");
  expect(value).toContain("    Source [1]");
  expect(value).toContain("    Indexed path: src/retry.ts");
  expect(value.indexOf("## Evidence status")).toBeLessThan(value.indexOf("## Answer"));
});

test("keeps generated Markdown sections structurally separate from raw answer boundaries", () => {
  const answers = [
    "<!-- unclosed comment\n\nAnswer text.",
    "<pre>unclosed\n\nAnswer text.",
    "<script>unclosed\n\nAnswer text.",
    "<style>unclosed\n\nAnswer text.",
    "```typescript\nconst value = `nested`;",
    "~~~python\nprint('x')",
    "````md\n```inner\ntext\n```\n",
    "> quote\n>\n> - nested item\n>\n> ```ts\n> const x = 1;\n> ```",
    "```ts\nconst x = 1;\n```\n\n~~~text\nvalue\n~~~",
  ];
  for (const answer of answers) {
    const value = formatAnswerAsMarkdown(input({ answer, question: "<!-- question-looking -->", sources: [{ ...sourceA, heading: "## source-looking" }] }));
    expect(value).toContain(answer);
    expect(parsedHeadings(value)).toEqual([
      "Engineering Research Answer",
      "Question",
      "Research context",
      "Evidence status",
      "Cited sources",
      "Answer",
    ]);
  }
});

test("preserves raw unclosed fences and active-looking answer text without executing it", () => {
  const answer = "# Unclosed\n\n~~~python\nprint('x')\n\n<script>untrusted-looking</script>";
  const value = formatAnswerAsMarkdown(input({ answer }));
  expect(value).toContain(`## Answer\n\n${answer}`);
  expect(value).not.toContain(`${answer}\n\n~~~`);
  expect(parsedHeadings(value)).toContain("Cited sources");
  expect(value).toContain("<script>untrusted-looking</script>");
});

test("supports every retrieval mode and truthful unknown metadata", () => {
  for (const mode of ["vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined"]) {
    expect(formatAnswerAsPlainText(input({ retrievalMode: mode }))).toContain(`Retrieval mode: ${mode}`);
  }
  expect(formatAnswerAsPlainText(input({ retrievalMode: "future-mode", filters: null }))).toContain("Retrieval mode: Unknown\nScope: Unknown");
});

test("keeps evidence status and limitations visible under all options", () => {
  const value = formatAnswerAsMarkdown(input({ insufficientEvidence: true, sources: [], citations: [] }), {
    includeResearchContext: false,
    includeCitedSourceReferences: false,
    includeAdditionalRetrievedSources: true,
  });
  expect(value).toContain("## Evidence status\n\nStatus: Insufficient evidence");
  expect(value).toContain("Source references intentionally excluded by export options.");
  expect(value).not.toContain("## Research context");
});

test("uses an unknown-citation section for retrieved sources when metadata is absent", () => {
  const value = formatAnswerAsMarkdown(input({ citations: undefined }), { includeAdditionalRetrievedSources: true });
  expect(value).toContain("## Retrieved sources (citation status unknown)");
  expect(value).not.toContain("## Cited sources");
});

test("plain text preserves Markdown, Unicode, and metadata boundaries", () => {
  const value = formatAnswerAsPlainText(input({ question: "Question\n## forged", answer: "## Answer\n\n日本語\n\n| x | y |" }));
  expect(value).toContain("ENGINEERING RESEARCH ANSWER");
  expect(value).toContain("## Answer\n\n日本語");
  expect(value).toContain("QUESTION\n\nQuestion\\n\\#\\# forged");
  expect(value).toContain("CITED SOURCES");
});

test("excludes private retrieval fields and expanded content", () => {
  const value = formatAnswerAsMarkdown(input({ sources: [{ ...sourceA, snippet: "secret snippet", score: 0.99 } as never] }));
  expect(value).not.toContain("secret snippet");
  expect(value).not.toContain("0.99");
  expect(value).not.toContain("conversation_id");
  expect(value).not.toContain("message_id");
});

test("does not mutate input arrays or produce time-dependent output", () => {
  const value = input();
  const before = JSON.stringify(value);
  const first = formatAnswerAsMarkdown(value, { includeAdditionalRetrievedSources: true });
  const second = formatAnswerAsMarkdown(value, { includeAdditionalRetrievedSources: true });
  expect(first).toBe(second);
  expect(JSON.stringify(value)).toBe(before);
});

test("generates deterministic local-date filenames and rejects invalid values", () => {
  const date = new Date(2026, 10, 27, 23, 59, 0);
  expect(generateExportFilename(date, "markdown")).toBe("eih-research-answer-2026-11-27.md");
  expect(generateExportFilename(date, "plain-text")).toBe("eih-research-answer-2026-11-27.txt");
  expect(() => generateExportFilename("invalid", "markdown")).toThrow("Invalid export date");
  expect(() => generateExportFilename(date, "pdf" as never)).toThrow("Unsupported export format");
});
