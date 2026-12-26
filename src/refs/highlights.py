"""PDF highlights and margin notes: extract, index, and format your annotations.

`reading.py` counts how many pages you marked; this module extracts the actual
text you highlighted and the sticky/margin comments you wrote, caches them in
`index.db` (keyed by PDF content hash, so each version is read once), feeds
them into full-text and semantic search, and formats them for notes.
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from . import library, pdf, reading, storage

if TYPE_CHECKING:
    from .config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS highlights (
    hash    TEXT NOT NULL,
    idx     INTEGER NOT NULL,
    page    INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    color   TEXT,
    quote   TEXT,
    comment TEXT,
    author  TEXT,
    date    TEXT,
    PRIMARY KEY (hash, idx)
);
CREATE TABLE IF NOT EXISTS highlights_done (
    hash TEXT PRIMARY KEY
);
"""

# Raised when quotes are read differently, so kept ones are read again. (2: only
# the marked words; before, a quote could hold its whole page.)
VERSION = 2

_TEXT_MARKUP = frozenset({"Highlight", "Underline", "StrikeOut", "Squiggly"})
_HYPHEN_RE = re.compile(r"(\w)-\s*\n\s*(\w)")
_WS_RE = re.compile(r"\s+")


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _clean_quote(text: str) -> str:
    # Rejoin end-of-line hyphenation ("estima-\ntion" -> "estimation") and collapse whitespace.
    text = _HYPHEN_RE.sub(r"\1\2", text)
    return _WS_RE.sub(" ", text).strip()


def on_page(doc: pdf.Document, marks: list[pdf.Mark]) -> list[dict]:
    """What these marks, all on one page, say, from the top of the page down."""
    on_text = [mark for mark in marks if mark.kind in _TEXT_MARKUP]
    quotes = dict(zip((mark.index for mark in on_text), map(_clean_quote, doc.words_under(on_text))))
    found = []
    for mark in sorted(marks, key=lambda m: (-round(m.rect[3], 1), round(m.rect[0], 1))):
        quote, comment = quotes.get(mark.index, ""), mark.content.strip()
        if quote or comment:
            found.append({"page": mark.page + 1, "kind": mark.kind, "color": doc.colour(mark), "quote": quote,
                          "comment": comment, "author": mark.author.strip(), "date": reading.marked_at(mark)})
    return found


def extract(path: Path, authors: set[str]) -> list[dict] | None:
    """Extract your highlights and margin comments from one PDF, in reading order.
    Returns None when the file is online-only (dataless) or transiently unreadable."""
    try:
        if getattr(os.lstat(path), "st_flags", 0) & storage.SF_DATALESS:
            return None
        return reading.survey(path, authors, extract_highlights=True)["highlights"]
    except OSError:
        return None


def store(conn: sqlite3.Connection, file_hash: str, items: list[dict]) -> None:
    """Save extracted highlights for `file_hash` and mark it done."""
    try:
        conn.execute("DELETE FROM highlights WHERE hash=?", (file_hash,))
    except sqlite3.OperationalError:
        ensure_schema(conn)
        conn.execute("DELETE FROM highlights WHERE hash=?", (file_hash,))
    if items:
        conn.executemany(
            "INSERT INTO highlights (hash, idx, page, kind, color, quote, comment, author, date) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [(file_hash, i, h["page"], h["kind"], h["color"], h["quote"], h["comment"],
              h["author"], h["date"]) for i, h in enumerate(items)],
        )
    conn.execute("INSERT OR REPLACE INTO highlights_done (hash) VALUES (?)", (file_hash,))


