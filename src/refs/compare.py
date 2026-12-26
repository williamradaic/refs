"""`refs compare`: which effort level, or which model, reads your papers well enough?

It reads a sample of your own papers once per setting and scores each reading
against the registry's record of the paper, which no model wrote. Nothing in
the library changes: the readings are thrown away, and only their cost is
entered in the ledger (budget.py).

The sample is papers whose record is verified, so the right title, authors and
year are known. That makes the task a little easier than your library as a
whole: a paper no reading could identify has no record to compare with.
"""

from __future__ import annotations

import random
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import extract, llm, providers, records, resolve
from .config import Config

TITLE_OK = 92                    # similarity at which two titles are the same paper's


@dataclass
class Score:
    """How one setting did."""

    choice: providers.Choice
    effort: str
    read: int = 0
    title: int = 0
    authors: int = 0
    year: int = 0
    described: int = 0
    dollars: float = 0.0
    seconds: float = 0.0
    misses: list[str] = field(default_factory=list)


def sample(cfg: Config, conn: sqlite3.Connection, size: int, seed: int = 1) -> list[tuple[str, dict]]:
    """Verified papers on disk as (path, the registry's record), never from a
    confidential folder. The same `seed` picks the same papers."""
    found = {}
    for path, file_hash in conn.execute("SELECT path, hash FROM paths ORDER BY path"):
        if file_hash in found or cfg.is_confidential(path):
            continue
        read = records.load_read(cfg, file_hash)
        record = ((read or {}).get("registry") or {}).get("record")
        if read and read.get("status") == "verified" and record and record.get("title") \
                and (read.get("reading") or {}).get("kind") != "appendix":
            found[file_hash] = (path, record)
    papers = list(found.values())
    random.Random(seed).shuffle(papers)
    return papers[:size]


def _one(cfg: Config, api, choice: providers.Choice, effort: str, info, topics: list[str]):
    started = time.monotonic()
    try:
        reading, usage = llm.read(api, choice, effort=effort, text=info.text if info.has_text else None,
                                  image_png=info.first_page_png, pages=info.pages, known_topics=topics,
                                  fields=cfg.fields, methods=cfg.methods)
    except (llm.ReadingError, llm.ServiceError) as error:
        return None, getattr(error, "usage", {}), time.monotonic() - started, str(error)
    return reading, usage, time.monotonic() - started, ""


def run(cfg: Config, papers: list[tuple[str, dict]], settings: list[tuple[object, providers.Choice, str]],
        workers: int = 4, tell=lambda line: None) -> list[Score]:
    """Read every paper with every (client, choice, effort) and score them."""
    topics = records.known_topics(cfg)
    opened = []
    for path, record in papers:
        info = extract.read_pdf(cfg.absolute(path), render_scan=True)
        if not info.error:
            opened.append((path, record, info))
    scores = []
    for api, choice, effort in settings:
        tell(f"reading {len(opened)} papers with {choice.model}, effort {effort} …")
        score = Score(choice, effort)
        # (A model on this Mac takes one at a time, and waiting is not its own time.)
        with ThreadPoolExecutor(max_workers=1 if choice.provider.local else workers) as pool:
            answers = list(pool.map(lambda p: _one(cfg, api, choice, effort, p[2], topics), opened))
        for (path, raw, _), (reading, usage, seconds, problem) in zip(opened, answers):
            name = path.rsplit("/", 1)[-1]
            score.dollars += llm.cost(usage) if usage else 0.0
            score.seconds += seconds
            if reading is None:
                score.misses.append(f"{name}: {problem}")
                continue
            score.read += 1
            title = resolve.title_similarity(reading.title or "", raw["title"]) >= TITLE_OK
            got = [a.family for a in reading.authors if a.family]
            true = [a["family"] for a in raw.get("authors") or [] if a.get("family")]
            # Nobody extra, and nobody missing.
            authors = min(resolve.surname_overlap(got, true), resolve.surname_overlap(true, got)) >= 0.99
            score.title += title
            score.authors += authors
            score.year += reading.year == raw.get("year")
            score.described += bool(reading.description)
            if title and authors and reading.year != raw.get("year"):
                score.misses.append(f"{name}: year {reading.year or 'not given'}, the registry has "
                                    f"{raw.get('year') or 'none'}")
            if not (title and authors):
                score.misses.append(f"{name}: read {reading.title!r} by "
                                    f"{', '.join(a.family for a in reading.authors) or 'nobody'}")
        scores.append(score)
    return scores


def table(scores: list[Score], papers: int) -> list[str]:
    """The result, one line per setting."""
    if not scores:
        return []
    wide = max(len("model"), *(len(s.choice.model) for s in scores))
    lines = [f"  {'model':<{wide}}  effort  read  title  authors  year  summary  $ per 1,000  seconds each"]
    for s in scores:
        cost_val = (1000 * s.dollars / papers) if papers > 0 else 0.0
        sec_val = (s.seconds / papers) if papers > 0 else 0.0
        cost = f"{cost_val:.2f}" + ("" if s.choice.listed or s.choice.provider.id == "openrouter" else "?")
        lines.append(f"  {s.choice.model:<{wide}}  {s.effort:<6}  {s.read:>4}  {s.title:>5}  {s.authors:>7}  {s.year:>4}"
                     f"  {s.described:>7}  {cost:>11}  {sec_val:>12.1f}")
    return lines
