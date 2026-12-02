import sqlite3

import pytest

from kanripo_mcp.corpus import Corpus, CorpusError


@pytest.fixture
def corpus(tmp_path):
    snapshot = tmp_path / "release-a"
    text_dir = snapshot / "texts" / "KR6q" / "KR6q0003"
    text_dir.mkdir(parents=True)
    (text_dir / "KR6q0003_001.txt").write_text(
        "#+TITLE: 景德傳燈錄\n<pb:KR6q0003_001_x-1a>¶\n"
        "說無上，¶\n菩提。&gaiji;¶\n無上菩提。\n",
        encoding="utf-8",
    )
    db = sqlite3.connect(snapshot / "index.sqlite")
    try:
        db.executescript("""
            CREATE VIRTUAL TABLE search_idx USING fts5(
                content, location UNINDEXED, txtid UNINDEXED, line_len UNINDEXED,
                tokenize='trigram'
            );
            CREATE TABLE metadata(txtid TEXT PRIMARY KEY, title TEXT, dynasty TEXT, raw_json TEXT);
            INSERT INTO metadata VALUES ('KR6', '佛部', '', '{}');
            INSERT INTO metadata VALUES ('KR6q', '禪宗部類', '', '{}');
            INSERT INTO metadata VALUES ('KR6q0003', '景德傳燈錄', '宋', '{"AUTHOR":"道原"}');
            INSERT INTO metadata VALUES ('KR6q0004', '天聖廣燈錄', '', '{}');
            INSERT INTO metadata VALUES ('KR6e0001', '大方廣佛華嚴經', '唐', '{}');
            INSERT INTO search_idx VALUES ('說無上菩提⬤無上菩提', 'KR6q0003_001:1a:0001', 'KR6q0003', 3);
            INSERT INTO search_idx VALUES ('菩提⬤無上菩提', 'KR6q0003_001:1a:0002', 'KR6q0003', 3);
            INSERT INTO search_idx VALUES ('無上菩提', 'KR6q0003_001:1a:0003', 'KR6q0003', 4);
            INSERT INTO search_idx VALUES ('無上菩提', 'KR6q0004_001:1a:0001', 'KR6q0004', 4);
            INSERT INTO search_idx VALUES ('無上菩提', 'KR6e0001_001:1a:0001', 'KR6e0001', 4);
        """)
    finally:
        db.close()
    return Corpus(snapshot)


def test_search_round_trip_and_pagination(corpus):
    scope = ("KR6", "KR6q", "宋", None)
    first = corpus.search("無上，菩提", 1, None, *scope)
    hit, = first["hits"]
    assert hit["line"] == 1
    assert hit["url"].endswith("/text/KR6q0003/001")
    passage = corpus.passage(hit["reference"], 1)
    assert [line["text"] for line in passage["lines"]] == ["說無上，", "菩提。&gaiji;"]
    second = corpus.search("無上菩提", 1, first["next_cursor"], *scope)
    assert second["hits"][0]["line"] == 3
    assert second["next_cursor"] is None

    with pytest.raises(CorpusError, match="another search"):
        corpus.search("菩提", 1, first["next_cursor"], *scope)
    with pytest.raises(CorpusError, match="different snapshot"):
        corpus.passage("release-z.1", 5)


def test_catalog_counts_and_short_search(corpus):
    catalog = corpus.catalog("subsection", 0, 20, None, "KR6", None, "宋")
    assert catalog["items"] == [{"id": "KR6q", "label": "禪宗部類", "work_count": 1}]
    assert corpus.catalog("work", 0, 20, "道原", None, None, None)["items"][0]["id"] == "KR6q0003"
    counts = corpus.counts("無上", "dynasty", 20, None, "KR6q", None, None)
    assert counts["total_matching_lines"] == 3
    assert counts["groups"] == [
        {"id": "宋", "matching_lines": 2},
        {"id": None, "matching_lines": 1},
    ]
    assert corpus.search("無上菩提", 20, None, "KR6", "KR6q", "唐", None)["hits"] == []


def test_query_deadline(corpus):
    corpus.timeout = 0
    with pytest.raises(CorpusError, match="timed out"):
        with corpus.connection("test") as db:
            db.execute(
                "WITH RECURSIVE run(n) AS (VALUES (1) UNION ALL"
                " SELECT n + 1 FROM run WHERE n < 10000) SELECT sum(n) FROM run"
            ).fetchone()
