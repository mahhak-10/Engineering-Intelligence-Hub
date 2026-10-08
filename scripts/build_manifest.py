import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE_BASE = ROOT / "knowledge_base"
OUTPUT = KNOWLEDGE_BASE / "manifest.json"

documents = []

# Curated repository documents
repo_folders = {
    "requests_corpus": "requests",
    "axios_corpus": "axios",
}

for folder_name, repo_name in repo_folders.items():
    folder = KNOWLEDGE_BASE / folder_name

    for path in folder.rglob("*"):
        if not path.is_file():
            continue

        relative_path = path.relative_to(ROOT).as_posix()

        if path.suffix.lower() in {".py", ".js", ".ts"}:
            doc_type = "code"
        else:
            doc_type = "doc"

        documents.append({
            "path": relative_path,
            "repo": repo_name,
            "type": doc_type
        })


# GitHub issues
issues_root = KNOWLEDGE_BASE / "issues"

for repo_folder in issues_root.iterdir():
    if not repo_folder.is_dir():
        continue

    repo_name = repo_folder.name

    for path in repo_folder.rglob("*"):
        if not path.is_file():
            continue

        documents.append({
            "path": path.relative_to(ROOT).as_posix(),
            "repo": repo_name,
            "type": "issue"
        })


# Synthetic incidents
incidents_root = KNOWLEDGE_BASE / "incidents"

for path in incidents_root.rglob("*"):
    if not path.is_file():
        continue

    documents.append({
        "path": path.relative_to(ROOT).as_posix(),
        "repo": "internal",
        "type": "incident"
    })


documents.sort(key=lambda x: x["path"])

manifest = {
    "documents": documents
}

with open(OUTPUT, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)

print(f"Manifest created: {OUTPUT}")
print(f"Total documents: {len(documents)}")