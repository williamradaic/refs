"""Reconcile the index with what is actually on disk.

One scan answers, for every PDF: is it new, a copy of something known, the
same file under a new name or folder, an edited version, or gone?

Identity rules, in order:
  1. Same path, same size and modified-time  -> unchanged (no need to re-read it).
  2. A new path whose inode (the disk's own file ID) matches a path that just
     vanished                                -> moved or renamed.
  3. A new path whose content hash is known  -> moved (if the old path vanished)
                                                or a copy (if it is still there).
  4. Same path, different content            -> modified; the new version
                                                remembers which one it replaced.
  5. A new path whose inode matches a vanished path, but whose size or time
     differ and whose content is new         -> moved *and* modified (moved,
                                                then annotated, between scans).
"""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from . import access, config, embed, extract, index, records, safety, storage, works
from .config import WHOLE, Config


@dataclass
class ScanReport:
    """What one scan found. Lists hold stored paths."""

    seen: int = 0
    unchanged: int = 0
    added: list[str] = field(default_factory=list)       # never seen before
    restored: list[str] = field(default_factory=list)    # known content, back on disk
    copies: list[str] = field(default_factory=list)      # extra location of a known file
    moved: list[tuple[str, str]] = field(default_factory=list)   # (old path, new path)
    modified: list[str] = field(default_factory=list)    # content changed in place
    removed: list[str] = field(default_factory=list)
    online_only: list[str] = field(default_factory=list)  # not downloaded; skipped
    blocked: list[dict] = field(default_factory=list)     # could not be read (access.py)
    seconds: float = 0.0
    embedded: int = 0                                     # texts given new vectors
    embed_error: str | None = None                        # why embedding failed, if it did
    marks_counted: int = 0                                # files whose markup was counted
    finished: list[str] = field(default_factory=list)     # detected as read: left the queue

    @property
    def changes(self) -> int:
        return (len(self.added) + len(self.restored) + len(self.copies)
                + len(self.moved) + len(self.modified) + len(self.removed))


def _ensure_file(conn: sqlite3.Connection, file_hash: str, size: int, now: str,
                 known_files: set[str], supersedes: str | None = None) -> bool:
    """Make sure `files` has a row for this content. Returns True if it was new."""
    if file_hash in known_files:
        return False
    conn.execute(
        "INSERT OR IGNORE INTO files (hash, size, first_seen, supersedes) VALUES (?,?,?,?)",
        (file_hash, size, now, supersedes),
    )
    known_files.add(file_hash)
    if supersedes:
        # An edited file (say, annotated in Preview) is the same document: carry
        # over what was known about the previous version.
        conn.execute(
            "UPDATE files SET work_id=o.work_id, kind=o.kind, kind_source=o.kind_source, appendix=o.appendix "
            "FROM (SELECT work_id, kind, kind_source, appendix FROM files WHERE hash=?) AS o "
            "WHERE files.hash=?",
            (supersedes, file_hash),
        )
    return True


def _put_path(conn: sqlite3.Connection, disk: storage.DiskFile, file_hash: str, now: str) -> None:
    """Insert or update the row for one location. Context columns are filled later."""
    conn.execute(
        "INSERT INTO paths (path, hash, inode, mtime, birthtime, size, last_seen) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET hash=excluded.hash, inode=excluded.inode, "
        "mtime=excluded.mtime, birthtime=excluded.birthtime, size=excluded.size, "
        "last_seen=excluded.last_seen",
        (disk.rel, file_hash, disk.inode, disk.mtime, disk.birthtime or disk.mtime, disk.size, now),
    )


def _log(conn: sqlite3.Connection, now: str, kind: str, path: str,
         file_hash: str | None, old_path: str | None = None) -> None:
    conn.execute(
        "INSERT INTO events (ts, kind, path, old_path, hash) VALUES (?,?,?,?,?)",
        (now, kind, path, old_path, file_hash),
    )


def _recognise(cfg: Config, conn: sqlite3.Connection, appeared: set[str], local: dict[str, str]) -> None:
    """Tie an annotated PDF that a new index meets for the first time to the
    version that was read, by its opening text, which marks do not change.
    Only PDFs without a reading are opened, and only when a reading has no PDF."""
    if not appeared:
        return
    reads = records.load_all_reads_readonly(cfg)
    fresh = {h for h in appeared if h not in reads}
    if not fresh:
        return
    all_works = works.load_all_readonly(cfg)
    noted = {new for w in all_works.values() for new in w.get("versions") or ()}
    known = {row[0] for row in conn.execute("SELECT hash FROM paths")}
    known |= noted
    known |= {old for w in all_works.values() for old in (w.get("versions") or {}).values()}
    orphans = {mark: h for h, read in reads.items()
               if h not in known and (mark := (read.get("pdf") or {}).get("fingerprint"))}
    if not orphans:
        return
    where = {h: rel for rel, h in local.items()}
    for file_hash in fresh - noted:
        info = extract.read_pdf(cfg.absolute(where[file_hash]))
        if info.fingerprint and (older := orphans.get(info.fingerprint)):
            conn.execute("UPDATE files SET supersedes=? WHERE hash=? AND supersedes IS NULL", (older, file_hash))


