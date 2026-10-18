import re

from .config import MAX_TOKENS, MIN_SECTION_TOKENS, OVERLAP_TOKENS
from .token_utils import count_tokens, truncate_tokens


def heading_level(line: str, extension: str):
    line = line.rstrip()

    if extension == ".md":
        match = re.match(r"^(#{1,6})\s+(.+)$", line)
        if match:
            return len(match.group(1)), match.group(2).strip()

    return None


def split_markdown(text: str):
    lines = text.splitlines()
    sections = []
    current_heading = []
    current_body = []

    for line in lines:
        result = heading_level(line, ".md")

        if result:
            if current_body:
                sections.append((
                    current_heading.copy(),
                    "\n".join(current_body).strip()
                ))

            level, title = result
            current_heading = current_heading[:level - 1]
            current_heading.append(title)
            current_body = []
        else:
            current_body.append(line)

    if current_body:
        sections.append((
            current_heading.copy(),
            "\n".join(current_body).strip()
        ))

    return sections


def split_rst(text: str):
    lines = text.splitlines()

    sections = []
    headings = []

    i = 0
    current_heading = []
    current_body = []

    while i < len(lines):
        line = lines[i]

        if (
            i + 1 < len(lines)
            and line.strip()
            and re.match(r"^[=\-~^\"']+$", lines[i + 1].strip())
            and len(lines[i + 1].strip()) >= len(line.strip())
        ):
            if current_body:
                sections.append((
                    current_heading.copy(),
                    "\n".join(current_body).strip()
                ))

            title = line.strip()
            underline = lines[i + 1].strip()

            if underline[0] == "=":
                level = 1
            elif underline[0] == "-":
                level = 2
            else:
                level = 3

            current_heading = current_heading[:level - 1]
            current_heading.append(title)

            current_body = []
            i += 2
            continue

        current_body.append(line)
        i += 1

    if current_body:
        sections.append((
            current_heading.copy(),
            "\n".join(current_body).strip()
        ))

    return sections


def split_large_section(text: str):
    paragraphs = re.split(r"\n\s*\n", text)
    chunks = []
    current = ""

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue

        candidate = f"{current}\n\n{paragraph}".strip()

        if count_tokens(candidate) <= MAX_TOKENS:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        if count_tokens(paragraph) <= MAX_TOKENS:
            current = paragraph
        else:
            # Split oversized paragraphs into bounded token windows.
            words = paragraph.split()
            piece = ""

            for word in words:
                candidate = f"{piece} {word}".strip()

                if count_tokens(candidate) <= MAX_TOKENS:
                    piece = candidate
                else:
                    if piece:
                        chunks.append(piece)
                    piece = word

            if piece:
                current = piece

    if current:
        chunks.append(current)

    return chunks


def chunk_document(text: str, extension: str):
    if extension == ".md":
        sections = split_markdown(text)
    else:
        sections = split_rst(text)

    chunks = []

    for heading_path, body in sections:
        if not body:
            continue

        heading = " > ".join(heading_path)

        if heading:
            prefix = f"Heading: {heading}\n\n"
        else:
            prefix = ""

        full_text = prefix + body

        if count_tokens(full_text) <= MAX_TOKENS:
            chunks.append({
                "heading_path": heading,
                "text": full_text
            })
            continue

        for piece in split_large_section(body):
            chunk_text = prefix + piece

            if count_tokens(chunk_text) > MAX_TOKENS:
                chunk_text = truncate_tokens(chunk_text, MAX_TOKENS)

            chunks.append({
                "heading_path": heading,
                "text": chunk_text
            })

    return chunks