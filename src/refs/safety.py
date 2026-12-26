"""Keeping your data whole: damaged records, conflicting copies, daily copies.

The records in <library>/.refs are plain files that a sync service, a full disk
or a crash can damage. Every scan starts with `check`, which

  * mends a record that is damaged: the file is set aside in .refs/damaged and
    the newest good copy from the daily copies takes its place;
  * combines the second copy a sync service makes when two Macs change one
    record at once ("w12ab (conflicted copy).json") with the record, and sets
    the second copy aside in .refs/conflicts;
  * once a day, copies all records to this Mac, outside the library folder
    (~/Library/Application Support/refs/copies), so that a mistake or a lost
    folder can be undone (`refs backups`).

Your PDFs and notes are not in the copies: they are your own files.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from . import config, records

if TYPE_CHECKING:
    from .config import Config

DAILY = 7              # copies kept of the last days...
WEEKLY = 8             # ...and one a week before that
SINGLES = ("collections.json", "review.json", "notices.json", "searches.json", "journal.jsonl")
_lock = threading.Lock()


def _state(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir)


def library_missing(cfg: Config) -> bool:
    """Is the library folder itself gone (moved, or on a disk not connected)?
    With the records kept elsewhere, an absent library folder only means that
    nothing was added yet."""
    if not cfg.base.is_dir():
        return True
    return config.inside(cfg.state_dir, cfg.library) and not cfg.absolute(cfg.library).is_dir()


# --- Daily copies ------------------------------------------------------------------------

def copies_dir(cfg: Config) -> Path:
    """This library's copies: one folder per library, by its path."""
    name = hashlib.sha256(str(_state(cfg)).encode()).hexdigest()[:10]
    return cfg.index_db.parent / "copies" / name


def copies(cfg: Config) -> list[Path]:
    """The copies there are, newest first."""
    try:
        return sorted((p for p in copies_dir(cfg).glob("*.zip") if not p.name.startswith(".")),
                      key=lambda p: p.name, reverse=True)
    except OSError:
        return []


def _record_files(cfg: Config) -> list[tuple[str, Path]]:
    """Every record to copy, as (name inside the state folder, path)."""
    state, found = _state(cfg), []
    for name in SINGLES:
        if (state / name).is_file():
            found.append((name, state / name))
    for folder in ("works", "reads"):
        try:
            with os.scandir(state / folder) as entries:
                found += [(f"{folder}/{e.name}", Path(e.path)) for e in entries
                          if e.name.endswith(".json") and not e.name.startswith(".")]
        except OSError:
            pass
    return sorted(found)


def holds(path: Path) -> int:
    """How many papers a copy holds."""
    with zipfile.ZipFile(path) as archive:
        return sum(name.startswith("works/") for name in archive.namelist())


def make_copy(cfg: Config, name: str | None = None) -> Path | None:
    """Copy every record into <copies>/<name>.zip (today's date by default).
    None when there is nothing to copy. Damaged records are left out."""
    files = _record_files(cfg)
    if not any(inside.startswith("works/") for inside, _ in files):
        return None
    folder = copies_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    target = folder / f"{name or date.today().isoformat()}.zip"
    temporary = folder / f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for inside, path in files:
                if path.suffix == ".json":
                    data = records.read_json(path)
                    if data is None or data.source is None:
                        continue
                    archive.writestr(inside, data.source[1])
                else:
                    try:
                        archive.writestr(inside, path.read_bytes())
                    except OSError:
                        continue
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _day(path: Path) -> date | None:
    try:
        return date.fromisoformat(path.stem[:10])
    except ValueError:
        return None


def _tidy(cfg: Config) -> None:
    """Keep the last DAILY copies, then the newest of each week for WEEKLY weeks."""
    weeks: set[tuple[int, int]] = set()
    oldest = date.today() - timedelta(weeks=WEEKLY)
    for path in copies(cfg)[DAILY:]:
        day = _day(path)
        if day is None:
            continue
        week = day.isocalendar()[:2]
        if day < oldest or week in weeks:
            path.unlink(missing_ok=True)
        weeks.add(week)


def _from_copies(cfg: Config, inside: str) -> tuple[dict | None, str]:
    """The newest good copy of one record, and the day it is from."""
    for path in copies(cfg):
        try:
            with zipfile.ZipFile(path) as archive:
                data = json.loads(archive.read(inside))
        except (KeyError, OSError, ValueError, zipfile.BadZipFile):
            continue
        if isinstance(data, dict):
            return data, path.stem[:10]
    return None, ""


def restore(cfg: Config, copy: Path) -> int:
    """Put the records back as they were in `copy`. What is there now is copied
    first ("...-before-restore"). Papers added since keep their records.
    Returns the number of papers restored. The caller holds ingest.exclusive."""
    state = _state(cfg)
    make_copy(cfg, f"{date.today().isoformat()}-{time.strftime('%H%M%S')}-before-restore")
    count = 0
    with zipfile.ZipFile(copy) as archive:
        for inside in archive.namelist():
            folder, _, name = inside.rpartition("/")
            if folder not in {"", "works", "reads"} or name != Path(name).name or not name:
                continue
            path = state / inside
            if name.endswith(".jsonl"):
                continue                             # the undo journal is about files as they are now
            data = json.loads(archive.read(inside))
            if folder == "reads" and path.exists():
                continue                             # a reading does not change; it may be newer
            records.write_json(path, data)
            count += folder == "works"
    return count


