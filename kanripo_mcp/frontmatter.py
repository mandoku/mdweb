"""Import the BKK catalog fields used by MCP snapshots."""

import csv
import json
import logging
import re
import unicodedata

LOG = logging.getLogger(__name__)
COLUMNS = {"id", "title", "titlePinyin", "titleEnglish", "notBefore", "notAfter", "dzt_date"}
MIN_YEAR = -(2 ** 63)
MAX_YEAR = 2 ** 63 - 1
FIELDS = "title_pinyin, title_english, not_before, not_after, dzt_years"


def title_search_key(value):
    decomposed = unicodedata.normalize("NFD", value.casefold().strip())
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def year(value):
    if not re.fullmatch(r"[+-]?[0-9]+", value):
        raise ValueError(f"invalid year {value!r}")
    result = int(value)
    if not MIN_YEAR <= result <= MAX_YEAR:
        raise ValueError(f"year out of range: {value!r}")
    return result


def read_frontmatter(path, work_ids):
    allowed = work_ids | {work_id[:4] for work_id in work_ids}
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        try:
            missing = COLUMNS - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"missing columns: {', '.join(sorted(missing))}")
            for row in reader:
                if None in row or None in row.values():
                    raise ValueError("incorrect number of columns")
                text_id = row["id"].strip()
                if text_id not in allowed:
                    continue
                if text_id in rows:
                    raise ValueError(f"duplicate ID {text_id}")
                title, pinyin, english = (row[key].strip() for key in ("title", "titlePinyin", "titleEnglish"))
                start, end = (
                    year(row[key].strip()) if row[key].strip() else None
                    for key in ("notBefore", "notAfter")
                )
                if start is not None and end is not None and start > end:
                    raise ValueError(f"reversed catalog dates for {text_id}")
                dzt = row["dzt_date"].strip()
                dzt_years = [year(value.strip()) for value in dzt.split(";")] if dzt else []
                rows[text_id] = (
                    text_id, title or None, pinyin or None, english or None,
                    title_search_key(pinyin), title_search_key(english),
                    start, end, json.dumps(dzt_years) if dzt_years else None,
                )
        except (csv.Error, ValueError) as exc:
            raise ValueError(f"{path}:{reader.line_num or 1}: {exc}") from exc
    return rows


def load_frontmatter(db, path, work_ids):
    rows = read_frontmatter(path, work_ids) if path is not None else {}
    db.execute("DROP TABLE IF EXISTS frontmatter")
    if path is None:
        return
    db.execute(
        "CREATE TABLE frontmatter (txtid TEXT PRIMARY KEY, catalog_title TEXT,"
        " title_pinyin TEXT, title_english TEXT, pinyin_search TEXT, english_search TEXT,"
        " not_before INTEGER, not_after INTEGER, dzt_years TEXT) WITHOUT ROWID"
    )
    db.executemany("INSERT INTO frontmatter VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows.values())
    LOG.info("Imported frontmatter for %s/%s exported works", len(work_ids & rows.keys()), len(work_ids))
