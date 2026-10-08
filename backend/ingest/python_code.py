import ast
from .token_utils import count_tokens


MAX_CODE_TOKENS = 900


def make_piece(lines, start, end, symbol):
    text = "\n".join(lines[start:end]).strip()

    if not text:
        return None

    return {
        "text": text,
        "start_line": start + 1,
        "end_line": end,
        "symbol": symbol,
    }


def split_large_block(lines, start, end, symbol, context=""):
    """
    Split a large code block into smaller line-based pieces.

    We prefer splitting at blank lines. If no suitable boundary exists,
    we fall back to approximately 60-line windows.
    """

    full_text = "\n".join(lines[start:end]).strip()

    if count_tokens(full_text) <= MAX_CODE_TOKENS:
        return [{
            "text": full_text,
            "start_line": start + 1,
            "end_line": end,
            "symbol": symbol,
        }]

    pieces = []
    current_start = start

    # Prefer blank-line boundaries
    boundaries = []

    for i in range(start + 1, end):
        if not lines[i].strip():
            boundaries.append(i + 1)

    if not boundaries:
        boundaries = list(range(start + 60, end, 60))

    previous = current_start

    for boundary in boundaries:
        candidate = "\n".join(
            lines[current_start:boundary]
        ).strip()

        if not candidate:
            continue

        candidate_with_context = (
            context + "\n\n" + candidate
            if context
            else candidate
        )

        if count_tokens(candidate_with_context) > MAX_CODE_TOKENS:
            if current_start < boundary - 1:
                piece = make_piece(
                    lines,
                    current_start,
                    boundary - 1,
                    symbol,
                )

                if piece:
                    if context:
                        piece["text"] = (
                            context
                            + "\n\n"
                            + piece["text"]
                        )

                    pieces.append(piece)

                current_start = boundary - 1

    # Remaining content
    if current_start < end:
        piece = make_piece(
            lines,
            current_start,
            end,
            symbol,
        )

        if piece:
            if context:
                piece["text"] = (
                    context
                    + "\n\n"
                    + piece["text"]
                )

            pieces.append(piece)

    # Safety fallback
    if not pieces:
        for chunk_start in range(start, end, 60):
            chunk_end = min(chunk_start + 60, end)

            piece = make_piece(
                lines,
                chunk_start,
                chunk_end,
                symbol,
            )

            if piece:
                if context:
                    piece["text"] = (
                        context
                        + "\n\n"
                        + piece["text"]
                    )

                pieces.append(piece)

    return pieces


def chunk_python(text):
    lines = text.splitlines()

    if not text.strip():
        return []

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return split_large_block(
            lines,
            0,
            len(lines),
            None,
        )

    chunks = []

    definitions = [
        node
        for node in tree.body
        if isinstance(
            node,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
            ),
        )
    ]

    # No functions/classes
    if not definitions:
        return split_large_block(
            lines,
            0,
            len(lines),
            None,
        )

    # Module-level imports/constants
    first_line = definitions[0].lineno - 1

    if first_line > 0:
        pieces = split_large_block(
            lines,
            0,
            first_line,
            None,
        )
        chunks.extend(pieces)

    for node in definitions:

        # -----------------------------------------------------
        # Function
        # -----------------------------------------------------

        if isinstance(
            node,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
            ),
        ):
            start = node.lineno - 1
            end = getattr(
                node,
                "end_lineno",
                node.lineno,
            )

            chunks.extend(
                split_large_block(
                    lines,
                    start,
                    end,
                    node.name,
                )
            )

        # -----------------------------------------------------
        # Class
        # -----------------------------------------------------

        elif isinstance(node, ast.ClassDef):

            class_start = node.lineno - 1
            class_end = getattr(
                node,
                "end_lineno",
                node.lineno,
            )

            class_context = (
                f"class {node.name}"
            )

            methods = [
                child
                for child in node.body
                if isinstance(
                    child,
                    (
                        ast.FunctionDef,
                        ast.AsyncFunctionDef,
                    ),
                )
            ]

            # Small class with no methods
            if not methods:
                chunks.extend(
                    split_large_block(
                        lines,
                        class_start,
                        class_end,
                        node.name,
                        class_context,
                    )
                )
                continue

            # Class header/docstring
            first_method_line = methods[0].lineno - 1

            if first_method_line > class_start:
                header = "\n".join(
                    lines[class_start:first_method_line]
                ).strip()

                if header:
                    chunks.append({
                        "text": header,
                        "start_line": class_start + 1,
                        "end_line": first_method_line,
                        "symbol": node.name,
                    })

            # Each method
            for method in methods:

                method_start = method.lineno - 1
                method_end = getattr(
                    method,
                    "end_lineno",
                    method.lineno,
                )

                signature_line = lines[
                    method_start
                ].strip()

                context = (
                    f"class {node.name}\n"
                    f"{signature_line}"
                )

                chunks.extend(
                    split_large_block(
                        lines,
                        method_start,
                        method_end,
                        f"{node.name}.{method.name}",
                        context,
                    )
                )

    return chunks