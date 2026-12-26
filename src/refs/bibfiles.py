"""The PDFs that a .bib or RIS file names: reading the names, finding the files
on this Mac, and copying them into the library with their papers.

Every program writes them its own way (`paths` lists the forms), and often not
where the file is now: relative to a .bib whose folder a browser does not tell,
or for another computer. So a PDF is looked for where the entry says and then,
in a folder you choose, by the end of its path.

The files you import from are never changed. PDFs in private folders
(exclude_paths, no_llm) are left out: a copy would lose that protection.
"""

from __future__ import annotations

import base64
import os
import plistlib
import re
import shutil
import sqlite3
import threading
import unicodedata
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import downloads, folderimport, latex, library, naming, records, rename, scan, shared, works
from .config import Config

Refused = folderimport.Refused

_BDSK_RE = re.compile(r"bdsk-file-\d+")
_ACCENT_RE = re.compile(r"\\[`'^\"~=.]\s*\{?\\?[a-zA-Z]|\\[uvcHdbkr](?:\{|\s)|\\(?:ss|ae|AE|oe|OE|aa|AA|o|O|l|L|i|j)\b")


# --- Reading the names ------------------------------------------------------------------

def _is_pdf(text: str) -> bool:
    return text.strip().lower().endswith(".pdf")


def _split(text: str, mark: str) -> list[str]:
    """`text` cut at each `mark` without a backslash before it."""
    return re.findall(rf"(?:\\.|[^\\{mark}])+", text, re.DOTALL)


def _plain(path: str) -> str:
    r"""A path without the escapes of a .bib file: \: and \; and \\, {\_} and {\'e}."""
    path = re.sub(r"\\([:;])", r"\1", path)
    path = latex.decode(path) if _ACCENT_RE.search(path) and "\\\\" not in path else latex.verbatim(path)
    return re.sub(r"\\+", "/", path).strip()              # what is left are Windows' separators


def _bdsk(text: str) -> str | None:
    """BibDesk's own field: a property list in base64 that has the path relative
    to the .bib file (older versions wrap it in an archive of objects)."""
    try:
        found = plistlib.loads(base64.b64decode(re.sub(r"\s+", "", text)))
    except Exception:                                       # noqa: BLE001 (damaged: no file)
        return None
    if not isinstance(found, dict):
        return None
    texts = [found.get("relativePath"), *(found.get("$objects") or [])]
    return next((t for t in texts if isinstance(t, str) and _is_pdf(t)), None)


def paths(fields: dict[str, str]) -> list[str]:
    """The PDFs a BibTeX entry names, as its program wrote them.

      JabRef, refs     :sub/x.pdf:PDF           several separated by ";"
      Zotero           Full Text:files/12/x.pdf:application/pdf
      Mendeley         :Users/ana/x.pdf:pdf     (without the first "/")
      Better BibTeX    /Users/ana/x.pdf
      Paperpile        All Papers/B/Berry 1995.pdf
      BibDesk          bdsk-file-1 (see _bdsk), or local-url
    """
    found = []
    # (Mendeley escapes with TeX's word for a backslash.)
    for one in _split((fields.get("file") or "").replace("$\\backslash$", "\\"), ";"):
        parts = _split(one, ":")
        # The first of three is a description, which is often a file name too.
        if len(parts) > 2 and any(map(_is_pdf, parts[1:])):
            parts = parts[1:]
        found += [_plain(p) for p in parts if _is_pdf(p.replace("}", ""))][:1]
    for name in sorted(fields):
        if _BDSK_RE.fullmatch(name) and (path := _bdsk(fields[name])):
            found.append(path)
    if local := fields.get("local-url"):
        found += links([latex.verbatim(local)])
    return list(dict.fromkeys(p for p in found if p))


def links(values: list[str]) -> list[str]:
    """The PDFs an RIS record names (L1): a path, a file:// address, or
    EndNote's internal-pdf://, which is a place inside its .Data folder."""
    found = []
    for value in values:
        parts = urlparse(value.strip())
        if parts.scheme in {"file", "internal-pdf"}:
            host = parts.netloc if parts.scheme == "internal-pdf" else ""
            value = unquote(f"{host}{parts.path}")
        elif parts.scheme in {"http", "https", "ftp"}:
            continue
        if _is_pdf(value):
            found.append(value.strip())
    return list(dict.fromkeys(found))


# --- Finding the files ------------------------------------------------------------------

def _usable(path: Path, private: list[str]) -> bool:
    """A PDF on this Mac that refs may take. A link counts as what it points to."""
    try:
        return _is_pdf(path.name) and path.is_file() and not folderimport._inside(str(path.resolve()), private)
    except (OSError, ValueError):                           # not readable, or not a possible path
        return False


def _tail(path: str) -> list[str]:
    """A path's names from the last to the first, as they compare."""
    return [unicodedata.normalize("NFC", part).casefold() for part in reversed(Path(path).parts) if part != "/"]


