"""Bring PDFs that are already in the watched folders fully into the library.

"Fully" means: read and looked up (the pipeline), filed under a work, and,
inside the library folder, renamed to the house convention. `refs add` and the folder
watcher both end here, so a paper saved from the browser, dropped on the web
page, or saved into the library folder in Finder is treated the same way.

Only one ingest runs at a time on this Mac, across processes (the web server,
its watcher, and any `refs add` started by hand). Without that, a file saved
into the library folder by `refs add` would also be picked up by the watcher a few
seconds later, and the model would be paid twice to read it.
"""

from __future__ import annotations

import copy
import fcntl
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Callable, Iterator

from . import appendices, budget, library, providers, records, rename, storage, works
from . import scan as scanner
from .config import Config


@dataclass
class Ingested:
    """What happened to one file."""

    rel: str                     # where it is now (after any rename)
    file_hash: str
    read: dict | None = None     # the read record; None if it was not processed
    work: dict | None = None
    renamed_from: str | None = None
    skipped: str | None = None   # why it was left for later, if it was
    processed_now: bool = False  # True if the pipeline ran (as opposed to a cached read)
    looked_up: bool = False      # no API key: only its printed identifiers were tried, in vain
    put_off: bool = False        # a registry or the local model could not be asked: worth another try soon
    issues: list[str] = field(default_factory=list)


@contextmanager
def exclusive(cfg: Config) -> Iterator[None]:
    """Hold the Mac-wide ingest lock (waits until any other ingest finishes).

    The lock is an OS file lock on a file next to the index, so it is released
    automatically if a process dies while holding it.
    """
    lock_path = cfg.index_db.parent / "ingest.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def looks_complete(cfg: Config, rel: str) -> bool:
    """True if the PDF seems fully written: it ends with the "%%EOF" marker.

    A browser or a syncing app may still be writing a file when it first appears;
    reading it then would cache a reading of half a document. A file that is
    not complete yet is skipped, and its next change triggers another look.
    """
    return storage.whole_pdf(cfg.absolute(rel))


def _existing_read_hashes(cfg: Config) -> set[str]:
    """File hashes that have a .json read record on disk (single scandir, no JSON parsing)."""
    folder = records.reads_dir(cfg)
    try:
        with os.scandir(folder) as entries:
            return {e.name[:-5] for e in entries
                    if e.name.endswith(".json") and not e.name.startswith(".")}
    except OSError:
        return set()


