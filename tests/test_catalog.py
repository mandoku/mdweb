import tempfile
import unittest
from pathlib import Path

from app import create_app
from app.search_db import get_db


class CatalogTest(unittest.TestCase):
    def test_collection_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in ("KR", "daoist", "general"):
                (root / folder).mkdir()

            def record(work, prop):
                return f":PROPERTIES:\n{prop}\n:KR_ID: {work}\n:END:\n"

            (root / "KR/KR5a.txt").write_text(
                record("KR5a0002", ":DZ: DZ0002") +
                record("KR5a0001", ":DZ: DZ0001 / JY003") +
                record("KR5a0999", ":DZ: DZ0999"))
            (root / "daoist/dzjy.org").write_text(
                "* JY003 Example\n" + record("KR5a0001", ":DZ: DZ0001"))
            (root / "KR/KR6a.txt").write_text(
                record("KR6a0001", ":CBETA_ID: T01n0001") +
                record("KR6a0002", ":CBETA_ID: X01n0002"))
            (root / "general/skqs1.org").write_text(
                record("KR1a0002", ":CUSTOM_ID: S1a0003"))
            (root / "general/sbck.org").write_text(
                record("KR1a0002", ":CUSTOM_ID: SB11n001"))

            app = create_app("testing")
            app.config.update(CATALOG_DIR=directory, INDEX_DB_PATH=":memory:")
            with app.app_context():
                get_db().executemany(
                    "INSERT INTO metadata(txtid, title) VALUES (?, 'Example')",
                    [(work,) for work in ("KR5a0001", "KR5a0002", "KR6a0001",
                                          "KR6a0002", "KR1a0002")])
                client = app.test_client()
                for coll, numbers in {
                    "DZ": ["DZ0001", "DZ0002"], "JY": ["JY003"],
                    "T": ["T01n0001"], "X": ["X01n0002"],
                    "SK1": ["S1a0003"], "SB": ["SB11n001"],
                    "KR5a": ["KR5a0001", "KR5a0002"],
                }.items():
                    with self.subTest(coll=coll):
                        response = client.get("/catalog", query_string={"coll": coll},
                                              environ_overrides={"REMOTE_ADDR": coll})
                        self.assertEqual(response.status_code, 200)
                        html = response.get_data(as_text=True)
                        self.assertEqual(html.count("<tr>"), len(numbers))
                        for number in numbers:
                            self.assertIn(f">{number}</a>", html)
                        if coll == "DZ":
                            self.assertLess(html.index("DZ0001"), html.index("DZ0002"))
                            self.assertIn("/text/KR5a0001", html)
