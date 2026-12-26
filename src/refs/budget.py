"""What reading PDFs costs, and the two brakes on automatic reading.

Every reading by the model is entered in a small ledger in the index (dollars
at list price, from the tokens used). Two rules then apply to what the folder
watcher reads on its own (watch.py):

* The monthly limit (`read_monthly_cap` in config.toml): once this calendar
  month's reading reaches it, automatic reading stops until the month turns.
  New PDFs are still indexed; they wait under "not identified".
* Large batches wait for your OK: more than BULK unread PDFs at once (outside
  the library folder) are not read until you approve them on the page, which
  shows how many and roughly what they cost. Adding a folder with hundreds of
  PDFs never quietly costs dollars.

Papers you add yourself (`refs add`, the add bar) are always read, and
`refs process` asks before a large run.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from . import providers
from .config import Config

# More unread PDFs than this in one pass wait for approval.
BULK = 25

SCHEMA = """
CREATE TABLE IF NOT EXISTS spending (
    created TEXT NOT NULL,          -- UTC, ISO format
    kind    TEXT NOT NULL,          -- "read" (asking has its own table, ask.py)
    cost    REAL NOT NULL           -- dollars, at list price
);
CREATE INDEX IF NOT EXISTS spending_kind_created ON spending(kind, created);
"""


_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS spending (
        created TEXT NOT NULL,          -- UTC, ISO format
        kind    TEXT NOT NULL,          -- "read" (asking has its own table, ask.py)
        cost    REAL NOT NULL           -- dollars, at list price
    )""",
    "CREATE INDEX IF NOT EXISTS spending_kind_created ON spending(kind, created)",
)


def ensure_schema(conn: sqlite3.Connection) -> None:
    for stmt in _STATEMENTS:
        conn.execute(stmt)


def record(conn: sqlite3.Connection, cost: float, kind: str = "read", *, commit: bool = True) -> None:
    """Enter one reading's cost in the ledger."""
    if cost <= 0:
        return
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        conn.execute("INSERT INTO spending VALUES (?, ?, ?)", (stamp, kind, cost))
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
        ensure_schema(conn)
        conn.execute("INSERT INTO spending VALUES (?, ?, ?)", (stamp, kind, cost))
    if commit:
        conn.commit()


def spent_this_month(conn: sqlite3.Connection, kind: str = "read") -> float:
    month_start = datetime.now(timezone.utc).strftime("%Y-%m-01")
    try:
        row = conn.execute("SELECT COALESCE(SUM(cost), 0) FROM spending WHERE kind = ? AND created >= ?",
                           (kind, month_start)).fetchone()
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
        return 0.0
    return float(row[0])


def left_this_month(cfg: Config, conn: sqlite3.Connection) -> float:
    """Dollars automatic reading may still spend this month."""
    return max(0.0, cfg.read_monthly_cap - spent_this_month(conn))


def per_pdf(cfg: Config) -> float:
    """A guess at one reading with the chosen model (about $0.001 with Claude Haiku)."""
    return providers.of(cfg).per_pdf


def estimate(cfg: Config, pdfs: int) -> float:
    return round(pdfs * per_pdf(cfg), 2)
