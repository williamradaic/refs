"""The local index: a SQLite database that makes the library fast to query.

It is a cache, not the source of truth. It can be deleted at any time and
rebuilt with `refs scan`. Tables:

  files   one row per distinct PDF *content* (keyed by SHA-256 hash)
  paths   one row per location on disk; several paths can share one hash
  events  a log of what each scan noticed (added, moved, modified, ...)
  search  full-text index over titles, authors, file names, contexts and notes
  vectors one vector per item (and per piece of its note) for semantic search;
          see embed.py
  texts   the text of every page, to search inside the PDFs; see fulltext.py
"""

from __future__ import annotations

import copy
import fcntl
import json
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from . import appendices, budget, collection, contexts, embed, fulltext, highlights, naming, notes, notices, query, reading, records, subjects, works
from .config import Config

# Bump when the tables change. An older index is simply dropped and rebuilt.
SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS files (
    hash        TEXT PRIMARY KEY,   -- SHA-256 of the content: the file's identity
    size        INTEGER NOT NULL,
    first_seen  TEXT NOT NULL,
    supersedes  TEXT,               -- hash of the earlier version, if edited in place
    work_id     TEXT,               -- the work (paper) this file is a copy or version of
    citekey     TEXT,
    kind        TEXT,               -- paper, book, chapter, report, appendix, other, unknown
    kind_source TEXT,               -- 'path' = guess from names/folders; 'read' = pipeline
    g_title     TEXT,               -- title, authors, year: from the read record when the
    g_authors   TEXT,               --   file has been processed, else guessed from its name
    g_year      INTEGER,            --   (g_authors is a JSON list of surnames)
    g_ids       TEXT,               -- JSON, e.g. {"nber": "32515"}
    status      TEXT,               -- verified, extracted, needs-review, classified, ...
    venue       TEXT,
    doi         TEXT,
    description TEXT,
    tags        TEXT,               -- JSON list
    pages       INTEGER,            -- your markup (reading.py): page count, pages that
    marked_pages INTEGER,           --   carry your marks, and the marks; NULL = not
    marks       INTEGER,            --   counted yet. Counted once per content.
    read_status TEXT,               -- the work's read status and queue time, copied
    queued      TEXT,               --   from its work file for the read:/queued: filters
    collections TEXT,               -- JSON list: the work's collections, yours and the
                                    --   ones its folders stand for (collection.py)
    marks_by    TEXT,               -- JSON {author: marks}: everyone's marks in this file,
    marks_latest TEXT,              --   and the newest one's date (annotations.py)
    is_working_paper INTEGER,       -- 1 when this file's read record is a working paper
    appendix    TEXT,               -- for an appendix of the work: what it is called
                                    --   ("Online appendix"); NULL = the paper itself
    notices     TEXT                -- JSON list: the work's retractions and corrections,
                                    --   worst first (notices.py); NULL = none known
);

CREATE TABLE IF NOT EXISTS paths (
    path        TEXT PRIMARY KEY,   -- a stored path (config.py)
    hash        TEXT NOT NULL REFERENCES files(hash),
    inode       INTEGER,
    mtime       REAL,
    birthtime   REAL,
    size        INTEGER,
    last_seen   TEXT,
    context     TEXT,               -- e.g. Research/bets
    area        TEXT,
    slug        TEXT
);
CREATE INDEX IF NOT EXISTS paths_hash ON paths(hash);
CREATE INDEX IF NOT EXISTS paths_context ON paths(context);
CREATE INDEX IF NOT EXISTS files_work_id ON files(work_id);
CREATE INDEX IF NOT EXISTS files_status ON files(status);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY,
    ts       TEXT NOT NULL,
    kind     TEXT NOT NULL,         -- added, copy, moved, modified, removed, restored
    path     TEXT NOT NULL,
    old_path TEXT,
    hash     TEXT
);

CREATE TABLE IF NOT EXISTS asks (
    key     TEXT PRIMARY KEY,       -- fingerprint of model, query and shortlist
    created TEXT NOT NULL,          -- UTC, ISO format
    query   TEXT NOT NULL,
    answer  TEXT NOT NULL,          -- JSON list of [item id, why]
    cost    REAL NOT NULL           -- dollars, at list price
);
CREATE INDEX IF NOT EXISTS asks_created ON asks(created);

CREATE TABLE IF NOT EXISTS lookups (
    hash    TEXT PRIMARY KEY,       -- a PDF looked up by its printed identifiers only
    created TEXT NOT NULL,          --   (no API key) and not identified, so it is not
    why     TEXT NOT NULL           --   opened again on every pass (ingest.py)
);

CREATE TABLE IF NOT EXISTS put_off (
    hash    TEXT PRIMARY KEY,       -- a PDF left for later at the last try
    created TEXT NOT NULL,
    why     TEXT NOT NULL           -- (ingest.py; the page says it)
);

CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    hash UNINDEXED, title, authors, aliases, filename, context, venue, tags, description, notes,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


# Verified schema cache: (resolved_path, st_dev, st_ino) -> PRAGMA schema_version.
# Any DDL change (CREATE/ALTER/DROP) bumps SQLite's schema_version cookie, and
# deleting/recreating the DB changes st_ino, so the cache is never stale.
_verified_dbs: dict[tuple[str, int, int], int] = {}
_verified_lock = threading.Lock()


@contextmanager
def _setting_up(db_path: Path) -> Iterator[None]:
    """Only one at a time creates or changes the tables, among the threads of
    this program and other refs programs (the page's first requests arrive
    together, and a command can run beside it). The others wait here, then find
    it done. An OS file lock next to the index, like ingest.exclusive, which
    cannot be used: whoever holds that one opens the index too."""
    with db_path.with_name(db_path.name + ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)       # released when the file is closed
        yield


class Index(sqlite3.Connection):
    """The index's connection, which also knows how to read a search."""
    economics = True               # expand what economists abbreviate ("IO", "RDD")?


def connect(cfg: Config) -> Index:
    """Open (and if needed create) the index."""
    db_path = cfg.index_db
    db_key: tuple[str, int, int] | None = None
    try:
        st = db_path.stat()
        db_key = (str(db_path), st.st_dev, st.st_ino)
    except OSError:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30, factory=Index)
    try:
        conn.economics = subjects.economics(cfg.fields)
        conn.row_factory = sqlite3.Row            # rows behave like dictionaries
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA cache_size = -16000")
        try:
            conn.execute("PRAGMA mmap_size = 67108864")
        except sqlite3.OperationalError:
            pass

        # Fast path: this DB file was already verified and its SQLite schema_version
        # cookie has not changed, so skip WAL setup and metadata queries.
        cookie = conn.execute("PRAGMA schema_version").fetchone()[0]
        if db_key is not None:
            with _verified_lock:
                if _verified_dbs.get(db_key) == cookie:
                    return conn

        # The usual case: the index is already as this version wants it. Then
        # nothing is written, so opening it never waits for a scan that holds the
        # write lock (the web page opens the index on every request).
        if not _schema_current(conn):
            with _setting_up(db_path):
                conn.execute("PRAGMA journal_mode = WAL")  # lets a reader and a writer coexist
                if not _schema_current(conn):              # not done by another while this one waited
                    _set_up(cfg, conn)
        try:
            st = db_path.stat()
            with _verified_lock:
                _verified_dbs[(str(db_path), st.st_dev, st.st_ino)] = (
                    conn.execute("PRAGMA schema_version").fetchone()[0]
                )
        except OSError:
            pass
        return conn
    except BaseException:
        conn.close()
        raise


def look(cfg: Config) -> Index | None:
    """Open the index only to read it: nothing is created, brought up to date or
    written. None when there is none yet, or another version of refs made it."""
    try:
        conn = sqlite3.connect(f"{cfg.index_db.absolute().as_uri()}?mode=rw", timeout=30, factory=Index, uri=True)
    except sqlite3.OperationalError:
        return None
    try:
        conn.economics = subjects.economics(cfg.fields)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        try:
            conn.execute("PRAGMA mmap_size = 67108864")
        except sqlite3.OperationalError:
            pass
        if _schema_current(conn):
            return conn
        conn.close()
        return None
    except BaseException:
        conn.close()
        raise


