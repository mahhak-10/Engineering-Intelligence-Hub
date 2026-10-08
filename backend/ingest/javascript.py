import re
from .token_utils import count_tokens


MAX_CODE_TOKENS = 900


def make_chunk(lines, start, end, symbol, context=None):
    body = "\n".join(lines[start:end]).strip()

    if not body:
        return None

    if context:
        text = context + "\n\n" + body
    else:
        text = body

    return {
        "text": text,
        "start_line": start + 1,
        "end_line": end,
        "symbol": symbol,
    }


def split_large_block(lines, start, end, symbol, context=None):
    """
    Split a large JavaScript block into smaller chunks.
    """

    full = make_chunk(
        lines,
        start,
        end,
        symbol,
        context,
    )

    if not full:
        return []

    if count_tokens(full["text"]) <= MAX_CODE_TOKENS:
        return [full]

    chunks = []

    # Prefer blank lines as boundaries.
    boundaries = [
        i + 1
        for i in range(start + 1, end)
        if not lines[i].strip()
    ]

    # Fallback to line windows.
    if not boundaries:
        boundaries = list(
            range(start + 50, end, 50)
        )

    current = start

    for boundary in boundaries:

        candidate = make_chunk(
            lines,
            current,
            boundary,
            symbol,
            context,
        )

        if not candidate:
            continue

        if count_tokens(candidate["text"]) > MAX_CODE_TOKENS:

            # Save everything before this boundary.
            if boundary - 1 > current:

                piece = make_chunk(
                    lines,
                    current,
                    boundary - 1,
                    symbol,
                    context,
                )

                if piece:
                    chunks.append(piece)

                current = boundary - 1

    # Remaining content.
    if current < end:

        piece = make_chunk(
            lines,
            current,
            end,
            symbol,
            context,
        )

        if piece:
            chunks.append(piece)

    return chunks


def find_class_methods(lines, class_start, class_end):
    """
    Find class methods using brace depth.

    This is intentionally lightweight rather than a full JavaScript parser.
    """

    methods = []

    depth = 0
    current_method = None

    method_pattern = re.compile(
        r"^\s*(?:async\s+)?"
        r"(?:static\s+)?"
        r"(?:get\s+|set\s+)?"
        r"([A-Za-z_$][\w$]*)\s*\("
    )

    for i in range(class_start, class_end):

        line = lines[i]

        # Detect method at class-level depth.
        if depth == 1:

            match = method_pattern.match(line)

            if match:
                if current_method is not None:
                    current_method["end"] = i

                current_method = {
                    "start": i,
                    "name": match.group(1),
                }

        # Update brace depth.
        depth += line.count("{")
        depth -= line.count("}")

        # Method closed.
        if current_method is not None and depth == 1:
            current_method["end"] = i + 1
            methods.append(current_method)
            current_method = None

    if current_method is not None:
        current_method["end"] = class_end
        methods.append(current_method)

    return methods


def chunk_javascript(text, source_path=None):
    lines = text.splitlines()

    if not text.strip():
        return []

    # ---------------------------------------------------------
    # Find top-level functions/classes
    # ---------------------------------------------------------

    declaration_pattern = re.compile(
        r"^\s*(?:export\s+default\s+|export\s+)?"
        r"(?:async\s+)?"
        r"(function|class)\s+"
        r"([A-Za-z_$][\w$]*)"
    )

    declarations = []

    for i, line in enumerate(lines):

        match = declaration_pattern.match(line)

        if match:
            declarations.append({
                "start": i,
                "type": match.group(1),
                "name": match.group(2),
            })

    # ---------------------------------------------------------
    # No detected declarations
    # ---------------------------------------------------------

    if not declarations:
        return split_large_block(
            lines,
            0,
            len(lines),
            None,
        )

    chunks = []

    # ---------------------------------------------------------
    # Prefix before first declaration
    # ---------------------------------------------------------

    first_start = declarations[0]["start"]

    if first_start > 0:

        chunks.extend(
            split_large_block(
                lines,
                0,
                first_start,
                None,
            )
        )

    # ---------------------------------------------------------
    # Process each declaration
    # ---------------------------------------------------------

    for index, declaration in enumerate(declarations):

        start = declaration["start"]

        end = (
            declarations[index + 1]["start"]
            if index + 1 < len(declarations)
            else len(lines)
        )

        name = declaration["name"]
        kind = declaration["type"]

        # -----------------------------------------------------
        # Class
        # -----------------------------------------------------

        if kind == "class":

            class_context = (
                f"JavaScript class: {name}"
            )

            methods = find_class_methods(
                lines,
                start,
                end,
            )

            # If methods weren't detected,
            # fall back to normal splitting.
            if not methods:

                chunks.extend(
                    split_large_block(
                        lines,
                        start,
                        end,
                        name,
                        class_context,
                    )
                )

                continue

            # -------------------------------------------------
            # Class header
            # -------------------------------------------------

            first_method = methods[0]["start"]

            header = make_chunk(
                lines,
                start,
                first_method,
                name,
            )

            if header:
                chunks.append(header)

            # -------------------------------------------------
            # Individual methods
            # -------------------------------------------------

            for method in methods:

                method_start = method["start"]
                method_end = method["end"]

                signature = lines[
                    method_start
                ].strip()

                context = (
                    f"JavaScript class: {name}\n"
                    f"{signature}"
                )

                chunks.extend(
                    split_large_block(
                        lines,
                        method_start,
                        method_end,
                        f"{name}.{method['name']}",
                        context,
                    )
                )

        # -----------------------------------------------------
        # Function
        # -----------------------------------------------------

        else:

            signature = lines[start].strip()

            context = (
                f"JavaScript function: {name}\n"
                f"{signature}"
            )

            chunks.extend(
                split_large_block(
                    lines,
                    start,
                    end,
                    name,
                    context,
                )
            )

    return chunks