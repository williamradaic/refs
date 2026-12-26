"""Follow changes in the watched folders as they happen.

`refs serve` (and so the login service) runs a watcher. macOS reports every
change under the watched folders (FSEvents, through the `watchdog` package);
the watcher waits until the changes settle, then does what `refs scan`
followed by `refs add` would do:

  1. scan: bring the index in line with the disk (moves, renames, copies,
     deletions are recognised there, see scan.py);
  2. ingest any PDF the pipeline has never read (ingest.py): read and look it
     up, file it under its work and, inside the library folder, rename it.

The watching process also keeps library.bib current (librarybib.py), and reads
the text of the PDFs so that they can be searched inside (fulltext.py).

When the watcher starts it does one such pass straight away, which catches
whatever changed while refs was not running.

Which new files are read is the `auto_process` setting (config.py). Notifications
appear for papers added through the library folder and for anything that went wrong;
everything is also written to the log (~/Library/Logs/refs.log for the service).
"""

from __future__ import annotations

import fcntl
import os
import subprocess
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import PurePosixPath
from typing import Callable

from . import access, budget, fulltext, index, ingest, library, librarybib, livebib, notes, notices, safety, works, zotero
from . import scan as scanner
from .brand import APP
from .config import Config

# Act once no change has been reported for this long (a copy of many files, or
# a browser download, arrives as a burst of events)...
QUIET_SECONDS = 4.0
# ...but at the latest this long after the first change, so a long copy is
# taken in steps instead of waiting for its very end.
MAX_WAIT_SECONDS = 60.0
# How many recent outcomes (a PDF read, skipped or failed; a scan's changes)
# the page's activity list can show.
RECENT = 50
# PDFs left because a registry or the local model could not be reached are tried again after this long.
RETRY_SECONDS = 600
# While nothing changes, how often to see whether the library folder is (back) there.
LIBRARY_EVERY = 20.0
# Registry lookups that had to be put off are tried again at most this often.
LOOK_UP_EVERY = 3600.0


def _log(message: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} watch: {message}", flush=True)


def notify(title: str, message: str) -> None:
    """A macOS notification. The text goes in as arguments, so quotes are safe."""
    subprocess.run(
        ["osascript", "-e", "on run argv",
         "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
         "-e", "end run", title, message],
        capture_output=True, timeout=10)


def _summary(report: scanner.ScanReport) -> str:
    """What a scan changed, in a few words ("2 new, 1 moved"); empty if nothing."""
    counts = [(len(report.added), "new"), (len(report.copies), "copied"), (len(report.moved), "moved"),
              (len(report.modified), "edited"), (len(report.removed), "gone"),
              (len(report.restored), "back")]
    return ", ".join(f"{n} {word}" for n, word in counts if n)


def _make_handler(watcher: "Watcher"):
    """Create a watchdog event handler (importing watchdog lazily)."""
    from watchdog.events import FileSystemEvent, FileSystemEventHandler

    class _Handler(FileSystemEventHandler):
        """Passes on the events that can matter to the index; ignores the rest."""

        def on_any_event(self, event: FileSystemEvent) -> None:
            if event.event_type in {"opened", "closed", "closed_no_write"}:
                return
            # A folder changes ("modified") whenever anything inside it does; only
            # a folder appearing, vanishing or moving can bring or take PDFs.
            if event.is_directory and event.event_type not in {"created", "deleted", "moved"}:
                return
            paths = [os.fsdecode(event.src_path), os.fsdecode(getattr(event, "dest_path", "") or "")]
            if any(watcher.relevant(p, event.is_directory) for p in paths if p):
                watcher.poke()

    return _Handler()


