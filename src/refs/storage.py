"""The only module that touches files under the Dropbox root.

Everything else works with Dropbox-relative paths ("Research/.../x.pdf").
Keeping file access in one place is what would let a hosted version swap the
local folder for the Dropbox API later without rewriting the rest.
"""

from __future__ import annotations

import hashlib
import os
import stat
import unicodedata
from dataclasses import dataclass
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

    rel: str        # Dropbox-relative path, forward slashes, NFC-normalised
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
    root_prefix = str(cfg.dropbox_root).rstrip(os.sep) + os.sep
    prefix_len = len(root_prefix)
    need_sep_replace = os.sep != "/"

    for root in cfg.watched:
        top = cfg.absolute(root)
        if not os.path.isdir(top):
            _refused(cfg, str(top), access.check(top, root), blocked)
            continue
        # Iterative os.scandir with follow_symlinks=False: avoids discarding
        # DirEntry objects (like os.walk does) and avoids per-file os.path.relpath.
        stack = [str(top)]
        while stack:
            folder = stack.pop()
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
                            # With the whole library folder watched: what syncing apps
                            # and the Mac keep there is not yours.
                            if root == WHOLE and (name.startswith(".") or name.endswith(BUNDLES)):
                                continue
                            if name.lower() not in ignore_dirs and full not in skipped:
                                subdirs.append(full)
                            continue
                        if not stat.S_ISREG(mode):
                            continue                   # symlink or something odd
                        if name.startswith("._") or not name.lower().endswith(".pdf"):
                            continue
                        if full in skipped:            # a single excluded file
                            continue
                        rel = full[prefix_len:] if full.startswith(root_prefix) \
                            else os.path.relpath(full, cfg.dropbox_root)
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
    """Note a folder that could not be read, by its library-relative path."""
    if found is not None and blocked is not None:
        blocked.append({**found, "path": _normalise(os.path.relpath(folder, cfg.dropbox_root))})


def sha256(cfg: Config, rel: str) -> str:
    """Content hash of a file: the file's identity, independent of its name."""
    with cfg.absolute(rel).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