# --- Mending -----------------------------------------------------------------------------

def mend(cfg: Config, path: Path) -> str:
    """Replace a damaged record with the newest good copy, if there is one, and
    set the damaged file aside. Returns what to tell you."""
    inside = path.relative_to(_state(cfg)).as_posix()
    with records.turn(path.parent):
        if records.state(path) != "damaged":
            return ""
        records.set_aside(path, "damaged")
        good, day = _from_copies(cfg, inside)
        if good is not None:
            records.write_json(path, good)
    what = {"collections.json": "the list of projects", "review.json": "your Triage choices",
            "notices.json": "the list of retractions", "searches.json": "your saved searches"}.get(inside)
    if what is None:
        title = ((good or {}).get("meta") or {}).get("title")
        what = f"the record of “{title}”" if title else "the record of a paper"
        if inside.startswith("reads/"):
            what = "what was read from a PDF"
    ending = f"was damaged and has been put back from the copy of {day}. Changes made after that copy may be missing" if good is not None else \
        "was damaged, and there is no earlier copy of it"
    text = f"{what[0].upper()}{what[1:]} {ending}. The damaged file is in {cfg.state_dir}/damaged."
    _tell(cfg, "mended" if good is not None else "damaged", text)
    return text


def _combine(cfg: Config, copy: Path, own: str) -> bool:
    """Fold a sync service's second copy of a record into the record. True if combined."""
    path = copy.with_name(f"{own}.json")
    with records.turn(path.parent):
        second = records.read_json(copy)
        if second is None:
            return False
        if int(second.get("schema", 0)) > records.SCHEMA:
            return False
        first = records.read_json(path)
        if first is None:
            if records.state(path) == "missing":
                copy.replace(path)                       # only the copy arrived
                return True
            return False
        if int(first.get("schema", 0)) > records.SCHEMA:
            return False
        if path.parent.name != "reads":                  # readings do not hold anything of yours
            base = _from_copies(cfg, path.relative_to(_state(cfg)).as_posix())[0] or \
                {"user": {"read_status": "unread", "tags": [], "notes": ""}}
            # Where both changed one thing, the later change stands.
            newer, older = (first, second) if path.stat().st_mtime >= copy.stat().st_mtime else (second, first)
            both = records.merge(base, dict(newer), dict(older), join_notes=True)
            first.clear()
            first.update(both)
            records.write_json(path, first)
        records.set_aside(copy, "conflicts")
        return True


def check(cfg: Config) -> None:
    """Before a scan: combine, mend, and make today's copy. The caller holds
    ingest.exclusive, so one runs at a time."""
    state = _state(cfg)
    if not state.is_dir():
        if copies(cfg):
            _records_gone(cfg)
        return
    combined = 0
    for folder in (state / "works", state / "reads", state):
        for path in sorted(folder.glob("*.json")) if folder == state else _json_in(folder):
            data = records.read_json(path)
            if data is None:
                if folder != state or path.name in SINGLES:
                    if records.state(path) == "damaged":
                        try:
                            mend(cfg, path)
                        except (records.NewerData, records.Unreadable):
                            pass
                continue
            own = data.get("id") if folder.name == "works" else data.get("hash") if folder.name == "reads" else \
                next((n[:-5] for n in SINGLES if n.endswith(".json") and records.is_copy(path.name, n[:-5])), None)
            if isinstance(own, str) and records.is_copy(path.name, own):
                try:
                    if _combine(cfg, path, own):
                        combined += 1
                except (records.NewerData, records.Unreadable):
                    pass
    if combined:
        _tell(cfg, "combined", f"Two Macs changed the same {'record' if combined == 1 else f'{combined} records'} at once. "
                               f"Both changes were kept; the second copies are in {cfg.state_dir}/conflicts.")
    today = copies_dir(cfg) / f"{date.today().isoformat()}.zip"
    if not today.exists():
        if make_copy(cfg) is not None:
            _tidy(cfg)
        elif copies(cfg):
            _records_gone(cfg)


def _json_in(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as entries:
            return sorted(Path(e.path) for e in entries
                          if e.name.endswith(".json") and not e.name.startswith("."))
    except OSError:
        return []


def _records_gone(cfg: Config) -> None:
    """There were records, and now there are none."""
    newest = copies(cfg)[0]
    try:
        held = holds(newest)
    except (OSError, zipfile.BadZipFile):
        return
    if held:
        _tell(cfg, "gone", f"The records of your {held:,} papers are no longer in {cfg.state_dir}. If a sync service is "
                           f"still bringing them, wait for it. Otherwise `refs backups restore {newest.stem}` "
                           "puts them back.")


# --- What you should know -------------------------------------------------------------------

def _messages_path(cfg: Config) -> Path:
    return copies_dir(cfg) / "messages.json"


def _tell(cfg: Config, kind: str, text: str) -> None:
    """Remember something to show on the page until you dismiss it."""
    with _lock:
        said = [m for m in messages(cfg) if m["text"] != text]
        _write_messages(cfg, [*said, {"at": time.time(), "kind": kind, "text": text}][-20:])


def messages(cfg: Config) -> list[dict]:
    try:
        found = json.loads(_messages_path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return found if isinstance(found, list) else []


def dismiss(cfg: Config) -> None:
    with _lock:
        _write_messages(cfg, [])


def _write_messages(cfg: Config, said: list[dict]) -> None:
    path = _messages_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(said, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
