"""Project .bib files that refs keeps up to date (`bib_live` in collections.json).

A project's .bib is yours, and often in a git repository or shared on Overleaf.
So refs does only two things to it:

  - a paper of the project that is not in the file, under any key, is added at
    its end;
  - an entry refs wrote, and nobody changed since, follows the paper's record
    (a preprint that came out, a corrected year). Its key never changes: your
    \\cite commands use it.

Everything else stays byte for byte: entries you wrote or edited, comments, the
order, the line endings. A paper taken out of the project keeps its entry. refs
never commits or pushes.

Which entries refs wrote is known by a digest of their text, kept on this Mac
next to the index (`live-bib.json`). If that file is lost, or an entry came from
refs on another Mac, an entry that reads exactly as refs would write it now
counts as refs' own; any other counts as yours.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from . import bib, collection, config, librarybib, records, works

if TYPE_CHECKING:
    import sqlite3

    from .config import Config

# The last texts of an entry that are remembered: a git checkout can bring an older one back.
REMEMBERED = 10
_CONFLICT_RE = re.compile(r"^(<{7}|>{7})( |\r?$)", re.MULTILINE)
_BRACE_OR_AT = re.compile(r"[{}]|\n@")


class CannotWrite(ValueError):
    """The file cannot be kept up to date now; the message says why."""


def state_path(cfg: Config) -> Path:
    return cfg.index_db.parent / "live-bib.json"


def live(cfg: Config) -> dict[str, Path]:
    """The projects whose .bib file is kept up to date, and the file of each."""
    return {name: path for name, entry in collection.load(cfg).items()
            if entry.get("bib_live") and (path := collection.bib_path(cfg, entry))}


def check(cfg: Config, target: Path | None) -> None:
    """Raise CannotWrite if refs cannot keep this file up to date."""
    if target is None:
        raise CannotWrite("choose its .bib file first")
    short = config.short_home(target)
    if target.suffix.lower() != ".bib":
        raise CannotWrite(f"{short} is not a .bib file")
    if target.resolve() == librarybib.path(cfg).resolve():
        raise CannotWrite("library.bib already holds the whole library; choose another file")
    if target.is_dir():
        raise CannotWrite(f"{short} is a folder")
    if not target.parent.is_dir():
        raise CannotWrite(f"the folder {config.short_home(target.parent)} is not on this Mac")


def members(conn: sqlite3.Connection, name: str, all_works: dict[str, dict]) -> list[dict]:
    """The papers of a project, its parts included, by citekey."""
    ids = {wid for wid, work in all_works.items() if any(collection.matches(n, name) for n in collection.explicit(work))}
    for row in conn.execute("SELECT DISTINCT work_id, collections FROM files "
                            "WHERE work_id IS NOT NULL AND collections IS NOT NULL AND collections != '[]' "
                            "AND (hash IN (SELECT hash FROM paths) OR hash LIKE 'work:%')"):
        if any(collection.matches(n, name) for n in collection.cleaned(json.loads(row["collections"]))):
            ids.add(row["work_id"])
    found = [all_works[i] for i in ids if "meta" in all_works.get(i, {}) and all_works[i].get("citekey")]
    return sorted(found, key=lambda w: w["citekey"])


def _spans(text: str) -> dict[str, tuple[int, int]]:
    """Where each entry is, by key, from its @ to its closing brace. An entry
    whose braces do not balance is left out (so it is never replaced)."""
    spans: dict[str, tuple[int, int]] = {}
    for match in bib._ENTRY.finditer(text):
        depth = 0
        start_brace = text.index("{", match.start())
        for token in _BRACE_OR_AT.finditer(text, start_brace):
            ch = token.group(0)
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if not depth:
                    spans.setdefault(match.group(2), (match.start(), token.end()))
                    break
            else:
                # An entry that is never closed ends where the next one starts.
                if bib._ENTRY.match(text, token.start() + 1):
                    break
    return spans


def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode(), digest_size=12).hexdigest()


def _another_paper(theirs: str | None, ours: str | None) -> bool:
    """Do two titles under one key belong to two papers? Another spelling, or a
    subtitle left out, is the same paper; so is an entry with no title."""
    if not theirs or not ours or theirs.startswith(ours) or ours.startswith(theirs):
        return False
    return difflib.SequenceMatcher(None, theirs, ours).ratio() < 0.6


def revise(text: str, papers: list[dict], known: dict[str, dict]) -> tuple[str, dict]:
    """The text of a .bib file brought up to date, and what was done:
    `added`, `updated` and `clashes` (citekeys). `known` is what refs wrote
    there, by work id ({"key", "digests"}); it is changed in place."""
    newline = "\r\n" if "\r\n" in text else "\n"
    spans = _spans(text)
    by_key, by_doi, by_title = {}, {}, {}
    for e in bib.read_entries(text):
        by_key.setdefault(e["key"], e)
        if e["doi"]:
            by_doi.setdefault(e["doi"], e["key"])
        if e["title"]:
            by_title.setdefault(e["title"], e["key"])

    done: dict[str, list[str]] = {"added": [], "updated": [], "clashes": []}
    replaced: list[tuple[int, int, str]] = []
    replaced_keys: set[str] = set()
    new: list[str] = []
    for work in papers:
        meta, citekey = work["meta"], work["citekey"]
        doi, title = (meta.get("doi") or "").lower() or None, bib._norm_title(meta.get("title") or "") or None
        mine = known.get(work["id"])
        key = mine["key"] if mine and mine["key"] in by_key else by_doi.get(doi) or by_title.get(title)
        if key is None and (other := by_key.get(citekey)):
            if _another_paper(other["title"], title):
                done["clashes"].append(citekey)
                continue
            key = citekey
        if key is None:
            entry = bib.entry(work)
            new.append(entry)
            known[work["id"]] = {"key": citekey, "digests": [_digest(entry)]}
            by_key[citekey] = {"key": citekey, "doi": doi, "title": title}
            if doi:
                by_doi.setdefault(doi, citekey)
            if title:
                by_title.setdefault(title, citekey)
            done["added"].append(citekey)
            continue
        if key not in spans or key in replaced_keys:          # just added/replaced for another record of it, or broken
            continue
        start, end = spans[key]
        now, wanted = text[start:end].replace("\r\n", "\n"), bib.entry({**work, "citekey": key})
        digests = mine["digests"] if mine and mine["key"] == key else []
        if now != wanted:
            if _digest(now) not in digests:                   # written or edited by someone
                continue
            replaced_keys.add(key)
            replaced.append((start, end, wanted))
            done["updated"].append(key)
        digest = _digest(wanted)
        known[work["id"]] = {"key": key, "digests": [*(d for d in digests if d != digest), digest][-REMEMBERED:]}

    for start, end, wanted in sorted(replaced, reverse=True):
        text = text[:start] + wanted.replace("\n", newline) + text[end:]
    if new:
        lead = ("" if not text or text.endswith("\n") else "\n") + ("\n" if text.strip() else "")
        text += (lead + "\n\n".join(new) + "\n").replace("\n", newline)
    return text, done


def update(cfg: Config, conn: sqlite3.Connection, name: str) -> dict:
    """Bring a project's .bib file up to date. Returns what `revise` did.
    Raises CannotWrite, or OSError; either way the file is as it was."""
    target = collection.bib_path(cfg, collection.load(cfg).get(name) or {})
    with records.turn(state_path(cfg).parent):
        state = records.read_json(state_path(cfg)) or {}
        files = state.setdefault("files", {})
        about = files.setdefault(str(target), {}) if target else {}
        entries = copy.deepcopy(about.get("entries") or {})
        try:
            done = _update(cfg, conn, name, target, entries)
            about["entries"] = entries
            about.pop("problem", None)
            if done["clashes"]:
                keys = ", ".join(done["clashes"])
                about["problem"] = f"left out {keys}: the file uses that key for another paper"
        except (CannotWrite, OSError) as error:
            about["problem"] = str(error) if isinstance(error, CannotWrite) else error.strerror or str(error)
            raise
        finally:
            records.write_json(state_path(cfg), state)
    return done


def _update(cfg: Config, conn: sqlite3.Connection, name: str, target: Path | None, known: dict) -> dict:
    check(cfg, target)
    target = target.resolve()                                 # a link stays a link
    papers = members(conn, name, works.load_all_readonly(cfg))
    before = target.read_bytes() if target.exists() else None
    try:
        text = (before or b"").decode("utf-8")
    except UnicodeDecodeError:
        raise CannotWrite(f"{target.name} is not saved as UTF-8") from None
    if _CONFLICT_RE.search(text):
        raise CannotWrite(f"{target.name} has a git conflict to resolve first")
    after, done = revise(text, papers, known)
    if after == text:
        return done
    temporary = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_bytes(after.encode("utf-8"))
        if before is not None:
            shutil.copymode(target, temporary)
        # Saved in an editor, or pulled, in the meantime? Then the next check does it.
        if (target.read_bytes() if target.exists() else None) != before:
            raise CannotWrite(f"{target.name} was being changed by another program")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return done


def update_all(cfg: Config, conn: sqlite3.Connection, log=lambda message: None) -> None:
    """Bring every such file up to date; one that cannot be does not stop the others."""
    for name, path in live(cfg).items():
        try:
            done = update(cfg, conn, name)
        except (CannotWrite, OSError) as error:
            log(f"{path.name} of {name} not updated: {error}")
            continue
        if done["added"] or done["updated"]:
            log(f"{path.name} of {name}: {len(done['added'])} added, {len(done['updated'])} updated")


def problems(cfg: Config) -> dict[str, str]:
    """Why a project's file is not up to date, by project."""
    wanted = live(cfg)
    files = (records.read_json(state_path(cfg)) or {}).get("files", {}) if wanted else {}
    return {name: text for name, path in wanted.items() if (text := files.get(str(path), {}).get("problem"))}


def fingerprint(cfg: Config) -> list[tuple]:
    """Something that changes when one of the files does (a pull, an edit)."""
    found = []
    for name, path in live(cfg).items():
        try:
            info = path.stat()
            found.append((name, str(path), info.st_size, info.st_mtime_ns))
        except OSError:
            found.append((name, str(path), None, None))
    return found