def _ensure_indexes(conn: sqlite3.Connection) -> None:
    """Create secondary indexes in place without forcing a full index rebuild."""
    conn.execute("CREATE INDEX IF NOT EXISTS files_appendix ON files(appendix) WHERE appendix IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS files_read_status ON files(read_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS files_g_year ON files(g_year)")
    conn.execute("CREATE INDEX IF NOT EXISTS files_queued ON files(queued) WHERE queued IS NOT NULL AND queued != ''")


def _set_up(cfg: Config, conn: sqlite3.Connection) -> None:
    """Create the tables, or bring an older index up to date. The caller holds _setting_up()."""
    # An index from an older version of the program is thrown away, not migrated:
    # everything in it can be recomputed from the files on disk.
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'meta'"
    ).fetchone()
    if has_meta:
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if row is None or int(row["value"]) != SCHEMA_VERSION:
            for table in ("search", "events", "paths", "files", "meta"):
                conn.execute(f"DROP TABLE IF EXISTS {table}")

    # The search table gained a `notes` column. Only that table is rebuilt (from
    # the rows already in the index), not the whole index: a full rebuild
    # would mean reading every PDF again.
    old_search = [r["name"] for r in conn.execute("PRAGMA table_info(search)")]
    rebuild_search = bool(old_search) and "notes" not in old_search
    if rebuild_search:
        conn.execute("DROP TABLE search")

    conn.executescript(SCHEMA)
    # Columns added since schema 3 are added in place, for the same reason:
    # `files` holds every hash, and rebuilding it would mean hashing every PDF.
    have_files = {r["name"] for r in conn.execute("PRAGMA table_info(files)")}
    for column, kind in ADDED_COLUMNS:
        if column not in have_files:
            conn.execute(f"ALTER TABLE files ADD COLUMN {column} {kind}")
    have_paths = {r["name"] for r in conn.execute("PRAGMA table_info(paths)")}
    for column, kind in ADDED_PATH_COLUMNS:
        if column not in have_paths:
            conn.execute(f"ALTER TABLE paths ADD COLUMN {column} {kind}")
    _ensure_indexes(conn)
    embed.ensure_schema(conn)
    highlights.ensure_schema(conn)
    budget.ensure_schema(conn)
    conn.executescript(fulltext.SCHEMA)
    conn.execute("DROP INDEX IF EXISTS highlights_hash")
    # Quotes read another way than now are read again: at the next scan, or when shown.
    row = conn.execute("SELECT value FROM meta WHERE key = 'highlights_version'").fetchone()
    if row is None or row["value"] != str(highlights.VERSION):
        conn.execute("DELETE FROM highlights_done WHERE hash IN (SELECT hash FROM files WHERE marks > 0)")
        conn.execute("UPDATE files SET marks_by = NULL WHERE marks > 0")
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('highlights_version', ?)", (str(highlights.VERSION),))
    conn.execute(
        "INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
    )
    if rebuild_search:
        refresh_derived(cfg, conn)
    conn.commit()


# Columns newer than the base schema 3 tables (added in place by connect()).
ADDED_COLUMNS = [("pages", "INTEGER"), ("marked_pages", "INTEGER"), ("marks", "INTEGER"),
                 ("read_status", "TEXT"), ("queued", "TEXT"), ("collections", "TEXT"),
                 ("marks_by", "TEXT"), ("marks_latest", "TEXT"), ("is_working_paper", "INTEGER"),
                 ("appendix", "TEXT"), ("notices", "TEXT")]
ADDED_PATH_COLUMNS = [("birthtime", "REAL")]
# (An index made before December 2026 also has a `term` in `paths`, which nothing reads.)

# What connect() creates, so it can tell, by reading only, that there is nothing to do.
_TABLES = {"meta", "files", "paths", "events", "search", "vectors",
           "highlights", "highlights_done", "asks", "spending", "lookups", "put_off",
           "texts", "texts_index", "texts_done"}
_INDEXES = {"paths_hash", "paths_context", "files_work_id", "files_status",
            "files_appendix", "files_read_status", "files_g_year", "files_queued",
            "asks_created", "spending_kind_created", "texts_hash"}


def _schema_current(conn: sqlite3.Connection) -> bool:
    """Is this the current schema, with every table, index and added column?"""
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master")}
    if not (_TABLES | _INDEXES) <= names:
        return False
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row is None or row["value"] != str(SCHEMA_VERSION):
        return False
    row = conn.execute("SELECT value FROM meta WHERE key = 'highlights_version'").fetchone()
    if row is None or row["value"] != str(highlights.VERSION):
        return False
    if "notes" not in {r["name"] for r in conn.execute("PRAGMA table_info(search)")}:
        return False
    have_files = {r["name"] for r in conn.execute("PRAGMA table_info(files)")}
    if not all(column in have_files for column, _ in ADDED_COLUMNS):
        return False
    have_paths = {r["name"] for r in conn.execute("PRAGMA table_info(paths)")}
    return all(column in have_paths for column, _ in ADDED_PATH_COLUMNS)


def count_marks(cfg: Config, conn: sqlite3.Connection, local_paths: dict[str, str]) -> int:
    """Count your markup in every file not counted yet (reading.py).

    `local_paths` maps a stored path to its hash, for files that are
    on this Mac (counting an online-only file would force a download). A file
    is counted once: annotating it changes its content, so it comes back as a
    new hash. Returns how many files were counted.
    """
    # marks_by is newer than the counts: files counted before it are counted
    # again, once.
    todo = {h for (h,) in conn.execute(
        "SELECT hash FROM files WHERE marked_pages IS NULL OR marks_by IS NULL")}
    if not todo:
        return 0
    authors = {name.strip().lower() for name in cfg.annotation_authors}
    counted = 0
    for rel, file_hash in local_paths.items():
        if file_hash not in todo:
            continue
        todo.discard(file_hash)                  # one path per content is enough
        # One opening of the PDF: count marks and extract highlights in one pass.
        found = reading.survey(cfg.absolute(rel), authors, extract_highlights=True)
        conn.execute("UPDATE files SET pages=?, marked_pages=?, marks=?, marks_by=?, marks_latest=? "
                     "WHERE hash=?",
                     (found["pages"], found["marked_pages"], found["marks"],
                      json.dumps(found["by_author"], ensure_ascii=False), found["latest"], file_hash))
        highlights.store(conn, file_hash, found["highlights"] if found["marks"] > 0 else [])
        counted += 1
    return counted


def _ancestors(file_hash: str, supersedes: dict[str, str | None]) -> list[str]:
    """This content and the versions it replaced, newest first. Annotating a
    PDF in several sittings makes a chain: each save supersedes the last."""
    chain, seen = [file_hash], {file_hash}
    while (older := supersedes.get(chain[-1])) and older not in seen:
        chain.append(older)
        seen.add(older)
    return chain


# An annotated PDF is a new file to the computer; `supersedes` ties it to the
# version that was read. The index can be deleted, and another Mac has its own, so
# the work remembers this too: `versions`, {content on disk: content in `files`}.
VERSIONS_KEPT = 20


def _versions_from_works(conn: sqlite3.Connection, all_works: dict[str, dict]) -> None:
    """Tell a new index which PDFs are annotated versions of which."""
    known = [(older, newer) for w in all_works.values() for newer, older in (w.get("versions") or {}).items()]
    if known:
        conn.executemany("UPDATE files SET supersedes=? WHERE hash=? AND supersedes IS NULL AND hash<>?",
                         [(older, newer, older) for older, newer in known])


def _versions_to_works(cfg: Config, all_works: dict[str, dict], file_to_work: dict[str, str],
                       versions_by_hash: dict[str, list[str]]) -> None:
    """Note the annotated versions on disk on their works."""
    found: dict[str, dict[str, str]] = {}
    for file_hash, chain in versions_by_hash.items():
        if file_hash in file_to_work or len(chain) == 1:
            continue
        filed = next((h for h in chain if h in file_to_work), None)
        if filed is not None:
            found.setdefault(file_to_work[filed], {})[file_hash] = filed
    for work_id, versions in found.items():
        work = all_works.get(work_id)
        before = (work or {}).get("versions") or {}
        if work is None or all(before.get(new) == old for new, old in versions.items()):
            continue
        work = all_works[work_id] = copy.deepcopy(work)
        kept = {k: v for k, v in before.items() if k not in versions}
        work["versions"] = dict([*kept.items(), *versions.items()][-VERSIONS_KEPT:])
        records.write_json(works.works_dir(cfg) / f"{work_id}.json", work)


