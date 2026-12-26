"""library.bib: the whole library as one BibTeX file, kept up to date.

The file is the way out if refs ever breaks or is abandoned. Every paper is an
entry with its PDF (`file`) and its collections (`keywords`), the two fields
JabRef and Zotero both read when they import a .bib: JabRef shows keywords as
groups, Zotero as tags. So projects survive without refs.

It lives in refs' own folder in the library (`<state>/library.bib`, next to
works/ and collections.json). The folder watcher (watch.py) rewrites it a few
seconds after works or collections change, and checks once a minute for
changes that arrived from another Mac. It is written only when its text
changes, so a syncing app stays quiet.

The `file` field uses JabRef's format (`:path:PDF`, the one Zotero and
Mendeley read too) with a path relative to the .bib file, so it holds on
another Mac whose folders are elsewhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import bib, collection, config, index, library, safety, works

if TYPE_CHECKING:
    import sqlite3

    from .config import Config

NAME = "library.bib"
DEBOUNCE_SECONDS = 3.0       # write this long after the last change...
CHECK_SECONDS = 60.0         # ...and look for changes from elsewhere this often


def path(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / NAME


def _escape_jabref(text: str) -> str:
    """JabRef's file field separates parts with ":" and ";": escape them."""
    return text.replace("\\", "\\\\").replace(":", "\\:").replace(";", "\\;")


def _library_copy(cfg: Config, locations: list[str]) -> str | None:
    """The PDF the entry points to: the copy in the library folder
    if there is one, else the first by path."""
    if not locations:
        return None
    return library.copy_of(cfg, locations) or min(locations)


def _from_bib(cfg: Config, rel: str) -> str:
    """The way to a PDF from the folder library.bib is in."""
    return os.path.relpath(cfg.absolute(rel), path(cfg).parent)


def render(cfg: Config, conn: sqlite3.Connection) -> str:
    """The text of library.bib: one entry per work, ordered by citekey."""
    all_works = works.load_all_readonly(cfg)
    # Each work's PDFs on disk and its collections, from the index.
    located: dict[str, list[str]] = {}
    member_of: dict[str, dict[str, None]] = {}
    extras: dict[str, list[tuple[str, str]]] = {}            # appendices: (label, path)
    for row in conn.execute("SELECT f.work_id, f.appendix, p.path FROM files f JOIN paths p ON p.hash = f.hash "
                            "WHERE f.work_id IS NOT NULL ORDER BY f.appendix, p.path"):
        if row["appendix"] is not None:
            extras.setdefault(row["work_id"], []).append((row["appendix"], row["path"]))
            continue
        located.setdefault(row["work_id"], []).append(row["path"])
    for row in conn.execute("SELECT DISTINCT work_id, collections FROM files "
                            "WHERE work_id IS NOT NULL AND collections IS NOT NULL "
                            "AND (hash IN (SELECT hash FROM paths) OR hash LIKE 'work:%')"):
        names = member_of.setdefault(row["work_id"], {})
        for n in collection.cleaned(json.loads(row["collections"])):
            names[n] = None

    entries = []
    for work in sorted(all_works.values(), key=lambda w: w["citekey"]):
        if "meta" not in work:
            continue
        extra = []
        # JabRef takes several files, "description:path:type" each: the paper
        # first, then its appendices by name.
        pdf = _library_copy(cfg, located.get(work["id"], []))
        attached = ([("", pdf)] if pdf else []) + extras.get(work["id"], [])
        if attached:
            extra.append(("file", ";".join(
                f"{_escape_jabref(label)}:{_escape_jabref(_from_bib(cfg, rel))}:PDF" for label, rel in attached)))
        # Index first; explicit memberships of a work the index has not seen yet too.
        indexed = member_of.get(work["id"])
        explicit = collection.explicit(work)
        if indexed and explicit:
            names = list(dict.fromkeys([*indexed, *explicit]))
        elif indexed:
            names = list(indexed)
        else:
            names = explicit
        if names:
            extra.append(("keywords", ", ".join(names)))
        entries.append(bib.entry(work, extra))
    header = ("% library.bib: every paper in refs, written by refs. Do not edit: it is\n"
              "% rewritten whenever the library changes. `keywords` = collections\n"
              "% (projects); `file` = the PDF, relative to this file.\n"
              f"% {len(entries)} entries.\n\n")
    return header + "\n\n".join(entries) + "\n"


