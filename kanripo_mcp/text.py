"""Classify transcribed and normalized text for MCP excerpts."""

import re

from kanripo_search import GAIJI_RE, LOOKAHEAD_CHARS, normalize, source_lines, with_lookahead

PARENTHESES_OR_GAIJI = re.compile(rf"{GAIJI_RE.pattern}|[()（）]")
TEXT_KINDS = ("base_text", "commentary")


def classified_lines(source):
    """Yield source lines with ordered (kind, text) spans, retaining delimiters."""
    depth = 0
    for physical, page, number, text in source_lines(source):
        spans = []
        start = 0
        for token in PARENTHESES_OR_GAIJI.finditer(text):
            if token.group() in ("(", "（"):
                if depth == 0 and token.start() > start:
                    spans.append(("base_text", text[start:token.start()]))
                    start = token.start()
                depth += 1
            elif token.group() in (")", "）") and depth:
                depth -= 1
                if depth == 0:
                    spans.append(("commentary", text[start:token.end()]))
                    start = token.end()
        if start < len(text):
            spans.append((TEXT_KINDS[bool(depth)], text[start:]))
        yield physical, page, number, text, spans


def indexed_masks(source, file_id):
    """Yield aligned masks (0 for base text, 1 for commentary) for mixed or commentary rows."""
    lines = []
    for _, page, number, _, spans in classified_lines(source):
        mask = "".join(
            ("1" if kind == "commentary" else "0") * len(normalize(part))
            for kind, part in spans
        )
        if mask:
            lines.append((mask, f"{file_id}:{page}:{number:04d}"))
    for mask, location, _ in with_lookahead(lines, LOOKAHEAD_CHARS):
        if "1" in mask:
            yield location, mask


def snippet_segments(snippet, mask):
    """Return labeled runs for an indexed snippet and its corresponding mask."""
    if not mask:
        return [{"kind": "base_text", "text": snippet}]
    return [
        {"kind": TEXT_KINDS[int(mask[run.start()])], "text": snippet[run.start():run.end()]}
        for run in re.finditer(r"0+|1+", mask)
    ]