def _reading_rank(e: tuple[int, int, int]) -> tuple[int, int]:
    return (reading.RANK.get(reading.detect(e[0], e[1]), -1), e[1])


def _detect_reading(cfg: Config, conn: sqlite3.Connection, all_works: dict) -> list[dict]:
    """Update each work's detected read status from its files' markup, and copy
    read status and queue time into `files` for the filters. Returns the works
    that just became read by detection and so left the queue."""
    best: dict[str, tuple[int, int, int]] = {}
    best_rank: dict[str, tuple[int, int]] = {}
    for row in conn.execute(
            "SELECT work_id, pages, marked_pages, marks FROM files WHERE work_id IS NOT NULL "
            "AND marked_pages IS NOT NULL AND appendix IS NULL AND hash IN (SELECT hash FROM paths)"):
        wid = row["work_id"]
        evidence = (row["pages"], row["marked_pages"], row["marks"])
        r = _reading_rank(evidence)
        if wid not in best_rank or r > best_rank[wid]:
            best[wid] = evidence
            best_rank[wid] = r

    finished = []
    wdir = works.works_dir(cfg)
    for work_id, work in list(all_works.items()):
        evidence = best.get(work_id)
        if evidence is None:
            continue
        status = reading.detect(evidence[0], evidence[1])
        if status is None:
            continue
        before = work.get("read_auto") or {}
        old = before.get("status")
        if old and (reading.RANK[status] < reading.RANK[old]
                    or (status == old and evidence[1] <= before.get("pages", 0))):
            continue
        work = copy.deepcopy(work)
        all_works[work_id] = work
        if reading.apply_detection(work, evidence):
            finished.append(work)
        records.write_json(wdir / f"{work_id}.json", work)

    if all_works:
        conn.executemany(
            "UPDATE files SET read_status=?, queued=? WHERE work_id=? "
            "AND (read_status IS NOT ? OR queued IS NOT ?)",
            [(rs := reading.effective(work)[0], q := work["user"].get("queued"), work_id, rs, q)
             for work_id, work in all_works.items()],
        )
    return finished


# --- Provisional document kind ------------------------------------------------

# Words that say a PDF is not a paper: refs keeps papers, books and chapters, and
# tells slides, problem sets, syllabi and notes apart only to leave them alone.
_LIST_RE = re.compile(r"syllab|reading[ _-]?list")
_NOT_PAPER_RE = re.compile(
    r"problem[ _-]?set|pset|(?<![a-z])ps[ _-]?\d|homework|(?<![a-z])hw[ _-]?\d"
    r"|solutions?(?![a-z])|exams?(?![a-z])|midterm|(?<![a-z])final(?![a-z ]| paper)"
    r"|notes|slides?(?![a-z])|lecture|handout|(?<![a-z])week[ _-]?\d|class[ _-]?\d"
    r"|(?<![a-z])sections?(?![a-z])"
)


