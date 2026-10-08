import re


def chunk_issue(text, source_path):
    lines = text.splitlines()

    title = ""
    issue_id = None

    # Find title
    for line in lines:
        stripped = line.strip()

        if stripped.startswith("#"):
            title = re.sub(r"^#+\s*", "", stripped)
            break

    # Try to extract an issue number from the path
    match = re.search(r"(?:issue[-_ ]?)?(\d+)", source_path, re.IGNORECASE)

    if match:
        issue_id = match.group(1)

    # Split on Markdown headings
    sections = []
    current = []

    for line in lines:
        if line.startswith("## ") and current:
            sections.append(current)
            current = [line]
        else:
            current.append(line)

    if current:
        sections.append(current)

    chunks = []

    for section in sections:
        body = "\n".join(section).strip()

        if not body:
            continue

        prefix_parts = []

        if title:
            prefix_parts.append(f"Title: {title}")

        if issue_id:
            prefix_parts.append(f"Issue: {issue_id}")

        prefix = "\n".join(prefix_parts)

        if prefix:
            body = prefix + "\n\n" + body

        chunks.append({
            "text": body,
            "start_line": None,
            "end_line": None,
            "symbol": None,
        })

    # Extremely small or heading-less file
    if not chunks:
        body = text.strip()

        if body:
            chunks.append({
                "text": body,
                "start_line": 1,
                "end_line": len(lines),
                "symbol": None,
            })

    return chunks