"""Text and matching conventions shared by MdWeb and the MCP server."""

import re

PB_RE = re.compile(r"<pb:([^_]+)_([^_]+)_([^-]+)-([^>]+)>")
GAIJI_RE = re.compile(r"(&[^;]+;)")
DROP_RE = re.compile(r"[\x00-\x7F\s\u3000-\u303F\uFF00-\uFFEF]")
LOOKAHEAD_CHARS = 32


def normalize(text):
    return DROP_RE.sub("", GAIJI_RE.sub("⬤", text))


def source_lines(lines):
    """Yield the source and index coordinates together with the transcription."""
    page = "0000"
    line_number = 0
    for physical_line, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        marker = PB_RE.search(line)
        if marker:
            page = marker.group(4)
            line = PB_RE.sub("", line)
        line = line.replace("¶", "").strip()
        if not line or line.startswith(("#", ":")):
            continue
        line_number += 1
        yield physical_line, page, line_number, line


def match_clause(query):
    # A match belongs to the line on which it starts, even if it crosses a break.
    if len(query) >= 3:
        phrase = '"' + query.replace('"', '""') + '"'
        return (
            "search_idx MATCH ? AND instr(content, ?) BETWEEN 1 AND line_len",
            (phrase, query),
        )
    return (
        "content LIKE ? AND instr(content, ?) BETWEEN 1 AND line_len",
        ("%" + query + "%", query),
    )
