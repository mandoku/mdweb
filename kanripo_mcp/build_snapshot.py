"""Build a separate MCP snapshot from the local mirrors of upstream master."""

import argparse
import logging
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from pathlib import Path

from .corpus import Corpus, JUAN, WORK_ID
from .frontmatter import load_frontmatter
from .text import indexed_masks

LOG = logging.getLogger(__name__)
UPSTREAM = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)kanripo/(KR[1-6][a-z][0-9]{4})(?:\.git)?")


def export_work(repo, dest):
    work = repo.name
    remote = subprocess.run(
        ["git", "-C", str(repo), "config", "--local", "--get", "remote.origin.url"],
        capture_output=True, text=True,
    )
    upstream = UPSTREAM.fullmatch(remote.stdout.strip())
    if remote.returncode or not upstream or upstream[1] != work:
        return False
    ref = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "refs/remotes/origin/master^{commit}"],
        capture_output=True, text=True,
    )
    if ref.returncode:
        return False

    target = dest / repo.parent.name / work
    with subprocess.Popen(
        ["git", "-C", str(repo), "archive", "--format=tar", ref.stdout.strip()],
        stdout=subprocess.PIPE,
    ) as process:
        assert process.stdout is not None
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                name = member.name
                if not member.isfile() or not name.startswith(work + "_") or not name.endswith(".txt"):
                    continue
                if not JUAN.fullmatch(name[len(work) + 1:-4]):
                    continue
                target.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, (target / name).open("wb") as output:
                    shutil.copyfileobj(source, output)
        # tarfile stops at the end marker. Drain any Git record padding before wait().
        while process.stdout.read(65536):
            pass
        if process.wait():
            raise RuntimeError(f"Could not export {work}.")
    return target.exists()


def build_snapshot(mirror, metadata, destination, works=(), *, frontmatter=None):
    if destination.exists() or destination.is_symlink():
        raise ValueError("The snapshot destination already exists.")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", destination.name):
        raise ValueError("Choose an alphanumeric snapshot version, with optional dashes or underscores.")
    mirror = mirror.resolve(strict=True)
    metadata = metadata.resolve(strict=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".kanripo-build-", dir=destination.parent) as temporary:
        staging = Path(temporary) / destination.name
        texts = staging / "texts"
        texts.mkdir(parents=True)
        candidates = (
            [mirror / work[:4] / work for work in works]
            if works else sorted(mirror.glob("KR*/*"))
        )
        exported = []
        skipped = []
        for repo in candidates:
            if not (WORK_ID.fullmatch(repo.name) and repo.parent.name == repo.name[:4]):
                continue
            if (repo / ".git").exists() and export_work(repo, texts):
                exported.append(repo.name)
            else:
                skipped.append(repo.name)
        if skipped:
            LOG.warning("Skipped %s works without an upstream master text: %s", len(skipped), ", ".join(skipped[:10]))
        if not exported or (works and skipped):
            raise ValueError("One or more requested works could not be exported.")

        finish_snapshot(staging, destination, metadata, frontmatter=frontmatter)


def finish_snapshot(staging, destination, metadata, *, resume=False, frontmatter=None):
    """Index an exported source snapshot and promote it after validation."""
    from app.indexer import build_corpus_direct, load_metadata

    if destination.exists() or destination.is_symlink():
        raise ValueError("The snapshot destination already exists.")
    texts = staging / "texts"
    exported = {path.name for path in texts.glob("*/*") if WORK_ID.fullmatch(path.name)}
    db_path = staging / "index.sqlite"
    build_corpus_direct(texts, db_path, rebuild=not resume, progress=report, resume=resume)
    if not load_metadata(metadata, db_path):
        raise ValueError("No catalog metadata was loaded.")
    db = sqlite3.connect(db_path)
    try:
        catalog = {row[0] for row in db.execute("SELECT txtid FROM metadata")}
        if not catalog.intersection(exported):
            raise ValueError("The catalog has no metadata for the exported works.")
        db.executemany(
            "DELETE FROM metadata WHERE txtid = ?",
            ((work,) for work in catalog - exported if WORK_ID.fullmatch(work)),
        )
        db.execute("DELETE FROM titles WHERE txtid NOT IN (SELECT txtid FROM metadata)")
        db.executemany(
            "INSERT OR IGNORE INTO metadata(txtid, collection) VALUES (?, ?)",
            ((work, work[:4]) for work in exported),
        )
        load_frontmatter(db, frontmatter, exported)
        db.execute("DROP TABLE IF EXISTS snippet_masks")
        db.execute("CREATE TABLE snippet_masks(location TEXT PRIMARY KEY, mask TEXT NOT NULL) WITHOUT ROWID")
        for path in texts.glob("*/*/*.txt"):
            work, _, juan = path.stem.partition("_")
            if work not in exported or work != path.parent.name or not JUAN.fullmatch(juan):
                continue
            with path.open(encoding="utf-8") as source:
                db.executemany("INSERT INTO snippet_masks VALUES (?, ?)", indexed_masks(source, path.stem))
        db.commit()
        db.execute("PRAGMA journal_mode=DELETE").fetchone()
    finally:
        db.close()
    Corpus(staging)
    staging.rename(destination)
    LOG.info("Published local snapshot %s with %s works", destination, len(exported))


def report(index, total, work, rows):
    if index == total or index % 100 == 0:
        LOG.info("Indexed %s/%s works (%s lines)", index, total, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mirror", required=True, type=Path)
    parser.add_argument("--metadata", required=True, type=Path)
    parser.add_argument("--frontmatter", type=Path, help="Optional BKK frontmatter CSV.")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--work", action="append", default=[], help="Limit the snapshot to these work IDs.")
    args = parser.parse_args()
    if any(not WORK_ID.fullmatch(work) for work in args.work):
        parser.error("--work requires an eight-character Kanripo ID")
    logging.basicConfig(level=logging.INFO)
    build_snapshot(args.mirror, args.metadata, args.output, args.work, frontmatter=args.frontmatter)


if __name__ == "__main__":
    main()