def unread_files(cfg: Config, conn: sqlite3.Connection, *, library_only: bool = False) -> list[tuple[str, str]]:
    """Indexed files the pipeline has never seen, as (path, hash) pairs.

    PDFs filed under an imported reference (zotero.py) are included, unless
    `library_only`: they came with a record, but nobody has checked it.
    A file counts as seen if it, or the version it replaced (an annotated copy
    is a new hash), has a read record. Files whose reading failed are not
    retried here: `refs process` retries those on request, so a persistent
    failure is not paid for on every change.
    """
    prefix = cfg.library + "/"
    if library_only:
        rows = conn.execute(
            "SELECT p.path, p.hash, f.supersedes FROM paths p JOIN files f USING(hash) "
            "WHERE f.status IS NULL AND p.path LIKE ? ORDER BY p.path",
            (prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",),
        ).fetchall()
        # Filter strictly by prefix (avoiding any LIKE edge cases with special chars).
        rows = [r for r in rows if r["path"].startswith(prefix)]
    else:
        rows = conn.execute(
            "SELECT p.path, p.hash, f.supersedes FROM paths p JOIN files f USING(hash) "
            "WHERE (f.status IS NULL OR f.status = 'imported') AND f.appendix IS NULL ORDER BY p.path",
        ).fetchall()
    if not rows:
        return []
    seen_reads = _existing_read_hashes(cfg)
    chosen: dict[str, str] = {}             # hash -> the path to process it from
    for row in rows:
        file_hash, rel = row["hash"], row["path"]
        if file_hash in seen_reads and records.load_read(cfg, file_hash) is not None:
            continue
        sup = row["supersedes"]
        if sup and sup in seen_reads and records.load_read(cfg, sup) is not None:
            continue
        # One file in several places is read once; one in the library folder is
        # preferred, because only there does the app rename it.
        if file_hash not in chosen or (rel.startswith(prefix) and not chosen[file_hash].startswith(prefix)):
            chosen[file_hash] = rel
    return sorted((rel, h) for h, rel in chosen.items())


def reader(cfg: Config):
    """The client of the chosen AI service, or None when there is no key for it:
    then PDFs are identified by what they print (pipeline.identify), for free."""
    from . import llm
    try:
        return llm.client(cfg)
    except SystemExit:
        return None


def with_ai(cfg: Config) -> str:
    """Who could read a PDF that printed nothing to go by, to start a sentence's end."""
    name = providers.of(cfg).provider.name
    return f"once you choose one in the settings, {name}" if cfg.ai_provider == providers.LOCAL \
        else f"with an API key, {name}"


def looked_up(conn: sqlite3.Connection) -> dict[str, str]:
    """PDFs whose printed identifiers led nowhere (hash -> why). Without a key,
    another try would end the same way, so automatic passes leave them out."""
    return dict(conn.execute("SELECT hash, why FROM lookups").fetchall())


def _identify(cfg: Config, conn: sqlite3.Connection, item: Ingested,
              hint_ids: dict[str, str] | None) -> None:
    """Identify one file without the model. A registry that cannot be reached
    costs only the files that need it."""
    from . import pipeline, resolve

    row = conn.execute("SELECT kind FROM files WHERE hash=?", (item.file_hash,)).fetchone()
    try:
        item.read, why = pipeline.identify(cfg, item.file_hash, item.rel,
                                           kind=row["kind"] if row else None, hint_ids=hint_ids)
    except resolve.Unavailable as error:
        item.skipped = f"{error}; it will be tried again"
        item.put_off = True
        return
    except Exception as error:                      # noqa: BLE001 (a registry's trouble; tried again later)
        item.skipped = f"the registries could not be asked ({type(error).__name__}); it will be tried again"
        item.put_off = True
        return
    if item.read is None:
        item.looked_up = True
        # A PDF that cannot be opened is no better off with a key.
        item.skipped = why if why.startswith(pipeline.CANNOT_OPEN) else \
            f"{why}; {with_ai(cfg)} can read it"
        conn.execute("INSERT OR REPLACE INTO lookups VALUES (?, ?, ?)",
                     (item.file_hash, datetime.now(timezone.utc).isoformat(timespec="seconds"), why))
    else:
        item.processed_now = True
        item.issues = list(item.read["issues"])
        conn.execute("DELETE FROM lookups WHERE hash=?", (item.file_hash,))
    conn.commit()


def _remember_why(conn: sqlite3.Connection, items: list[Ingested]) -> None:
    """Keep why each PDF was left for later, so that the page can say it."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for item in items:
        if item.read is None and item.skipped and not item.looked_up:
            conn.execute("INSERT OR REPLACE INTO put_off VALUES (?, ?, ?)", (item.file_hash, now, item.skipped))
        else:
            conn.execute("DELETE FROM put_off WHERE hash=?", (item.file_hash,))
    conn.commit()


def why_not(conn: sqlite3.Connection, file_hash: str) -> str | None:
    """Why this PDF is not identified, as the last try ended; None if there was none."""
    for table in ("put_off", "lookups"):
        if row := conn.execute(f"SELECT why FROM {table} WHERE hash=?", (file_hash,)).fetchone():
            return row[0]
    return None


def identify_as(cfg: Config, conn: sqlite3.Connection, rel: str, file_hash: str, record: dict) -> Ingested:
    """You said what this PDF is (pipeline.by_hand): file it under that record.
    The caller holds `exclusive(cfg)`."""
    from . import pipeline
    pipeline.by_hand(cfg, file_hash, rel, record)
    for table in ("put_off", "lookups"):
        conn.execute(f"DELETE FROM {table} WHERE hash=?", (file_hash,))
    conn.commit()
    [item] = ingest(cfg, conn, [(rel, file_hash)], check_complete=False)
    return item


def ingest(cfg: Config, conn: sqlite3.Connection, files: list[tuple[str, str]], *,
           source_url: str | None = None, check_complete: bool = True,
           hint_ids: dict[str, str] | None = None,
           progress: Callable[[int, int, str], None] | None = None,
           on_result: Callable[[Ingested], None] | None = None,
           budget_left: float | None = None) -> list[Ingested]:
    """Process, file and (inside the library folder) rename the given (path, hash) pairs.

    The caller holds `exclusive(cfg)` and has scanned, so every path is indexed.
    Files that already have a read record are not read again (no cost).
    Without an API key a file is identified by the DOI, arXiv or NBER number it
    prints, if it prints one; otherwise it is left for later.
    `check_complete=False` skips the "still being written?" test, for a file
    that was handed over explicitly (`refs add file.pdf`). `hint_ids`:
    identifiers known from elsewhere (the DOI on the page a PDF came from),
    used when the PDF itself prints none. `budget_left`, in
    dollars, stops reading once this run has spent it (the monthly limit on
    automatic reading, budget.py); None means no limit.

    For the page: `progress(done, total, path)` is called before each file,
    and `on_result(item)` after each file that was read or left for later.
    """
    results = [Ingested(rel=rel, file_hash=h) for rel, h in files]
    api, no_key = None, False
    spent = 0.0                                 # dollars this run, for budget_left
    topics: list[str] | None = None
    llm_mod = pipeline_mod = None

    # 1. Read and look up each file that has no read record yet.
    for done, item in enumerate(results):
        if progress is not None:
            progress(done, len(results), item.rel)
        item.read = records.load_read(cfg, item.file_hash)
        if item.read is not None:
            continue
        if check_complete and not looks_complete(cfg, item.rel):
            item.skipped = "the file looks incomplete (still downloading, or cut short?)"
            _tell(on_result, item)
            continue
        confidential = cfg.is_confidential(item.rel)
        if llm_mod is None:
            from . import llm as llm_mod, pipeline as pipeline_mod
        if api is None and not confidential and not no_key:
            try:
                api = llm_mod.client(cfg)
            except SystemExit:                  # no API key stored
                no_key = True
        if api is None and not confidential:
            _identify(cfg, conn, item, hint_ids)
            _tell(on_result, item)
            continue
        if not confidential and (why := llm_mod.not_ready(api, providers.of(cfg))):
            item.skipped, item.put_off = f"{why}; it will be tried again", True
            _tell(on_result, item)
            continue
        if budget_left is not None and not confidential and spent + budget.per_pdf(cfg) > budget_left:
            item.skipped = "this month's reading limit is reached (read_monthly_cap)"
            _tell(on_result, item)
            continue
        if topics is None:
            topics = records.known_topics(cfg)
        # The hint only when there is one: the folder watcher's call stays as it was.
        item.read = pipeline_mod.process_file(cfg, api, item.file_hash, item.rel, topics,
                                              **({"hint_ids": hint_ids} if hint_ids else {}))
        item.processed_now = True
        item.issues = list(item.read["issues"])
        if not item.read.get("reused_reading"):
            cost = llm_mod.cost(item.read.get("usage") or {})
            spent += cost
            budget.record(conn, cost)
        _tell(on_result, item)

    if progress is not None:                    # all read: filing and indexing follow
        progress(len(results), len(results), "")
    _remember_why(conn, results)

    # 2. File everything under its work (and attach PDFs that a "wanted" work awaited).
    file_to_work = works.sync(cfg)
    all_works = works.load_all_readonly(cfg)
    for item in results:
        if item.read is None:
            continue
        item.work = all_works.get(file_to_work.get(item.file_hash, ""))
        if item.work and source_url and not item.work["user"].get("source_url"):
            # Load a mutable copy before writing so readonly cache stays untouched.
            mutable = works.load_one(cfg, item.work["id"]) or copy.deepcopy(item.work)
            mutable["user"]["source_url"] = source_url
            records.write_json(works.works_dir(cfg) / f"{mutable['id']}.json", mutable)
            item.work = mutable

    # 3. Inside the library folder, a verified paper gets its proper name straight away.
    for item in results:
        if item.work is None or not library.holds(cfg, item.rel):
            continue
        current = PurePosixPath(item.rel).name
        downloaded = current.startswith("added-")      # the app's own temporary name
        extra = item.file_hash in (item.work.get("appendices") or {})
        new_name = rename.proposed_name(item.work, current, allow_unverified=downloaded, appendix=extra)
        if not new_name:
            continue
        is_wp = bool((item.read.get("reading") or {}).get("is_working_paper")) and not extra
        new_name = rename.free_name(cfg, item.rel, new_name, is_wp)
        if new_name and (new_rel := rename.apply(cfg, item.rel, new_name, item.file_hash)):
            item.renamed_from, item.rel = item.rel, new_rel

    # 4. Bring the index up to date with the renames and the new records.
    scanner.scan(cfg, conn)
    return results


def look_up_again(cfg: Config, conn: sqlite3.Connection) -> int:
    """Repeat the registry step for PDFs whose lookup had to be put off (the
    daily limit was used up, or a registry was out of reach). Free: what the model
    read is reused. Stops as soon as a registry is out again. Returns how many
    were settled. The caller holds `exclusive(cfg)`."""
    waiting = {h: read for h, read in records.load_all_reads_readonly(cfg).items()
               if read.get("pending") and read.get("reading")}
    if not waiting:
        return 0
    from . import pipeline, resolve

    host_of = {"openalex": resolve.OPENALEX, "crossref": "api.crossref.org", "arxiv": "export.arxiv.org"}
    where = dict(conn.execute("SELECT hash, MIN(path) FROM paths GROUP BY hash").fetchall())
    settled = unsettled = 0
    for file_hash, read in waiting.items():
        pending_hosts = [host_of.get(str(p).lower(), str(p)) for p in (read.get("pending") or ())]
        if pending_hosts and all(resolve.blocked_for(h) for h in pending_hosts):
            continue
        rel = where.get(file_hash)
        if rel is None or pipeline.by_identifier(read) or cfg.is_confidential(rel):
            continue
        if pipeline.process_file(cfg, None, file_hash, rel, previous=read)["pending"]:
            unsettled += 1
            if unsettled == 3:                  # not one odd paper: the registry is still out
                break
        else:
            settled += 1
    if settled:
        scanner.scan(cfg, conn)
    return settled


def add_appendix(cfg: Config, conn: sqlite3.Connection, rel: str, file_hash: str, work_id: str,
                 label: str | None = None) -> str:
    """File an indexed PDF as an appendix of a paper you named. Nothing is
    read, so it costs nothing. In the library folder it takes the paper's name
    plus "-appendix". Returns its path. The caller holds `exclusive(cfg)`."""
    work = appendices.link(cfg, conn, work_id, file_hash, label=label)["work"]
    if library.holds(cfg, rel):
        current = PurePosixPath(rel).name
        name = rename.proposed_name(work, current, appendix=True, allow_unverified=current.startswith("added-"))
        name = rename.free_name(cfg, rel, name, False) if name else None
        if name and (new_rel := rename.apply(cfg, rel, name, file_hash)):
            rel = new_rel
    scanner.scan(cfg, conn)
    return rel


def _tell(on_result: Callable[[Ingested], None] | None, item: Ingested) -> None:
    """Pass one file's outcome on; a failure there never stops the reading."""
    if on_result is not None:
        try:
            on_result(item)
        except Exception:                               # noqa: BLE001
            pass


def headline(item: Ingested) -> str:
    """One line describing a file's outcome, for logs and notifications."""
    name = PurePosixPath(item.rel).name
    if item.skipped:
        return f"{name}: skipped, {item.skipped}"
    if item.read is None:
        return f"{name}: not read"
    if item.work and (extra := (item.work.get("appendices") or {}).get(item.file_hash)):
        paper = item.work.get("meta") or {}
        return (f"[appendix] {extra['label']} of @{item.work['citekey']}, {paper.get('title')}"
                + ("" if item.work["files"] else " (that paper has no PDF yet)"))
    if item.work is None and appendices.detect(item.read):
        return f"{name}: an appendix, but of which paper is not clear; attach it to one yourself"
    meta = records.final_metadata(item.read)
    if not meta["title"]:
        kind = (item.read.get("reading") or {}).get("kind") or "unknown"
        return f"{name}: {item.read['status']} ({kind})"
    who = ", ".join(meta["surnames"][:3]) + (" et al." if len(meta["surnames"]) > 3 else "")
    return f"[{item.read['status']}] {who} ({meta['year']}) {meta['title']}"


def reread(cfg: Config, conn: sqlite3.Connection,
           targets: list[tuple[str | None, str, str]], *,
           clear_overrides: bool = False,
           progress: Callable[[int, int, str], None] | None = None) -> dict:
    """Re-read existing PDFs through the model and fresh registry lookups to repopulate metadata.

    `targets` is a list of `(work_id | None, rel_path, file_hash)`. Citekeys,
    collections, reading history, queue and Obsidian notes are preserved.
    The caller holds `exclusive(cfg)`.
    """
    from . import llm, pipeline

    topics = records.known_topics(cfg)
    api, no_key = None, False
    live_hashes = {row[0] for row in conn.execute("SELECT DISTINCT hash FROM paths")}
    done, failed = [], []

    def _update_work(work_id: str | None, file_hash: str) -> None:
        if not work_id:
            return
        work = works.load_one(cfg, work_id)
        if work is None:
            return
        # Attach the freshly read hash and drop superseded hashes no longer on disk
        # so works.sync() rebuilds metadata from this fresh read record.
        kept = [h for h in work.get("files") or [] if h == file_hash or h in live_hashes]
        if file_hash not in kept:
            kept.append(file_hash)
        work["files"] = kept
        if clear_overrides:
            for k in ("overrides", "override_source", "confirmed"):
                work["user"].pop(k, None)
        records.write_json(works.works_dir(cfg) / f"{work_id}.json", work)

    for idx, (work_id, rel, file_hash) in enumerate(targets, 1):
        if progress is not None:
            progress(idx, len(targets), PurePosixPath(rel).name)
        if appendices.is_one(conn, file_hash):
            failed.append((rel, "an appendix has no record of its own to re-read"))
            continue
        confidential = cfg.is_confidential(rel)
        if api is None and not confidential and not no_key:
            try:
                api = llm.client(cfg)
            except SystemExit:
                no_key = True
        if api is None and not confidential:
            # What the model read is worth more than what an identifier gives: keep it.
            before = records.load_read(cfg, file_hash)
            if pipeline.by_you(before):
                failed.append((rel, "you said what this PDF is; change it with Edit"))
                continue
            if before is not None and not pipeline.by_identifier(before):
                failed.append((rel, "no API key (run `refs setup-key`)"))
                continue
            item = Ingested(rel=rel, file_hash=file_hash)
            _identify(cfg, conn, item, None)
            if item.read is None:
                failed.append((rel, item.skipped))
            else:
                _update_work(work_id, file_hash)
                done.append((rel, item.read["status"], item.issues))
            continue
        if not confidential and (why := llm.not_ready(api, providers.of(cfg))):
            failed.append((rel, why))            # what was read before stays
            continue
        try:
            read = pipeline.process_file(cfg, api, file_hash, rel, topics, previous=None, refresh=True)
        except Exception as error:  # noqa: BLE001
            failed.append((rel, f"{type(error).__name__}: {error}"))
            continue
        cost = llm.cost(read.get("usage") or {})
        if cost:
            budget.record(conn, cost)

        _update_work(work_id, file_hash)
        done.append((rel, read["status"], read.get("issues") or []))

    if done:
        # scanner.scan() runs index.refresh_derived(), which runs works.sync().
        scanner.scan(cfg, conn)
    return {"done": len(done), "failed": failed, "results": done}