def sync_for_hash(cfg: Config, conn: sqlite3.Connection, file_hash: str, rel_path: str) -> list[dict]:
    """Ensure highlights for `file_hash` are extracted and cached; return them."""
    try:
        done = conn.execute("SELECT 1 FROM highlights_done WHERE hash=?", (file_hash,)).fetchone()
    except sqlite3.OperationalError:
        ensure_schema(conn)
        done = None
    if done is None:
        authors = {name.strip().lower() for name in cfg.annotation_authors}
        items = extract(cfg.absolute(rel_path), authors)
        if items is None:
            return []
        store(conn, file_hash, items)
        conn.commit()
        return items
    rows = conn.execute(
        "SELECT page, kind, color, quote, comment, author, date FROM highlights "
        "WHERE hash=? ORDER BY idx", (file_hash,),
    ).fetchall()
    return [dict(r) for r in rows]


def for_work(cfg: Config, conn: sqlite3.Connection, work_id: str) -> list[dict]:
    """Return your highlights and comments from the work's best marked PDF and
    those kept in its record (made in Zotero's reader), then those in its
    appendices, each with "appendix" set to its label."""
    from . import appendices, works
    items = _for_paper(cfg, conn, work_id)
    if kept := ((works.load_one(cfg, work_id) or {}).get("user") or {}).get("highlights"):
        items = sorted([*items, *kept], key=lambda h: h.get("page") or 0)
    done: set[str] = set()
    for extra in appendices.of_work(conn, work_id):
        if extra["marks"] and extra["hash"] not in done:
            done.add(extra["hash"])
            items = items + [{**h, "appendix": extra["label"]}
                             for h in sync_for_hash(cfg, conn, extra["hash"], extra["path"])]
    return items


def _for_paper(cfg: Config, conn: sqlite3.Connection, work_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT p.path, f.hash, f.marks FROM paths p JOIN files f ON f.hash = p.hash "
        "WHERE f.work_id = ? AND f.appendix IS NULL ORDER BY f.marks DESC, p.path", (work_id,),
    ).fetchall()
    if not rows:
        return []
    # Prefer the library copy when it has marks; otherwise whichever copy has the most marks.
    lib_prefix = library.folder(cfg) + "/"
    chosen = next((r for r in rows if r["path"].startswith(lib_prefix) and (r["marks"] or 0) > 0), None)
    if chosen is None:
        chosen = next((r for r in rows if (r["marks"] or 0) > 0), None)
    if chosen is None:
        return []
    return sync_for_hash(cfg, conn, chosen["hash"], chosen["path"])


def kept_text(work: dict) -> str:
    """The highlights kept in a work's record, as text to search."""
    kept = (work.get("user") or {}).get("highlights") or ()
    return "\n".join(" ".join(filter(None, [h.get("quote"), h.get("comment")])) for h in kept)


def all_text_by_hash(conn: sqlite3.Connection) -> dict[str, str]:
    """Combined quotes and comments per file hash, for FTS5 and semantic search."""
    try:
        cursor = conn.execute(
            "SELECT hash, quote, comment FROM highlights ORDER BY hash, idx"
        )
    except sqlite3.OperationalError:
        return {}
    buckets: dict[str, list[str]] = {}
    for row in cursor:
        quote, comment = row["quote"], row["comment"]
        if quote and comment:
            buckets.setdefault(row["hash"], []).append(f"{quote} {comment}")
        elif quote:
            buckets.setdefault(row["hash"], []).append(quote)
        elif comment:
            buckets.setdefault(row["hash"], []).append(comment)
    return {h: "\n".join(lines) for h, lines in buckets.items()}


def format_markdown(items: list[dict]) -> str:
    """Format extracted highlights as clean Markdown bullets with page numbers."""
    if not items:
        return ""
    lines = ["## PDF Highlights", ""]
    section = None
    for item in items:
        if item.get("appendix") != section:
            section = item.get("appendix")
            lines += ["", f"### {section}", ""]
        page = item.get("page")
        quote = (item.get("quote") or "").strip()
        comment = (item.get("comment") or "").strip()
        prefix = f"- **p. {page}:** " if page else "- "
        if quote and comment:
            lines.append(f'{prefix}"{quote}" — *{comment}*')
        elif quote:
            lines.append(f'{prefix}"{quote}"')
        elif comment:
            lines.append(f"{prefix}*{comment}*")
    return "\n".join(lines)
