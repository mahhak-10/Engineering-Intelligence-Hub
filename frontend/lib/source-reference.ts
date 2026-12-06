import type { ChatSource } from "./api";

const sourceTypeLabels: Record<NonNullable<ChatSource["type"]>, string> = {
  code: "Source code",
  doc: "Documentation",
  issue: "Issue",
  incident: "Incident",
};

function escapeReferenceValue(value: string): string {
  return Array.from(value, (character) => {
    const codePoint = character.codePointAt(0) ?? 0;
    if (character === "\\") return "\\\\";
    if (character === "\n") return "\\n";
    if (character === "\r") return "\\r";
    if (character === "\t") return "\\t";
    if (codePoint < 0x20 || (codePoint >= 0x7f && codePoint <= 0x9f) || codePoint === 0x2028 || codePoint === 0x2029) return `\\u${codePoint.toString(16).padStart(4, "0")}`;
    return character;
  }).join("");
}

function positiveInteger(value: number | null | undefined): value is number {
  return value !== null && value !== undefined && Number.isSafeInteger(value) && value > 0;
}

export function sourceLocation(source: ChatSource): string | null {
  if (positiveInteger(source.page_number)) return `Page ${source.page_number}`;
  const start = positiveInteger(source.start_line) ? source.start_line : null;
  const end = positiveInteger(source.end_line) ? source.end_line : null;
  if (start !== null && end !== null) return start <= end ? `Lines ${start}–${end}` : null;
  if (start !== null) return `Line ${start}`;
  if (end !== null) return `Line ${end}`;
  return null;
}

export function sourceTypeLabel(type: ChatSource["type"]): string | null {
  return type && sourceTypeLabels[type] ? sourceTypeLabels[type] : null;
}

export function formatSourceReference(source: ChatSource, sourceNumber: number): string {
  const lines = [`Source [${sourceNumber}]`];
  if (typeof source.repo === "string" && source.repo.trim()) lines.push(`Repository: ${escapeReferenceValue(source.repo)}`);
  const typeLabel = sourceTypeLabel(source.type);
  if (typeLabel) lines.push(`Document type: ${typeLabel}`);
  lines.push(`Indexed path: ${escapeReferenceValue(source.path)}`);
  if (typeof source.symbol === "string" && source.symbol.trim()) lines.push(`Symbol: ${escapeReferenceValue(source.symbol)}`);
  if (typeof source.heading === "string" && source.heading.trim()) lines.push(`Heading: ${escapeReferenceValue(source.heading)}`);
  const location = sourceLocation(source);
  if (location) {
    if (location.startsWith("Page ")) lines.push(location.replace("Page ", "Page: "));
    else if (location.startsWith("Lines ")) lines.push(location.replace("Lines ", "Indexed lines: "));
    else lines.push(location.replace("Line ", "Indexed line: "));
  }
  return lines.join("\n");
}
