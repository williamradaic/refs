"""Importing a folder, once: finding the papers in any folder on this Mac, and
copying the ones you tick into the library.

For a folder refs should not follow: a course's files, an old project, a disk
from another computer. Every PDF in it, however deep, is judged on this Mac and
for free, as in Downloads (downloads.judge). Nothing in the folder is changed,
and nothing is remembered about it: refs does not look there again.

Folders you keep from refs or from the AI (exclude_paths, no_llm) are left out,
because a copy in the library would lose that protection.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import time
from pathlib import Path

from . import access, downloads, organize, storage
from .config import Config

LIMIT = 2000            # PDFs looked at in one folder, at most
SECONDS = 3.0           # how long one listing reads new PDFs before it answers


class Refused(organize.Refused):
    """An import refs will not make; the message says why."""


def _top(cfg: Config, folder: str, *, library: bool = False) -> Path:
    if not folder.strip():
        raise Refused("choose a folder")
    top = Path(folder).expanduser()
    if not top.is_absolute():
        raise Refused("give the folder's full path")
    top = top.resolve()
    if (found := access.check(top, str(top))) is not None:
        raise Refused(f"macOS does not let refs read {top}: {found['why']}")
    if not top.is_dir():
        raise Refused(f"there is no folder at {top}")
    own = cfg.absolute(cfg.library).resolve()
    if not library and (top == own or own in top.parents):
        raise Refused("that is the library folder: its papers are here already")
    if _inside(str(top), _private(cfg)):
        raise Refused("that folder is private (Settings, Privacy): its PDFs would lose that in the library")
    return top


def _private(cfg: Config) -> list[str]:
    return [str(cfg.absolute(rel).resolve()) for rel in [cfg.state_dir, *cfg.exclude_paths, *cfg.no_llm]]


def _inside(path: str, folders: list[str]) -> bool:
    return any(path == f or path.startswith(f + os.sep) for f in folders)


def _pdfs(cfg: Config, top: Path, *, library: bool = False,
          limit: int | None = None) -> list[tuple[Path, os.stat_result]]:
    """Every PDF under `top`, by folder and name, but for private folders and
    (unless `library`) the library folder. Links are not followed."""
    skipped = _private(cfg) if library else [*_private(cfg), str(cfg.absolute(cfg.library).resolve())]
    out, stack = [], [str(top)]
    while stack:
        if limit is not None and len(out) >= limit:
            break
        folder = stack.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue                                    # not readable: the rest still counts
        subdirs: list[str] = []
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                if entry.name.lower() not in cfg.ignore_dirs and not entry.name.startswith(".") \
                        and not _inside(entry.path, skipped):
                    subdirs.append(entry.path)
            elif stat.S_ISREG(st.st_mode) and entry.name.lower().endswith(".pdf") \
                    and not entry.name.startswith("._") and not _inside(entry.path, skipped):
                out.append((Path(entry.path), st))
                if limit is not None and len(out) >= limit:
                    break
        if subdirs and (limit is None or len(out) < limit):
            stack.extend(reversed(subdirs))
    return sorted(out, key=lambda found: (str(found[0].parent), found[0].name))


def listing(cfg: Config, conn: sqlite3.Connection, folder: str, *, seconds: float = SECONDS) -> dict:
    """The PDFs in `folder`, each with its verdict and, when the library has the
    same file, where it is. A large folder takes several calls: each reads new
    PDFs for a few seconds, and `unseen` says how many are left."""
    top = _top(cfg, folder)
    found = _pdfs(cfg, top, limit=LIMIT + 1)
    until, seen, unseen = time.monotonic() + seconds, [], 0
    for path, st in found[:LIMIT]:
        looked = downloads._seen_get((str(path), st.st_size, st.st_mtime_ns))
        if looked is None and time.monotonic() > until:
            unseen += 1
            continue
        try:
            file_hash, verdict = looked or downloads._look(path, st)
        except OSError:
            continue                                    # gone meanwhile
        seen.append((path, file_hash, verdict))
    known = downloads._known_map(conn, {file_hash for _, file_hash, _ in seen})
    items, first = [], set()
    for path, file_hash, verdict in seen:
        if file_hash in first:                          # the same file twice in the folder: once is enough
            continue
        first.add(file_hash)
        items.append({"path": str(path), "name": path.name, "folder": str(path.parent.relative_to(top)),
                      "kind": verdict.kind, "why": verdict.why, "in_refs": known.get(file_hash)})
    return {"folder": str(top), "name": top.name, "items": items, "unseen": unseen,
            "more": max(0, len(found) - LIMIT)}


def take(cfg: Config, conn: sqlite3.Connection, folder: str, paths: list[str]) -> dict:
    """Copy the PDFs at `paths`, all inside `folder`, into the library folder.
    Returns {"taken": [new path], "known": [(path, library path)], "refused": [(path, why)]}.
    The caller holds the ingest lock and starts the reading."""
    top = _top(cfg, folder)
    rel_dir, target_dir = downloads.destination(cfg)
    there = {str(path): st for path, st in _pdfs(cfg, top)}
    taken, known, refused, batch = [], [], [], set()
    for path in dict.fromkeys(paths):
        if path not in there:
            refused.append((path, "no longer in that folder"))
            continue
        try:
            file_hash, whole = downloads._hash_and_complete(Path(path))
            if not whole:
                refused.append((path, "not a whole PDF"))
            elif (rel := downloads._known(conn, file_hash)) or file_hash in batch:
                known.append((path, rel))
            else:
                target = downloads._free_name(target_dir, Path(path).name)
                storage.copy_file(Path(path), target)
                batch.add(file_hash)
                taken.append(f"{rel_dir}/{target.name}")
        except OSError as error:
            refused.append((path, f"{type(error).__name__}: {error}"))
    return {"taken": taken, "known": known, "refused": refused}