def _stem(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    dot = name.rfind(".")
    return name[:dot] if dot > 0 else name


def guess_kind(rel: str, ctx: contexts.Context, guess: naming.NameGuess) -> str:
    """First, cheap guess at what a PDF is, from its name and folder alone:
    "paper", "other" (not a paper) or "unknown". Reading the PDF replaces it."""
    folders_raw, _, name_raw = rel.rpartition("/")
    name = name_raw.lower()
    folders = folders_raw.lower()
    title_words = len((guess.title or "").split())

    # A bare NBER/SSRN/arXiv id, or a name in the house convention with a real
    # title, is a paper whatever words that title contains ("...-nobel-lecture").
    if guess.style in {"jstor", "id"}:
        return "paper"
    if guess.style == "convention" and ((guess.authors and title_words >= 2) or title_words >= 3):
        return "paper"

    # Otherwise look for tell-tale words, first in the file name, then in the
    # folders above it ("Problem Sets/coding/plot.pdf").
    for text in (name, folders):
        if _LIST_RE.search(text):
            return "other"
        if text is folders and "reading" in text:
            break       # inside a readings folder: leave it to the rules below
        if _NOT_PAPER_RE.search(text):
            return "other"

    # Anything inside a folder of a readings folder, or named like "Author 2017".
    if ctx.in_readings or guess.looks_like_paper:
        return "paper"
    return "unknown"


# --- Derived columns and the search index -------------------------------------

_STYLE_RANK = {"convention": 0, "jstor": 1, "loose": 2, "id": 3, "none": 4}


def _refresh_derived_with_aux(
    cfg: Config, conn: sqlite3.Connection,
) -> tuple[list[dict], dict[str, str], dict[str, str]]:
    """Core refresh_derived returning `(finished, note_text, hl_text)` so scan()
    can hand the already-loaded notes and highlights straight to embed.refresh()."""
    by_hash: dict[str, list[tuple[str, contexts.Context]]] = {}

    # 1. Context columns for every path (update only rows whose derived context changed).
    layout = contexts.layout_for(cfg)
    path_updates = []
    for row in conn.execute(
        "SELECT path, hash, context, area, slug FROM paths"
    ).fetchall():
        rel_path = row["path"]
        ctx = layout.derive(rel_path)
        if (row["context"] != ctx.key or row["area"] != ctx.area
                or row["slug"] != ctx.slug):
            path_updates.append((ctx.key, ctx.area, ctx.slug, rel_path))
        by_hash.setdefault(row["hash"], []).append((rel_path, ctx))
    if path_updates:
        conn.executemany(
            "UPDATE paths SET context=?, area=?, slug=? WHERE path=?", path_updates,
        )

    # 2. Per file: metadata from its read record if the pipeline has processed it,
    #    otherwise the most informative file name among its paths.
    file_to_work, all_works, all_reads = works.sync_with_state(cfg)
    _versions_from_works(conn, all_works)
    supersedes = dict(conn.execute("SELECT hash, supersedes FROM files").fetchall())
    note_text = notes.bodies(cfg)           # your reading notes, by citekey
    hl_text = highlights.all_text_by_hash(conn)

    # Collections (collection.py). A work is in the collections its PDFs'
    # folders stand for, wherever each PDF is, and in those you put it in.
    # Worked out per work first, so every file of a work carries the same
    # list and a filter finds the work through any of its files.
    versions_by_hash = {h: _ancestors(h, supersedes) for h in by_hash}
    work_of_hash = {
        h: next((file_to_work[v] for v in versions if v in file_to_work), None)
        for h, versions in versions_by_hash.items()
    }
    _versions_to_works(cfg, all_works, file_to_work, versions_by_hash)
    from_folders: dict[str, dict[str, None]] = {}       # work id (or hash) -> names, in order
    for file_hash, located in by_hash.items():
        names = from_folders.setdefault(work_of_hash[file_hash] or file_hash, {})
        for _, ctx in located:
            if (found := collection.implicit(ctx)) is not None:
                names[found] = None

    explicit_by_work = {wid: collection.explicit(w) for wid, w in all_works.items()}

    def collections_of(work_id: str | None, file_hash: str) -> list[str]:
        mine = explicit_by_work.get(work_id, []) if work_id else []
        extra = from_folders.get(work_id or file_hash)
        if not extra:
            return mine
        if not mine:
            return list(extra)
        return list(dict.fromkeys([*mine, *extra]))

    # Appendices (appendices.py): files of a work that are not the paper. An
    # annotated one is a new hash, so the versions it replaced are asked too.
    label_of: dict[str, str] = {}
    for h, versions in versions_by_hash.items():
        held = (all_works.get(work_of_hash[h] or "") or {}).get("appendices") or {}
        if (noted := next((held[v] for v in versions if v in held), None)) is not None:
            label_of[h] = noted.get("label") or appendices.DEFAULT_LABEL
    # Highlights kept in a paper's record count like those in its PDFs.
    for h, wid in work_of_hash.items():
        if h not in label_of and (kept := highlights.kept_text(all_works.get(wid) or {})):
            hl_text[h] = "\n".join(filter(None, [hl_text.get(h), kept]))
    # What they add to the paper's own search row: file names and your highlights.
    extra_names: dict[str, list[str]] = {}
    extra_text: dict[str, list[str]] = {}
    for h in label_of:
        wid = work_of_hash[h]
        extra_names.setdefault(wid, []).extend(_stem(p) for p, _ in by_hash[h])
        if h in hl_text:
            extra_text.setdefault(wid, []).append(hl_text[h])

    existing_files = {
        r[0]: tuple(r[1:]) for r in conn.execute(
            "SELECT hash, g_title, g_authors, g_year, g_ids, kind, kind_source, status, "
            "venue, doi, description, tags, work_id, citekey, collections, is_working_paper, appendix "
            "FROM files WHERE hash NOT LIKE 'work:%'"
        )
    }
    file_updates = []
    desired_search: dict[str, tuple] = {}
    for file_hash, located in by_hash.items():
        guesses = [(naming.parse_filename(p.rsplit("/", 1)[-1]), p, ctx) for p, ctx in located]
        if len(guesses) > 1:
            guesses.sort(key=lambda item: _STYLE_RANK[item[0].style])
        best, best_path, best_ctx = guesses[0]

        # Merge identifiers from all names (one copy may be "w32515.pdf").
        ids: dict[str, str] = {}
        for guess, _, _ in guesses:
            ids.update(guess.ids)

        # Defaults: guessed from names and folders.
        kind_ctx = next((ctx for _, _, ctx in guesses if ctx.in_readings), best_ctx)
        title, authors, year = best.title, best.authors, best.year
        kind, kind_source = guess_kind(best_path, kind_ctx, best), "path"
        status = venue = doi = description = None
        is_wp = 0
        tags: list[str] = []

        # An edited file (annotated, say) has a new hash but is the same document:
        # fall back to the read record of the versions it replaced.
        versions = versions_by_hash[file_hash]
        read = next((r for h in versions if (r := all_reads.get(h)) is not None), None)
        if read is not None:
            status = read["status"]
            if registry := read.get("registry"):       # confidential files: ids only
                ids.update({"doi": registry["record"]["doi"]} if registry["record"].get("doi") else {})
            if printed := read.get("reading"):
                meta = records.final_metadata(read)
                title = meta["title"] or title
                authors = meta["surnames"] or authors
                year = meta["year"] or year
                venue, doi = meta["venue"], meta["doi"]
                kind, kind_source = records.kind_of(printed), "read"
                if kind == "appendix" and work_of_hash[file_hash] and file_hash not in label_of:
                    kind = "paper"          # you said it is not one
                description = printed.get("description")
                is_wp = 1 if printed.get("is_working_paper") else 0
                tags = [*printed.get("fields", []), *printed.get("methods", []), *printed.get("topics", [])]

        # A file that belongs to a work shows the work's metadata: a working
        # paper filed under its published version is listed as that publication.
        work_id = work_of_hash[file_hash]
        citekey = None
        former_names: list[str] = []
        if work_id and "meta" in all_works.get(work_id, {}):
            work = all_works[work_id]
            meta, citekey = work["meta"], work["citekey"]
            title, year = meta.get("title") or title, meta.get("year") or year
            authors = [a["family"] for a in meta.get("authors") or [] if a.get("family")] or authors
            venue, doi, status = meta.get("venue"), meta.get("doi"), meta.get("status")
            # Model tags (minus any the user hid) plus your own personal tags;
            # collections are kept apart, in their own column (collection.py).
            hidden_tags = {t.lower() for t in (work["user"].get("hidden_tags") or [])}
            auto_tags = [t for t in (work.get("tags") if "tags" in work else tags)
                         if t.lower() not in hidden_tags]
            user_tags = work["user"].get("tags") or []
            tags = list(dict.fromkeys([*auto_tags, *user_tags]))
            ids.update({f"alias{n}": a for n, a in enumerate(
                [*work.get("aliases", []), *work.get("bib_keys", {})])})
            former_names = work["user"].get("former_names", [])

        if file_hash in label_of:
            kind, kind_source, description, is_wp = "appendix", "read", None, 0
            status = status or "classified"     # filed: nothing left to identify

        cols = collections_of(work_id, file_hash)
        new_vals = (
            title, json.dumps(authors, ensure_ascii=False), year, json.dumps(ids), kind,
            kind_source, status, venue, doi, description,
            json.dumps(tags, ensure_ascii=False), work_id, citekey,
            json.dumps(cols, ensure_ascii=False), is_wp, label_of.get(file_hash),
        )
        if existing_files.get(file_hash) != new_vals:
            file_updates.append((*new_vals, file_hash))
        if file_hash in label_of:
            continue                        # found through its paper, never by itself

        # 3. One search row per file. `aliases` holds author initials, so that
        #    "blp" finds Berry-Levinsohn-Pakes.
        initials = "".join(a[0] for a in authors if a) if len(authors) >= 2 else ""
        desired_search[file_hash] = (
            title or "",
            " ".join(authors),
            " ".join(filter(None, [initials, citekey, *ids.values()])),
            " ".join([*(_stem(p) for p, _ in located),
                      *(_stem(n) for n in former_names), *extra_names.get(work_id, ())]),
            " ".join([*(f"{ctx.key} {ctx.below}" for _, ctx in located),
                      *cols]),
            venue or "",
            " ".join(tags),
            description or "",
            "\n".join(filter(None, [note_text.get(notes.stem(citekey), ""), hl_text.get(file_hash, ""),
                                    *extra_text.get(work_id, ())])),
        )

    if file_updates:
        conn.executemany(
            "UPDATE files SET g_title=?, g_authors=?, g_year=?, g_ids=?, kind=?, kind_source=?, "
            "status=?, venue=?, doi=?, description=?, tags=?, work_id=?, citekey=?, collections=?, "
            "is_working_paper=?, appendix=? WHERE hash=?",
            file_updates,
        )

    # 4. Read status: detected from your markup, laid under what you set.
    finished = _detect_reading(cfg, conn, all_works)

    # 5. Works with no PDF on disk (quick-added without a file, or imported from
    #    Zotero) get a stand-in row, so they can be found like any other.
    with_files = {file_to_work[h] for h in by_hash if h in file_to_work and h not in label_of}
    with_files |= {work_of_hash[h] for h in by_hash if work_of_hash[h] and h not in label_of}
    existing_stubs = {
        r[0]: tuple(r) for r in conn.execute(
            "SELECT hash, size, first_seen, work_id, citekey, kind, kind_source, "
            "g_title, g_authors, g_year, g_ids, status, venue, doi, description, tags, "
            "read_status, queued, collections, is_working_paper FROM files WHERE hash LIKE 'work:%'"
        )
    }
    desired_stubs: dict[str, tuple] = {}
    for work_id, work in all_works.items():
        if work_id in with_files or "meta" not in work:
            continue
        meta, user = work["meta"], work["user"]
        authors = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
        hidden_tags = {t.lower() for t in (user.get("hidden_tags") or [])}
        auto_tags = [t for t in work.get("tags", []) if t.lower() not in hidden_tags]
        tags = list(dict.fromkeys([*auto_tags, *user.get("tags", [])]))
        cols = explicit_by_work.get(work_id, [])
        stub_hash = f"work:{work_id}"
        desired_stubs[stub_hash] = (
            stub_hash, 0, work["created"], work_id, work["citekey"], meta.get("kind"),
            "work", meta.get("title"), json.dumps(authors, ensure_ascii=False), meta.get("year"),
            "{}", "no-file", meta.get("venue"), meta.get("doi"), work.get("description"),
            json.dumps(tags, ensure_ascii=False), reading.effective(work)[0], user.get("queued"),
            json.dumps(cols, ensure_ascii=False), 1 if meta.get("is_working_paper") else 0,
        )
        initials = "".join(a[0] for a in authors if a) if len(authors) >= 2 else ""
        desired_search[stub_hash] = (
            meta.get("title") or "", " ".join(authors),
            " ".join(filter(None, [initials, work["citekey"], *work.get("aliases", []),
                                   *work.get("bib_keys", {})])),
            " ".join(extra_names.get(work_id, ())), " ".join(cols), meta.get("venue") or "", " ".join(tags),
            work.get("description") or "",
            "\n".join(filter(None, [note_text.get(notes.stem(work["citekey"]), ""),
                                    highlights.kept_text(work), *extra_text.get(work_id, ())])),
        )
    stale_stubs = [(h,) for h in existing_stubs if h not in desired_stubs]
    changed_stubs = [vals for h, vals in desired_stubs.items() if existing_stubs.get(h) != vals]
    if stale_stubs:
        conn.executemany("DELETE FROM files WHERE hash=?", stale_stubs)
    if changed_stubs:
        conn.executemany(
            "INSERT OR REPLACE INTO files (hash, size, first_seen, work_id, citekey, kind, kind_source, "
            "g_title, g_authors, g_year, g_ids, status, venue, doi, description, tags, "
            "read_status, queued, collections, is_working_paper) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            changed_stubs,
        )

    # 6. Diff the FTS5 search table so unchanged rows cause zero WAL churn.
    existing_search: dict[str, list[tuple[int, tuple]]] = {}
    for r in conn.execute(
        "SELECT hash, rowid, title, authors, aliases, filename, context, venue, tags, description, notes "
        "FROM search"
    ):
        existing_search.setdefault(r[0], []).append((r[1], tuple(r[2:])))
    stale_rowids: list[tuple[int]] = []
    insert_search: list[tuple] = []
    for h, entries in existing_search.items():
        wanted = desired_search.get(h)
        if wanted is None:
            stale_rowids.extend((rid,) for rid, _ in entries)
        elif len(entries) != 1 or entries[0][1] != wanted:
            stale_rowids.extend((rid,) for rid, _ in entries)
            insert_search.append((h, *wanted))
    for h, wanted in desired_search.items():
        if h not in existing_search:
            insert_search.append((h, *wanted))
    if stale_rowids:
        conn.executemany("DELETE FROM search WHERE rowid=?", stale_rowids)
    if insert_search:
        conn.executemany(
            "INSERT INTO search (hash, title, authors, aliases, filename, context, venue, tags, "
            "description, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            insert_search,
        )

    notices.update_index(cfg, conn, all_works)
    return finished, note_text, hl_text


def refresh_derived(cfg: Config, conn: sqlite3.Connection) -> list[dict]:
    """Recompute everything that follows from paths alone.

    Run after every scan. Contexts, name guesses, provisional kinds and the
    search index are all functions of the current paths, and only changed rows
    are written back. Returns the works that left the queue because they were
    detected as read.
    """
    finished, _, _ = _refresh_derived_with_aux(cfg, conn)
    return finished


def refresh_work(cfg: Config, conn: sqlite3.Connection, work: dict) -> dict:
    """Re-derive metadata for a single work from its read records + user edits,
    write it to disk, and update only its rows in `files` and `search`.

    Avoids walking the folders and rebuilding the whole FTS5 table on /edit,
    /confirm, /doi, and published-update applies.
    """
    not_appendices = set((work.get("user") or {}).get("not_appendices") or ())
    candidates = []
    for h in (work.get("files") or []):
        r = records.load_read(cfg, h)
        if r is None:
            continue
        kind = (r.get("reading") or {}).get("kind")
        if h in not_appendices and kind == "appendix":
            r = {**r, "reading": {**r["reading"], "kind": "paper"}}
            kind = "paper"
        if kind in records.LIBRARY_KINDS:
            candidates.append(r)
    if candidates:
        if len(candidates) == 1:
            best = candidates[0]
            best_meta = works._meta_from(best)
        else:
            scored = [(works._STATUS_RANK.get(r["status"], 9), (m := works._meta_from(r))["is_working_paper"], r, m)
                      for r in candidates]
            _, _, best, best_meta = min(scored, key=lambda item: (item[0], item[1]))
        work["meta"] = best_meta
        reading_rec = best.get("reading") or {}
        work["description"] = reading_rec.get("description")
        hidden = {t.lower() for t in (work["user"].get("hidden_tags") or [])}
        raw_tags = [*reading_rec.get("fields", []), *reading_rec.get("methods", []),
                    *reading_rec.get("topics", [])]
        work["tags"] = [t for t in raw_tags if t.lower() not in hidden]
    if "meta" in work:
        works.apply_user_edits(work)
    records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work)

    work_id = work["id"]
    meta = work.get("meta") or {}
    user = work.get("user") or {}
    citekey = work.get("citekey")
    title = meta.get("title")
    year = meta.get("year")
    authors = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
    venue, doi, status = meta.get("venue"), meta.get("doi"), meta.get("status")
    kind = meta.get("kind")
    description = work.get("description")
    tags = works.shown_tags(work)
    former_names = user.get("former_names") or []
    initials = "".join(a[0] for a in authors if a) if len(authors) >= 2 else ""
    note_body = notes.read(cfg, work)["body"].strip() if citekey and notes.enabled(cfg) else ""
    read_status = reading.effective(work)[0]
    queued = user.get("queued")
    found_notices = notices.of(work, notices.load(cfg))      # a corrected DOI has its own

    rows = conn.execute(
        "SELECT hash, g_ids, collections FROM files WHERE work_id=? AND appendix IS NULL", (work_id,)
    ).fetchall()
    # Its appendices' file names and highlights are part of the paper's search row.
    extras = appendices.of_work(conn, work_id)
    extra_names = [PurePosixPath(a["path"]).stem for a in extras]
    extra_hashes = list(dict.fromkeys(a["hash"] for a in extras))
    extra_hl: dict[str, list[str]] = {}
    if extra_hashes:
        placeholders = ",".join("?" * len(extra_hashes))
        for r in conn.execute(
            f"SELECT hash, quote, comment FROM highlights WHERE hash IN ({placeholders}) ORDER BY idx",
            extra_hashes,
        ):
            part = " ".join(p for p in (r["quote"], r["comment"]) if p)
            if part:
                extra_hl.setdefault(r["hash"], []).append(part)
    extra_text = ["\n".join(extra_hl[h]) for h in extra_hashes if h in extra_hl]
    layout = contexts.layout_for(cfg)
    for row in rows:
        file_hash = row["hash"]
        is_stub = file_hash == f"work:{work_id}"
        cols = json.loads(row["collections"] or "[]")
        ids = json.loads(row["g_ids"] or "{}")
        if not is_stub:
            ids = {k: v for k, v in ids.items() if not k.startswith("alias")}
            ids.update({f"alias{n}": a for n, a in enumerate(
                [*work.get("aliases", []), *work.get("bib_keys", {})])})
        conn.execute(
            "UPDATE files SET g_title=?, g_authors=?, g_year=?, g_ids=?, kind=?, status=?, "
            "venue=?, doi=?, description=?, tags=?, citekey=?, read_status=?, queued=?, "
            "is_working_paper=? WHERE hash=?",
            (title, json.dumps(authors, ensure_ascii=False), year, json.dumps(ids), kind,
             "no-file" if is_stub else status, venue, doi, description,
             json.dumps(tags, ensure_ascii=False), citekey, read_status, queued,
             1 if meta.get("is_working_paper") else 0, file_hash),
        )
        conn.execute("UPDATE files SET notices=? WHERE hash=?",
                     (json.dumps(found_notices, ensure_ascii=False) if found_notices else None, file_hash))
        locs = conn.execute(
            "SELECT path FROM paths WHERE hash=?", (file_hash,)
        ).fetchall() if not is_stub else []
        hl_rows = conn.execute(
            "SELECT quote, comment FROM highlights WHERE hash=? ORDER BY idx", (file_hash,)
        ).fetchall() if not is_stub else []
        hl_joined = "\n".join(
            " ".join(p for p in (r["quote"], r["comment"]) if p)
            for r in hl_rows if r["quote"] or r["comment"]
        )
        conn.execute("DELETE FROM search WHERE hash=?", (file_hash,))
        conn.execute(
            "INSERT INTO search (hash, title, authors, aliases, filename, context, venue, tags, "
            "description, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                file_hash,
                title or "",
                " ".join(authors),
                " ".join(filter(None, [initials, citekey, *work.get("aliases", []),
                                       *work.get("bib_keys", {}), *ids.values()])),
                " ".join([*(() if is_stub else [*(PurePosixPath(r["path"]).stem for r in locs),
                                                *(PurePosixPath(n).stem for n in former_names)]),
                          *extra_names]),
                " ".join([*(f"{ctx.key} {ctx.below}" for ctx in (layout.derive(r["path"]) for r in locs)),
                          *cols]),
                venue or "",
                " ".join(tags),
                description or "",
                "\n".join(filter(None, [note_body, hl_joined, highlights.kept_text(work), *extra_text])),
            ),
        )
    conn.commit()
    return work


