"""Renaming files to the house convention, with a journal so it can be undone.

Rules:
  * only verified works are renamed: the name is built from registry metadata;
  * in place only: a rename never moves a file to another folder;
  * never inside folders other tools manage (overleaf) or a Git repo;
  * every rename is appended to <state>/journal.jsonl and can be reversed.

`plan()` decides what a set of files should be called; the command line
(`refs rename`) and the web page's Review > renames both use it.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import naming, records, storage, works
from .config import Config


def journal_path(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / "journal.jsonl"


def proposed_name(work: dict, current_name: str, *, allow_unverified: bool = False,
                  appendix: bool = False) -> str | None:
    """The canonical file name for a work, or None if it must not be renamed.
    With `appendix`, the name for an appendix of it: "...-appendix.pdf".

    `allow_unverified` is only for a file the app itself just downloaded under a
    temporary name: a name built from the model's reading beats "added-93bc.pdf".
    """
    meta = work.get("meta") or {}
    surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
    if not surnames or not meta.get("title"):
        return None
    if meta.get("status") not in {"verified", "confirmed"} and not allow_unverified:
        return None
    # Keep an existing "-ocr" marker: it says the file is a scan with added text.
    base = current_name.rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    is_ocr = stem.lower().endswith("ocr")
    name = naming.canonical_name(surnames, meta.get("year"), meta["title"], ocr=is_ocr)
    return f"{name.removesuffix('.pdf')}-appendix.pdf" if appendix else name


def disambiguate(name: str, taken: set[str] | dict[str, str], is_working_paper: bool,
                 *, free: str | None = None, case_insensitive: bool = False, _lowered: bool = False) -> str:
    """Pick a free name when two different PDFs of one paper sit in the same folder.

    The first file to claim a name keeps it (callers offer published versions
    first). A working-paper version then becomes "...-wp.pdf"; anything else,
    or a second working paper, gets "-2", "-3", ...
    `free`, if given, is a name treated as available even if present in `taken`
    (the file's own current name, which renaming frees).
    """
    if case_insensitive:
        taken_keys = taken if _lowered else {k.lower() for k in taken}
        free_key = free.lower() if free is not None else None

        def available(cand: str) -> bool:
            key = cand.lower()
            return key not in taken_keys or key == free_key
    else:
        def available(cand: str) -> bool:
            return cand not in taken or cand == free

    if available(name):
        return name
    stem = name.removesuffix(".pdf")
    if is_working_paper:
        wp = f"{stem}-wp.pdf"
        if available(wp):
            return wp
    number = 2
    while True:
        cand = f"{stem}-{number}.pdf"
        if available(cand):
            return cand
        number += 1


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def disambiguate_dir(name: str, folder: Path, is_working_paper: bool,
                     *, free: str | None = None, extra_taken: set[str] | frozenset[str] = frozenset()) -> str:
    """Pick a free name in `folder` using O(1) existence checks instead of globbing the folder."""
    extra_lower = {t.lower() for t in extra_taken}
    free_path = (folder / free) if free else None

    def available(cand: str) -> bool:
        if cand in extra_taken or cand.lower() in extra_lower:
            return False
        if cand == free:
            return True
        cand_path = folder / cand
        if not cand_path.exists():
            return True
        return free_path is not None and _same_file(cand_path, free_path)

    if available(name):
        return name
    stem = name.removesuffix(".pdf")
    if is_working_paper:
        wp = f"{stem}-wp.pdf"
        if available(wp):
            return wp
    number = 2
    while True:
        cand = f"{stem}-{number}.pdf"
        if available(cand):
            return cand
        number += 1


def free_name(cfg: Config, rel: str, new_name: str, is_working_paper: bool) -> str | None:
    """The name one file should get in its own folder, or None to leave it as is.

    Other PDFs already in the folder keep their names; the file's own current
    name does not count as taken, since renaming frees it. So a working paper
    already called "...-wp.pdf" next to the published "....pdf" stays put
    instead of becoming "...-2.pdf".
    """
    current = PurePosixPath(rel).name
    folder = cfg.absolute(rel).parent
    final = disambiguate_dir(new_name, folder, is_working_paper, free=current)
    return None if final == current else final


def _folder_blocked(cfg: Config, folder_rel: str, no_rename_lower: frozenset[str] | None = None,
                    git_cache: dict[str, bool] | None = None) -> str | None:
    """Why files in `folder_rel` must be left alone, or None if renaming is allowed."""
    blocked_names = no_rename_lower if no_rename_lower is not None else frozenset(n.lower() for n in cfg.no_rename)
    parts = PurePosixPath(folder_rel).parts if folder_rel and folder_rel != "." else ()
    for folder in parts:
        if folder.lower() in blocked_names:
            return f"inside a managed folder ({folder})"
    # Walk up from the folder: a .git anywhere above means a repository.
    folder = cfg.absolute(folder_rel) if parts else cfg.base
    top = {cfg.base, Path.home().resolve()}
    if git_cache is None:
        while folder not in top and folder != folder.parent:
            if (folder / ".git").exists():
                return "inside a Git repository"
            folder = folder.parent
        return None
    chain: list[str] = []
    in_git = False
    while folder not in top and folder != folder.parent:
        key = str(folder)
        if key in git_cache:
            in_git = git_cache[key]
            break
        chain.append(key)
        if (folder / ".git").exists():
            in_git = True
            break
        folder = folder.parent
    for key in chain:
        git_cache[key] = in_git
    return "inside a Git repository" if in_git else None


def blocked_reason(cfg: Config, rel: str) -> str | None:
    """Why this file must be left alone, or None if renaming is allowed."""
    return _folder_blocked(cfg, str(PurePosixPath(rel).parent))


def apply(cfg: Config, rel: str, new_name: str, file_hash: str | None = None, *,
          _checked: bool = False) -> str | None:
    """Rename one file in place. Returns the new relative path, or None if skipped."""
    old = cfg.absolute(rel)
    new = old.with_name(new_name)
    if old.name == new_name or (not _checked and blocked_reason(cfg, rel)) or not old.exists():
        return None
    if new.exists() and not _same_file(old, new):  # never overwrite: another file has that name
        return None
    new_rel = str(PurePosixPath(rel).with_name(new_name))
    relocate(cfg, rel, new_rel, file_hash)
    return new_rel


def relocate(cfg: Config, rel: str, new_rel: str, file_hash: str | None, action: str = "rename") -> None:
    """Rename, move or copy ("copy") one file, with its line in the journal so
    `undo` can reverse it. The line is written first: whatever stops refs
    halfway through many files, every one that moved can be put back."""
    path = journal_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps({
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "from": rel, "to": new_rel, "hash": file_hash, "action": action,
    }, ensure_ascii=False) + "\n").encode()
    with records.turn(path.parent), path.open("a+b") as handle:
        before = handle.seek(0, os.SEEK_END)
        if before:                        # a line cut short (a full disk) ends here
            handle.seek(before - 1)
            if handle.read(1) != b"\n":
                line = b"\n" + line
        try:
            handle.write(line)
            handle.flush()
            source, target = cfg.absolute(rel), cfg.absolute(new_rel)
            (storage.copy_file if action == "copy" else storage.move_file)(source, target)
        except BaseException:
            try:
                handle.truncate(before)   # it did not happen
            except OSError:
                pass
            raise


def to_trash(source: Path) -> Path:
    """Move a file to the macOS Trash under its own name. Returns where it went."""
    trash_dir = Path.home() / ".Trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    target = trash_dir / source.name
    number = 2
    while target.exists():                         # never overwrite something in the Trash
        target = trash_dir / f"{source.stem} {number}{source.suffix}"
        number += 1
    storage.move_file(source, target)
    return target


class CannotUndo(Exception):
    """The last step cannot be reversed; the message says why. `restored` holds
    the steps reversed before it, as `undo` returns them."""

    def __init__(self, message: str, restored: list[tuple[str, str, str]]):
        super().__init__(message)
        self.restored = restored


def _why_not(entry: dict, current: Path, original: Path) -> str | None:
    """Why one step cannot be reversed, or None if it can."""
    was, now = entry["from"], entry["to"]
    if entry.get("action") == "copy":
        if not current.exists():
            return f"the copy {now} is no longer there"
        return None if original.exists() else f"{now} is the only copy left, as {was} is no longer there"
    if not current.exists():
        return f"{was} is already back" if original.exists() else \
            f"{now} has been renamed, moved or removed since"
    if original.exists() and not _same_file(current, original):
        return f"there is another file at {was} now"
    return None if original.parent.is_dir() else f"its folder, {PurePosixPath(was).parent}, is no longer there"


def undo(cfg: Config, count: int = 1) -> list[tuple[str, str, str]]:
    """Reverse the last `count` renames, moves or copies.

    Returns (original path, path it had, action). A rename or move is put back;
    a copy is sent to the Trash (not deleted, since you may have marked it up),
    and only while the original is still there, so undo never removes the
    last copy of a file. It stops at a step that cannot be reversed
    (CannotUndo) instead of reversing an older one you did not mean; that step
    is then forgotten, so undoing again goes on with the one before it.
    """
    jpath = journal_path(cfg)
    if not jpath.exists():
        return []
    with records.turn(jpath.parent):
        lines = jpath.read_text(encoding="utf-8", errors="replace").splitlines()
        restored, problem = [], None
        try:
            while lines and len(restored) < count and problem is None:
                try:
                    entry = json.loads(lines[-1])
                    current, original = cfg.absolute(entry["to"]), cfg.absolute(entry["from"])
                except (ValueError, KeyError, TypeError):
                    lines.pop()                          # a line cut short says nothing
                    continue
                action = entry.get("action", "rename")
                problem = _why_not(entry, current, original)
                if problem is None:
                    if action == "copy":
                        to_trash(current)
                    else:
                        storage.move_file(current, original)
                    restored.append((entry["from"], entry["to"], action))
                lines.pop()
        finally:
            storage.write_file("".join(line + "\n" for line in lines).encode(), jpath)
    if problem is not None:
        raise CannotUndo(f"The last {'step' if not restored else 'step left'} cannot be undone: {problem}. "
                         "Undo again for the step before it.", restored)
    return restored


# --- Planning renames for many files ------------------------------------------------

@dataclass
class Proposal:
    path: str           # the stored path now
    new_name: str       # the name it would get (same folder)
    file_hash: str
    work_id: str


def plan(cfg: Config, conn: sqlite3.Connection, items: list[dict],
         all_works: dict[str, dict]) -> tuple[list[Proposal], list[str], list[tuple[str, str]]]:
    """What the files of these search results should be called.

    Returns (proposals, identical copies that would collide, [(path, why protected)]).
    Two files in one folder can want the same name: published versions choose
    first; an identical copy is reported, not renamed; a different version of
    the same paper gets a "-wp" or "-2" suffix.
    """
    candidates, protected = [], []
    no_rename_lower = frozenset(n.lower() for n in cfg.no_rename)
    blocked_cache: dict[str, str | None] = {}
    git_cache: dict[str, bool] = {}
    path_info: dict[str, tuple[str, int | None]] | None = None

    for item in items:
        work = all_works.get(item["work_id"] or "")
        if not work:
            continue
        for rel, extra in [*((loc["path"], False) for loc in item["locations"]),
                           *((a["path"], True) for a in item.get("appendices") or ())]:
            folder, sep, name = rel.rpartition("/")
            if not sep:
                folder = "."
            new_name = proposed_name(work, name, appendix=extra)
            if not new_name or new_name == name:
                continue
            if folder not in blocked_cache:
                blocked_cache[folder] = _folder_blocked(cfg, folder, no_rename_lower, git_cache)
            if reason := blocked_cache[folder]:
                protected.append((rel, reason))
                continue
            if path_info is None:
                path_info = {
                    row["path"]: (row["hash"], row["is_working_paper"])
                    for row in conn.execute(
                        "SELECT p.path, p.hash, f.is_working_paper "
                        "FROM paths p JOIN files f ON f.hash = p.hash"
                    )
                }
            info = path_info.get(rel)
            if info is None:
                continue
            file_hash, wp_col = info
            if extra:
                is_wp = False
            elif wp_col is not None:
                is_wp = bool(wp_col)
            else:
                reading = (records.load_read(cfg, file_hash) or {}).get("reading") or {}
                is_wp = bool(reading.get("is_working_paper"))
            candidates.append((rel, new_name, file_hash, is_wp, work["id"]))

    proposals, copies = [], []
    taken: dict[str, dict[str, str]] = {}          # folder -> {name.lower(): hash that owns it}
    raw_counts: dict[str, dict[str, int]] = {}     # folder -> {name.lower(): count on disk}
    for rel, new_name, file_hash, is_wp, work_id in sorted(candidates, key=lambda c: (c[3], c[0])):
        folder, sep, current = rel.rpartition("/")
        if not sep:
            folder = "."
        names = taken.get(folder)
        if names is None:
            names = {}
            counts: dict[str, int] = {}
            try:
                with os.scandir(cfg.absolute(folder)) as entries:
                    for entry in entries:
                        if entry.name.lower().endswith(".pdf"):
                            low = entry.name.lower()
                            names[low] = ""
                            counts[low] = counts.get(low, 0) + 1
            except OSError:
                pass
            taken[folder] = names
            raw_counts[folder] = counts
        else:
            counts = raw_counts[folder]
        if names.get(new_name.lower()) == file_hash:
            copies.append(rel)                     # same content as a file already planned
            continue
        # The file's own current name is not "taken": renaming frees it. (Counting
        # it turned "x-wp.pdf", next to the published "x.pdf", into "x-2.pdf".)
        cur_low = current.lower()
        own_free = current if (names.get(cur_low) in ("", file_hash) and counts.get(cur_low, 0) <= 1) else None
        final = disambiguate(new_name, names, is_wp, free=own_free, case_insensitive=True, _lowered=True)
        if final == current:
            continue                               # already has the right name
        names[final.lower()] = file_hash
        proposals.append(Proposal(rel, final, file_hash, work_id))
    return proposals, copies, protected


def apply_many(cfg: Config, proposals: list[Proposal]) -> list[tuple[str, str]]:
    """Carry out proposals. Returns (old path, new path) for each one done.

    The old name is kept on the work ("former names"), so descriptive names
    you gave files stay searchable.
    """
    if not proposals:
        return []
    unique_wids = list(dict.fromkeys(p.work_id for p in proposals if p.work_id))
    all_works = works.load_all(cfg) if len(unique_wids) > 200 else {
        wid: w for wid in unique_wids if (w := works.load_one(cfg, wid)) is not None
    }
    no_rename_lower = frozenset(n.lower() for n in cfg.no_rename)
    blocked_cache: dict[str, str | None] = {}
    git_cache: dict[str, bool] = {}
    done = []
    for proposal in proposals:
        folder, sep, old_name = proposal.path.rpartition("/")
        if not sep:
            folder = "."
        if folder not in blocked_cache:
            blocked_cache[folder] = _folder_blocked(cfg, folder, no_rename_lower, git_cache)
        if blocked_cache[folder]:
            continue
        new_rel = apply(cfg, proposal.path, proposal.new_name, proposal.file_hash,
                        _checked=True)
        if new_rel is None:
            continue
        done.append((proposal.path, new_rel))
        work = all_works.get(proposal.work_id)
        if work is not None:
            former = work["user"].setdefault("former_names", [])
            if old_name not in former:
                former.append(old_name)
                records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work, durable=False)
    return done
