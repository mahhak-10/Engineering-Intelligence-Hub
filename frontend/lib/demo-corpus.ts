import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const approvedSources = [
  "demo/retries.md",
  "demo/maintenance.md",
  "demo/retention.md",
] as const;

export function loadDemoDocuments() {
  const [header, ...rows] = readFileSync(
    resolve(process.cwd(), "../deploy/demo/passages.csv"), "utf8",
  ).trimEnd().split(/\r?\n/);

  // The approved fixture uses one unquoted passage per row. Reject format and membership changes.
  if (header !== "source,text" || rows.length !== approvedSources.length) {
    throw new Error("Unexpected Beacon corpus format or size.");
  }
  return rows.map((row, index) => {
    const [path, text, extra] = row.split(",");
    if (path !== approvedSources[index] || !text?.trim() || text.includes('"') || extra !== undefined) {
      throw new Error("Unexpected Beacon passage.");
    }
    const filename = path.slice("demo/".length);
    return { path, filename, id: filename.slice(0, -".md".length), text };
  });
}
