"""Map edition numbers in KR-Catalog to canonical Kanripo works."""
from functools import lru_cache
from pathlib import Path

SOURCES = {
    "DZ": "KR/KR5*.txt",
    "JY": "daoist/dzjy.org",
    "SB": "general/sbck.org",
    **{f"SK{i}": f"general/skqs{i}.org" for i in range(1, 5)},
    "T": "KR/KR6*.txt",
    "X": "KR/KR6*.txt",
}


@lru_cache(maxsize=64)
def _entries(path, mtime_ns):
    # Cache each file until it changes. Property order varies by catalog.
    entries = []
    heading = ""
    props = {}
    with path.open(encoding="utf-8") as source:
        for line in source:
            line = line.strip()
            if line.startswith("*"):
                heading = line.lstrip("* ").split(" ", 1)[0]
                props = {}
            elif line == ":PROPERTIES:":
                props = {}
            elif line == ":END:":
                if props.get("KR_ID"):
                    if path.name == "dzjy.org":
                        number = heading.rstrip("*")
                    elif path.name.startswith("KR5"):
                        number = props.get("DZ", "").partition(" ")[0].strip("()")
                    elif path.name.startswith("KR6"):
                        number = props.get("CBETA_ID", "")
                    else:
                        number = props.get("CUSTOM_ID", "")
                        if not number.startswith("S"):
                            number = props["KR_ID"]
                    entries.append((number, props["KR_ID"]))
                props = {}
            elif line.startswith(":"):
                key, _, value = line[1:].partition(":")
                props[key] = value.strip()
    return entries


def collection_rows(db, directory, coll):
    entries = set()
    for path in Path(directory).glob(SOURCES[coll]):
        entries.update(_entries(path, path.stat().st_mtime_ns))
    if coll in ("DZ", "JY", "T", "X"):
        entries = {(num, work) for num, work in entries if num.startswith(coll)}

    titles = {}
    ids = sorted({work for _, work in entries})
    for start in range(0, len(ids), 900):
        batch = ids[start:start + 900]
        marks = ",".join("?" for _ in batch)
        titles.update(db.execute(
            f"SELECT txtid, title FROM metadata WHERE txtid IN ({marks})", batch
        ))
    return [{"ID": work, "EXTRAID": num, "TITLE": titles[work]}
            for num, work in sorted(entries) if work in titles]
