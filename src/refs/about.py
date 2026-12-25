"""The About window: how many papers there are, and how far you have read.

Each paper is counted once, under the mark the list shows for it: a queued
paper is "queued" whatever its reading status, as its bookmark takes the place
of the reading mark. So the five numbers add up to the number of papers.
"""

from __future__ import annotations

import sqlite3

from . import __version__, reading, works
from .config import Config

ORDER = ("unread", "queued", "reading", "skimmed", "read")


def numbers(cfg: Config, conn: sqlite3.Connection) -> dict:
    """{version, papers, with_pdf, reading: [{status, count}, ...]}"""
    # A file that is not a readable work (written by hand, half synced) has no "meta".
    papers = {wid: work for wid, work in works.load_all_readonly(cfg).items() if "meta" in work}
    # On disk now, as the list says it: a work can outlive its PDF, and an
    # appendix alone is not the paper.
    on_disk = {row[0] for row in conn.execute(
        "SELECT DISTINCT f.work_id FROM files f JOIN paths p ON p.hash = f.hash "
        "WHERE f.work_id IS NOT NULL AND f.appendix IS NULL")}
    counts = dict.fromkeys(ORDER, 0)
    for work in papers.values():
        queued = (work.get("user") or {}).get("queued")
        counts["queued" if queued else reading.effective(work)[0]] += 1
    return {"version": __version__, "papers": len(papers), "with_pdf": len(on_disk & papers.keys()),
            "reading": [{"status": status, "count": counts[status]} for status in ORDER]}
