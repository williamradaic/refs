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

import shutil
import sqlite3
from pathlib import Path

from . import index, records, rename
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
    kept_hashes = set(_review(cfg)["kept_copies"])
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
    review = _review(cfg)
    kept = review["kept_copies"]
    kept_set = set(kept)
    changed = False
    for h in file_hashes:
        if h and h not in kept_set:
            kept.append(h)
            kept_set.add(h)
            changed = True
    if changed:
        records.write_json(_review_path(cfg), review)


def unkeep_copies(cfg: Config, file_hash: str) -> None:
    """Undo `keep_copies`: the set comes back to the Review queue."""
    review = _review(cfg)
    if file_hash in review["kept_copies"]:
        review["kept_copies"].remove(file_hash)
        records.write_json(_review_path(cfg), review)


def trash(cfg: Config, conn: sqlite3.Connection, rel: str, *, other_version_ok: bool = False) -> Path:
    """Move one copy of a file to the macOS Trash. Returns where it went.

    Refused for the last copy of a file and inside managed folders. With
    `other_version_ok` (a recommendation of keep.py), the last copy of one
    version may go while the paper keeps a file of another version (a working
    paper next to the published article); never the paper's last file. The
    file keeps its name in the Trash, so it can be dragged back.
    """
    file_hash = _hash_of(conn, rel)
    others = conn.execute("SELECT COUNT(*) FROM paths WHERE hash=? AND path<>?",
                          (file_hash, rel)).fetchone()[0]
    if others == 0 and other_version_ok:
        others = conn.execute(
            "SELECT COUNT(*) FROM paths p JOIN files f ON f.hash = p.hash WHERE p.path<>? AND f.work_id = "
            "(SELECT work_id FROM files WHERE hash=? AND work_id IS NOT NULL) "
            # An appendix is not another version of the paper, nor the other way round.
            "AND (f.appendix IS NULL) = (SELECT appendix IS NULL FROM files WHERE hash=?)", (rel, file_hash, file_hash)).fetchone()[0]
    if others == 0:
        raise Refused("this is the only copy, and the last one is never trashed")
    if reason := rename.blocked_reason(cfg, rel):
        raise Refused(f"this file is left alone: {reason}")
    return rename.to_trash(cfg.absolute(rel))


# --- Folders ------------------------------------------------------------------------------

def _folder_allowed(cfg: Config, folder: str) -> str | None:
    """Why refs cannot put a PDF in `folder`, or None if it can."""
    if folder == cfg.state_dir or folder.startswith(cfg.state_dir + "/"):
        return "that folder holds the library's own records"
    return rename._folder_blocked(cfg, folder)


def make_folder(cfg: Config, folder: str, *, anywhere: bool = False) -> str:
    """Create `folder` (library-relative), with any missing folders above it,
    for a project. Returns the cleaned path.

    Only inside the watched folders, never in a managed folder (overleaf, Git
    repositories, ...) or refs' own. Names that start with "." or contain ".."
    are refused, so nothing can point outside the library.
    `anywhere` lifts the first limit for a shared project's folder, which
    is watched because it is shared.
    """
    parts = [p.strip() for p in folder.strip().strip("/").split("/")]
    if not parts or any(not p or p.startswith(".") for p in parts):
        raise Refused("folder names cannot be empty or start with a dot")
    if any(ch in p for p in parts for ch in ("\\", ":", "\0")):
        raise Refused("folder names cannot contain \\, : or control characters")
    clean = "/".join(parts)
    if not anywhere and not any(clean.startswith(root + "/") for root in cfg.watched):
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
    import json
    from datetime import datetime, timezone

    unique_paths = list(dict.fromkeys(paths))
    if not unique_paths:
        return [], []
    folder = folder.strip("/")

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

    # Batch-fetch hashes for all paths in one query.
    placeholders = ",".join("?" * len(unique_paths))
    hash_by_path = dict(conn.execute(
        f"SELECT path, hash FROM paths WHERE path IN ({placeholders})", unique_paths
    ).fetchall())
    journal_lines: list[str] = []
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
            shutil.copy2(source, target)                 # keeps the modification time
            kept_hashes.append(file_hash)
            new_rel = f"{folder}/{source.name}"
            journal_lines.append(json.dumps({
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "from": rel, "to": new_rel, "hash": file_hash, "action": "copy",
            }, ensure_ascii=False) + "\n")
            done.append((rel, new_rel))
        except Refused as error:
            refused.append((rel, str(error)))
        except OSError as error:                     # e.g. the file vanished meanwhile
            refused.append((rel, f"{type(error).__name__}: {error}"))

    rename.journal_many(cfg, journal_lines)
    if kept_hashes:
        keep_copies_many(cfg, kept_hashes)
    return done, refused
