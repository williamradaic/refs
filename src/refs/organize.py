"""Copies of a PDF: into a folder shared with coauthors, and identical ones.

* Copies: the same PDF stored in more than one place. Each extra copy can be
  moved to the Trash (never the last one), or the set can be marked as kept on
  purpose, which takes it out of the Copies review (and can be un-kept).
* Copying library files into the folder of a shared project (shared.py). The
  original stays put. Every copy is journaled like a rename, so
  `refs rename --undo` sends it to the Trash.
* New folder: create the folder of a project.

Files that other tools manage (Overleaf, Git repositories) are never moved or
trashed, and nothing is ever put into their folders.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import config, index, records, rename
from .config import Config


class Refused(Exception):
    """An action refs will not take; the message says why."""


def _review_path(cfg: Config) -> Path:
    # Synced with the other records, so a "kept" decision holds on every Mac.
    return cfg.absolute(cfg.state_dir) / "review.json"


def _review(cfg: Config) -> dict:
    return records.read_json(_review_path(cfg)) or {"kept_copies": []}


def _hash_of(conn: sqlite3.Connection, rel: str) -> str:
    row = conn.execute("SELECT hash FROM paths WHERE path=?", (rel,)).fetchone()
    if row is None:
        raise Refused("that file is not in the index (rescan with R?)")
    return row["hash"]


# --- Identical copies -----------------------------------------------------------------

def copies_split(cfg: Config, conn: sqlite3.Connection, *,
                 items: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """Return `(to_review, kept_on_purpose)` duplicate sets in a single pass."""
    from . import shared                                # shared.py uses this module
    kept_hashes = set(_review(cfg).get("kept_copies") or ())
    shared_folders = shared.folders(cfg)
    pool = index.search(conn, [], {}, limit=None) if items is None else items
    active: list[dict] = []
    kept: list[dict] = []
    for item in pool:
        locs = item["locations"]
        if len(locs) < 2:
            continue
        paths = [loc["path"] for loc in locs]
        if shared.recorded(cfg, paths, item.get("collections") or [], shared_folders):
            continue
        (kept if item["hash"] in kept_hashes else active).append(item)
    return active, kept


def copies(cfg: Config, conn: sqlite3.Connection, *, kept: bool = False,
           items: list[dict] | None = None) -> list[dict]:
    """Files stored in more than one place: the sets still to review, or with
    `kept=True` the sets you marked as on purpose (so they can be un-kept).

    A library copy plus copies in the shared folders of collections the paper
    is in (shared.py) is how it should be, so such a set is never listed.
    """
    active, kept_list = copies_split(cfg, conn, items=items)
    return kept_list if kept else active


def keep_copies(cfg: Config, file_hash: str) -> None:
    keep_copies_many(cfg, [file_hash])


def keep_copies_many(cfg: Config, file_hashes: list[str]) -> None:
    if not file_hashes:
        return
    rpath = _review_path(cfg)
    with records.turn(rpath.parent):
        review = _review(cfg)
        kept = review.setdefault("kept_copies", [])
        kept_set = set(kept)
        changed = False
        for h in file_hashes:
            if h and h not in kept_set:
                kept.append(h)
                kept_set.add(h)
                changed = True
        if changed:
            records.write_json(rpath, review, new=not isinstance(review, records.Loaded))


def unkeep_copies(cfg: Config, file_hash: str) -> None:
    """Undo `keep_copies`: the set comes back to the Review queue."""
    rpath = _review_path(cfg)
    with records.turn(rpath.parent):
        review = _review(cfg)
        kept = review.setdefault("kept_copies", [])
        if file_hash in kept:
            kept.remove(file_hash)
            records.write_json(rpath, review, new=not isinstance(review, records.Loaded))


def trash(cfg: Config, conn: sqlite3.Connection, rel: str, *, other_version_ok: bool = False) -> Path:
    """Move one copy of a file to the macOS Trash. Returns where it went.

    Refused for the last copy of a file and inside managed folders. With
    `other_version_ok` (a recommendation of keep.py), the last copy of one
    version may go while the paper keeps a file of another version (a working
    paper next to the published article); never the paper's last file. The
    file keeps its name in the Trash, so it can be dragged back.
    """
    file_hash = _hash_of(conn, rel)
    rows = conn.execute(
        "SELECT path FROM paths WHERE hash=? AND path<>?", (file_hash, rel)
    ).fetchall()
    has_other = any(cfg.absolute(p).exists() for (p,) in rows)
    if not has_other and other_version_ok:
        rows = conn.execute(
            "SELECT p.path FROM paths p JOIN files f ON f.hash = p.hash WHERE p.path<>? AND f.work_id = "
            "(SELECT work_id FROM files WHERE hash=? AND work_id IS NOT NULL) "
            # An appendix is not another version of the paper, nor the other way round.
            "AND (f.appendix IS NULL) = (SELECT appendix IS NULL FROM files WHERE hash=?)",
            (rel, file_hash, file_hash),
        ).fetchall()
        has_other = any(cfg.absolute(p).exists() for (p,) in rows)
    if not has_other:
        raise Refused("this is the only copy, and the last one is never trashed")
    if reason := rename.blocked_reason(cfg, rel):
        raise Refused(f"this file is left alone: {reason}")
    source = cfg.absolute(rel)
    if not source.exists():
        raise Refused("that file is no longer on disk")
    trashed = rename.to_trash(source)
    try:
        conn.execute("DELETE FROM paths WHERE path=?", (rel,))
        conn.commit()
    except sqlite3.Error:
        pass
    return trashed


# --- Folders ------------------------------------------------------------------------------

def _folder_allowed(cfg: Config, folder: str) -> str | None:
    """Why refs cannot put a PDF in `folder`, or None if it can."""
    if folder == cfg.state_dir or folder.startswith(cfg.state_dir + "/"):
        return "that folder holds the library's own records"
    return rename._folder_blocked(cfg, folder)


def make_folder(cfg: Config, folder: str, *, anywhere: bool = False) -> str:
    """Create `folder` (a stored path, config.py), with any missing folders above it,
    for a project. Returns the cleaned path.

    Only inside the watched folders, never in a managed folder (overleaf, Git
    repositories, ...) or refs' own. Names that start with "." or contain ".."
    are refused, so nothing can point elsewhere.
    `anywhere` lifts the first limit for a shared project's folder, which
    is watched because it is shared.
    """
    folder = config.stored(folder.strip(), cfg.base)
    top = next((start for start in config.OUTSIDE if folder.startswith(start)), "")
    parts = [p.strip() for p in folder.removeprefix(top).split("/")]
    if not parts or any(not p or p.startswith(".") for p in parts):
        raise Refused("folder names cannot be empty or start with a dot")
    if any(ch in p for p in parts for ch in ("\\", ":", "\0")):
        raise Refused("folder names cannot contain \\, : or control characters")
    clean = top + "/".join(parts)
    if not anywhere and (clean in cfg.watched or not cfg.is_watched(clean)):
        raise Refused("new folders go inside one of the watched folders")
    if reason := _folder_allowed(cfg, clean):
        raise Refused(f"cannot create a folder there: {reason}")
    target = cfg.absolute(clean)
    if target.exists() and not target.is_dir():
        raise Refused(f"{clean} exists and is not a folder")
    target.mkdir(parents=True, exist_ok=True)
    return clean


# --- Copying into a folder -----------------------------------------------------------------

def copy_many(cfg: Config, conn: sqlite3.Connection, paths: list[str],
              folder: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Copy PDFs into `folder`, for a folder that coauthors see. Each file is
    tried on its own, so one refusal (a name already there, say) does not stop
    the rest. Returns ([(path, new path)], [(path, why it was refused)]). Every
    copy is one journal entry, so undoing len(done) steps reverses them all.
    The originals may be in a managed folder: they are only read. The pairs are
    marked as kept on purpose, so they do not turn up under Copies.
    """
    unique_paths = list(dict.fromkeys(paths))
    if not unique_paths:
        return [], []
    folder = folder.rstrip("/")

    # Validate destination folder once instead of per file.
    dest_err: str | None = None
    if not cfg.is_watched(folder):
        dest_err = "that folder is outside the watched folders"
    elif reason := _folder_allowed(cfg, folder):
        dest_err = f"cannot copy into that folder: {reason}"
    else:
        target_dir = cfg.absolute(folder)
        if not target_dir.is_dir():
            dest_err = "that folder does not exist"
    if dest_err is not None:
        return [], [(rel, dest_err) for rel in unique_paths]

    # Batch-fetch hashes for all paths in chunked queries.
    hash_by_path: dict[str, str] = {}
    for start in range(0, len(unique_paths), 500):
        chunk = unique_paths[start:start + 500]
        placeholders = ",".join("?" * len(chunk))
        hash_by_path.update(conn.execute(
            f"SELECT path, hash FROM paths WHERE path IN ({placeholders})", chunk
        ).fetchall())
    kept_hashes: list[str] = []
    done, refused = [], []

    for rel in unique_paths:
        try:
            file_hash = hash_by_path.get(rel)
            if file_hash is None:
                raise Refused("that file is not in the index (rescan with R?)")
            source = cfg.absolute(rel)
            target = target_dir / source.name
            if target.exists():
                raise Refused(f"{folder} already has a file called {source.name}")
            new_rel = f"{folder}/{source.name}"
            rename.relocate(cfg, rel, new_rel, file_hash, "copy")
            kept_hashes.append(file_hash)
            done.append((rel, new_rel))
        except Refused as error:
            refused.append((rel, str(error)))
        except OSError as error:                     # e.g. the file vanished meanwhile
            refused.append((rel, f"{type(error).__name__}: {error}"))

    if kept_hashes:
        keep_copies_many(cfg, kept_hashes)
    return done, refused