def update_tags(conn: sqlite3.Connection, work: dict) -> list[str]:
    """Copy a work's effective tags (model + personal, minus hidden) into the index at once."""
    tags = works.shown_tags(work)
    tags_json = json.dumps(tags, ensure_ascii=False)
    conn.execute("UPDATE files SET tags=? WHERE work_id=?", (tags_json, work["id"]))
    # Keep FTS5 tags column in sync for this work's rows.
    rows = conn.execute(
        "SELECT rowid, hash, title, authors, aliases, filename, context, venue, description, notes "
        "FROM search WHERE hash IN (SELECT hash FROM files WHERE work_id=?)",
        (work["id"],),
    ).fetchall()
    tags_str = " ".join(tags)
    for row in rows:
        conn.execute("DELETE FROM search WHERE rowid=?", (row["rowid"],))
        conn.execute(
            "INSERT INTO search (hash, title, authors, aliases, filename, context, venue, tags, "
            "description, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (row["hash"], row["title"], row["authors"], row["aliases"], row["filename"],
             row["context"], row["venue"], tags_str, row["description"], row["notes"]),
        )
    conn.commit()
    return tags


def update_collections(conn: sqlite3.Connection, work: dict) -> list[str]:
    """Copy a work's collections into the index after you changed them, so
    filters and free-text search see the change at once (no scan). Returns the work's full list."""
    names: dict[str, None] = dict.fromkeys(collection.explicit(work))
    for row in conn.execute("SELECT DISTINCT p.context, p.area, p.slug FROM paths p "
                            "JOIN files f ON f.hash = p.hash WHERE f.work_id = ?", (work["id"],)):
        ctx = contexts.Context(row["context"], row["area"] or "", row["slug"])
        if (found := collection.implicit(ctx)) is not None:
            names[found] = None
    new_cols = list(names)
    old_cols_by_hash = {
        r["hash"]: json.loads(r["collections"] or "[]")
        for r in conn.execute("SELECT hash, collections FROM files WHERE work_id=?", (work["id"],))
    }
    conn.execute("UPDATE files SET collections=? WHERE work_id=?",
                 (json.dumps(new_cols, ensure_ascii=False), work["id"]))
    # Keep FTS5 context column in sync with the updated collections.
    new_tail = " ".join(new_cols)
    rows = conn.execute(
        "SELECT rowid, hash, title, authors, aliases, filename, context, venue, tags, description, notes "
        "FROM search WHERE hash IN (SELECT hash FROM files WHERE work_id=?)",
        (work["id"],),
    ).fetchall()
    for row in rows:
        cur_ctx = row["context"] or ""
        if row["hash"].startswith("work:"):
            new_ctx = new_tail
        else:
            old_tail = " ".join(old_cols_by_hash.get(row["hash"], ()))
            if old_tail and cur_ctx == old_tail:
                prefix = ""
            elif old_tail and cur_ctx.endswith(" " + old_tail):
                prefix = cur_ctx[:-(len(old_tail) + 1)]
            else:
                prefix = cur_ctx
            new_ctx = " ".join(p for p in (prefix, new_tail) if p)
        if new_ctx != cur_ctx:
            conn.execute("DELETE FROM search WHERE rowid=?", (row["rowid"],))
            conn.execute(
                "INSERT INTO search (hash, title, authors, aliases, filename, context, venue, tags, "
                "description, notes) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (row["hash"], row["title"], row["authors"], row["aliases"], row["filename"],
                 new_ctx, row["venue"], row["tags"], row["description"], row["notes"]),
            )
    conn.commit()
    return new_cols


