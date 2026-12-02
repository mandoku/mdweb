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

from kanripo_search import LOOKAHEAD_CHARS, match_clause, normalize, source_lines

LOG = logging.getLogger(__name__)
WORK_ID = re.compile(r"KR[1-6][a-z][0-9]{4}")
JUAN = re.compile(r"[a-zA-Z0-9]+(?:\.[a-zA-Z0-9]+)*")
READER = "https://www.kanripo.org"
WORK_CONDITION = "txtid GLOB 'KR[1-6][a-z][0-9][0-9][0-9][0-9]'"
AUTHOR = "CASE WHEN json_valid(raw_json) THEN json_extract(raw_json, '$.AUTHOR') END"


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

    @staticmethod
    def scope(db, section, subsection, dynasty, work_id):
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
        return "".join(" AND " + condition for condition in conditions), parameters

    def catalog(self, kind, offset, limit, query, section, subsection, dynasty):
        with self.connection("browse_catalog") as db:
            scope, params = self.scope(db, section, subsection, dynasty, None)
            where = f"WHERE {WORK_CONDITION}{scope}"
            if kind == "work":
                if query:
                    if WORK_ID.fullmatch(query):
                        where += " AND txtid = ?"
                        params.append(query)
                    else:
                        where += f" AND (instr(title, ?) > 0 OR instr({AUTHOR}, ?) > 0)"
                        params.extend((query, query))
                sql = (
                    f"SELECT txtid AS id, title AS label, NULLIF(dynasty, '') AS dynasty,"
                    f" {AUTHOR} AS author FROM metadata {where} ORDER BY txtid"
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
                    sql = (
                        f"SELECT facet.id, COALESCE(NULLIF(label.title, ''), facet.id) AS label,"
                        f" facet.work_count FROM (SELECT substr(txtid,1,{length}) AS id,"
                        f" count(*) AS work_count FROM metadata {where} GROUP BY id) AS facet"
                        " LEFT JOIN metadata label ON label.txtid = facet.id ORDER BY facet.id"
                    )
            rows = db.execute(sql + " LIMIT ? OFFSET ?", [*params, limit + 1, offset]).fetchall()
        return {
            "items": [dict(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    @staticmethod
    def normalized_query(query):
        query = normalize(query)
        if not 1 <= len(query) <= LOOKAHEAD_CHARS + 1:
            raise CorpusError(f"Enter 1 to {LOOKAHEAD_CHARS + 1} searchable characters.")
        return query

    def search(self, query, limit, cursor, section, subsection, dynasty, work_id):
        query = self.normalized_query(query)
        identity = hashlib.sha256(
            json.dumps([self.version, query, section, subsection, dynasty, work_id]).encode()
        ).hexdigest()[:24]
        after = 0
        if cursor:
            token = re.fullmatch(r"([0-9a-f]{24})\.([1-9][0-9]{0,17})", cursor)
            if not token or token[1] != identity:
                raise CorpusError("The cursor has expired or belongs to another search. Start at the first page.")
            after = int(token[2])
        where, params = match_clause(query)
        with self.connection("search_passages") as db:
            scope, scope_params = self.scope(db, section, subsection, dynasty, work_id)
            rows = db.execute(
                f"SELECT rowid, txtid, location, content FROM search_idx"
                f" WHERE {where}{scope} AND rowid > ? ORDER BY rowid LIMIT ?",
                [*params, *scope_params, after, limit + 1],
            ).fetchall()
            hits = []
            for row in rows[:limit]:
                match_at = row["content"].find(query)
                snippet = row["content"][max(0, match_at - 12):match_at + len(query) + 12]
                hits.append({**self.citation(db, row), "snippet": snippet})
        return {
            "snapshot": self.version,
            "hits": hits,
            "next_cursor": f"{identity}.{rows[limit - 1]['rowid']}" if len(rows) > limit else None,
        }

    def citation(self, db, row):
        text_id, juan, page, line = self.coordinates(row)
        meta = db.execute("SELECT title, dynasty FROM metadata WHERE txtid = ?", (text_id,)).fetchone()
        return {
            "reference": f"{self.version}.{row['rowid']}",
            "work_id": text_id,
            "title": (meta["title"] if meta else None) or text_id,
            "dynasty": (meta["dynasty"] or None) if meta else None,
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
        path = self.text_root / text_id[:4] / text_id / f"{text_id}_{juan}.txt"
        try:
            path = path.resolve(strict=True)
            path.relative_to(self.text_root)
            with path.open(encoding="utf-8") as source:
                lines, matched = [], False
                for physical, source_page, number, text in source_lines(source):
                    if time.monotonic() >= deadline:
                        raise CorpusError("Passage retrieval timed out.")
                    if number > line + context:
                        break
                    if number < line - context:
                        continue
                    if number == line:
                        matched = source_page == page and normalize(text) == row["content"][:row["line_len"]]
                    lines.append({
                        "line": number, "source_line": physical,
                        "page": None if source_page == "0000" else source_page,
                        "text": text[:1000], "truncated": len(text) > 1000,
                    })
        except (OSError, UnicodeError, ValueError) as exc:
            if isinstance(exc, CorpusError):
                raise
            raise CorpusError("The source transcription is unavailable for this passage.") from exc
        if not matched:
            raise CorpusError("The source transcription does not match this index snapshot.")
        return {**citation, "lines": lines}

    def counts(self, query, group_by, limit, section, subsection, dynasty, work_id):
        where, params = match_clause(self.normalized_query(query))
        field = {
            "section": "substr(txtid,1,3)",
            "subsection": "substr(txtid,1,4)",
            "work": "txtid",
            "dynasty": "(SELECT NULLIF(m.dynasty, '') FROM metadata m WHERE m.txtid = search_idx.txtid)",
        }[group_by]
        with self.connection("count_matches") as db:
            scope, scope_params = self.scope(db, section, subsection, dynasty, work_id)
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
