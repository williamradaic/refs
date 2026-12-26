"""Learn the citation keys your project .bib files use for library papers.

A project may cite Berry, Levinsohn and Pakes as `BLP95` while refs calls the
paper `berry1995automobile`. Each time the library is synced, refs reads the
.bib files listed in the `bib_files` setting, matches every entry to a work
(same DOI, or the same title ignoring case, braces and punctuation) and keeps
the project's key on the work under `bib_keys`. The search index includes
those keys, so `refs find BLP95` finds the paper, and an agent reading a .tex
file can resolve `\\cite{BLP95}`.

The .bib files are only read, never changed. The keys are recomputed on every
sync, so a key that disappears from its file disappears from refs too.
"""

from __future__ import annotations

import glob
import os
import threading
from pathlib import Path

from . import bib
from .config import Config

# Stat-validated cache of parsed .bib entries: path -> ((ino, size, mtime_ns), list[dict])
_bib_cache: dict[str, tuple[tuple[int, int, int], list[dict]]] = {}
_bib_cache_lock = threading.Lock()


def _read_entries_cached(path: Path) -> list[dict] | None:
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        with _bib_cache_lock:
            _bib_cache.pop(key, None)
        return None
    sig = (st.st_ino, st.st_size, st.st_mtime_ns)
    with _bib_cache_lock:
        cached = _bib_cache.get(key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    try:
        entries = bib.read_entries(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    with _bib_cache_lock:
        if len(_bib_cache) > 1024:
            _bib_cache.clear()
        _bib_cache[key] = (sig, entries)
    return entries


def bib_paths(cfg: Config) -> list[Path]:
    """The .bib files the `bib_files` patterns, and the collections, point to.

    A pattern starting with "~" or "/" is a path on this Mac; anything else is
    relative to the base folder (config.py). `**` matches any depth of folders.
    """
    from . import collection

    found: set[Path] = set()
    for pattern in cfg.bib_files:
        base = os.path.expanduser(pattern) if pattern.startswith(("~", "/")) \
            else str(cfg.base / pattern)
        for match in glob.glob(base, recursive=True):
            path = Path(match)
            if path.suffix == ".bib" and path.is_file():
                found.add(path.resolve())
    # Also the .bib file of each registered collection (`refs project new --bib`),
    # treated as literal paths so characters like [, ], *, ? do not break lookup.
    for entry in collection.load(cfg).values():
        if bib_file := entry.get("bib_file"):
            path = Path(os.path.expanduser(bib_file)) if bib_file.startswith(("~", "/")) else cfg.base / bib_file
            if path.suffix == ".bib" and path.is_file():
                found.add(path.resolve())
    return sorted(found)


def label(cfg: Config, path: Path) -> str:
    """A short, machine-independent name for a .bib file, for display."""
    return cfg.relative(path)


def compute(cfg: Config, works: dict[str, dict]) -> tuple[dict[str, dict[str, str]], dict]:
    """Compute `bib_keys` ({key: .bib file}) for every work cited in a project .bib
    file without mutating `works`. Returns (learned_by_wid, summary)."""
    paths = bib_paths(cfg)
    summary = {"files": 0, "entries": 0, "matched": 0}
    if not paths:
        return {}, summary

    by_doi: dict[str, set[str]] = {}
    by_title: dict[str, set[str]] = {}
    for wid, work in works.items():
        meta = work.get("meta") or {}
        if meta.get("doi"):
            by_doi.setdefault(meta["doi"].lower(), set()).add(wid)
        if title := bib._norm_title(meta.get("title") or ""):
            by_title.setdefault(title, set()).add(wid)

    learned: dict[str, dict[str, str]] = {}
    for path in paths:
        entries = _read_entries_cached(path)
        if entries is None:
            continue
        file_label = label(cfg, path)
        summary["files"] += 1
        summary["entries"] += len(entries)
        for entry in entries:
            # A DOI is decisive; a title only counts if exactly one work has it.
            candidates = by_doi.get(entry["doi"] or "") or by_title.get(entry["title"] or "") or set()
            if len(candidates) != 1:
                continue
            [wid] = candidates
            summary["matched"] += 1
            if entry["key"] != works[wid].get("citekey"):
                learned.setdefault(wid, {}).setdefault(entry["key"], file_label)

    sorted_learned = {wid: dict(sorted(keys.items())) for wid, keys in learned.items()}
    return sorted_learned, summary


def learn(cfg: Config, works: dict[str, dict]) -> dict:
    """Set `bib_keys` ({key: .bib file}) on every work some .bib file cites.

    Changes `works` in place; the caller writes the works that changed.
    Returns a summary: files read, entries, entries matched.
    """
    learned, summary = compute(cfg, works)
    for wid, work in works.items():
        keys = learned.get(wid)
        if keys:
            work["bib_keys"] = keys
        else:
            work.pop("bib_keys", None)
    return summary
