"""Collections shared with coauthors: copies in their folders.

A project shared with coauthors has a Dropbox shared folder (collections.json:
`shared` and `folder`). Coauthors see only that folder, so the library keeps
the paper and the shared folder gets a copy:

* Putting a paper in a shared collection copies its library file into the
  collection's folder (organize.copy_many: journaled, undoable).
* Taking it out never deletes anything by itself; the page asks whether the
  shared copy should go to the Trash.
* A PDF a coauthor adds to the shared folder is offered under Triage
  (inbox.py), to copy into the library with the collection filled in.

A copy is *recorded* when the work has one location in the library and
another in the folder of a shared collection it belongs to. That is derived,
not stored, and recorded copies stay out of the Copies review.
"""

from __future__ import annotations

import sqlite3

from . import collection, config, library, organize
from .config import Config


def folders(cfg: Config) -> dict[str, str]:
    """Shared collections and their folders: {name: folder}."""
    return {name: config.stored(entry["folder"], cfg.base) for name, entry in collection.load(cfg).items()
            if entry.get("shared") and entry.get("folder")}


def _inside(rel: str, folder: str) -> bool:
    return rel.startswith(folder + "/")


def collection_at(cfg: Config, rel: str, shared: dict[str, str] | None = None) -> str | None:
    """The shared collection whose folder holds this path, if any."""
    shared = folders(cfg) if shared is None else shared
    return next((name for name, f in shared.items() if _inside(rel, f)), None)


def recorded(cfg: Config, paths: list[str], member_of: list[str],
             shared: dict[str, str] | None = None) -> bool:
    """Is this set of locations a library copy plus copies in the shared
    folders of collections the work is in (and nothing else)?"""
    shared = folders(cfg) if shared is None else shared
    has_lib = False
    elsewhere: list[str] = []
    for p in paths:
        if library.holds(cfg, p):
            has_lib = True
        else:
            elsewhere.append(p)
    if not has_lib or not elsewhere:
        return False
    mine = [shared[n] for n in member_of if n in shared]
    return bool(mine) and all(any(_inside(p, f) for f in mine) for p in elsewhere)


def _paths_by_work(conn: sqlite3.Connection, work_ids: list[str]) -> dict[str, list[str]]:
    if not work_ids:
        return {}
    placeholders = ",".join("?" * len(work_ids))
    by_work: dict[str, list[str]] = {}
    for row in conn.execute(
        f"SELECT f.work_id, p.path FROM paths p JOIN files f ON f.hash = p.hash "
        f"WHERE f.work_id IN ({placeholders}) AND f.appendix IS NULL ORDER BY p.path",
        work_ids,
    ):
        by_work.setdefault(row["work_id"], []).append(row["path"])
    return by_work


def copy_in(cfg: Config, conn: sqlite3.Connection, work_ids: list[str], name: str, *,
            shared_map: dict[str, str] | None = None) -> dict:
    """Copy each work's library file into the shared collection's folder,
    unless it has a file there already. Returns {"copied": [(work id, path)],
    "refused": [(work id, why)]}. The caller scans afterwards."""
    folder = (folders(cfg) if shared_map is None else shared_map).get(name)
    copied, refused = [], []
    if folder is None:
        return {"copied": copied, "refused": refused}
    try:
        organize.make_folder(cfg, folder, anywhere=True)  # a new shared folder may not exist yet
    except organize.Refused as error:
        return {"copied": copied, "refused": [(w, str(error)) for w in work_ids]}
    unique_ids = list(dict.fromkeys(work_ids))
    paths_map = _paths_by_work(conn, unique_ids)
    to_copy: list[tuple[str, str]] = []
    for work_id in unique_ids:
        paths = paths_map.get(work_id) or []
        if not paths:
            refused.append((work_id, "no PDF yet"))
            continue
        if any(_inside(p, folder) for p in paths):
            continue                                      # coauthors have it already
        source = library.copy_of(cfg, paths) or paths[0]
        to_copy.append((work_id, source))
    if to_copy:
        wid_by_source: dict[str, list[str]] = {}
        for wid, src in to_copy:
            wid_by_source.setdefault(src, []).append(wid)
        done, failed = organize.copy_many(cfg, conn, [src for _, src in to_copy], folder)
        for src, new_path in done:
            for wid in wid_by_source.get(src, ()):
                copied.append((wid, new_path))
        for src, why in failed:
            for wid in wid_by_source.get(src, ()):
                refused.append((wid, why))
    return {"copied": copied, "refused": refused}


def copies_of(cfg: Config, conn: sqlite3.Connection, work_ids: list[str], name: str) -> list[str]:
    """The works' files inside a shared collection's folder (what taking them
    out of the collection could send to the Trash, if you say so)."""
    folder = folders(cfg).get(name)
    if folder is None or not work_ids:
        return []
    unique_ids = list(dict.fromkeys(work_ids))
    paths_map = _paths_by_work(conn, unique_ids)
    return [p for w in unique_ids for p in paths_map.get(w, ()) if _inside(p, folder)]


def collect(cfg: Config, conn: sqlite3.Connection, work_ids: list[str], names: list[str]) -> list[str]:
    """Put works in collections, with what that brings: a copy in a shared
    collection's folder, and the index updated at once. Returns the clean
    names used (a name that cannot be one is skipped)."""
    from datetime import datetime, timezone
    from . import index, ingest, records, works
    from . import scan as scanner

    used: list[str] = []
    for raw in names:
        try:
            name = collection.clean_name(raw)
        except collection.Invalid:
            continue
        if name not in used:
            used.append(name)
    if not used:
        return []

    unique_ids = list(dict.fromkeys(work_ids))
    all_works = works.load_all(cfg) if len(unique_ids) > 200 else {
        wid: w for wid in unique_ids if (w := works.load_one(cfg, wid)) is not None
    }
    wdir = works.works_dir(cfg)
    changed_cols: set[str] = set()
    for wid in unique_ids:
        work = all_works.get(wid)
        if work is None:
            continue
        dirty = False
        for name in used:
            if collection.put(work, name):
                changed_cols.add(name)
                dirty = True
        if dirty:
            records.write_json(wdir / f"{wid}.json", work)

    registry = collection.load(cfg)
    reg_dirty = False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for name in used:
        if name not in registry:
            collection.register(cfg, name, registry=registry)
            reg_dirty = True
        if name in changed_cols:
            registry[name]["touched"] = now
            reg_dirty = True
    if reg_dirty:
        collection.save(cfg, registry)

    shared_map = {n: e["folder"].strip("/") for n, e in registry.items()
                  if e.get("shared") and e.get("folder")}
    shared_targets = [name for name in used if name in shared_map]
    if shared_targets:
        copied_any = False
        with ingest.exclusive(cfg):
            for name in shared_targets:
                if copy_in(cfg, conn, unique_ids, name, shared_map=shared_map)["copied"]:
                    copied_any = True
            if copied_any:
                scanner.scan(cfg, conn)

    for wid in unique_ids:
        work = all_works.get(wid)
        if work is not None:
            index.update_collections(conn, work)
    return used
