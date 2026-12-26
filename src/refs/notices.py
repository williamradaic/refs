"""Retractions and corrections: papers in the library that a registry lists as
retracted, corrected, or under an expression of concern.

Crossref attaches such notices to the paper they are about (`updated-by`), from
publishers and from the Retraction Watch database. A paper can be retracted
long after it was added, so every DOI is asked about again once a week, fifty
to a request, by the process that watches the folders (or `refs notices
--check`). OpenAlex and its daily limit are not used.

What Crossref said is kept in `<state>/notices.json`, by DOI. The index has a
copy per work, for the list and the `has:retraction` filter. "Seen" (you know
about it) is yours, so it is in the work file: `user.seen_notices`.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import config, records, works
from .config import Config

# What Crossref calls a notice -> what it means for the paper, worst first.
# Other types (a new version, an addendum, a clarification) change nothing a
# reader must know before citing it, and are left out.
KINDS = {
    "retracted": {"retraction", "withdrawal", "removal", "partial_retraction"},
    "concern": {"expression_of_concern"},
    "corrected": {"correction", "erratum", "corrigendum", "corrected_article", "corrected"},
}
RANK = {kind: n for n, kind in enumerate(KINDS)}
WORDS = {"retracted": "retracted", "concern": "expression of concern", "corrected": "corrected"}

RECHECK = timedelta(days=7)
BATCH = 50                       # DOIs per request to Crossref
RETRY_SECONDS = 3600.0           # how often the background checker looks for papers that are due

_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
# DOIs that are not Crossref's: arXiv registers its own with DataCite.
_ELSEWHERE = ("10.48550/",)

_write_lock = threading.Lock()


def path(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / "notices.json"


def load(cfg: Config) -> dict[str, dict]:
    """What Crossref last said: DOI -> {"checked": when, "notices": [...]}."""
    papers = (records.read_json(path(cfg)) or {}).get("papers")
    return papers if isinstance(papers, dict) else {}


def doi_of(work: dict) -> str | None:
    """The DOI to ask Crossref about, or None if it would not know the paper."""
    doi = ((work.get("meta") or {}).get("doi") or "").strip().lower()
    return doi if _DOI_RE.match(doi) and not doi.startswith(_ELSEWHERE) else None


def of(work: dict, papers: dict[str, dict]) -> list[dict]:
    """A work's notices, the worst first, then the newest."""
    return (papers.get(doi_of(work) or "") or {}).get("notices") or []


def unseen(work: dict, papers: dict[str, dict]) -> list[dict]:
    """Its notices that want your attention: a retraction or an expression of
    concern you have not marked as seen. Corrections are common and often minor
    (a missing declaration), so they are shown but never put in Triage."""
    seen = (work.get("user") or {}).get("seen_notices") or ()
    return [n for n in of(work, papers) if n["kind"] != "corrected" and n["key"] not in seen]


def parse(updated_by: list[dict]) -> list[dict]:
    """Crossref's `updated-by` list as notices. The publisher and Retraction
    Watch often both report the same one: it is listed once."""
    found: dict[str, dict] = {}
    for item in updated_by or []:
        name = str(item.get("type") or "").strip().lower().replace("-", "_").replace(" ", "_")
        kind = next((k for k, names in KINDS.items() if name in names), None)
        if kind is None:
            continue
        doi = (item.get("DOI") or "").strip().lower()
        parts = ((item.get("updated") or {}).get("date-parts") or [[]])[0] or []
        date = "-".join(f"{int(p):02d}" for p in parts if p) or None
        key = f"{kind}:{doi}"
        if key not in found:
            found[key] = {"key": key, "kind": kind, "label": item.get("label") or name.replace("_", " "),
                          "date": date, "doi": doi or None}
    newest_first = sorted(found.values(), key=lambda n: n["date"] or "", reverse=True)
    return sorted(newest_first, key=lambda n: RANK[n["kind"]])


def describe(notice: dict) -> str:
    """"retracted 2010-02-06"."""
    return " ".join(filter(None, [WORDS[notice["kind"]], notice.get("date")]))


def due(papers: dict[str, dict], dois: set[str], now: datetime) -> list[str]:
    """The DOIs never asked about, or not in the last week."""
    limit = (now - RECHECK).isoformat(timespec="seconds")
    return sorted(d for d in dois if ((papers.get(d) or {}).get("checked") or "") <= limit)