def write(cfg: Config, conn: sqlite3.Connection | None = None) -> bool:
    """Write library.bib if its text changed. True if it was written."""
    own = conn is None
    conn = index.connect(cfg) if own else conn
    try:
        text = render(cfg, conn)
    finally:
        if own:
            conn.close()
    target = path(cfg)
    try:
        if target.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return True


def fingerprint(cfg: Config) -> bytes:
    """Something that changes whenever a work file or the registry does: a digest
    of each file's name, size and modification time. Cheap (no file is read)."""
    found: list[tuple[str, int, int]] = []
    try:
        with os.scandir(works.works_dir(cfg)) as entries:
            for entry in entries:
                if entry.name.endswith(".json"):
                    try:
                        info = entry.stat()
                    except OSError:
                        continue
                    found.append((entry.name, info.st_size, info.st_mtime_ns))
    except FileNotFoundError:
        pass
    try:
        info = collection.registry_path(cfg).stat()
        found.append(("collections.json", info.st_size, info.st_mtime_ns))
    except FileNotFoundError:
        pass
    found.sort()
    h = hashlib.blake2b(digest_size=16)
    for name, size, mtime_ns in found:
        h.update(f"{name}\0{size}\0{mtime_ns}\n".encode())
    return h.digest()


class Exporter:
    """Keeps library.bib, and the projects' own .bib files that ask for it
    (livebib.py), current from a background thread.

    `poke()` after a change writes it DEBOUNCE_SECONDS later (a burst of edits,
    a batch filing, makes one write). Between pokes it checks the work files
    every CHECK_SECONDS, which catches changes made by the command line or by
    refs on another Mac. Only one process per Mac runs it: the one that
    watches the folders (watch.py).
    """

    def __init__(self, cfg: Config, *, debounce: float = DEBOUNCE_SECONDS,
                 check: float = CHECK_SECONDS, log=None, on_change=None) -> None:
        self.cfg = cfg
        self.debounce, self.check = debounce, check
        self._log = log or (lambda message: None)
        self._on_change = on_change or (lambda: None)         # a project's file stopped, or resumed, being kept
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen: bytes | None = None
        self._projects_seen: list | None = None              # the projects' files, livebib.py
        self.last_written: float | None = None
        self.error: str | None = None

    def poke(self) -> None:
        self._wake.set()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="refs-librarybib", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def run_once(self, force: bool = False) -> bool:
        """Write library.bib if the works or collections changed (or `force`)."""
        cfg = self.cfg
        # Before setup nothing is written: the library folder is only a guess
        # until you choose one, and this would create .refs in it.
        if config.not_set_up(cfg):
            return False
        # Nor while the library folder is gone: this would make an empty one.
        if safety.library_missing(cfg):
            return False
        from . import livebib

        seen = fingerprint(cfg)
        same = not force and seen == self._seen
        need_projects = not same or livebib.fingerprint(cfg) != self._projects_seen
        if not need_projects and same:
            return False
        conn = index.connect(cfg)
        try:
            if need_projects:
                # The projects' own .bib files, each with its own errors.
                before = livebib.problems(cfg)
                livebib.update_all(cfg, conn, self._log)
                if livebib.problems(cfg) != before:
                    self._on_change()
                self._projects_seen = livebib.fingerprint(cfg)
            if same:
                return False
            written = write(cfg, conn)
        finally:
            conn.close()
        self._seen = seen
        self.error = None
        if written:
            self.last_written = time.time()
            self._log(f"wrote {cfg.state_dir}/{NAME}")
        return written

    def _loop(self) -> None:
        # No write at start: the watcher's first pass, which fills the index,
        # pokes when it is done. Writing earlier would race that pass and miss
        # the collections that come from folders.
        while not self._halt.is_set():
            poked = self._wake.wait(self.check)
            if self._halt.is_set():
                return
            if poked:
                # Let a burst of changes finish before writing once.
                while self._wake.is_set() and not self._halt.is_set():
                    self._wake.clear()
                    self._halt.wait(self.debounce)
            try:
                # A poke means something may have changed: render even if the
                # work files look the same (a scan changes which PDF an entry
                # points to); the file is written only if its text differs.
                self.run_once(force=poked)
            except Exception as error:                  # noqa: BLE001 (never stop the thread)
                self.error = f"{type(error).__name__}: {error}"
                self._log(f"library.bib not written: {self.error}")
