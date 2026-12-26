"""The only module that touches the files in the library.

Everything else works with stored paths ("Research/.../x.pdf", see config.py).
Keeping file access in one place is what would let a hosted version swap the
local folder for the Dropbox API later without rewriting the rest.
"""

from __future__ import annotations

import errno
import hashlib
import mmap
import os
import re
import shutil
import stat
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import access
from .config import WHOLE, Config

# macOS marks online-only cloud files ("dataless") with this flag. Reading one
# forces a download, so the scanner leaves them alone.
SF_DATALESS = 0x40000000
# Folders that the Mac shows as one file: nothing in them is yours to file.
BUNDLES = (".app", ".photoslibrary", ".bundle")


@dataclass(frozen=True)
class DiskFile:
    """One PDF found on disk, with the facts needed to detect changes cheaply."""

    rel: str        # its stored path, forward slashes, NFC-normalised
    inode: int      # the file's ID on this disk: survives rename and move
    mtime: float    # last-modified time
    size: int
    online_only: bool = False
    birthtime: float = 0.0   # file creation time on macOS (falls back to mtime)


def _normalise(rel: str) -> str:
    # macOS can hand back accented names in a decomposed form; store one form
    # (NFC) so "kőszegi" always compares equal to itself.
    return rel if rel.isascii() else unicodedata.normalize("NFC", rel)


def walk_pdfs(cfg: Config, blocked: list[dict] | None = None) -> Iterator[DiskFile]:
    """Yield every PDF under the watched folders, skipping ignored folders.

    Folders that exist but cannot be read (macOS refused, say) are added to
    `blocked` (access.refusal): what is in them is unknown, not gone."""
    # Never entered or read: the app's own state folder, excluded paths
    # (folders or single files). A watched folder inside an excluded one (a
    # shared collection's) is still walked: only folders met on the way down
    # are checked.
    skipped = {str(cfg.absolute(rel)) for rel in [cfg.state_dir, *cfg.exclude_paths]}
    ignore_dirs = cfg.ignore_dirs
    need_sep_replace = os.sep != "/"
    visited: set[str] = set()

    for root in cfg.watched:
        top = cfg.absolute(root)
        top_key = os.path.normpath(str(top))
        if top_key in visited:
            continue
        if not os.path.isdir(top):
            visited.add(top_key)
            _refused(cfg, str(top), access.check(top, root), blocked)
            continue
        # A file's stored path is the folder's, and what comes after it on disk.
        start = "" if root == WHOLE else root + "/"
        prefix_len = len(str(top).rstrip(os.sep)) + 1
        # Iterative os.scandir with follow_symlinks=False: avoids discarding
        # DirEntry objects (like os.walk does) and avoids per-file os.path.relpath.
        stack = [top_key]
        while stack:
            folder = stack.pop()
            if folder in visited:
                continue
            visited.add(folder)
            try:
                with os.scandir(folder) as entries:
                    subdirs: list[str] = []
                    for entry in entries:
                        name = entry.name
                        full = entry.path
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue                   # vanished mid-scan
                        mode = st.st_mode
                        if stat.S_ISDIR(mode):
                            # With the whole base folder watched: what syncing apps
                            # and the Mac keep there is not yours.
                            if root == WHOLE and (name.startswith(".") or name.endswith(BUNDLES)):
                                continue
                            if name.lower() not in ignore_dirs and full not in skipped and full not in visited:
                                subdirs.append(full)
                            continue
                        if not stat.S_ISREG(mode):
                            continue                   # symlink or something odd
                        if name.startswith("._") or not name.lower().endswith(".pdf"):
                            continue
                        if full in skipped:            # a single excluded file
                            continue
                        rel = start + full[prefix_len:]
                        if need_sep_replace:
                            rel = rel.replace(os.sep, "/")
                        yield DiskFile(
                            rel=_normalise(rel),
                            inode=st.st_ino,
                            mtime=st.st_mtime,
                            size=st.st_size,
                            online_only=bool(getattr(st, "st_flags", 0) & SF_DATALESS),
                            birthtime=getattr(st, "st_birthtime", st.st_mtime),
                        )
                    if subdirs:
                        # Push in reverse sorted order for deterministic traversal.
                        subdirs.sort(reverse=True)
                        stack.extend(subdirs)
            except OSError as error:
                _refused(cfg, folder, access.refusal(folder, error), blocked)
                continue


def _refused(cfg: Config, folder: str, found: dict | None, blocked: list[dict] | None) -> None:
    """Note a folder that could not be read, by its stored path."""
    if found is not None and blocked is not None:
        blocked.append({**found, "path": cfg.relative(folder)})


def sha256(cfg: Config, rel: str) -> str:
    """Content hash of a file: the file's identity, independent of its name."""
    with cfg.absolute(rel).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# How much of the end of a PDF to search for its end marker first.
TAIL_BYTES = 4096


_END_RE = re.compile(rb"startxref\s+(\d{1,12})\s+%%EOF")


def whole_pdf(path: Path) -> bool:
    """Is a PDF fully written? It starts as one and has the end marker "%%EOF"
    at its end. Some programs and websites add data after it, so one further up
    counts too if it says where the file's table is. (A PDF made for the web has
    a marker near its start, in a download cut short as well, that says 0.)"""
    try:
        with path.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                return False
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - TAIL_BYTES))
            if b"%%EOF" in handle.read():
                return True
            with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as content:
                return any(int(m[1]) > 0 for m in _END_RE.finditer(content))
    except (OSError, ValueError):
        return False


# --- Putting files in place ----------------------------------------------------------
# A PDF appears in a folder whole or not at all, also when the disk fills up or
# refs is stopped halfway: it is written under a hidden name first.

def _hidden(target: Path) -> Path:
    return target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def write_file(content: bytes, target: Path) -> None:
    temporary = _hidden(target)
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def copy_file(source: Path, target: Path) -> None:
    """Copy a file, keeping its modification time."""
    temporary = _hidden(target)
    try:
        shutil.copy2(source, temporary)
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def move_file(source: Path, target: Path) -> None:
    """Move a file; to another disk, that is a copy and then a removal."""
    try:
        os.rename(source, target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        copy_file(source, target)
        source.unlink()