def scan(cfg: Config, conn: sqlite3.Connection,
         progress: Callable[[int, int], None] | None = None) -> ScanReport:
    """Bring the index in line with the disk and report what changed.

    Read-only with respect to your files: it only reads PDFs and writes the index.
    `progress(done, total)` is called while files are being hashed.
    """
    started = time.monotonic()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report = ScanReport()

    # The library folder itself is not there (moved, or on a disk that is not
    # connected): what refs knows stays as it is until it is back.
    if safety.library_missing(cfg):
        report.blocked.append({"path": "", "by": "missing", "why": "not found"})
        report.seconds = time.monotonic() - started
        return report
    safety.check(cfg)                           # damaged records, conflicting copies, today's copy

    # --- Snapshot both sides -------------------------------------------------
    disk = {f.rel: f for f in storage.walk_pdfs(cfg, report.blocked)}
    known = {row["path"]: row for row in conn.execute(
        "SELECT path, hash, inode, mtime, birthtime, size FROM paths"
    )}
    known_files = {row[0] for row in conn.execute("SELECT hash FROM files")}
    report.seen = len(disk)

    # Paths in the index that are no longer on disk: either deleted, or the
    # "from" side of a move. Indexed two ways so a new path can claim one.
    # A folder that could not be read or whose watched root is disconnected says
    # nothing about its files: they stay out of `gone` so copies elsewhere cannot
    # claim them as moved.
    unseen = tuple("" if b["path"] == WHOLE else b["path"] + "/" for b in report.blocked)
    lost = [root for root in cfg.watched if not cfg.absolute(root).is_dir()]
    lost_counts: dict[str, int] = {}
    gone: set[str] = set()
    for p in set(known) - set(disk):
        if unseen and p.startswith(unseen):
            continue
        lost_root = next((r for r in lost if config.inside(p, r)), None)
        if lost_root is not None:
            lost_counts[lost_root] = lost_counts.get(lost_root, 0) + 1
            continue
        gone.add(p)
    for root in lost:
        if count := lost_counts.get(root):
            report.blocked.append({"path": root, "by": "missing", "why": "not found", "pdfs": count})
    live_hashes = {row["hash"] for p, row in known.items() if p not in gone}
    gone_by_inode = {(known[p]["inode"], known[p]["size"], known[p]["mtime"]): p for p in gone}
    # By inode alone, for a file that was moved and then edited (rule 5).
    gone_by_inode_only = {known[p]["inode"]: p for p in gone if known[p]["inode"]}
    gone_by_hash: dict[str, deque[str]] = defaultdict(deque)
    for p in gone:
        gone_by_hash[known[p]["hash"]].append(p)
    claimed: set[str] = set()   # vanished paths already matched to a new path

    # Only files that are new or changed need their content read.
    to_hash = sum(
        1 for rel, f in disk.items()
        if not f.online_only and (
            rel not in known
            or known[rel]["mtime"] != f.mtime or known[rel]["size"] != f.size
        )
    )
    hashed = 0

    def content_hash(rel: str) -> str | None:
        """None if the file cannot be read: it is reported, and the scan goes on."""
        nonlocal hashed
        try:
            digest = storage.sha256(cfg, rel)
        except OSError as error:
            digest = None
            if (found := access.refusal(rel, error)) is not None:
                report.blocked.append(found)
        hashed += 1
        if progress:
            progress(hashed, to_hash)
        return digest

    local: dict[str, str] = {}
    birthtime_backfill: list[tuple[float, str]] = []
    appeared: set[str] = set()  # contents at a path that is new and not a move

    # --- Walk the disk -------------------------------------------------------
    for rel, f in disk.items():
        old = known.get(rel)

        # Case A: a path the index already knows.
        if old is not None:
            if (old["mtime"] == f.mtime and old["size"] == f.size) or f.online_only:
                report.unchanged += 1
                if not f.online_only:
                    local[rel] = old["hash"]
                if old["birthtime"] is None and f.birthtime:
                    birthtime_backfill.append((f.birthtime, rel))
                continue
            new_hash = content_hash(rel)
            if new_hash is None:
                report.unchanged += 1        # unreadable now: what was known stands
                continue
            if new_hash != old["hash"]:
                _ensure_file(conn, new_hash, f.size, now, known_files, supersedes=old["hash"])
                _log(conn, now, "modified", rel, new_hash)
                report.modified.append(rel)
            else:
                report.unchanged += 1        # touched, but same content
            _put_path(conn, f, new_hash, now)
            live_hashes.add(new_hash)
            local[rel] = new_hash
            continue

        # Case B: a path the index has not seen.
        if f.online_only:                    # reading it would force a download
            report.online_only.append(rel)
            continue

        # B1. Same inode, size and time as a vanished path: a rename or move.
        #     The content cannot have changed, so there is no need to re-read it.
        old_path = gone_by_inode.get((f.inode, f.size, f.mtime))
        if old_path is not None and old_path not in claimed:
            file_hash = known[old_path]["hash"]
        else:
            # B2. Otherwise read the content and look the hash up.
            file_hash = content_hash(rel)
            if file_hash is None:
                continue
            q = gone_by_hash.get(file_hash)
            old_path = None
            while q:
                cand = q.popleft()
                if cand not in claimed:
                    old_path = cand
                    break

        if old_path is not None:
            claimed.add(old_path)
            conn.execute("DELETE FROM paths WHERE path=?", (old_path,))
            _put_path(conn, f, file_hash, now)
            _log(conn, now, "moved", rel, file_hash, old_path)
            report.moved.append((old_path, rel))
            live_hashes.add(file_hash)
            local[rel] = file_hash
            continue

        # B4. Same inode as a vanished path, new content: moved, then edited
        #     (annotated, say) before this scan. Without this it would look
        #     like a new paper and its old self like a deletion. The new
        #     content remembers the version it replaced, as an edit in place does.
        old_path = gone_by_inode_only.get(f.inode)
        if old_path is not None and old_path not in claimed and file_hash not in known_files:
            claimed.add(old_path)
            old_hash = known[old_path]["hash"]
            conn.execute("DELETE FROM paths WHERE path=?", (old_path,))
            _ensure_file(conn, file_hash, f.size, now, known_files, supersedes=old_hash)
            _put_path(conn, f, file_hash, now)
            _log(conn, now, "moved", rel, old_hash, old_path)
            _log(conn, now, "modified", rel, file_hash)
            report.moved.append((old_path, rel))
            report.modified.append(rel)
            live_hashes.add(file_hash)
            local[rel] = file_hash
            continue

        # B3. Not a move. New content, a copy, or known content coming back.
        is_new_content = _ensure_file(conn, file_hash, f.size, now, known_files)
        has_other = (not is_new_content) and (file_hash in live_hashes)
        _put_path(conn, f, file_hash, now)
        live_hashes.add(file_hash)
        appeared.add(file_hash)
        local[rel] = file_hash
        if is_new_content:
            kind, bucket = "added", report.added
        elif has_other:
            kind, bucket = "copy", report.copies
        else:
            kind, bucket = "restored", report.restored
        _log(conn, now, kind, rel, file_hash)
        bucket.append(rel)

    if birthtime_backfill:
        conn.executemany("UPDATE paths SET birthtime=? WHERE path=?", birthtime_backfill)

    # --- Whatever vanished and was not claimed by a move is gone -------------
    # The `files` row stays: if the same content reappears it is recognised.
    removed = sorted(gone - claimed)
    if removed:
        conn.executemany("DELETE FROM paths WHERE path=?", [(p,) for p in removed])
        conn.executemany("INSERT INTO events (ts, kind, path, old_path, hash) VALUES (?,?,?,?,?)",
                         [(now, "removed", p, None, known[p]["hash"]) for p in removed])
        report.removed.extend(removed)

    # --- A removed paper whose PDF is back returns as it was (works.py) -------
    works.restore(cfg, conn, appeared)
    _recognise(cfg, conn, appeared, local)

    # --- Your markup in files not counted yet (reading.py) --------------------
    report.marks_counted = index.count_marks(cfg, conn, local)

    # --- Recompute contexts, name guesses, kinds, read status and search -----
    finished, note_text, hl_text = index._refresh_derived_with_aux(cfg, conn)
    report.finished = [f"{w['citekey']}: {w['meta'].get('title') or ''}" for w in finished]
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('last_scan', ?)", (now,))
    # Keep the events log bounded so index.db does not grow unbounded.
    conn.execute(
        "DELETE FROM events WHERE rowid <= (SELECT rowid FROM events ORDER BY rowid DESC LIMIT 1 OFFSET 5000)"
    )
    conn.commit()

    # --- Vectors for semantic search: only what is new or changed -------------
    # A failure here (say, no network for the first model download) must not
    # spoil the scan: keyword search works without vectors.
    try:
        report.embedded = embed.refresh(cfg, conn, note_text=note_text, hl_text=hl_text)
        conn.commit()
    except Exception as error:                       # noqa: BLE001
        conn.rollback()
        report.embed_error = f"{type(error).__name__}: {error}"

    report.seconds = time.monotonic() - started
    return report
