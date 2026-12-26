"""Read records: the per-file results the pipeline stores in the library.

Kept apart from pipeline.py so that quick commands such as `refs find` can read
the records without loading the PDF and API libraries.
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import Config

LIBRARY_KINDS = {"paper", "book", "chapter"}

# Kinds that refs used to tell apart. Read records that have one are left as they
# are (support for coursework may want it: docs/roadmap.md) and count as "other".
RETIRED_KINDS = {"slides", "syllabus", "notes", "problem-set"}


def kind_of(reading: dict) -> str | None:
    """The kind of document a saved reading says a PDF is."""
    kind = reading.get("kind")
    return "other" if kind in RETIRED_KINDS else kind

# Stat-validated cache of raw JSON text for read/work files: path -> ((ino, size, mtime_ns), text).
# Keying on inode + size + mtime_ns guarantees instant invalidation whenever a file is rewritten
# (atomic replace creates a new inode) or edited externally, while avoiding repeated disk reads.
_JSON_CACHE_MAX = 8192
_json_cache: dict[str, tuple[tuple[int, int, int], str]] = {}
_json_cache_lock = threading.Lock()

# Stat-validated cache of parsed read dicts for read-only callers:
# reads_dir -> {filename: ((ino, size, mtime_ns), read_dict)}
_reads_ro_cache: dict[str, dict[str, tuple[tuple[int, int, int], dict]]] = {}
_reads_ro_lock = threading.Lock()


def reads_dir(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / "reads"


class Loaded(dict):
    """What a JSON file held, and the text it was read from. `write_json`
    compares the two to tell your change from one made to the file meanwhile.
    Copies (copy.deepcopy) keep it; `{**work}` and `dict(work)` do not."""

    source: tuple[str, str] | None = None            # (path, text)


def _loaded(path: str, text: str) -> Loaded | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    out = Loaded(data)
    out.source = (path, text)
    return out


def read_json(path: Path, *, _stat: os.stat_result | None = None) -> Loaded | None:
    """Load a JSON file; None if it is missing, damaged, or cannot be read
    (`state` tells these apart)."""
    key = str(path)
    try:
        st = _stat if _stat is not None else path.stat()
        sig = (st.st_ino, st.st_size, st.st_mtime_ns)
    except FileNotFoundError:
        with _json_cache_lock:
            _json_cache.pop(key, None)
        return None
    except OSError:
        return None
    with _json_cache_lock:
        cached = _json_cache.get(key)
    if cached is not None and cached[0] == sig:
        return _loaded(key, cached[1])
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    data = _loaded(key, text)
    if data is None:
        return None
    with _json_cache_lock:
        if len(_json_cache) >= _JSON_CACHE_MAX:
            _json_cache.clear()
        _json_cache[key] = (sig, text)
    return data


# A file that cannot be parsed but was changed this recently may still be
# arriving (a sync service writing it): not called damaged yet.
ARRIVING_SECONDS = 10


def state(path: Path) -> str:
    """Of a JSON file: "ok", "missing", "arriving", "damaged" (its contents are
    not a record), or "unreadable" (the disk or the sync service does not give
    it now: it may be fine). Only a missing file may be treated as missing."""
    if read_json(path) is not None:
        return "ok"
    try:
        changed = path.stat().st_mtime
        path.read_bytes()
    except FileNotFoundError:
        placeholder = path.with_name(f".{path.name}.icloud")     # iCloud took it off this disk
        return "unreadable" if placeholder.exists() else "missing"
    except OSError:
        return "unreadable"
    if read_json(path) is not None:                              # finished meanwhile
        return "ok"
    return "arriving" if abs(time.time() - changed) < ARRIVING_SECONDS else "damaged"


def state_folder(path: Path) -> Path:
    """The state folder (.refs) a record is in."""
    return path.parent.parent if path.parent.name in {"works", "reads"} else path.parent


def set_aside(path: Path, folder: str) -> Path:
    """Move a file refs will not use to <state>/<folder>/, under a name of its own."""
    target_dir = state_folder(path) / folder
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    target, number = target_dir / f"{stamp} {path.name}", 2
    while target.exists():
        target, number = target_dir / f"{stamp} {number} {path.name}", number + 1
    path.replace(target)
    return target


class Unreadable(RuntimeError):
    """A record is there but cannot be read now, so it is not overwritten."""


# --- One change at a time ----------------------------------------------------------------

_held = threading.local()


@contextmanager
def turn(folder: Path) -> Iterator[None]:
    """Wait for the other threads and refs programs on this Mac that are
    changing records in `folder`. The lock is on the folder itself, so nothing
    is left in it, and it is released if the program dies."""
    held: dict[str, int] = _held.__dict__.setdefault("folders", {})
    key = os.path.realpath(folder)
    if key in held:                                              # already ours
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    folder.mkdir(parents=True, exist_ok=True)
    handle = os.open(folder, os.O_RDONLY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
        except OSError:
            pass                                                 # a disk without locks
        held[key] = 1
        try:
            yield
        finally:
            del held[key]
    finally:
        os.close(handle)                                         # releases it


# Lists whose order carries no meaning beyond "oldest first": two changes to one
# are both kept. In any other list (a paper's authors) the later change wins.
_SETS = {"tags", "hidden_tags", "collections", "files", "keys", "aliases", "reads", "highlights",
         "former_names", "seen_notices", "not_appendices", "kept_copies"}
_NOTHING = object()


def merge(base, ours, theirs, key: str = "", *, join_notes: bool = False):
    """Both changes made to one record since `base`. Where both changed the same
    single value, `ours` stands (with `join_notes`, both texts of a note do)."""
    if ours == base or ours == theirs:
        return theirs
    if theirs == base:
        return ours
    if isinstance(ours, dict) and isinstance(theirs, dict):
        base = base if isinstance(base, dict) else {}
        out = {}
        for name in [*ours, *(k for k in theirs if k not in ours)]:
            value = merge(base.get(name, _NOTHING), ours.get(name, _NOTHING), theirs.get(name, _NOTHING),
                          name, join_notes=join_notes)
            if value is not _NOTHING:
                out[name] = value
        return out
    if isinstance(ours, list) and isinstance(theirs, list) and key in _SETS:
        base = base if isinstance(base, list) else []
        dropped = [x for x in base if x not in ours or x not in theirs]
        return [*(x for x in ours if x not in dropped),
                *(x for x in theirs if x not in ours and x not in dropped)]
    if join_notes and key == "notes" and isinstance(ours, str) and isinstance(theirs, str):
        return ours if theirs in ours else theirs if ours in theirs else f"{theirs}\n\n{ours}"
    return ours


# The version of the JSON files refs keeps in the library (works, read records,
# review.json); each file carries it as "schema". Raise it when their shape
# changes in a way an older refs would get wrong, and have read_json upgrade
# older files. A file written by a newer refs is read but never overwritten, so
# an older copy of refs on another Mac cannot undo what the newer one wrote.
SCHEMA = 1


class NewerData(RuntimeError):
    """A file was written by a newer version of refs: update this one."""


def write_json(path: Path, data: dict, *, new: bool = False, durable: bool = True) -> None:
    """Write a JSON file in one step, so a reader never sees half a file.

    If `data` was read from this file (`Loaded`) and the file changed since, by
    another request, a scan or another program, both changes are kept (`merge`),
    and `data` is brought up to date. `new` says that `data` was just made: if
    the file exists after all, what it holds wins. A damaged file is set aside
    (<state>/damaged/), never overwritten. `durable=False` skips waiting for the
    disk, for many records at once that can be made again.
    """
    with turn(path.parent):
        existing = read_json(path)
        if existing is None and (found := state(path)) != "missing":
            if found == "ok":
                existing = read_json(path)
                if existing is None:
                    raise Unreadable(f"{path.name} cannot be read now (is it still being synced?), "
                                     "so it was not changed. Try again in a moment.")
            elif found in {"unreadable", "arriving"}:
                raise Unreadable(f"{path.name} cannot be read now (is it still being synced?), "
                                 "so it was not changed. Try again in a moment.")
            elif found == "damaged":
                set_aside(path, "damaged")
            else:
                raise Unreadable(f"{path.name} cannot be read now ({found}), "
                                 "so it was not changed. Try again in a moment.")
        if existing is not None:
            if int(existing.get("schema", 0)) > SCHEMA:
                raise NewerData(f"{path.name} was written by a newer version (data version "
                                f"{existing['schema']}, this one knows {SCHEMA}). Update with "
                                "`uv tool upgrade refs`; nothing was overwritten.")
            source = getattr(data, "source", None)
            merged = None
            if new:
                merged = merge({}, dict(existing), data)
            elif source is not None and source[0] == str(path) and existing.source is not None and source[1] != existing.source[1]:
                merged = merge(json.loads(source[1]), data, dict(existing))
            if merged is not None and merged is not data:
                data.clear()
                data.update(merged)
        text = json.dumps({**data, "schema": SCHEMA}, indent=1, ensure_ascii=False)
        if existing is not None and existing.source is not None and existing.source[1] == text:
            if isinstance(data, Loaded):
                data.source = (str(path), text)
            return                                               # nothing changed: keep the sync quiet
        temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                handle.write(text)
                if durable:                                      # else a power cut can leave it empty
                    handle.flush()
                    os.fsync(handle.fileno())
            temporary.replace(path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        if isinstance(data, Loaded):
            data.source = (str(path), text)
        try:
            st = path.stat()
            with _json_cache_lock:
                _json_cache[str(path)] = ((st.st_ino, st.st_size, st.st_mtime_ns), text)
        except OSError:
            with _json_cache_lock:
                _json_cache.pop(str(path), None)


def is_copy(name: str, own: str | None) -> bool:
    """Is `name` a second copy a sync service made of the record `own`
    ("w12ab (conflicted copy).json", "w12ab 2.json", "w12ab-MacBook.json")?
    It is not a record of its own: safety.check combines the two."""
    stem = name.removesuffix(".json")
    return bool(own) and stem != own and stem.startswith(own)


def load_read(cfg: Config, file_hash: str) -> dict | None:
    return read_json(reads_dir(cfg) / f"{file_hash}.json")


def load_all_reads(cfg: Config) -> dict[str, dict]:
    """Every read record, keyed by file hash (single scandir, stat-cached)."""
    folder = reads_dir(cfg)
    if not folder.is_dir():
        return {}
    out: dict[str, dict] = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.endswith(".json") or entry.name.startswith("."):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                read = read_json(Path(entry.path), _stat=st)
                if read and not is_copy(entry.name, read.get("hash")):
                    out[entry.name[:-5]] = read
    except FileNotFoundError:
        pass
    return out


def load_all_reads_readonly(cfg: Config) -> dict[str, dict]:
    """Every read record, keyed by file hash, for callers that only read the dicts.

    Stat-validates every file in reads/ via a single os.scandir and reuses the
    already-parsed dicts for unchanged files (zero disk reads and zero JSON
    re-parsing when nothing changed). Callers MUST NOT mutate returned dicts.
    """
    if load_all_reads is not _ORIGINAL_LOAD_ALL_READS:
        return load_all_reads(cfg)
    folder = reads_dir(cfg)
    if not folder.is_dir():
        return {}
    dir_key = str(folder)
    with _reads_ro_lock:
        prev = _reads_ro_cache.get(dir_key, {})
    fresh: dict[str, tuple[tuple[int, int, int], dict]] = {}
    out: dict[str, dict] = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.endswith(".json") or entry.name.startswith("."):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                sig = (st.st_ino, st.st_size, st.st_mtime_ns)
                cached = prev.get(entry.name)
                if cached is not None and cached[0] == sig:
                    read = cached[1]
                else:
                    read = read_json(Path(entry.path), _stat=st)
                    if not read or is_copy(entry.name, read.get("hash")):
                        continue
                fresh[entry.name] = (sig, read)
                out[entry.name[:-5]] = read
    except FileNotFoundError:
        pass
    with _reads_ro_lock:
        _reads_ro_cache[dir_key] = fresh
    return out


_ORIGINAL_LOAD_ALL_READS = load_all_reads


def final_metadata(read: dict) -> dict:
    """The metadata the library shows for a read record, and where it came from.

    Registry facts when there is a registry record; otherwise what the model
    transcribed from the page.
    """
    registry, reading = read.get("registry"), read.get("reading") or {}
    if registry:
        record = registry["record"]
        return {
            "title": record["title"], "venue": record["venue"],
            "year": registry.get("year_printed") or record["year"],
            "surnames": [a["family"] for a in record["authors"] if a.get("family")],
            "doi": record["doi"], "source": record["source"],
        }
    return {
        "title": reading.get("title"), "year": reading.get("year"),
        "venue": reading.get("venue"),
        "surnames": [a["family"] for a in reading.get("authors") or [] if a.get("family")],
        "doi": None, "source": "pdf",
    }


def known_topics(cfg: Config) -> list[str]:
    """Topics already used in the library, most frequent first."""
    counts: dict[str, int] = {}
    for read in load_all_reads_readonly(cfg).values():
        for topic in (read.get("reading") or {}).get("topics") or []:
            key = topic.lower()
            counts[key] = counts.get(key, 0) + 1
    return sorted(counts, key=lambda t: -counts[t])