# --- Queries --------------------------------------------------------------------

# `key:value` filters accepted by search(), mapped to what they compare against.
# `#220a` is `collection:220a` (cli._split_query). project: (and course:, its older name) is a
# collection too, and also still match the folder's own name (slug).
FILTER_ALIASES = {"in": "context"}
PATH_FILTERS = {"slug", "area", "context"}
FILE_FILTERS = {"kind", "year", "author", "status", "tag", "read", "queued", "collection",
                "course", "project", "has"}


def _file_dict(row: sqlite3.Row, locations: list[sqlite3.Row]) -> dict:
    """Shape one file and its locations for display or JSON output."""
    raw_authors = row["g_authors"]
    raw_ids = row["g_ids"]
    raw_tags = row["tags"]
    raw_cols = row["collections"]
    return {
        "hash": row["hash"],
        "work_id": row["work_id"],
        "citekey": row["citekey"],
        "title": row["g_title"],
        "authors": [] if not raw_authors or raw_authors == "[]" else json.loads(raw_authors),
        "year": row["g_year"],
        "ids": {} if not raw_ids or raw_ids == "{}" else json.loads(raw_ids),
        "kind": row["kind"],
        "kind_source": row["kind_source"],
        "status": row["status"],
        "venue": row["venue"],
        "doi": row["doi"],
        "description": row["description"],
        "tags": [] if not raw_tags or raw_tags == "[]" else json.loads(raw_tags),
        "read_status": row["read_status"],
        "queued": row["queued"],
        "marks": row["marks"] or 0,
        "marked_pages": row["marked_pages"] or 0,
        "first_seen": row["first_seen"],      # when refs first indexed this content
        "collections": [] if not raw_cols or raw_cols == "[]" else json.loads(raw_cols),
        "is_working_paper": bool(row["is_working_paper"]),
        "notices": json.loads(row["notices"] or "[]"),      # retractions, corrections (notices.py)
        "locations": [
            {
                "path": loc["path"], "context": loc["context"], "area": loc["area"],
                "slug": loc["slug"],
                "mtime": loc["mtime"], "birthtime": loc["birthtime"],
            }
            for loc in locations
        ],
    }


# --- Semantic ranking settings (embed.py) ---------------------------------------
# Only items at least this similar to the query count as semantic matches, and
# only those within SEMANTIC_BAND of the best one: a query that matches one
# paper well should not drag in fifty that match it vaguely. Calibrated on the
# real library with bge-small-en-v1.5; another model needs new values.
SEMANTIC_FLOOR = 0.60
SEMANTIC_BAND = 0.12
SEMANTIC_DEPTH = 60          # never more semantic matches than this
RRF_K = 60                   # reciprocal rank fusion: score = sum of 1 / (K + rank)

# Cache of lowercase author surnames per DB state:
# db_path -> ((db_stat, wal_stat, total_changes), set[str])
_surnames_cache: dict[str, tuple[tuple[tuple[int, int, int] | None, tuple[int, int, int] | None, int], set[str]]] = {}
_surnames_lock = threading.Lock()