class Watcher:
    """Runs a scan-and-ingest pass whenever the watched folders settle after a change."""

    def __init__(self, cfg: Config, *, quiet: float = QUIET_SECONDS,
                 notifier: Callable[[str, str], None] | None = notify) -> None:
        self.quiet = quiet
        self.notifier = notifier
        self._lock = threading.Lock()
        self._use(cfg)
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._first_event = self._last_event = 0.0
        self._observer = None
        self._thread: threading.Thread | None = None
        self._lock_file = None
        self._warned_no_key = False
        # Read by the web page to know when to reload the list.
        self.generation = 0
        self.last_pass: str | None = None
        self.last_message = ""
        # The pass in progress: {"stage": scanning|zotero|indexing|reading|filing, "done",
        # "total", "file" (the PDF being read), "since" (when this stage began)},
        # and when the pass began. None between passes.
        self.progress: dict | None = None
        self.pass_started: float | None = None
        self.last_pass_seconds: float | None = None
        # What recent passes did, newest last (see _remember).
        self.recent: deque[dict] = deque(maxlen=RECENT)
        self._entries: dict[str, dict] = {}     # this pass's entries by path, for renames
        # A large batch of unread PDFs waiting for your OK ({"pdfs", "dollars"}),
        # whether you gave it, and whether the monthly limit stopped reading.
        self.held: dict | None = None
        self._approved = False
        self.limit_reached = False
        # "ai", or "identifiers" when there is no API key (pipeline.identify).
        self.reader = "ai"
        # Folders and files the last scan could not read (access.py), and the
        # ones you were already told about.
        self.blocked: list[dict] = []
        self._look_up_at = 0.0              # when lookups put off may be tried again
        self._told_blocked: set[str] = set()
        self._put_off = False               # the last pass left PDFs that a registry could not be asked about
        self._records_late = False              # some work files could not be read last time
        self._missing = False                   # the library folder was not there last time
        self._everything = False                # the page asked: identify all that is left
        # Keeps library.bib current; started with the watcher (one per Mac).
        self.exporter: librarybib.Exporter | None = None
        # Asks Crossref about retractions and corrections, in the same way.
        self.checker: notices.Checker | None = None
        # Reads the text inside the PDFs for search, in the same way.
        self.texts: fulltext.Reader | None = None

    def _use(self, cfg: Config) -> None:
        """Take these settings: what to watch, and what to ignore."""
        # Folders whose changes never matter: the app's own records (written
        # by every pass, so watching them would loop) and excluded paths.
        skip = [str(cfg.absolute(rel)) for rel in [cfg.state_dir, *cfg.exclude_paths]]
        skip_prefixes = tuple((s, s + os.sep) for s in skip)
        watched_roots = sorted(
            (str(cfg.absolute(root)).rstrip(os.sep) for root in cfg.watched),
            key=len, reverse=True,
        )
        # Reading notes (usually outside the watched folders): an edited note
        # changes what search finds, so it too starts a pass.
        # None when notes are off: then no note path is relevant.
        notes_dir = notes.folder(cfg)
        notes_str = str(notes_dir) if notes_dir else None
        notes_prefix = (notes_str + os.sep) if notes_str else None
        with self._lock:
            self.cfg = cfg
            self._skip = skip
            self._skip_prefixes = skip_prefixes
            self._watched_roots = watched_roots
            self._notes = notes_str
            self._notes_prefix = notes_prefix
        if getattr(self, "exporter", None) is not None:
            self.exporter.cfg = cfg
        if getattr(self, "checker", None) is not None:
            self.checker.cfg = cfg
        if getattr(self, "texts", None) is not None:
            self.texts.cfg = cfg

    def _schedule(self) -> bool:
        """Ask FSEvents for changes in the watched folders and the notes folder."""
        with self._lock:
            observer = self._observer
            if observer is None:
                return False
            cfg = self.cfg
            notes_dir = self._notes
            observer.unschedule_all()
            handler = _make_handler(self)
            for root in cfg.watched:
                top = cfg.absolute(root)
                if top.is_dir():
                    observer.schedule(handler, str(top), recursive=True)
            if notes_dir and os.path.isdir(notes_dir):
                observer.schedule(handler, notes_dir, recursive=False)
            return True

    def approve(self) -> None:
        """You said yes to the batch the page showed: read it in the next pass."""
        with self._lock:
            self._approved = True
        self.poke()

    def identify_all(self) -> None:
        """The page's "identify them": every PDF not identified yet, wherever it
        is and whatever auto_process says, in the next pass."""
        with self._lock:
            self._everything = True
            self._approved = True
        self.poke()

    def reconfigure(self, cfg: Config) -> None:
        """Settings changed (the settings page): watch what they now say, and
        run a pass soon. The pass in progress, if any, finishes first: passes
        run one at a time on the watcher's own thread."""
        self._use(cfg)
        if self._schedule():
            _log(f"settings changed: watching {', '.join(cfg.watched_names())} (reading new PDFs: {cfg.auto_process})")
            self.poke()

    # --- events ----------------------------------------------------------------------

    def relevant(self, path: str, is_directory: bool) -> bool:
        """Could a change at this path change the index?"""
        with self._lock:
            cfg = self.cfg
            notes_prefix = self._notes_prefix
            skip_prefixes = self._skip_prefixes
            watched_roots = self._watched_roots
            ignore_dirs = cfg.ignore_dirs
        if notes_prefix and path.startswith(notes_prefix):
            name = os.path.basename(path)
            if not is_directory and name.endswith(".md"):
                return not name.startswith(".")
            # Anything else counts only if the notes share a folder with PDFs.
            if not cfg.is_watched(cfg.relative(path)):
                return False
        if not is_directory:
            name = os.path.basename(path)
            if not name.lower().endswith(".pdf") or name.startswith("._"):
                return False
        if any(path == skip or path.startswith(prefix) for skip, prefix in skip_prefixes):
            return False
        rel_parts: list[str] | None = None
        for root in watched_roots:
            if path == root:
                rel_parts = []
                break
            if path.startswith(root + os.sep):
                rel_parts = path[len(root) + 1:].split(os.sep)
                break
        if rel_parts is None:
            rel_parts = path.split(os.sep)
        if any(part.lower() in ignore_dirs for part in rel_parts if part):
            return False
        return True

    def poke(self) -> None:
        """Note a change; a pass follows once things are quiet."""
        now = time.monotonic()
        with self._lock:
            if not self._wake.is_set():
                self._first_event = now
            self._last_event = now
            self._wake.set()

    def look_up_soon(self) -> None:
        """Try the lookups that were put off in a pass now (a new OpenAlex key)."""
        self._look_up_at = 0.0
        self.poke()

    # --- running ---------------------------------------------------------------------

    def start(self) -> bool:
        """Start watching in the background. False if another refs already watches."""
        # One watcher per Mac: a second `refs serve` (or `refs watch`) stays quiet.
        lock_path = self.cfg.index_db.parent / "watch.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_file = lock_path.open("w")
        try:
            fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock_file.close()
            self._lock_file = None
            _log("another refs process is already watching; this one will not")
            return False

        try:
            from watchdog.observers import Observer
            observer = Observer()
            observer.daemon = True
            with self._lock:
                self._observer = observer
            self._schedule()
            observer.start()
        except Exception:
            with self._lock:
                observer = self._observer
                self._observer = None
            if observer is not None:
                observer.stop()
            self._lock_file.close()
            self._lock_file = None
            raise
        _log(f"watching {', '.join(self.cfg.watched_names())} (reading new PDFs: {self.cfg.auto_process})")

        self._wake.set()                     # first pass now: catch up on changes made while off
        self._thread = threading.Thread(target=self._loop, name="refs-watch", daemon=True)
        self._thread.start()
        self.exporter = librarybib.Exporter(self.cfg, log=_log, on_change=self._bib_changed)
        self.exporter.start()
        self.checker = notices.Checker(self.cfg, on_change=self._noticed, log=_log)
        self.checker.start()
        self.texts = fulltext.Reader(self.cfg, log=_log)
        self.texts.start()
        return True

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()
        if self.exporter is not None:
            self.exporter.stop()
        if self.checker is not None:
            self.checker.stop()
        if self.texts is not None:
            self.texts.stop()
        with self._lock:
            observer = self._observer
            self._observer = None
        if observer is not None:
            observer.stop()
            observer.join(timeout=2.0)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        if self._lock_file is not None:
            self._lock_file.close()          # closing releases the lock
            self._lock_file = None

    def _settle(self) -> float:
        """Wait until no change has arrived for `quiet` seconds (or MAX_WAIT has passed)."""
        while not self._halt.is_set():
            now = time.monotonic()
            with self._lock:
                last_event = self._last_event
                first_event = self._first_event
            quiet_for, waited = now - last_event, now - first_event
            if quiet_for >= self.quiet or waited >= MAX_WAIT_SECONDS:
                return last_event
            self._halt.wait(min(self.quiet - quiet_for, 1.0) + 0.05)
        with self._lock:
            return self._last_event

    def _loop(self) -> None:
        while not self._halt.is_set():
            # A library folder that went away tells nobody when it is back.
            since = time.monotonic()
            while not self._wake.wait(LIBRARY_EVERY):
                there = not safety.library_missing(self.cfg)
                if there and self._missing:
                    self._schedule()
                    self.poke()
                elif there and self._records_late:    # records were still arriving: look again
                    self.poke()
                elif there and self._put_off and time.monotonic() - since >= RETRY_SECONDS:
                    self.poke()                       # a registry was out of reach: ask it again
                self._missing = not there
            settled_at = self._settle()
            if self._halt.is_set():
                return
            # Clear before the pass only if no newer event arrived after settling:
            # a change arriving during or right before the pass keeps `_wake` set.
            with self._lock:
                if self._last_event == settled_at:
                    self._wake.clear()
            try:
                self.run_pass()
            except Exception:
                _log("pass failed:\n" + traceback.format_exc())
                self._tell(f"{APP}: watcher error", "A pass failed; details in ~/Library/Logs/refs.log.")

    def run_pass(self) -> list[ingest.Ingested]:
        """One scan-and-ingest pass. Public so it can be run directly (and tested)."""
        cfg = self.cfg
        self._entries = {}
        with ingest.exclusive(cfg):
            self.pass_started = time.time()
            self._stage("scanning", 0, 0)
            conn = index.connect(cfg)
            try:
                report = scanner.scan(cfg, conn, progress=self._scanning)
                self._remember_scan(report)
                self.blocked = report.blocked
                self._missing = safety.library_missing(cfg)
                self._records_late = not self._missing and works.waiting(cfg)
                if self._missing:                     # not there: nothing to read or file
                    self._told_blocked.add("")
                    return []
                # Setup asked for a Zotero library: before anything is read, so
                # its PDFs are filed under their references.
                if zotero.waiting(cfg):
                    imported = zotero.run_requested(
                        cfg, conn, progress=lambda done, total: self._stage("zotero", done, total))
                    _log("Zotero: " + (" ".join(zotero.summary_lines(imported)) if imported
                                       else f"import failed: {zotero.status(cfg)['error']}"))
                    # A failed import may still have brought something in.
                    self._stage("indexing", 0, 0)
                    scanner.scan(cfg, conn)
                    self.generation += 1
                with self._lock:
                    everything, self._everything = self._everything, False
                scope = "all" if everything else cfg.auto_process
                pending = ([] if scope == "none" else
                           ingest.unread_files(cfg, conn, library_only=scope == "library"))
                if scope == "library" and pending:
                    pending = [p for p in pending if p[1] not in zotero.loose_files(cfg)]
                # Without a key, files are identified by what they print: free,
                # so nothing waits for an OK, and each is tried once.
                free = bool(pending) and ingest.reader(cfg) is None
                if free:
                    tried = ingest.looked_up(conn)
                    pending = [p for p in pending if p[1] not in tried]
                    with self._lock:
                        self._approved = False      # an OK was for this, not for paid reading later
                if pending:
                    self.reader = "identifiers" if free else "ai"
                # Papers in the library folder (you added them) are read; a large
                # batch anywhere else waits for your OK on the page (budget.py).
                added = [p for p in pending if library.holds(cfg, p[0])]
                others = [p for p in pending if not library.holds(cfg, p[0])]
                if len(others) > budget.BULK and not free:
                    with self._lock:
                        approved, self._approved = self._approved, False
                    if not approved:
                        self.held = {"pdfs": len(others), "dollars": budget.estimate(cfg, len(others))}
                        others = []
                    else:
                        self.held = None
                else:
                    self.held = None
                    if others:
                        with self._lock:
                            self._approved = False          # an OK covers one batch
                pending = added + others
                # Reading on its own stops at the monthly limit.
                left = budget.left_this_month(cfg, conn)
                results = (ingest.ingest(cfg, conn, pending, progress=self._reading,
                                         on_result=self._remember, budget_left=left)
                           if pending else [])
                self._put_off = any(r.put_off for r in results)
                self.limit_reached = any(r.skipped and "reading limit" in r.skipped for r in results)
                # Lookups put off earlier, tried again at most once an hour.
                again = 0
                if time.monotonic() >= self._look_up_at:
                    self._look_up_at = time.monotonic() + LOOK_UP_EVERY
                    again = ingest.look_up_again(cfg, conn)
            finally:
                conn.close()
                self.progress = None
                if self.pass_started is not None:
                    self.last_pass_seconds = round(time.time() - self.pass_started, 1)
                self.pass_started = None
        self.last_pass = datetime.now().isoformat(timespec="seconds")
        self._report(report, results)
        if again:
            self.generation += 1
            self.last_message = f"checked {again} paper{'s' if again != 1 else ''} with the registries again"
        # Every pass, not only one that changed something: the first pass after
        # a start (or an upgrade) is what fills the index's collections, and
        # library.bib is written only if its text actually changes.
        if self.exporter is not None:
            self.exporter.poke()
        if self.checker is not None:             # papers just added are asked about now
            self.checker.poke()
        if self.texts is not None:
            self.texts.poke()
        return results

    def _stage(self, stage: str, done: int, total: int, file: str | None = None) -> None:
        """Say where the pass is. `since` stays put while the stage does not
        change, so the page can tell how fast it goes and estimate the rest."""
        same = self.progress is not None and self.progress["stage"] == stage
        since = self.progress["since"] if same else time.time()
        self.progress = {"stage": stage, "done": done, "total": total, "file": file, "since": since}

    def _scanning(self, done: int, total: int) -> None:
        # After the last file is hashed, the index and search vectors are
        # rebuilt (the first time, the search model is downloaded).
        self._stage("indexing" if done >= total else "scanning", done, total)

    def _reading(self, done: int, total: int, rel: str = "") -> None:
        # After the last file: filing under works, renaming in the library folder, indexing.
        if rel:
            self._stage("reading", done, total, rel)
        else:
            self._stage("filing", done, total)

    def _remember_scan(self, report: scanner.ScanReport) -> None:
        """What the scan found in the folders, for the activity list (if anything)."""
        found = _summary(report)
        if found:
            with self._lock:
                self.recent.append({"at": time.time(), "outcome": "scan", "path": None,
                                    "text": f"folders: {found}", "issues": []})

    def _remember(self, item: ingest.Ingested) -> None:
        """One file's outcome, for the page's activity list, as soon as it is known."""
        if item.skipped:
            outcome = "skipped"
        elif any("failed" in issue or "could not open" in issue for issue in item.issues):
            outcome = "failed"
        elif item.read is not None and item.read.get("status") == "needs-review":
            outcome = "review"
        else:
            outcome = "read"
        entry = {"at": time.time(), "outcome": outcome, "path": item.rel,
                 "text": ingest.headline(item), "issues": list(item.issues)}
        with self._lock:
            self._entries[item.rel] = entry
            self.recent.append(entry)

    # --- telling you what happened ---------------------------------------------------------

    def _tell(self, title: str, message: str) -> None:
        if self.notifier is not None:
            try:
                self.notifier(title, message)
            except Exception:                # a notification is never worth a failed pass
                pass

    def _report(self, report: scanner.ScanReport, results: list[ingest.Ingested]) -> None:
        summary = _summary(report)
        if summary:
            _log(f"scan: {summary}")
        for item in results:
            if item.renamed_from:
                with self._lock:
                    if entry := self._entries.get(item.renamed_from):
                        entry["path"], entry["renamed_from"] = item.rel, item.renamed_from
            line = ingest.headline(item)
            if item.renamed_from:
                line += f"  (renamed {PurePosixPath(item.renamed_from).name} -> {PurePosixPath(item.rel).name})"
            _log(f"{item.rel if not item.renamed_from else item.renamed_from}: {line}")
            for issue in item.issues:
                _log(f"    ! {issue}")
        with self._lock:
            self._entries.clear()
        for line in report.finished:
            _log(f"read (from your markup), off the queue: {line}")
        if report.changes or report.finished or any(item.read is not None or item.looked_up for item in results):
            self.generation += 1
            self.last_message = self._message(results) or (f"library updated: {summary}" if summary else "")
            if report.finished:              # detected as read while queued: say so
                done = report.finished[0].split(": ", 1)[-1] if len(report.finished) == 1 \
                    else f"{len(report.finished)} papers"
                self.last_message = f"read {done}: off the queue"

        # Notifications: every paper that came in through the library folder, and problems.
        for item in results:
            failed = any("failed" in issue or "could not open" in issue for issue in item.issues)
            if item.processed_now and library.holds(self.cfg, item.rel):
                title = f"{APP}: needs review" if item.read["status"] == "needs-review" or failed else f"{APP}: added"
                self._tell(title, ingest.headline(item))
            elif failed:
                self._tell(f"{APP}: could not read a PDF", f"{item.rel}: {item.issues[0]}")
        if any(item.looked_up for item in results) and not self._warned_no_key:
            self._warned_no_key = True
            self._tell(f"{APP}: some PDFs are not identified",
                       f"They print no DOI, arXiv or NBER number {APP} could use. "
                       f"{(who := ingest.with_ai(self.cfg))[0].upper()}{who[1:]} can read them.")
        new = {b["path"] for b in self.blocked} - self._told_blocked
        self._told_blocked = {b["path"] for b in self.blocked}
        if new:
            for b in self.blocked:
                _log(f"cannot read {b['path']}: {b['why']}")
            self.generation += 1                # the page shows it at once
            self._tell(f"{APP} cannot read a folder",
                       f"{sorted(new)[0]}" + (f" and {len(new) - 1} more" if len(new) > 1 else "")
                       + f". Open {APP} to see how to allow it.")

    def _bib_changed(self) -> None:
        """A project's .bib file can no longer be kept up to date, or can again:
        the page reloads, and says which and why."""
        wrong = livebib.problems(self.cfg)
        self.last_message = "; ".join(f"the .bib file of {name} is not up to date: {why}" for name, why in wrong.items()) \
            or "the projects' .bib files are up to date again"
        self.generation += 1

    def _noticed(self, result: dict) -> None:
        """Crossref lists notices refs did not know of: the page reloads its
        list. Only a retraction or an expression of concern is worth interrupting for."""
        self.generation += 1
        serious = {work["id"]: (work, notice) for work, notice in reversed(result["new"])
                   if notice["kind"] != "corrected"}
        if not serious:
            return
        work, notice = next(iter(serious.values()))
        what = "retracted" if notice["kind"] == "retracted" else "under an expression of concern"
        self.last_message = (f"@{work['citekey']} is {what}" if len(serious) == 1
                             else f"{len(serious)} papers are retracted or under an expression of concern")
        self._tell(f"{APP}: retracted paper" if notice["kind"] == "retracted" else f"{APP}: expression of concern",
                   f"{work['meta'].get('title')}" + (f" and {len(serious) - 1} more" if len(serious) > 1 else ""))

    @staticmethod
    def _message(results: list[ingest.Ingested]) -> str:
        """A short line for the web page about what was just read."""
        read = [item for item in results if item.processed_now]
        if not read:
            return ""
        if len(read) > 1 and all(item.read.get("identified_by") == "identifier" for item in read):
            return f"identified {len(read)} PDFs by the identifiers they print"
        if len(read) == 1:
            return f"added {ingest.headline(read[0])}"
        return f"read {len(read)} new PDFs"

    def status(self) -> dict:
        with self._lock:
            cfg = self.cfg
            watching = self._observer is not None
            recent = list(reversed(self.recent))
            watched = cfg.watched_names()
            auto_process = cfg.auto_process
        return {"watching": watching, "generation": self.generation,
                "last_pass": self.last_pass, "last_pass_seconds": self.last_pass_seconds,
                "message": self.last_message,
                "progress": self.progress, "pass_started": self.pass_started,
                "pending": self._wake.is_set(), "now": time.time(),
                "watched": watched, "auto_process": auto_process,
                "recent": recent,          # newest first
                "reader": self.reader, "blocked": self.blocked, "program": access.program(),
                "held": self.held, "limit_reached": self.limit_reached,
                "zotero": zotero.status(cfg),
                "texts": self.texts.progress if self.texts is not None else None,
                "library_bib": None if self.exporter is None else
                {"written": self.exporter.last_written, "error": self.exporter.error}}
