import type { ChatSource, RetrievalMode } from "./api";
import { formatSourceReference } from "./source-reference";

export type ExportFormat = "markdown" | "plain-text";

export type AnswerExportOptions = {
  includeResearchContext?: boolean;
  includeCitedSourceReferences?: boolean;
  includeAdditionalRetrievedSources?: boolean;
};

export type AnswerExportSource = Pick<ChatSource, "id" | "path" | "repo" | "type" | "symbol" | "heading" | "start_line" | "end_line" | "page_number"> & {
  citation_index?: unknown;
};

export type AnswerExportInput = {
  question?: unknown;
  answer: unknown;
  completionState: unknown;
  retrievalMode?: unknown;
  filters?: unknown;
  insufficientEvidence?: unknown;
  citations?: unknown;
  sources?: readonly AnswerExportSource[];
};

export type ExportEligibility =
  | { eligible: true }
  | { eligible: false; reason: "not-completed" | "empty-answer" | "invalid-input" };

export type QuestionAssociationMessage = {
  role: "user" | "assistant";
  content: unknown;
};

export type SourceClassification = {
  cited: AnswerExportSource[];
  additional: AnswerExportSource[];
  unavailableDeclaredIndices: number[];
  citationStatus: "known" | "unavailable" | "malformed";
};

export const DEFAULT_ANSWER_EXPORT_OPTIONS: Required<AnswerExportOptions> = {
  includeResearchContext: true,
  includeCitedSourceReferences: true,
  includeAdditionalRetrievedSources: false,
};