class Finder:
    """Where the PDFs an entry names are. `folder`: one you chose to look in."""

    def __init__(self, cfg: Config, folder: str | None = None) -> None:
        self.private = folderimport._private(cfg)
        self.folder: Path | None = None
        self.by_name: dict[str, list[tuple[list[str], Path]]] = {}
        if folder:
            self.folder = folderimport._top(cfg, folder, library=True).resolve()
            for path, _ in folderimport._pdfs(cfg, self.folder, library=True):
                tail = _tail(str(path))
                self.by_name.setdefault(tail[0], []).append((tail, path))

    def find(self, named: str) -> Path | None:
        path = Path(named).expanduser() if named.startswith("~") else Path(named)
        if self.folder is not None:
            places: list[Path] = []
            candidate = path if path.is_absolute() else self.folder / path
            try:
                resolved = candidate.resolve()
                if resolved.is_relative_to(self.folder):
                    places.append(resolved)
            except (OSError, ValueError):
                pass
        else:
            # Mendeley leaves out the first "/".
            places = [path] if path.is_absolute() else [Path("/") / path]
        for place in places:
            if _usable(place, self.private):
                return place
        # The folder has moved, or the entry was written on another computer:
        # the file with the same name whose folders agree furthest up.
        wanted, best, most, tied = _tail(named), None, 0, False
        for tail, place in self.by_name.get(wanted[0], []) if wanted else []:
            agree = next((n for n, (a, b) in enumerate(zip(wanted, tail)) if a != b), min(len(wanted), len(tail)))
            if agree > most:
                best, most, tied = place, agree, False
            elif agree == most:
                tied = True
        return best if best is not None and not tied and _usable(best, self.private) else None


def _with_pdf(conn: sqlite3.Connection) -> set[str]:
    """The works that have a PDF on disk (an appendix is not the paper's)."""
    return {r[0] for r in conn.execute("SELECT DISTINCT f.work_id FROM files f JOIN paths p ON p.hash = f.hash "
                                       "WHERE f.work_id IS NOT NULL AND f.appendix IS NULL")}


def locate(cfg: Config, conn: sqlite3.Connection, items: list[dict], folder: str | None = None) -> dict:
    """What an import would bring: {"found": {idx: [path]}, "missing": how many
    entries name PDFs that are not there}. Papers that have a PDF are left out."""
    finder, have = Finder(cfg, folder), _with_pdf(conn)
    found: dict[int, list[str]] = {}
    missing = 0
    for item in items:
        if not item.get("files") or item.get("status") == "unresolved" or item.get("work_id") in have:
            continue
        there = [str(path) for named in item["files"] if (path := finder.find(named)) is not None]
        if there:
            found[item["idx"]] = list(dict.fromkeys(there))
        else:
            missing += 1
    return {"found": found, "missing": missing}


# --- Bringing them in ---------------------------------------------------------------------

def bring(cfg: Config, conn: sqlite3.Connection, wanted: list[dict],
          progress: Callable[[int, int], None] | None = None) -> dict:
    """Give each work of `wanted` ({"work_id", "paths"}) its PDFs. One the
    library has already is used where it is; any other is copied into the
    library folder under the paper's name. A work that has a PDF is left as it
    is. Each work is saved as it is done, so an import that is cut short can be
    run again. The caller holds the ingest lock.

    Returns {"copied", "linked": how many PDFs, "refused": [(path, why)]}."""
    private, have = folderimport._private(cfg), _with_pdf(conn)
    everything = works.load_all_readonly(cfg)
    owner = {h: wid for wid, w in everything.items() for h in [*w["files"], *(w.get("appendices") or ())]}
    target_dir = cfg.absolute(library.folder(cfg))
    target_dir.mkdir(parents=True, exist_ok=True)
    copied, linked, refused, given = 0, 0, [], []
    for done, want in enumerate(wanted):
        if progress is not None:
            progress(done, len(wanted))
        if want["work_id"] in have or (work := works.load_one(cfg, want["work_id"])) is None:
            continue
        meta, before = work["meta"], len(work["files"])
        surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
        proper = naming.canonical_name(surnames, meta.get("year"), meta["title"]) \
            if surnames and naming.slugify(meta.get("title") or "") else None
        for text in want["paths"]:
            path = Path(text)
            if not _usable(path, private):
                refused.append((text, "no longer there, or in a private folder"))
                continue
            try:
                file_hash, whole = downloads._hash_and_complete(path)
                if not whole:
                    refused.append((text, "not a whole PDF"))
                    continue
                if owner.get(file_hash, work["id"]) != work["id"]:
                    refused.append((text, "it is the PDF of another paper in the library"))
                    continue
                if downloads._known(conn, file_hash) is not None:
                    linked += 1
                elif file_hash not in owner:
                    name = rename.disambiguate_dir(proper or unicodedata.normalize("NFC", path.name), target_dir,
                                                   meta.get("type") in {"report", "posted-content"})
                    temporary = target_dir / f".{name}.{os.getpid()}.{threading.get_ident()}.refs-tmp"
                    try:
                        shutil.copy2(path, temporary)
                        temporary.replace(target_dir / name)
                    finally:
                        temporary.unlink(missing_ok=True)
                    copied += 1
            except OSError as error:
                refused.append((text, error.strerror or str(error)))
                continue
            owner[file_hash] = work["id"]
            if file_hash not in work["files"]:
                work["files"].append(file_hash)
        if len(work["files"]) > before:
            records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work)
            given.append(work)
    if given:
        scan.scan(cfg, conn)
        # Coauthors get theirs, as when a paper with a PDF joins a shared project.
        sent = False
        for name in shared.folders(cfg):
            theirs = [w["id"] for w in given if name in w["user"].get("collections", [])]
            if theirs and shared.copy_in(cfg, conn, theirs, name)["copied"]:
                sent = True
        if sent:
            scan.scan(cfg, conn)
    return {"copied": copied, "linked": linked, "refused": refused}
