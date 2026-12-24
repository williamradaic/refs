"""Renaming files to the house convention, with a journal so it can be undone.

Rules (from the plan):
  * only verified works are renamed: the name is built from registry metadata;
  * in place only: a rename never moves a file to another folder;
  * never inside folders other tools manage (canvas-sync, overleaf) or a Git repo;
  * every rename is appended to <state>/journal.jsonl and can be reversed.

`plan()` decides what a set of files should be called; the command line
(`refs rename`) and the web page's Review > renames both use it.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import naming, records, works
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
                 *, free: str | None = None) -> str:
    """Pick a free name when two different PDFs of one paper sit in the same folder.

    The first file to claim a name keeps it (callers offer published versions
    first). A working-paper version then becomes "...-wp.pdf"; anything else,
    or a second working paper, gets "-2", "-3", ...
    `free`, if given, is a name treated as available even if present in `taken`
    (the file's own current name, which renaming frees).
    """
    if name not in taken or name == free:
        return name
    stem = name.removesuffix(".pdf")
    if is_working_paper:
        wp = f"{stem}-wp.pdf"
        if wp not in taken or wp == free:
            return wp
    number = 2
    while True:
        cand = f"{stem}-{number}.pdf"
        if cand not in taken or cand == free:
            return cand
        number += 1


def disambiguate_dir(name: str, folder: Path, is_working_paper: bool,
                     *, free: str | None = None, extra_taken: set[str] | frozenset[str] = frozenset()) -> str:
    """Pick a free name in `folder` using O(1) existence checks instead of globbing the folder."""
    def available(cand: str) -> bool:
        if cand == free:
            return cand not in extra_taken
        return cand not in extra_taken and not (folder / cand).exists()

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
    folder = cfg.absolute(folder_rel) if parts else cfg.dropbox_root
    if git_cache is None:
        while folder != cfg.dropbox_root and folder != folder.parent:
            if (folder / ".git").exists():
                return "inside a Git repository"
            folder = folder.parent
        return None
    chain: list[str] = []
    in_git = False
    while folder != cfg.dropbox_root and folder != folder.parent:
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
          _checked: bool = False, _journal_entries: list[str] | None = None) -> str | None:
    """Rename one file in place. Returns the new relative path, or None if skipped."""
    old = cfg.absolute(rel)
    new = old.with_name(new_name)
    if old.name == new_name or (not _checked and blocked_reason(cfg, rel)) or not old.exists():
        return None
    if new.exists():                      # never overwrite: another file has that name
        return None
    os.rename(old, new)
    new_rel = str(PurePosixPath(rel).with_name(new_name))
    if _journal_entries is not None:
        _journal_entries.append(json.dumps({
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "from": rel, "to": new_rel, "hash": file_hash, "action": "rename",
        }, ensure_ascii=False) + "\n")
    else:
        journal(cfg, rel, new_rel, file_hash)
    return new_rel


def journal(cfg: Config, rel: str, new_rel: str, file_hash: str | None, action: str = "rename") -> None:
    """Record one rename, move or copy, so `undo` can reverse it."""
    path = journal_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "from": rel, "to": new_rel, "hash": file_hash, "action": action,
        }, ensure_ascii=False) + "\n")


def journal_many(cfg: Config, entries: list[str]) -> None:
    """Append multiple pre-serialized JSONL journal lines in a single open."""
    if not entries:
        return
    path = journal_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(entries)


def to_trash(source: Path) -> Path:
    """Move a file to the macOS Trash under its own name. Returns where it went."""
    trash_dir = Path.home() / ".Trash"
    target = trash_dir / source.name
    number = 2
    while target.exists():                         # never overwrite something in the Trash
        target = trash_dir / f"{source.stem} {number}{source.suffix}"
        number += 1
    os.rename(source, target)                      # same disk: a move, not a copy
    return target


def undo(cfg: Config, count: int = 1) -> list[tuple[str, str, str]]:
    """Reverse the last `count` renames, moves or copies.

    Returns (original path, path it had, action). A rename or move is put back;
    a copy is sent to the Trash (not deleted, since you may have marked it up),
    and only while the original is still there, so undo never removes the
    last copy of a file.
    """
    jpath = journal_path(cfg)
    if not jpath.exists():
        return []
    lines = jpath.read_text(encoding="utf-8").splitlines()
    restored = []
    while lines and len(restored) < count:
        entry = json.loads(lines.pop())
        action = entry.get("action", "rename")
        current, original = cfg.absolute(entry["to"]), cfg.absolute(entry["from"])
        if action == "copy":
            if current.exists() and original.exists():
                to_trash(current)
                restored.append((entry["from"], entry["to"], action))
        elif current.exists() and not original.exists():
            os.rename(current, original)
            restored.append((entry["from"], entry["to"], action))
    temporary = jpath.with_name(f".{jpath.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        temporary.replace(jpath)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return restored


# --- Planning renames for many files ------------------------------------------------

@dataclass
class Proposal:
    path: str           # Dropbox-relative path now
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
    taken: dict[str, dict[str, str]] = {}          # folder -> {name: hash that owns it}
    for rel, new_name, file_hash, is_wp, work_id in sorted(candidates, key=lambda c: (c[3], c[0])):
        folder, sep, current = rel.rpartition("/")
        if not sep:
            folder = "."
        names = taken.get(folder)
        if names is None:
            names = {}
            try:
                with os.scandir(cfg.absolute(folder)) as entries:
                    for entry in entries:
                        if entry.name.lower().endswith(".pdf"):
                            names[entry.name] = ""
            except OSError:
                pass
            taken[folder] = names
        if names.get(new_name) == file_hash:
            copies.append(rel)                     # same content as a file already planned
            continue
        # The file's own current name is not "taken": renaming frees it. (Counting
        # it turned "x-wp.pdf", next to the published "x.pdf", into "x-2.pdf".)
        own_free = current if names.get(current) in ("", file_hash) else None
        final = disambiguate(new_name, names, is_wp, free=own_free)
        if final == current:
            continue                               # already has the right name
        names[final] = file_hash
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
    journal_lines: list[str] = []
    dirty_works: set[str] = set()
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
                        _checked=True, _journal_entries=journal_lines)
        if new_rel is None:
            continue
        done.append((proposal.path, new_rel))
        work = all_works.get(proposal.work_id)
        if work is not None:
            former = work["user"].setdefault("former_names", [])
            if old_name not in former:
                former.append(old_name)
                dirty_works.add(work["id"])
    journal_many(cfg, journal_lines)
    wdir = works.works_dir(cfg)
    for wid in dirty_works:
        records.write_json(wdir / f"{wid}.json", all_works[wid])
    return done