def _file_sig(path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def surnames(conn: sqlite3.Connection) -> set[str]:
    """Every author surname in the library, lowercase (to tell names from words)."""
    db = conn.execute("PRAGMA database_list").fetchone()["file"]
    cacheable = bool(db) and not conn.in_transaction
    sig: tuple[tuple[int, int, int] | None, tuple[int, int, int] | None, int] | None = None
    if cacheable:
        sig = (_file_sig(db), _file_sig(db + "-wal"), conn.total_changes)
        with _surnames_lock:
            cached = _surnames_cache.get(db)
        if cached is not None and cached[0] == sig:
            return cached[1]
    names: set[str] = set()
    for (raw,) in conn.execute("SELECT g_authors FROM files WHERE g_authors IS NOT NULL"):
        if raw and raw != "[]":
            names.update(n.lower() for n in json.loads(raw) if n)
    if cacheable and sig is not None:
        with _surnames_lock:
            _surnames_cache[db] = (sig, names)
    return names


def _match_expression(terms: list[str], any_word: bool = False, *, economics: bool = True) -> str:
    """The FTS5 query for the words: each quoted (so punctuation is harmless) and
    prefix-matched; in an economics library, a known abbreviation also matches
    its expansion ("IO" finds "industrial organization")."""
    parts = []
    for term in terms:
        word = '"' + term.replace('"', '""') + '"*'
        if economics and (full := query.abbreviation(term)):
            word = f'({word} OR "{full}")'
        parts.append(word)
    return (" OR " if any_word else " AND ").join(parts)


def _without_expression(word: str, *, economics: bool = True) -> str:
    """The FTS5 query for a word or phrase to leave out: whole words, not the
    beginnings that a search matches (-car keeps cartels), and the plural."""
    word = word.replace('"', "")
    parts = [f'"{word}"', f'"{word}s"']
    if economics and (full := query.abbreviation(word)):
        parts.append(f'"{full}"')
    return " OR ".join(parts)


def _filter(key: str, wanted: str) -> tuple[str, str]:
    """A filter by the name it has here, its value in lowercase."""
    key, wanted = FILTER_ALIASES.get(key, key), wanted.lower()
    if key in {"area", "context"} and wanted == "dump":        # the library folder's older name
        wanted = "library"
    return key, wanted


def _yes(text: str) -> bool:
    return text in {"yes", "true", "1"}


def _test(key: str, wanted: str, appendices_of: dict) -> Callable[[sqlite3.Row, list[sqlite3.Row]], bool]:
    """What one `key:value` filter asks of a file and its locations."""
    if key == "year":
        years = query.years(wanted)
        def test(row, locs):
            year = str(row["g_year"] or "")
            return years is not None and year.isdigit() and years[0] <= int(year) <= years[1]
    elif key == "author":
        def test(row, locs): return wanted in (row["g_authors"] or "").lower()
    elif key == "tag":                                  # shown with dashes, whatever it is written with
        plain = wanted.replace("-", " ")
        def test(row, locs): return plain in (row["tags"] or "").lower().replace("-", " ")
    elif key == "status":
        def test(row, locs): return (row["status"] or "unprocessed") == wanted
    elif key == "read":
        def test(row, locs): return (row["read_status"] or "") == wanted
    elif key == "queued":
        def test(row, locs): return bool(row["queued"]) == _yes(wanted)
    elif key == "has":
        if wanted not in {"appendix", "appendices", *HAS_NOTICE}:
            raise ValueError(f"has:{wanted} (known: has:appendix, has:retraction, has:correction)")
        if wanted in HAS_NOTICE:
            def test(row, locs):
                return any(n["kind"] in HAS_NOTICE[wanted] for n in json.loads(row["notices"] or "[]"))
        else:
            def test(row, locs): return row["work_id"] in appendices_of
    elif key in {"collection", "course", "project"}:
        # Several #names (joined with commas) must all hold; a parent takes in its sub-collections.
        names = wanted.split(",")
        def test(row, locs):
            have = collection.cleaned(json.loads(row["collections"] or "[]"))
            return all(any(collection.matches(n, name) for n in have)
                       or key != "collection" and any((loc["slug"] or "").lower() == name for loc in locs)
                       for name in names)
    elif key in PATH_FILTERS:                           # any of its places will do
        loose = key == "context"
        def test(row, locs):
            return any(wanted in (loc[key] or "").lower() if loose else (loc[key] or "").lower() == wanted
                       for loc in locs)
    else:
        def test(row, locs): return (row[key] or "") == wanted
    return test


# has:retraction and has:correction -> the kinds of notice they find (notices.py).
HAS_NOTICE = {"retraction": {"retracted", "concern"}, "correction": {"corrected"}}


def search(
    conn: sqlite3.Connection, terms: list[str], filters: dict[str, str] | None = None,
    limit: int | None = 50, *, semantic: bool = False, wide: bool = False,
    inside: bool = False, include_appendices: bool = True,
    report: dict | None = None, _cache: dict | None = None,
) -> list[dict]:
    """Find files by free text and/or `key:value` filters.

    Free-text words must all match (prefix match, so "demand est" works).
    Words between quotes must stand together, and nothing is found by meaning.
    filters["-"] holds what to leave out (query.split): a paper with such a word
    in its details, not only inside its PDF, or that passes such a filter.
    A file passes a path filter if *any* of its locations satisfies it.

    semantic=True also ranks items by meaning (embed.py) and merges the two
    rankings, so "IO paper on ice cream" finds a paper whose summary speaks of
    frozen-dessert demand. It is used for searches people type (`find`, the
    web page); commands that act on what they select (`process`, `rename`)
    keep the exact keyword match.
    wide=True builds a shortlist for ask.py instead: any one word may match,
    and semantic matches are not cut off by similarity.
    inside=True adds, after everything else, the papers that only have the words
    inside their PDF (fulltext.py), all on one page: `match` is "text", and
    `inside` the page, for fulltext.show.
    include_appendices=False skips loading each work's appendices when the
    caller does not need them (e.g. saved-search counts).
    report, if given, receives how sure the ranking is: keyword_hits,
    top_similarity and margin (best similarity minus the fifth best).
    """
    filters = dict(filters or {})
    without = filters.pop("-", ())                   # what a minus leaves out (query.split)
    filters = dict(_filter(k, v) for k, v in filters.items())
    leave_words = [value for key, value in without if not key]
    leave_out = [_filter(key, value) for key, value in without if key]
    unknown = {*filters, *(key for key, _ in leave_out)} - PATH_FILTERS - FILE_FILTERS
    if unknown:
        raise ValueError(f"unknown filter(s): {', '.join(sorted(unknown))}")
    terms, quoted = query.phrases([t for t in terms if t.strip()])
    semantic = semantic and not quoted
    if report is not None:
        report.update(keyword_hits=0, top_similarity=None, margin=None, semantic_used=False)

    queued_wanted = _yes(filters["queued"]) if "queued" in filters else None
    kind_wanted = filters.get("kind")
    years_wanted = query.years(filters["year"]) if "year" in filters else None
    status_wanted = filters.get("status")
    read_wanted = filters.get("read")

    # Appendices on disk, by work: listed with their paper, never as a result.
    need_appendices = include_appendices or filters.get("has") in {"appendix", "appendices"} \
        or any(k == "has" and v in {"appendix", "appendices"} for k, v in leave_out)
    appendices_of: dict[str, list[dict]] = {}
    if need_appendices:
        for row in conn.execute(
            "SELECT f.work_id, f.hash, f.appendix, f.pages, f.marks, f.marked_pages, p.path "
            "FROM files f JOIN paths p ON p.hash = f.hash WHERE f.appendix IS NOT NULL "
            "ORDER BY f.appendix, p.path"
        ):
            appendices_of.setdefault(row["work_id"], []).append({
                "path": row["path"], "hash": row["hash"], "label": row["appendix"],
                "pages": row["pages"], "marks": row["marks"] or 0, "marked_pages": row["marked_pages"] or 0})

    # Candidate files, best text match first (or SQL-filtered files when there is no text).
    if terms:
        rows = conn.execute(
            "SELECT f.* FROM search JOIN files f ON f.hash = search.hash "
            # Column weights (hash, title, authors, aliases, filename, context,
            # venue, tags, description, notes): a hit on initials or citekey
            # counts most, a word buried in the description least.
            "WHERE search MATCH ? "
            "ORDER BY bm25(search, 0, 5.0, 5.0, 10.0, 2.0, 1.0, 1.0, 2.0, 0.5, 1.0)",
            # A wide search leaves out describing words ("paper", "on"), which
            # would otherwise match nearly everything once any word may match.
            (_match_expression([t for t in terms if t.lower() not in query.FILLER] or terms,
                               any_word=wide, economics=conn.economics)
             if wide else _match_expression(terms, economics=conn.economics),),
        ).fetchall()
        if report is not None:
            report["keyword_hits"] = len(rows)
        # How each result was found, for the page: by your words, by meaning, or both.
        by_words = {embed.unit_of(r) for r in rows}
        by_meaning: set[str] = set()

        # Meaning, for queries of several words or ones the words alone miss;
        # never for a query of names and identifiers only ("blp", "chetty
        # looney", a citekey): that is a lookup, and similarity means nothing.
        # The model gets the words as typed. Spelling out "IO" here would make
        # the field outweigh the topic ("IO paper on ice cream" then finds IO
        # syllabi); the keyword side already matches the expansion.
        if semantic and (wide or len(terms) >= 2 or not rows):
            if _cache is not None and "surnames" in _cache:
                known_surnames = _cache["surnames"]
            else:
                known_surnames = surnames(conn)
                if _cache is not None:
                    _cache["surnames"] = known_surnames
            lookup_only = all(query.is_lookup(t, known_surnames) for t in terms)
            if not lookup_only:
                if _cache is not None and "ranked" in _cache:
                    ranked = _cache["ranked"]
                else:
                    ranked = embed.rank(conn, " ".join(terms))
                    if _cache is not None:
                        _cache["ranked"] = ranked
                if ranked:
                    top = ranked[0][1]
                    if report is not None:
                        report.update(semantic_used=True, top_similarity=round(top, 4),
                                      margin=round(top - ranked[min(4, len(ranked) - 1)][1], 4))
                    if not wide:
                        ranked = [(u, s) for u, s in ranked
                                  if s >= max(SEMANTIC_FLOOR, top - SEMANTIC_BAND)]
                    ranked = ranked[:SEMANTIC_DEPTH]
                    by_meaning = {unit for unit, _ in ranked}
                    # Reciprocal rank fusion: each list contributes 1 / (K + rank).
                    # A keyword hit gets a hair more, so a tie goes to the exact match.
                    score: dict[str, float] = {}
                    for position, row in enumerate(rows):
                        score.setdefault(embed.unit_of(row), 1 / (RRF_K + position) + 1e-6)
                    for position, (unit, _) in enumerate(ranked):
                        score[unit] = score.get(unit, 0.0) + 1 / (RRF_K + position)
                    wanted_units = list(score)
                    if not wanted_units:
                        rows = []
                    elif len(wanted_units) <= 400:
                        placeholders = ",".join("?" * len(wanted_units))
                        rows = conn.execute(
                            f"SELECT * FROM files WHERE work_id IN ({placeholders}) "
                            f"OR hash IN ({placeholders})",
                            [*wanted_units, *wanted_units],
                        ).fetchall()
                        rows = [r for r in rows if embed.unit_of(r) in score]
                        rows.sort(key=lambda r: -score[embed.unit_of(r)])
                    else:
                        rows = [r for r in conn.execute("SELECT * FROM files")
                                if embed.unit_of(r) in score]
                        rows.sort(key=lambda r: -score[embed.unit_of(r)])

        # The words inside the PDFs, for papers not found yet. An appendix's
        # are its paper's.
        by_text: dict[str, fulltext.Hit] = {}
        if inside and (hits := fulltext.find(conn, terms, economics=conn.economics)):
            found_already = {embed.unit_of(r) for r in rows}
            hit_hashes = list(hits)
            units: dict[str, str] = {}
            for start in range(0, len(hit_hashes), 500):
                chunk = hit_hashes[start:start + 500]
                ph = ",".join("?" * len(chunk))
                units.update(conn.execute(
                    f"SELECT hash, COALESCE(work_id, hash) FROM files WHERE hash IN ({ph})", chunk
                ).fetchall())
            for file_hash, hit in hits.items():
                unit = units.get(file_hash)
                if unit is None or unit in found_already:
                    continue
                if unit not in by_text or hit.score > by_text[unit].score:
                    by_text[unit] = hit
            if by_text:
                wanted_units = list(by_text)
                more = []
                for start in range(0, len(wanted_units), 400):
                    chunk = wanted_units[start:start + 400]
                    ph = ",".join("?" * len(chunk))
                    more.extend(conn.execute(
                        f"SELECT * FROM files WHERE appendix IS NULL AND (work_id IN ({ph}) OR hash IN ({ph}))",
                        [*chunk, *chunk],
                    ).fetchall())
                more = [r for r in more if embed.unit_of(r) in by_text]
                more.sort(key=lambda r: -by_text[embed.unit_of(r)].score)
                rows = [*rows, *more]
    else:
        # Push simple exact file filters straight into SQL so filtered views
        # (needs-review, unread, queued, single year/kind) skip scanning the rest.
        where: list[str] = []
        params: list = []
        if kind_wanted is not None:
            where.append("kind = ?")
            params.append(kind_wanted)
        if years_wanted is not None:
            where.append("g_year BETWEEN ? AND ?")
            params += years_wanted
        if status_wanted is not None:
            if status_wanted == "unprocessed":
                where.append("status IS NULL")
            else:
                where.append("status = ?")
                params.append(status_wanted)
        if read_wanted is not None:
            where.append("read_status = ?")
            params.append(read_wanted)
        if queued_wanted is not None:
            where.append("queued IS NOT NULL AND queued != ''" if queued_wanted else "(queued IS NULL OR queued = '')")
        sql = "SELECT * FROM files" + (" WHERE " + " AND ".join(where) if where else "")
        rows = conn.execute(sql, params).fetchall()

    has_path_filter = bool((PATH_FILTERS | {"project", "course"}) & ({*filters} | {k for k, _ in leave_out}))
    locations: dict[str, list[sqlite3.Row]] = {}
    work_locations: dict[str, list[sqlite3.Row]] = {}
    if rows and len(rows) <= 250:
        hashes = [r["hash"] for r in rows if not r["hash"].startswith("work:")]
        if hashes:
            placeholders = ",".join("?" * len(hashes))
            for loc in conn.execute(
                f"SELECT * FROM paths WHERE hash IN ({placeholders}) ORDER BY path", hashes
            ):
                locations.setdefault(loc["hash"], []).append(loc)
        if has_path_filter:
            work_ids = list({r["work_id"] for r in rows if r["work_id"]})
            for start in range(0, len(work_ids), 500):
                chunk = work_ids[start:start + 500]
                ph = ",".join("?" * len(chunk))
                for loc in conn.execute(
                    f"SELECT f.work_id, p.* FROM files f JOIN paths p ON p.hash = f.hash "
                    f"WHERE f.work_id IN ({ph}) AND f.appendix IS NULL ORDER BY p.path",
                    chunk,
                ):
                    work_locations.setdefault(loc["work_id"], []).append(loc)
    elif rows:
        if has_path_filter:
            for loc in conn.execute(
                "SELECT f.work_id, p.* FROM paths p JOIN files f ON f.hash = p.hash "
                "WHERE f.appendix IS NULL ORDER BY p.path"
            ):
                locations.setdefault(loc["hash"], []).append(loc)
                if loc["work_id"]:
                    work_locations.setdefault(loc["work_id"], []).append(loc)
        else:
            for loc in conn.execute("SELECT * FROM paths ORDER BY path"):
                locations.setdefault(loc["hash"], []).append(loc)

    # Each filter's test, made once instead of read again for every row.
    must = [_test(key, wanted, appendices_of) for key, wanted in filters.items()]
    must_not = [_test(key, wanted, appendices_of) for key, wanted in leave_out]
    left_out: set[str] = set()                       # papers with a word that was left out
    for word in leave_words:
        left_out |= {embed.unit_of(r) for r in conn.execute(
            "SELECT f.* FROM search JOIN files f ON f.hash = search.hash WHERE search MATCH ?",
            (_without_expression(word, economics=conn.economics),))}

    def passes(row: sqlite3.Row, locs: list[sqlite3.Row]) -> bool:
        return (all(test(row, locs) for test in must) and not any(test(row, locs) for test in must_not)
                and not (left_out and embed.unit_of(row) in left_out))

    # One result per work: several files of the same paper are merged, and
    # their locations listed together.
    results: list[dict] = []
    seen_works: dict[str, dict] = {}
    for row in rows:
        if row["appendix"] is not None:
            continue
        # A stand-in row for a work without a PDF has no locations; any other
        # row without a location is a file that has left the disk.
        if row["hash"] not in locations and not row["hash"].startswith("work:"):
            continue
        row_locations = locations.get(row["hash"], [])
        wid = row["work_id"]
        eval_locations = work_locations.get(wid, row_locations) if (has_path_filter and wid) else row_locations
        if not passes(row, eval_locations):
            continue
        item = _file_dict(row, row_locations)
        earlier = seen_works.get(wid) if wid else None
        if earlier is not None:
            earlier["locations"] += item["locations"]
            earlier["hashes"].append(item["hash"])
            earlier["marks"] = max(earlier.get("marks", 0), item.get("marks", 0))
            earlier["marked_pages"] = max(earlier.get("marked_pages", 0), item.get("marked_pages", 0))
            continue
        item["hashes"] = [item["hash"]]
        item["appendices"] = appendices_of.get(wid, []) if include_appendices else []
        if terms:
            unit = embed.unit_of(row)
            item["match"] = ("both" if unit in by_words and unit in by_meaning
                             else "meaning" if unit in by_meaning
                             else "text" if unit in by_text else "words")
            if item["match"] == "text":
                item["inside"] = by_text[unit]
        if wid:
            seen_works[wid] = item
        results.append(item)

    if terms:
        # Papers first: library works rank above other PDFs
        # that merely mention the same words. (sort is stable: relevance order
        # is kept within each group.) Those with the words only inside come last.
        results.sort(key=lambda r: (r["match"] == "text", r["work_id"] is None))
    if not terms:   # no relevance ranking available: order like the folder tree
        def folder_order(r: dict) -> tuple:
            if not r["locations"]:
                return ("~", r["title"] or "")          # no file: after everything else
            first = r["locations"][0]
            return (first["context"] or "", first["path"])
        results.sort(key=folder_order)
    # Then the library copy (area "library") first among
    # each result's locations: the one opened, cited and handed to agents.
    for item in results:
        item["locations"].sort(key=lambda loc: loc["area"] != "library")
    return results[:limit] if limit else results
