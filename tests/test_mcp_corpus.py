import sqlite3

import pytest

from kanripo_mcp.corpus import Corpus, CorpusError
from kanripo_mcp.frontmatter import load_frontmatter, read_frontmatter


@pytest.fixture
def corpus(tmp_path):
    snapshot = tmp_path / "release-a"
    text_dir = snapshot / "texts" / "KR6q" / "KR6q0003"
    text_dir.mkdir(parents=True)
    (text_dir / "KR6q0003_001.txt").write_text(
        "#+TITLE: 景德傳燈錄\n<pb:KR6q0003_001_x-1a>¶\n"
        "說無上，¶\n菩提。&gaiji;¶\n無上菩提。\n"
        "佛說（舊(小)注¶\n<pb:KR6q0003_001_x-2a>¶\n"
        "續注）新文&字(形);。\n",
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
            INSERT INTO search_idx VALUES ('說無上菩提⬤無上菩提佛說舊小注續注新文⬤', 'KR6q0003_001:1a:0001', 'KR6q0003', 3);
            INSERT INTO search_idx VALUES ('菩提⬤無上菩提佛說舊小注續注新文⬤', 'KR6q0003_001:1a:0002', 'KR6q0003', 3);
            INSERT INTO search_idx VALUES ('無上菩提佛說舊小注續注新文⬤', 'KR6q0003_001:1a:0003', 'KR6q0003', 4);
            INSERT INTO search_idx VALUES ('佛說舊小注續注新文⬤', 'KR6q0003_001:1a:0004', 'KR6q0003', 5);
            INSERT INTO search_idx VALUES ('續注新文⬤', 'KR6q0003_001:2a:0005', 'KR6q0003', 5);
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


def test_labels_in_search_lookahead_and_source_context(corpus):
    scope = (None, None, None, "KR6q0003")
    hit, = corpus.search("舊小注續注", 20, None, *scope)["hits"]
    assert hit["line"] == 4
    assert hit["snippet_segments"] == [
        {"kind": "base_text", "text": "佛說"},
        {"kind": "commentary", "text": "舊小注續注"},
        {"kind": "base_text", "text": "新文⬤"},
    ]
    lines = corpus.passage(hit["reference"], 1)["lines"]
    assert [line["segments"] for line in lines] == [
        [{"kind": "base_text", "text": "無上菩提。"}],
        [{"kind": "base_text", "text": "佛說"}, {"kind": "commentary", "text": "（舊(小)注"}],
        [{"kind": "commentary", "text": "續注）"}, {"kind": "base_text", "text": "新文&字(形);。"}],
    ]
    hit, = corpus.search("續注新文", 20, None, *scope)["hits"]
    line, = corpus.passage(hit["reference"], 0)["lines"]
    assert line["page"] == "2a"
    assert line["segments"] == lines[-1]["segments"]


FRONTMATTER_HEADER = "id,title,titlePinyin,titleEnglish,notBefore,notAfter,dzt_date\n"


def test_frontmatter_titles_and_year_scopes(corpus, tmp_path):
    csv = tmp_path / "frontmatter.csv"
    csv.write_text(
        FRONTMATTER_HEADER
        + "index,Index,,,,,\n"
        + "KR6q,禪宗部類,Chán,Chan Buddhism,,,\n"
        + 'KR6q0003,景德傳燈錄新題,Jǐngdé,"Record, Lamp",413,413,390; 410; 413\n'
        + "KR6e0001,華嚴經,Huáyán,Flower Garland,-900,-100,\n"
        + "KR6q9999,Outside snapshot,,,,,\n",
        encoding="utf-8",
    )
    with pytest.raises(CorpusError, match="--frontmatter"):
        corpus.catalog("work", 0, 20, None, None, None, None, from_year=390)

    with sqlite3.connect(corpus.root / "index.sqlite") as db:
        db.execute("UPDATE metadata SET title = '景德傳燈錄舊題' WHERE txtid = 'KR6q0003'")
        load_frontmatter(db, csv, {"KR6q0003", "KR6e0001", "KR6q0004"})
        assert db.execute("SELECT count(*) FROM frontmatter").fetchone() == (3,)
    corpus = Corpus(corpus.root)

    for query in ("Jingde", "RECORD, LAMP", "景德傳燈錄新題", "景德傳燈錄舊題", "道原", "KR6q0003"):
        work, = corpus.catalog("work", 0, 20, query, None, None, None)["items"]
        assert work["label"] == "景德傳燈錄新題"
        assert work["title_english"] == "Record, Lamp"
        assert work["author"] == "道原"
        assert work["dzt_years"] == [390, 410, 413]

    db_query = corpus.catalog("work", 0, 20, None, None, None, None, to_year=-900)
    assert [item["id"] for item in db_query["items"]] == ["KR6e0001"]
    facet, = corpus.catalog("subsection", 0, 20, None, "KR6", None, None, from_year=410)["items"]
    assert facet["title_english"] == "Chan Buddhism"
    assert facet["work_count"] == 1
    scope = (None, "KR6q", "宋", None)
    for requested_year, expected in ((390, 2), (400, 0), (413, 2)):
        years = {"from_year": requested_year, "to_year": requested_year}
        hits = corpus.search("無上菩提", 20, None, *scope, **years)["hits"]
        counts = corpus.counts("無上菩提", "work", 20, *scope, **years)
        assert len(hits) == counts["total_matching_lines"] == expected
        if hits:
            passage = corpus.passage(hits[0]["reference"], 0)
            assert passage["title_pinyin"] == "Jǐngdé"
            assert passage["dzt_years"] == [390, 410, 413]

    with pytest.raises(CorpusError, match="valid year bounds"):
        corpus.catalog("work", 0, 20, None, None, None, None, from_year=413, to_year=390)
    first = corpus.search("無上菩提", 1, None, *scope, from_year=390)
    assert corpus.search("無上菩提", 1, first["next_cursor"], *scope, from_year=390)["hits"]
    with pytest.raises(CorpusError, match="another search"):
        corpus.search("無上菩提", 1, first["next_cursor"], *scope, from_year=413)


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ("KR6q0003,Title,,,four,413,\n", "invalid year"),
        ("KR6q0003,Title,,,414,413,\n", "reversed catalog dates"),
        ("KR6q0003,Title,,,,,390; unknown\n", "invalid year"),
        ("KR6q0003,Title,,,,,\nKR6q0003,Duplicate,,,,,\n", "duplicate ID"),
    ],
)
def test_bad_frontmatter_reports_row(tmp_path, rows, message):
    csv = tmp_path / "frontmatter.csv"
    csv.write_text(FRONTMATTER_HEADER + rows, encoding="utf-8")
    with pytest.raises(ValueError, match=rf"frontmatter\.csv:[23]: {message}"):
        read_frontmatter(csv, {"KR6q0003"})