const retrievalModes = new Set<RetrievalMode>([
  "vector", "hybrid", "keyword", "keyword_or", "keyword_identifier", "keyword_combined",
]);
const filterKeys = new Set(["repo", "doc_type", "source_path"]);
const documentTypes = new Set(["doc", "code", "issue", "incident"]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function literal(value: unknown): string {
  if (typeof value !== "string") return "Unknown";
  return Array.from(value, (character) => {
    const codePoint = character.codePointAt(0) ?? 0;
    if (character === "\\") return "\\\\";
    if (character === "\n") return "\\n";
    if (character === "\r") return "\\r";
    if (character === "\t") return "\\t";
    if (character === "`") return "\\`";
    if (character === "[" || character === "]" || character === "<" || character === ">") return `\\${character}`;
    if (character === "#" && (value.startsWith("#") || value.includes("\n#"))) return "\\#";
    if (codePoint < 0x20 || (codePoint >= 0x7f && codePoint <= 0x9f) || codePoint === 0x2028 || codePoint === 0x2029) {
      return `\\u${codePoint.toString(16).padStart(4, "0")}`;
    }
    return character;
  }).join("");
}

function normalizedOptions(options?: AnswerExportOptions): Required<AnswerExportOptions> {
  return {
    includeResearchContext: options?.includeResearchContext ?? DEFAULT_ANSWER_EXPORT_OPTIONS.includeResearchContext,
    includeCitedSourceReferences: options?.includeCitedSourceReferences ?? DEFAULT_ANSWER_EXPORT_OPTIONS.includeCitedSourceReferences,
    includeAdditionalRetrievedSources: options?.includeAdditionalRetrievedSources ?? DEFAULT_ANSWER_EXPORT_OPTIONS.includeAdditionalRetrievedSources,
  };
}

export function validateExportEligibility(input: AnswerExportInput): ExportEligibility {
  if (!isRecord(input) || typeof input.answer !== "string") return { eligible: false, reason: "invalid-input" };
  if (input.completionState !== "completed") return { eligible: false, reason: "not-completed" };
  if (!input.answer.trim()) return { eligible: false, reason: "empty-answer" };
  return { eligible: true };
}

export function associateHistoricalQuestion(messages: readonly QuestionAssociationMessage[], assistantIndex: number): string | null {
  if (!Number.isInteger(assistantIndex) || assistantIndex < 0 || assistantIndex >= messages.length) return null;
  if (messages[assistantIndex]?.role !== "assistant") return null;
  const previous = messages[assistantIndex - 1];
  return previous?.role === "user" && isNonEmptyString(previous.content) ? previous.content : null;
}

function validSource(source: AnswerExportSource | unknown): source is AnswerExportSource {
  return isRecord(source) && isNonEmptyString(source.id) && isNonEmptyString(source.path);
}

function sourceNumber(source: AnswerExportSource, fallback: number): number {
  return isPositiveInteger(source.citation_index) ? source.citation_index : fallback;
}

function normalizedCitations(value: unknown): { indices: number[]; status: SourceClassification["citationStatus"] } {
  if (value === undefined) return { indices: [], status: "unavailable" };
  if (!Array.isArray(value)) return { indices: [], status: "malformed" };
  const indices: number[] = [];
  let malformed = false;
  for (const item of value) {
    if (!isPositiveInteger(item)) {
      malformed = true;
      continue;
    }
    if (!indices.includes(item)) indices.push(item);
  }
  return { indices, status: malformed ? "malformed" : "known" };
}

export function classifySources(input: Pick<AnswerExportInput, "citations" | "sources">): SourceClassification {
  const { indices, status } = normalizedCitations(input.citations);
  const sources = (input.sources ?? []).flatMap((source, index) => validSource(source) ? [{ source, number: sourceNumber(source, index + 1) }] : []);
  const citedNumbers = new Set(indices);
  const cited = status === "known" ? sources.filter(({ number }) => citedNumbers.has(number)).map(({ source }) => source) : [];
  const additional = sources.filter(({ number }) => !citedNumbers.has(number)).map(({ source }) => source);
  const unavailableDeclaredIndices = status === "known" ? indices.filter((number) => !sources.some((item) => item.number === number)) : [];
  return { cited, additional, unavailableDeclaredIndices, citationStatus: status };
}

function context(input: AnswerExportInput): { mode: string; scope: string } {
  const mode = typeof input.retrievalMode === "string" && retrievalModes.has(input.retrievalMode as RetrievalMode)
    ? input.retrievalMode
    : "Unknown";
  if (!isRecord(input.filters) || Object.keys(input.filters).some((key) => !filterKeys.has(key))) return { mode, scope: "Unknown" };
  const filters = input.filters as Record<string, unknown>;
  if (Object.keys(filters).some((key) => {
    const value = filters[key];
    return key === "doc_type" ? typeof value !== "string" || !documentTypes.has(value) : !isNonEmptyString(value);
  })) return { mode, scope: "Unknown" };
  const labels = [
    isNonEmptyString(filters.repo) ? `Repository: ${literal(filters.repo)}` : null,
    typeof filters.doc_type === "string" ? `Document type: ${literal(filters.doc_type)}` : null,
    isNonEmptyString(filters.source_path) ? `File path: ${literal(filters.source_path)}` : null,
  ].filter((item): item is string => item !== null);
  return { mode, scope: labels.length ? labels.join(" · ") : "All sources" };
}

function evidenceStatus(value: unknown): string {
  if (value === true) return "Insufficient evidence";
  if (value === false) return "Not flagged as insufficient";
  return "Unknown";
}

function limitations(input: AnswerExportInput, classification: SourceClassification, options: Required<AnswerExportOptions>): string[] {
  const result: string[] = [];
  if (!options.includeCitedSourceReferences) result.push("Source references intentionally excluded by export options.");
  else if (classification.cited.length === 0 && classification.citationStatus === "known") result.push("No valid source references available.");
  if (classification.citationStatus === "unavailable") result.push("Declared citation metadata unavailable.");
  if (classification.citationStatus === "malformed") result.push("Declared citation metadata is malformed.");
  if (classification.unavailableDeclaredIndices.length > 0) result.push(`Declared citation indices without mapped sources: ${classification.unavailableDeclaredIndices.join(", ")}.`);
  if (options.includeCitedSourceReferences && classification.cited.length === 0 && (input.sources ?? []).length === 0) result.push("No valid source references available.");
  return [...new Set(result)];
}

function sourceBlock(source: AnswerExportSource, fallback: number, indent: string): string {
  return formatSourceReference(source as ChatSource, sourceNumber(source, fallback)).split("\n").map((line) => `${indent}${line}`).join("\n");
}

function sourceSections(input: AnswerExportInput, classification: SourceClassification, options: Required<AnswerExportOptions>, markdown: boolean): string[] {
  if (!options.includeCitedSourceReferences) return [];
  const indent = markdown ? "    " : "";
  const sections: string[] = [];
  if (classification.citationStatus === "unavailable" || classification.citationStatus === "malformed") {
    if (options.includeAdditionalRetrievedSources && classification.additional.length > 0) {
      sections.push(`${markdown ? "## Retrieved sources (citation status unknown)" : "RETRIEVED SOURCES (CITATION STATUS UNKNOWN)"}\n\n${classification.additional.map((source, index) => sourceBlock(source, index + 1, indent)).join("\n\n")}`);
    }
    return sections;
  }
  sections.push(`${markdown ? "## Cited sources" : "CITED SOURCES"}\n\n${classification.cited.length > 0 ? classification.cited.map((source, index) => sourceBlock(source, sourceNumber(source, index + 1), indent)).join("\n\n") : "No cited source references available."}`);
  if (options.includeAdditionalRetrievedSources && classification.additional.length > 0) {
    sections.push(`${markdown ? "## Additional retrieved sources" : "ADDITIONAL RETRIEVED SOURCES"}\n\n${classification.additional.map((source, index) => sourceBlock(source, sourceNumber(source, index + 1), indent)).join("\n\n")}`);
  }
  return sections;
}

function prepare(input: AnswerExportInput, options?: AnswerExportOptions) {
  const eligibility = validateExportEligibility(input);
  if (!eligibility.eligible) throw new Error(`Answer is not eligible for export: ${eligibility.reason}.`);
  const resolvedOptions = normalizedOptions(options);
  const classification = classifySources(input);
  return { answer: input.answer as string, question: isNonEmptyString(input.question) ? literal(input.question) : "Original question unavailable", context: context(input), status: evidenceStatus(input.insufficientEvidence), limitations: limitations(input, classification, resolvedOptions), classification, options: resolvedOptions };
}

export function formatAnswerAsMarkdown(input: AnswerExportInput, options?: AnswerExportOptions, inertAnswer = false): string {
  const prepared = prepare(input, options);
  const answer = inertAnswer
    ? prepared.answer.split(/\r\n?|\n/).map(line => `    ${line}`).join("\n")
    : prepared.answer;
  const sections = [
    "# Engineering Research Answer",
    `## Question\n\n${prepared.question}`,
    prepared.options.includeResearchContext ? `## Research context\n\nRetrieval mode: ${prepared.context.mode}\nScope: ${prepared.context.scope}` : null,
    `## Evidence status\n\nStatus: ${prepared.status}${prepared.limitations.length ? `\n\nLimitations:\n${prepared.limitations.map((item) => `- ${item}`).join("\n")}` : ""}`,
    ...sourceSections(input, prepared.classification, prepared.options, true),
    `## Answer\n\n${answer}`,
  ].filter((section): section is string => section !== null);
  return `${sections.join("\n\n")}\n`;
}

export function formatAnswerAsPlainText(input: AnswerExportInput, options?: AnswerExportOptions): string {
  const prepared = prepare(input, options);
  const sections = [
    "ENGINEERING RESEARCH ANSWER",
    `QUESTION\n\n${prepared.question}`,
    prepared.options.includeResearchContext ? `RESEARCH CONTEXT\n\nRetrieval mode: ${prepared.context.mode}\nScope: ${prepared.context.scope}` : null,
    `EVIDENCE STATUS\n\nStatus: ${prepared.status}${prepared.limitations.length ? `\n\nLimitations:\n${prepared.limitations.map((item) => `- ${item}`).join("\n")}` : ""}`,
    `ANSWER\n\n${prepared.answer}`,
    ...sourceSections(input, prepared.classification, prepared.options, false),
  ].filter((section): section is string => section !== null);
  return `${sections.join("\n\n")}\n`;
}

export function generateExportFilename(date: Date | string, format: ExportFormat): string {
  if (format !== "markdown" && format !== "plain-text") throw new Error("Unsupported export format.");
  const value = date instanceof Date ? date : new Date(date);
  if (Number.isNaN(value.getTime())) throw new Error("Invalid export date.");
  const year = value.getFullYear().toString().padStart(4, "0");
  const month = (value.getMonth() + 1).toString().padStart(2, "0");
  const day = value.getDate().toString().padStart(2, "0");
  return `eih-research-answer-${year}-${month}-${day}.${format === "markdown" ? "md" : "txt"}`;
}