def check(cfg: Config, *, everything: bool = False,
          progress: Callable[[int, int], None] | None = None) -> dict:
    """Ask Crossref about the papers that are due (or all of them).

    Returns {"checked", "left", "trouble", "new"}: `new` lists (work, notice)
    pairs not known before. What was learned before Crossref stopped answering
    is kept, and the rest stays due."""
    from . import resolve

    by_doi: dict[str, list[dict]] = {}
    for work in works.load_all_readonly(cfg).values():
        if doi := doi_of(work):
            by_doi.setdefault(doi, []).append(work)
    before = load(cfg)
    now = datetime.now(timezone.utc)
    todo = sorted(by_doi) if everything else due(before, set(by_doi), now)
    result: dict = {"checked": 0, "left": 0, "trouble": None, "new": []}
    if not todo:
        return result
    stamp = now.isoformat(timespec="seconds")
    fresh: dict[str, dict] = {}
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        try:
            answer = resolve.updates_to(batch)
        except resolve.Unavailable as error:
            result.update(trouble=str(error), left=len(todo) - start)
            break
        for doi in batch:
            # A DOI missing from the answer is not Crossref's, or not today:
            # that is no news, so what was known about it stands.
            fresh[doi] = {"checked": stamp, "notices": parse(answer[doi]) if doi in answer
                          else (before.get(doi) or {}).get("notices") or []}
        if progress:
            progress(min(start + BATCH, len(todo)), len(todo))
    result["checked"] = len(fresh)
    for doi, entry in fresh.items():
        known = {n["key"] for n in (before.get(doi) or {}).get("notices") or []}
        result["new"] += [(work, n) for n in entry["notices"] if n["key"] not in known for work in by_doi[doi]]
    if fresh:
        npath = path(cfg)
        with _write_lock, records.turn(npath.parent):
            live_dois = {d for w in works.load_all_readonly(cfg).values() if (d := doi_of(w))} | set(by_doi)
            existing = records.read_json(npath)
            current = (existing or {}).get("papers")
            current_papers = current if isinstance(current, dict) else {}
            # Papers that left the library are dropped from the file here.
            papers = {d: p for d, p in {**current_papers, **fresh}.items() if d in live_dois}
            if isinstance(existing, records.Loaded):
                existing["papers"] = dict(sorted(papers.items()))
                records.write_json(npath, existing)
            else:
                records.write_json(npath, {"papers": dict(sorted(papers.items()))}, new=True)
    return result


def mark_seen(work: dict, papers: dict[str, dict]) -> None:
    """You know about all of this work's notices: they leave Triage (the paper
    stays flagged). The caller saves the work."""
    user = work.setdefault("user", {})
    user["seen_notices"] = list(dict.fromkeys([*(user.get("seen_notices") or []),
                                               *(n["key"] for n in of(work, papers))]))


def update_index(cfg: Config, conn: sqlite3.Connection, all_works: dict[str, dict] | None = None) -> None:
    """Copy each work's notices to its rows in the index. Does not commit."""
    if all_works is None:
        all_works = works.load_all_readonly(cfg)
    papers = load(cfg)
    conn.execute("UPDATE files SET notices = NULL WHERE notices IS NOT NULL")
    conn.executemany("UPDATE files SET notices = ? WHERE work_id = ? AND appendix IS NULL",
                     [(json.dumps(found, ensure_ascii=False), work_id)
                      for work_id, work in all_works.items() if (found := of(work, papers))])


def warnings(chosen: list[dict], papers: dict[str, dict]) -> list[str]:
    """One line per retracted (or doubted) paper among those about to be cited."""
    lines = []
    for work in chosen:
        worst = next(iter(of(work, papers)), None)
        if worst and worst["kind"] != "corrected":
            lines.append(f"warning: @{work['citekey']}: {describe(worst)}"
                         + (f" (https://doi.org/{worst['doi']})" if worst["doi"] else ""))
    return lines


class Checker:
    """Runs `check` in the background, for the one process per Mac that watches
    the folders (watch.py): soon after a `poke()`, for papers just added, and
    otherwise once an hour, which costs nothing while no paper is due."""

    def __init__(self, cfg: Config, *, on_change: Callable[[dict], None] | None = None,
                 log: Callable[[str], None] | None = None) -> None:
        self.cfg = cfg
        self._on_change = on_change or (lambda result: None)
        self._log = log or (lambda message: None)
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None

    def poke(self) -> None:
        self._wake.set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="refs-notices", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def run_once(self) -> dict | None:
        """One check. None before setup, when the library folder is only a guess."""
        cfg = self.cfg
        if config.not_set_up(cfg):
            return None
        result = check(cfg)
        if result["checked"]:
            from . import index                  # it uses this module too
            conn = index.connect(cfg)
            try:
                update_index(cfg, conn)
                conn.commit()
            finally:
                conn.close()
            self._log(f"asked Crossref about {result['checked']} papers: {len(result['new'])} new notices")
        if result["trouble"]:
            self._log(f"retraction check put off: {result['trouble']}")
        if result["new"]:
            self._on_change(result)
        return result

    def _loop(self) -> None:
        while not self._halt.is_set():
            self._wake.wait(RETRY_SECONDS)
            if self._halt.is_set():
                return
            self._wake.clear()
            try:
                result = self.run_once()
            except Exception as error:  # noqa: BLE001 (tried again in an hour)
                self._log(f"retraction check failed: {type(error).__name__}: {error}")
                result = None
            if result and result["trouble"]:
                # Changes in the library must not turn into a retry each.
                self._halt.wait(RETRY_SECONDS)
