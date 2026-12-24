#!/usr/bin/env python3
"""Create minimal Readme.org files for text repositories that lack one.

The generated table of contents links to the first page marker in each text
file. Existing Readme.org files are left untouched.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path


TITLE_RE = re.compile(r"^#\+TITLE:\s*(.*?)\s*$", re.IGNORECASE | re.MULTILINE)
EDITION_RE = re.compile(
    r"^#\+PROPERTY:\s*BASEEDITION\s+(\S+)", re.IGNORECASE | re.MULTILINE
)
PAGE_RE = re.compile(r"<pb:[^>]*?_(\d{3}-\d+[ab])>")


def metadata(text_file: Path) -> tuple[str, str, str]:
    """Return title, edition and first page anchor from a source text."""
    text = text_file.read_text(encoding="utf-8", errors="replace")
    title_match = TITLE_RE.search(text)
    edition_match = EDITION_RE.search(text)
    page_match = PAGE_RE.search(text)
    title = title_match.group(1) if title_match else text_file.stem
    edition = edition_match.group(1) if edition_match else ""
    anchor = page_match.group(1) if page_match else ""
    return title, edition, anchor


def build_readme(repo: Path) -> str | None:
    files = sorted(repo.glob(f"{repo.name}_*.txt"))
    if not files:
        return None

    title, edition, _ = metadata(files[0])
    heading = f"{title} / {edition}" if edition else title
    lines = [f"#+TITLE: {heading}", "目次"]
    for text_file in files:
        file_title, _, anchor = metadata(text_file)
        label = file_title
        if text_file.stem != f"{repo.name}_000":
            label = f"{file_title} {text_file.stem[-3:]}"
        if anchor:
            target = f"{text_file.name}::{anchor}"
        else:
            # Org file links without an anchor still open the text file.
            target = text_file.name
        lines.append(f" - [[file:{target}][{label}]]")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="directory containing collection directories")
    parser.add_argument("--only", help="generate for one work ID, e.g. KR1f0014")
    parser.add_argument("--dry-run", action="store_true", help="list files without writing them")
    args = parser.parse_args()

    if not args.root.is_dir():
        parser.error(f"root is not a directory: {args.root}")

    repos = sorted(args.root.glob("*/*"))
    if args.only:
        repos = [repo for repo in repos if repo.name == args.only]

    created = 0
    for repo in repos:
        if not repo.is_dir() or (repo / "Readme.org").exists():
            continue
        content = build_readme(repo)
        if content is None:
            continue
        destination = repo / "Readme.org"
        if args.dry_run:
            print(destination)
        else:
            destination.write_text(content, encoding="utf-8")
            print(f"created {destination}")
        created += 1

    print(f"{created} Readme.org file(s) {'would be created' if args.dry_run else 'created'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
