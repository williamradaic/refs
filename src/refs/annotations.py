"""Annotations across a paper's copies: who marked which copy, and how recently.

A paper can sit in the library and, as a recorded copy, in a folder shared
with coauthors (shared.py). Each copy gathers its own highlights and notes:
yours in the library copy, a coauthor's in the shared one. The index keeps,
per file, everyone's marks by author and the newest mark's date (reading.survey,
counted with the scan). From that, each copy of a paper gets a line on the page
("library copy: your marks on 14 pages, last 12 Nov · bets copy: 6 marks by a
coauthor, last 18 Nov ⚑") and a flag when another copy has newer marks, or
marks the library copy lacks.

Read status already counts your marks on any copy (index._detect_reading).
Bringing the marks over is `pull` below (the pull merge).
"""

from __future__ import annotations

import itertools
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import PurePosixPath

from . import library, pdf, pdfmarks, shared, storage
from .config import Config


def copies(cfg: Config, conn: sqlite3.Connection, work_id: str) -> list[dict]:
    """Each file of a work on disk, library copy first: where it is, your
    marks, others' marks, the newest mark's date, and whether to flag it."""
    me = {name.strip().lower() for name in cfg.annotation_authors}
    shared_map = shared.folders(cfg)
    rows = conn.execute(
        "SELECT p.path, p.mtime, p.context, f.hash, f.marked_pages, f.marks, f.marks_by, f.marks_latest "
        "FROM paths p JOIN files f ON f.hash = p.hash WHERE f.work_id = ? AND f.appendix IS NULL ORDER BY p.path",
        (work_id,)).fetchall()
    found = []
    for row in rows:
        by = json.loads(row["marks_by"] or "{}")
        total = sum(by.values())
        # A mark with no date of its own: the file's own time stands in.
        latest = row["marks_latest"] or (
            datetime.fromtimestamp(row["mtime"], timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
            if total and row["mtime"] else None)
        in_shared = shared.collection_at(cfg, row["path"], shared_map)
        found.append({
            "path": row["path"], "hash": row["hash"],
            "where": "library" if library.holds(cfg, row["path"])
                     else f"#{in_shared}" if in_shared else (row["context"] or ""),
            "shared": in_shared,
            "your_pages": row["marked_pages"], "your_marks": row["marks"],
            "others": {a: n for a, n in by.items() if a.strip().lower() not in me},
            "by_author": by, "latest": latest if total else None,
            "flag": None,
        })
    found.sort(key=lambda c: c["where"] != "library")
    lib = next((c for c in found if c["where"] == "library"), None)
    if lib is None:
        return found
    for copy in found:
        if copy is lib or copy["hash"] == lib["hash"] or not copy["latest"]:
            continue
        lacking = [a for a, n in copy["by_author"].items() if n > lib["by_author"].get(a, 0)]
        newer = lib["latest"] is None or copy["latest"] > lib["latest"]
        if lacking:
            names = ", ".join(a or "no name" for a in lacking[:3])
            copy["flag"] = f"marks the library copy lacks ({names})"
        elif newer:
            copy["flag"] = "newer marks than the library copy"
    return found


# --- Bringing marks over: the pull merge ----------------------------------------------------
# "Bring annotations from the bets copy": each mark in that copy that the
# library copy lacks is copied into the library copy, with its author,
# text, look and dates. Matching: the mark's own id (/NM) with its page,
# kind and author, else page + kind + author + position. Only the library copy is written, after a copy
# of it is kept in refs' folder. Deletions do not travel (a mark removed in
# one copy is not removed in the other). GoodNotes or Notability ink that never reached
# the PDF cannot be seen.

QUIET_SECONDS = 300          # a file changed this recently may still be syncing


class Refused(Exception):
    """A merge refs will not do; the message says why."""


def _key(mark: pdf.Mark) -> tuple:
    """A mark without a usable id: page, kind, author and position (two people
    highlighting the same passage made two marks)."""
    return (mark.page, mark.kind, mark.author.strip().lower(), *map(round, mark.rect))


def _ident(mark: pdf.Mark) -> tuple | None:
    """A mark by its id. The id alone is not enough: some programs number marks
    per file ("fitz-A0"), so two copies can share one for different marks.
    With its page, kind and author it is."""
    return (mark.page, mark.kind, mark.author.strip().lower(), mark.id) if mark.id else None


def pull(cfg: Config, conn: sqlite3.Connection, work_id: str, source: str, *, into: str | None = None,
         now: float | None = None) -> dict:
    """Bring the marks of one copy of a paper (`source`, a path) into its
    library copy, or into another copy of it (`into`: the one the Copies
    review keeps). Returns {"added", "skipped" (marks that could not be read),
    "backup" (the library copy as it was, under refs' folder) or None}.
    Refused when there is no library copy, when the two are different
    versions (their pages do not line up), or when either changed in the last
    few minutes (a syncing app may still be syncing: a write now could make a
    conflicted copy)."""
    import time

    from pypdf import PdfReader

    paths = library.paths_of(conn, work_id)
    target = into or library.copy_of(cfg, paths)
    if target is None:
        raise Refused("the paper has no copy in the library folder to bring marks into")
    if target not in paths:
        raise Refused("that is not a copy of this paper")
    if source not in paths or source == target:
        raise Refused("that is not another copy of this paper")
    now = time.time() if now is None else now
    for rel in (source, target):
        if now - cfg.absolute(rel).stat().st_mtime < QUIET_SECONDS:
            raise Refused(f"{PurePosixPath(rel).name} changed in the last few minutes; try again once "
                          "it has finished syncing")
    source_abs, target_abs = cfg.absolute(source), cfg.absolute(target)
    try:
        with pdf.open(source_abs) as src, pdf.open(target_abs) as dst:
            if src.page_count != dst.page_count:
                raise Refused(f"the copies are different versions ({src.page_count} and {dst.page_count} pages); "
                              "their marks cannot be lined up")
            missing = []
            for number in range(src.page_count):
                if theirs := src.marks(number):
                    ours = dst.marks(number)
                    have = {_ident(m) for m in ours} - {None} | {_key(m) for m in ours}
                    missing += [m for m in theirs if _ident(m) not in have and _key(m) not in have]
        if not missing:
            return {"added": 0, "skipped": 0, "backup": None}
        added = 0
        writer = pdfmarks.Writer(target_abs)
        with source_abs.open("rb") as handle:
            reader = PdfReader(handle)
            for number, marks in itertools.groupby(missing, key=lambda m: m.page):
                originals = pdfmarks.page_marks(reader, number)
                for mark in marks:
                    if mark.index < len(originals) and originals[mark.index].get("/Subtype") == f"/{mark.kind}":
                        writer.copy(number, originals[mark.index])
                        added += 1
        skipped = len(missing) - added
        if not added:
            return {"added": 0, "skipped": skipped, "backup": None}
        # Keep the library copy as it was, then write it in place.
        from . import notes, works
        work = works.load_one(cfg, work_id) or {}
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        safe_name = notes.stem(work.get("citekey") or work_id)
        backup = f"{cfg.state_dir}/annotation-backups/{safe_name}-{stamp}.pdf"
        cfg.absolute(backup).parent.mkdir(parents=True, exist_ok=True)
        storage.copy_file(target_abs, cfg.absolute(backup))
        writer.save()
        return {"added": added, "skipped": skipped, "backup": backup}
    except pdfmarks.Locked:
        raise Refused(f"{PurePosixPath(target).name} is protected against changes, so marks "
                      "cannot be added to it") from None
    except (Refused, OSError):
        raise
    except Exception as error:                           # noqa: BLE001 (damaged in one of many ways)
        raise Refused(f"the PDFs could not be read or written ({error})") from error
