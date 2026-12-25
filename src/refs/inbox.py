"""PDFs coauthors added to a shared folder, which the library lacks.

A shared collection (shared.py) has a folder its coauthors see too. A paper one
of them puts there is offered on the page, under Triage, with its collection
filled in. Taking it copies it into the library; the coauthors keep theirs.

A PDF counts as in the library when the library folder holds the same file,
or a file of the same paper. Shared folders are indexed, so the index says
what each file is, and nothing is opened here.
"""

from __future__ import annotations

import sqlite3
from pathlib import PurePosixPath

from . import library, records, shared, works
from .config import Config


def _offered(cfg: Config, conn: sqlite3.Connection, folders: dict[str, str]) -> list[dict]:
    """The papers in the shared folders ({name: folder}): path, work_id, kind,
    collection, and in_library."""
    if not folders:
        return []
    in_library = library.folder(cfg) + "/"
    hashes, held, rows = set(), set(), []
    for row in conn.execute("SELECT p.path, f.hash, f.work_id, f.kind, f.appendix "
                            "FROM paths p JOIN files f ON f.hash = p.hash"):
        if row["path"].startswith(in_library):
            hashes.add(row["hash"])
            if row["work_id"] and row["appendix"] is None:
                held.add(row["work_id"])
        elif (row["work_id"] or row["kind"] in records.LIBRARY_KINDS) \
                and (name := shared.collection_at(cfg, row["path"], folders)):
            rows.append((name, row))
    return [{"path": row["path"], "work_id": row["work_id"], "kind": row["kind"] or "paper", "collection": name,
             "in_library": row["hash"] in hashes or row["work_id"] in held} for name, row in rows]


def listing(cfg: Config, conn: sqlite3.Connection, *, all_works: dict | None = None) -> dict:
    """Papers in shared folders, those the library lacks and those it has
    (`in_library`). Each item: path, name, folder, kind, work_id, title,
    authors, year, collection."""
    folders = shared.folders(cfg)
    all_works = works.load_all_readonly(cfg) if all_works is None else all_works
    items = []
    for found in _offered(cfg, conn, folders):
        meta = (all_works.get(found["work_id"] or "") or {}).get("meta") or {}
        path = PurePosixPath(found["path"])
        items.append(found | {
            "name": path.name, "folder": str(path.parent), "title": meta.get("title"), "year": meta.get("year"),
            "authors": [a["family"] for a in meta.get("authors") or [] if a.get("family")]})
    items.sort(key=lambda i: (i["folder"], i["name"]))
    return {"items": items, "shared": folders}


def waiting(cfg: Config, conn: sqlite3.Connection) -> int:
    """For the sidebar: how many papers there are to take in."""
    return sum(not i["in_library"] for i in _offered(cfg, conn, shared.folders(cfg)))


def take(cfg: Config, conn: sqlite3.Connection, paths: list[str]) -> dict:
    """Copy PDFs (`paths`, from `listing`) into the library, named by their
    record when it can be trusted (library.place), and journaled. Returns
    {"taken": [(path, new path, work id or None, collection)], "refused":
    [(path, why)]}. The caller holds the ingest lock, scans, puts known papers
    in their collections and reads new ones."""
    all_works = works.load_all_readonly(cfg)
    offered = {i["path"]: i for i in listing(cfg, conn, all_works=all_works)["items"] if not i["in_library"]}
    taken, refused, names = [], [], set()
    for rel in dict.fromkeys(paths):
        item = offered.get(rel)
        if item is None:
            refused.append((rel, "gone, or already in the library"))
            continue
        try:
            new_rel = library.place(cfg, conn, rel, all_works.get(item["work_id"] or ""), mode="copy", taken=names)
        except (library.Refused, OSError) as error:
            refused.append((rel, str(error)))
            continue
        names.add(PurePosixPath(new_rel).name)
        taken.append((rel, new_rel, item["work_id"], item["collection"]))
    return {"taken": taken, "refused": refused}
