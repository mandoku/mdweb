"""Read-only queries and passage retrieval for a single corpus snapshot."""

import hashlib
import json
import logging
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from kanripo_search import LOOKAHEAD_CHARS, match_clause, normalize

from .frontmatter import FIELDS, MAX_YEAR, MIN_YEAR, title_search_key
from .text import classified_lines, indexed_masks, snippet_segments

LOG = logging.getLogger(__name__)
WORK_ID = re.compile(r"KR[1-6][a-z][0-9]{4}")
JUAN = re.compile(r"[a-zA-Z0-9]+(?:\.[a-zA-Z0-9]+)*")
READER = "https://www.kanripo.org"
WORK_CONDITION = "txtid GLOB 'KR[1-6][a-z][0-9][0-9][0-9][0-9]'"
AUTHOR = "CASE WHEN json_valid(raw_json) THEN json_extract(raw_json, '$.AUTHOR') END"


def result_fields(row):
    result = dict(row)
    for key in FIELDS.split(", "):
        value = result.pop(key, None)
        if value is not None:
            result[key] = json.loads(value) if key == "dzt_years" else value
    return result


class CorpusError(ValueError):
    pass


class Corpus:
    def __init__(self, root, timeout=3.0):
        self.root = Path(root).resolve(strict=True)
        self.text_root = (self.root / "texts").resolve(strict=True)
        self.version = self.root.name
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", self.version):
            raise CorpusError("The snapshot directory needs a versioned name.")
        wal = self.root / "index.sqlite-wal"
        if wal.exists() and wal.stat().st_size:
            raise CorpusError("The snapshot has uncheckpointed data. Rebuild it before serving.")
        self.db_uri = (self.root / "index.sqlite").as_uri() + "?mode=ro&immutable=1"
        self.timeout = timeout
        with self.connection("startup") as db:
            columns = {r["name"] for r in db.execute("PRAGMA table_info(search_idx)")}
            if "line_len" not in columns:
                raise CorpusError("The snapshot lacks line_len. Rebuild it with the current indexer.")
            if not db.execute("SELECT 1 FROM search_idx LIMIT 1").fetchone():
                raise CorpusError("The snapshot has an empty search index.")
            if not db.execute(f"SELECT 1 FROM metadata WHERE {WORK_CONDITION} LIMIT 1").fetchone():
                raise CorpusError("The snapshot lacks work metadata.")
            self.has_snippet_masks = db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'snippet_masks'"
            ).fetchone() is not None
            self.has_frontmatter = db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'frontmatter'"
            ).fetchone() is not None
        self.frontmatter_join = " LEFT JOIN frontmatter USING (txtid)" if self.has_frontmatter else ""
        self.work_title = "COALESCE(catalog_title, title)" if self.has_frontmatter else "title"
        self.frontmatter_fields = f", {FIELDS}" if self.has_frontmatter else ""

    @contextmanager
    def connection(self, operation, deadline=None):
        started = time.monotonic()
        deadline = started + self.timeout if deadline is None else deadline
        db = sqlite3.connect(self.db_uri, uri=True)
        db.row_factory = sqlite3.Row
        db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        status = "ok"
        try:
            yield db
        except CorpusError:
            status = "invalid"
            raise
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                status = "timeout"
                raise CorpusError("The query timed out. Try narrowing the scope.") from exc
            status = "error"
            raise
        finally:
            db.close()
            LOG.info("%s %s %.3fs", operation, status, time.monotonic() - started)

    def scope(self, db, section, subsection, dynasty, work_id, from_year=None, to_year=None):
        conditions, parameters = [], []
        for value, pattern, label in (
            (section, r"KR[1-6]", "section"),
            (subsection, r"KR[1-6][a-z]", "subsection"),
            (work_id, WORK_ID, "work ID"),
        ):
            if value is None:
                continue
            if not re.fullmatch(pattern, value):
                raise CorpusError(f"Invalid {label}. Use browse_catalog to find Kanripo IDs.")
            if label == "work ID":
                conditions.append("txtid = ?")
                parameters.append(value)
            else:
                # IDs are ASCII, so these bounds also work on the metadata key index.
                conditions.append("txtid >= ? AND txtid < ?")
                parameters.extend((value, value + "~"))
        if dynasty is not None:
            if not db.execute(
                f"SELECT 1 FROM metadata WHERE dynasty = ? AND {WORK_CONDITION} LIMIT 1",
                (dynasty,),
            ).fetchone():
                raise CorpusError("Unknown dynasty label. Use browse_catalog to find recorded labels.")
            conditions.append("txtid IN (SELECT txtid FROM metadata WHERE dynasty = ?)")
            parameters.append(dynasty)
        if from_year is not None or to_year is not None:
            start = MIN_YEAR if from_year is None else from_year
            end = MAX_YEAR if to_year is None else to_year
            if not MIN_YEAR <= start <= end <= MAX_YEAR:
                raise CorpusError("Enter valid year bounds with from_year at or before to_year.")
            if not self.has_frontmatter:
                raise CorpusError("Year filters require a snapshot built with --frontmatter.")
            conditions.append(
                "txtid IN (SELECT txtid FROM frontmatter"
                " WHERE (not_after >= ? AND not_before <= ?)"
                " OR EXISTS (SELECT 1 FROM json_each(dzt_years) WHERE value BETWEEN ? AND ?))"
            )
            parameters.extend((start, end, start, end))
        return "".join(" AND " + condition for condition in conditions), parameters

    def catalog(self, kind, offset, limit, query, section, subsection, dynasty, *, from_year=None, to_year=None):
        with self.connection("browse_catalog") as db:
            scope, params = self.scope(db, section, subsection, dynasty, None, from_year, to_year)
            where = f"WHERE {WORK_CONDITION}{scope}"
            if kind == "work":
                if query:
                    if WORK_ID.fullmatch(query):
                        where += " AND txtid = ?"
                        params.append(query)
                    else:
                        matches = f"instr(title, ?) > 0 OR instr({AUTHOR}, ?) > 0"
                        params.extend((query, query))
                        if self.has_frontmatter:
                            matches += " OR instr(catalog_title, ?) > 0"
                            params.append(query)
                            key = title_search_key(query)
                            if key:
                                matches += " OR instr(pinyin_search, ?) > 0 OR instr(english_search, ?) > 0"
                                params.extend((key, key))
                        where += f" AND ({matches})"
                sql = (
                    f"SELECT txtid AS id, {self.work_title} AS label, NULLIF(dynasty, '') AS dynasty,"
                    f" {AUTHOR} AS author{self.frontmatter_fields}"
                    f" FROM metadata{self.frontmatter_join} {where} ORDER BY txtid"
                )
            else:
                if query:
                    raise CorpusError("Use kind=work to look up a title, author, or work ID.")
                if kind == "dynasty":
                    sql = (
                        f"SELECT dynasty AS id, dynasty AS label, count(*) AS work_count"
                        f" FROM metadata {where} AND dynasty <> '' GROUP BY dynasty ORDER BY dynasty"
                    )
                else:
                    length = 3 if kind == "section" else 4
                    label = "NULLIF(label.title, '')"
                    extras, join = "", ""
                    if kind == "subsection" and self.has_frontmatter:
                        label = f"catalog_title, {label}"
                        extras = ", title_pinyin, title_english"
                        join = " LEFT JOIN frontmatter ON frontmatter.txtid = facet.id"
                    sql = (
                        f"SELECT facet.id, COALESCE({label}, facet.id) AS label,"
                        f" facet.work_count{extras} FROM (SELECT substr(txtid,1,{length}) AS id,"
                        f" count(*) AS work_count FROM metadata {where} GROUP BY id) AS facet"
                        f" LEFT JOIN metadata label ON label.txtid = facet.id{join} ORDER BY facet.id"
                    )
            rows = db.execute(sql + " LIMIT ? OFFSET ?", [*params, limit + 1, offset]).fetchall()
        return {
            "items": [result_fields(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    @staticmethod
    def normalized_query(query):
        query = normalize(query)
        if not 1 <= len(query) <= LOOKAHEAD_CHARS + 1:
            raise CorpusError(f"Enter 1 to {LOOKAHEAD_CHARS + 1} searchable characters.")
        return query

    def search(self, query, limit, cursor, section, subsection, dynasty, work_id, *, from_year=None, to_year=None):
        query = self.normalized_query(query)
        identity_fields = [self.version, query, section, subsection, dynasty, work_id]
        if from_year is not None or to_year is not None:
            identity_fields.extend((from_year, to_year))
        identity = hashlib.sha256(
            json.dumps(identity_fields).encode()
        ).hexdigest()[:24]
        after = 0
        if cursor:
            token = re.fullmatch(r"([0-9a-f]{24})\.([1-9][0-9]{0,17})", cursor)
            if not token or token[1] != identity:
                raise CorpusError("The cursor has expired or belongs to another search. Start at the first page.")
            after = int(token[2])
        where, params = match_clause(query)
        deadline = time.monotonic() + self.timeout
        with self.connection("search_passages", deadline) as db:
            scope, scope_params = self.scope(db, section, subsection, dynasty, work_id, from_year, to_year)
            rows = db.execute(
                f"SELECT rowid, txtid, location, content FROM search_idx"
                f" WHERE {where}{scope} AND rowid > ? ORDER BY rowid LIMIT ?",
                [*params, *scope_params, after, limit + 1],
            ).fetchall()
            hits = []
            source_masks = {}
            for row in rows[:limit]:
                match_at = row["content"].find(query)
                start, end = max(0, match_at - 12), match_at + len(query) + 12
                snippet = row["content"][start:end]
                citation = self.citation(db, row)
                mask = self._snippet_mask(db, row, citation, source_masks, deadline)
                hits.append({
                    **citation, "snippet": snippet,
                    "snippet_segments": snippet_segments(snippet, mask[start:end]),
                })
        return {
            "snapshot": self.version,
            "hits": hits,
            "next_cursor": f"{identity}.{rows[limit - 1]['rowid']}" if len(rows) > limit else None,
        }

    def _snippet_mask(self, db, row, citation, source_masks, deadline):
        location = row["location"]
        if self.has_snippet_masks:
            record = db.execute("SELECT mask FROM snippet_masks WHERE location = ?", (location,)).fetchone()
            return record["mask"] if record else ""

        # Older snapshots can derive the same masks from their frozen transcriptions.
        text_id, juan = citation["work_id"], citation["juan"]
        file_id = f"{text_id}_{juan}"
        if file_id not in source_masks:
            with self.source(text_id, juan, deadline) as source:
                source_masks[file_id] = dict(indexed_masks(source, file_id))
        return source_masks[file_id].get(location, "")

    def citation(self, db, row):
        text_id, juan, page, line = self.coordinates(row)
        meta = db.execute(
            f"SELECT {self.work_title} AS title, NULLIF(dynasty, '') AS dynasty{self.frontmatter_fields}"
            f" FROM metadata{self.frontmatter_join} WHERE txtid = ?", (text_id,),
        ).fetchone()
        fields = result_fields(meta) if meta else {}
        return {
            **fields,
            "reference": f"{self.version}.{row['rowid']}",
            "work_id": text_id,
            "title": fields.get("title") or text_id,
            "dynasty": fields.get("dynasty"),
            "juan": juan,
            "page": None if page == "0000" else page,
            "line": line,
            "url": f"{READER}/text/{text_id}/{quote(juan, safe='')}",
        }

    @staticmethod
    def coordinates(row):
        file_id, page, line = row["location"].rsplit(":", 2)
        text_id, juan = file_id.split("_", 1)
        if text_id != row["txtid"] or not WORK_ID.fullmatch(text_id) or not JUAN.fullmatch(juan):
            raise CorpusError("This passage has an unsupported source location.")
        return text_id, juan, page, int(line)

    @contextmanager
    def source(self, text_id, juan, deadline):
        path = self.text_root / text_id[:4] / text_id / f"{text_id}_{juan}.txt"

        def timed_lines(source):
            for line in source:
                if time.monotonic() >= deadline:
                    raise CorpusError("Source transcription retrieval timed out.")
                yield line

        try:
            path = path.resolve(strict=True)
            path.relative_to(self.text_root)
            with path.open(encoding="utf-8") as source:
                yield timed_lines(source)
        except (OSError, UnicodeError, ValueError) as exc:
            if isinstance(exc, CorpusError):
                raise
            raise CorpusError("The source transcription is unavailable for this passage.") from exc

    def passage(self, reference, context):
        version, _, index_row = reference.rpartition(".")
        if version != self.version:
            raise CorpusError("This passage reference is from a different snapshot. Search again.")
        if not re.fullmatch(r"[1-9][0-9]{0,17}", index_row):
            raise CorpusError("Use a passage reference from search_passages.")
        deadline = time.monotonic() + self.timeout
        with self.connection("get_passage", deadline) as db:
            row = db.execute(
                "SELECT rowid, txtid, location, content, line_len FROM search_idx WHERE rowid = ?",
                (int(index_row),),
            ).fetchone()
            if row is None:
                raise CorpusError("Passage reference not found. Search again.")
            citation = self.citation(db, row)
        text_id, juan, page, line = self.coordinates(row)
        with self.source(text_id, juan, deadline) as source:
            lines, matched = [], False
            for physical, source_page, number, text, spans in classified_lines(source):
                if number > line + context:
                    break
                if number < line - context:
                    continue
                if number == line:
                    matched = source_page == page and normalize(text) == row["content"][:row["line_len"]]
                segments, remaining = [], 1000
                for kind, part in spans:
                    if not remaining:
                        break
                    segments.append({"kind": kind, "text": part[:remaining]})
                    remaining -= min(remaining, len(part))
                lines.append({
                    "line": number, "source_line": physical,
                    "page": None if source_page == "0000" else source_page,
                    "text": text[:1000], "segments": segments, "truncated": len(text) > 1000,
                })
        if not matched:
            raise CorpusError("The source transcription does not match this index snapshot.")
        return {**citation, "lines": lines}

    def counts(self, query, group_by, limit, section, subsection, dynasty, work_id, *, from_year=None, to_year=None):
        where, params = match_clause(self.normalized_query(query))
        field = {
            "section": "substr(txtid,1,3)",
            "subsection": "substr(txtid,1,4)",
            "work": "txtid",
            "dynasty": "(SELECT NULLIF(m.dynasty, '') FROM metadata m WHERE m.txtid = search_idx.txtid)",
        }[group_by]
        with self.connection("count_matches") as db:
            scope, scope_params = self.scope(db, section, subsection, dynasty, work_id, from_year, to_year)
            rows = db.execute(
                f"SELECT bucket, n, sum(n) OVER() AS total FROM"
                f" (SELECT {field} AS bucket, count(*) AS n FROM search_idx"
                f" WHERE {where}{scope} GROUP BY bucket)"
                " ORDER BY n DESC, bucket LIMIT ?",
                [*params, *scope_params, limit + 1],
            ).fetchall()
        return {
            "total_matching_lines": rows[0]["total"] if rows else 0,
            "groups": [{"id": row["bucket"], "matching_lines": row["n"]} for row in rows[:limit]],
            "has_more_groups": len(rows) > limit,
        }
