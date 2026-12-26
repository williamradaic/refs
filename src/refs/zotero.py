"""Bring a Zotero library in, once, while refs is being set up.

What comes over: references, collections, tags, notes, citation keys, PDFs, and
the highlights and comments made in Zotero's own reader. Zotero keeps those in
its database, not in the PDFs. In a PDF that refs copies out of Zotero they are
drawn as ordinary annotations, so every PDF program shows them. A PDF you
already keep in your folders is never written to (it may be shared): its
highlights are kept with the paper's record (`user.highlights`).

Zotero is only read, never modified: the database is copied to a temporary
folder first (including its write-ahead log, where recent changes live).

Each Zotero reference becomes a work, or joins the work that already exists
for the same paper. PDFs are matched to files already in the index, by path
for linked attachments and by content for attachments stored inside Zotero.

Setup only asks (`request`); the watcher's first pass, or the terminal setup,
does the import (`run_requested`). The request is a small file next to the
index, so an import that was interrupted is taken up again.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import unicodedata
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import quote

from . import bib, config, folderimport, library, naming, pdf, pdfmarks, records, rename
from .config import Config

# Zotero item type -> the registry vocabulary used elsewhere, and our "kind".
_TYPES = {
    "journalArticle": ("journal-article", "paper"), "preprint": ("preprint", "paper"),
    "manuscript": ("posted-content", "paper"), "report": ("report", "paper"),
    "thesis": ("report", "paper"), "conferencePaper": ("proceedings-article", "paper"),
    "bookSection": ("book-chapter", "chapter"), "book": ("book", "book"),
}


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_EXTRA_KEY_RE = re.compile(r"^\s*citation key\s*:\s*(\S+)", re.I | re.M)
_YEAR_RE = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


@contextmanager
def snapshot(zotero_dir: Path) -> Iterator[sqlite3.Connection]:
    """Open a private copy of zotero.sqlite, so Zotero itself is never touched."""
    with tempfile.TemporaryDirectory(prefix="refs-zotero-") as tmp:
        folder = Path(tmp)
        dst = folder / "zotero.sqlite"
        src_db = zotero_dir / "zotero.sqlite"
        copied = False
        try:
            uri = f"file:{quote(str(src_db.resolve()), safe='/')}?mode=ro"
            src_conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            try:
                dst_conn = sqlite3.connect(dst)
                try:
                    src_conn.backup(dst_conn)
                    copied = True
                finally:
                    dst_conn.close()
            finally:
                src_conn.close()
        except sqlite3.Error:
            dst.unlink(missing_ok=True)
        if not copied:
            # Fallback: copy the main DB and -wal without -shm so SQLite cleanly
            # recovers WAL frames instead of reading a torn -shm index.
            for name in ("zotero.sqlite", "zotero.sqlite-wal"):
                src = zotero_dir / name
                if src.exists():
                    shutil.copy2(src, folder / name)
        conn = sqlite3.connect(dst)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


def _strip_html(text: str) -> str:
    return html.unescape(_WS_RE.sub(" ", _HTML_TAG_RE.sub(" ", text))).strip()


# --- Finding Zotero on this Mac -------------------------------------------------------

_PREF_RE = re.compile(r'^user_pref\("extensions\.zotero\.(dataDir|baseAttachmentPath)",\s*(".*")\);', re.M)


def _prefs() -> dict[str, str]:
    """Zotero's own settings that say where its files are, if you changed them."""
    profiles = Path.home() / "Library" / "Application Support" / "Zotero" / "Profiles"
    found: dict[str, str] = {}
    for path in sorted(profiles.glob("*/prefs.js")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name, value in _PREF_RE.findall(text):
            try:
                found[name] = json.loads(value)
            except ValueError:
                continue
    return found


def is_library(folder: Path) -> bool:
    return (folder / "zotero.sqlite").is_file()


def find() -> Path | None:
    """Zotero's data folder on this Mac: the one set in Zotero, else ~/Zotero."""
    for folder in (_prefs().get("dataDir"), Path.home() / "Zotero"):
        if folder and is_library(Path(folder)):
            return Path(folder)
    return None


# --- Reading the database --------------------------------------------------------------

@dataclass
class Library:
    """What a Zotero library holds (its trash and its news feeds excluded)."""

    items: list[dict]                   # references, each with its children
    loose: list[dict]                   # PDFs that belong to no reference
    other: Counter                      # item types refs has no place for -> how many
    loose_notes: int = 0                # notes that belong to no reference


_ANNOTATIONS = {1: "Highlight", 2: "Text", 3: "Square", 4: "Ink", 5: "Underline", 6: "FreeText"}


def _annotation(row: sqlite3.Row) -> dict | None:
    """One mark made in Zotero's reader. None if its place cannot be read."""
    try:
        position = json.loads(row["position"])
        page = int(position["pageIndex"])
    except (ValueError, TypeError, KeyError):
        return None                     # an EPUB's or web page's annotation has no page
    if row["type"] not in _ANNOTATIONS:
        return None
    return {"id": f"zotero-{row['key']}", "page": page + 1, "kind": _ANNOTATIONS[row["type"]],
            "color": row["color"], "quote": _WS_RE.sub(" ", row["text"] or "").strip(),
            "comment": _strip_html(row["comment"] or ""), "date": (row["dateModified"] or "").replace(" ", "T") or None,
            "position": position}


def read_library(conn: sqlite3.Connection) -> Library:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    live = "NOT IN (SELECT itemID FROM deletedItems)"
    feeds = ("AND i.libraryID NOT IN (SELECT libraryID FROM libraries WHERE type = 'feed')"
             if "libraries" in tables else "")
    items: dict[int, dict] = {}
    other: Counter = Counter()
    for row in conn.execute(
        f"SELECT i.itemID, i.key, t.typeName, i.dateAdded FROM items i "
        f"JOIN itemTypes t USING(itemTypeID) WHERE i.itemID {live} {feeds} "
        f"AND t.typeName NOT IN ('attachment', 'note', 'annotation')"
    ):
        if row["typeName"] in _TYPES:
            items[row["itemID"]] = {
                "key": row["key"], "zotero_type": row["typeName"], "added": row["dateAdded"],
                "fields": {}, "authors": [], "editors": [], "collections": [], "tags": [],
                "notes": [], "attachments": [],
            }
        else:
            other[row["typeName"]] += 1

    for row in conn.execute(
        "SELECT d.itemID, f.fieldName, v.value FROM itemData d "
        "JOIN fields f USING(fieldID) JOIN itemDataValues v USING(valueID)"):
        if row["itemID"] in items:
            items[row["itemID"]]["fields"][row["fieldName"]] = row["value"]

    for row in conn.execute(
        "SELECT ic.itemID, c.firstName, c.lastName, ct.creatorType FROM itemCreators ic "
        "JOIN creators c USING(creatorID) JOIN creatorTypes ct USING(creatorTypeID) "
        "ORDER BY ic.itemID, ic.orderIndex"):
        if row["itemID"] in items and row["lastName"]:
            person = {"given": row["firstName"] or "", "family": row["lastName"]}
            role = "authors" if row["creatorType"] == "author" else "editors"
            items[row["itemID"]][role].append(person)

    trashed = ("WHERE c.collectionID NOT IN (SELECT collectionID FROM deletedCollections)"
               if "deletedCollections" in tables else "")
    for row in conn.execute("SELECT ci.itemID, c.collectionName FROM collectionItems ci "
                            f"JOIN collections c USING(collectionID) {trashed}"):
        if row["itemID"] in items:
            items[row["itemID"]]["collections"].append(row["collectionName"])

    # type 0 = tags you added by hand; type 1 = keywords imported automatically.
    for row in conn.execute("SELECT it.itemID, t.name FROM itemTags it JOIN tags t USING(tagID) "
                            "WHERE it.type = 0"):
        if row["itemID"] in items:
            items[row["itemID"]]["tags"].append(row["name"])

    loose_notes = 0
    for row in conn.execute(f"SELECT n.parentItemID, n.note FROM itemNotes n JOIN items i USING(itemID) "
                            f"WHERE n.itemID {live} {feeds}"):
        cleaned = _strip_html(row["note"] or "")
        if cleaned and row["parentItemID"] in items:
            items[row["parentItemID"]]["notes"].append(cleaned)
        elif cleaned and row["parentItemID"] is None:
            loose_notes += 1

    loose: list[dict] = []
    attachments: dict[int, dict] = {}
    for row in conn.execute(
        f"SELECT a.itemID, a.parentItemID, i.key, a.path, a.linkMode FROM itemAttachments a "
        f"JOIN items i USING(itemID) WHERE a.contentType = 'application/pdf' "
        f"AND a.path IS NOT NULL AND a.itemID {live} {feeds}"):
        attachment = {"key": row["key"], "path": row["path"], "linked": row["linkMode"] == 2, "marks": []}
        if row["parentItemID"] in items:
            items[row["parentItemID"]]["attachments"].append(attachment)
        elif row["parentItemID"] is None:
            loose.append(attachment)
        else:
            continue
        attachments[row["itemID"]] = attachment

    if "itemAnnotations" in tables:                 # Zotero 6 and later
        # `isExternal`: read from the PDF itself, so already in it. In a group
        # library, only the marks you made.
        others = ("AND a.itemID NOT IN (SELECT itemID FROM groupItems WHERE createdByUserID IS NOT NULL "
                  "AND createdByUserID IS NOT (SELECT CAST(value AS INTEGER) FROM settings "
                  "WHERE setting = 'account' AND key = 'userID'))"
                  if {"groupItems", "settings"} <= tables else "")
        for row in conn.execute(
            f"SELECT a.*, i.key, i.dateModified FROM itemAnnotations a JOIN items i USING(itemID) "
            f"WHERE NOT a.isExternal AND a.itemID {live} {others} ORDER BY a.parentItemID, a.sortIndex"):
            if row["parentItemID"] in attachments and (mark := _annotation(row)) is not None:
                attachments[row["parentItemID"]]["marks"].append(mark)
    return Library(list(items.values()), loose, other, loose_notes)


def citation_key(item: dict) -> str | None:
    """The key you cite it by: Zotero's field, or Better BibTeX's line in Extra."""
    extra = _EXTRA_KEY_RE.search(item["fields"].get("extra") or "")
    return item["fields"].get("citationKey") or (extra.group(1) if extra else None)


def to_record(item: dict) -> dict:
    """A Zotero item in the same shape as a registry record."""
    fields = item["fields"]
    record_type, kind = _TYPES[item["zotero_type"]]
    year = _YEAR_RE.search(fields.get("date", ""))
    venue = (fields.get("publicationTitle") or fields.get("bookTitle")
             or fields.get("seriesTitle") or fields.get("institution") or fields.get("repository"))
    doi = bib.clean_doi(fields.get("DOI") or "") or None
    return {
        "title": fields.get("title") or "", "authors": item["authors"] or item["editors"],
        "year": int(year.group(1)) if year else None, "venue": venue, "type": record_type,
        "kind": kind, "doi": doi, "volume": fields.get("volume"), "issue": fields.get("issue"),
        "pages": fields.get("pages"), "publisher": fields.get("publisher"),
        "abstract": fields.get("abstractNote"), "source": "zotero",
    }


# --- Its PDFs -----------------------------------------------------------------------------

def _on_disk(zotero_dir: Path, attachment: dict, base: str | None) -> Path | None:
    """Where an attachment's file should be, if its path means anything here."""
    path = attachment["path"]
    if not attachment["linked"]:
        key = attachment.get("key") or ""
        rel = path.removeprefix("storage:")
        if not key or "/" in key or "\\" in key or Path(rel).is_absolute():
            return None
        try:
            storage_root = (zotero_dir / "storage").resolve()
            key_root = (storage_root / key).resolve()
            if not key_root.is_relative_to(storage_root) or key_root == storage_root:
                return None
            candidate = (key_root / rel).resolve()
        except (OSError, ValueError):
            return None
        return candidate if candidate.is_relative_to(key_root) else None
    if path.startswith("attachments:"):             # relative to Zotero's base folder
        if not base:
            return None
        rel = path.removeprefix("attachments:")
        if Path(rel).is_absolute():
            return None
        try:
            base_root = Path(base).resolve()
            candidate = (base_root / rel).resolve()
        except (OSError, ValueError):
            return None
        return candidate if candidate.is_relative_to(base_root) else None
    return Path(path) if path.startswith("/") else None


def locate_attachment(cfg: Config, zotero_dir: Path, attachment: dict, known_paths: dict[str, str],
                      known_hashes: set[str], base: str | None = None,
                      ) -> tuple[str | None, Path | None, bool]:
    """Find an attachment. Returns (content hash, file on disk, already indexed?).

    Linked files: matched by path. The stored path may come from another
    computer, so the part from a scanned folder's name onward is tried too
    ("…/1-Papers Library/x.pdf" is looked for under the watched folder called
    "1-Papers Library"). A linked file beside the library folder that refs does
    not watch was left out on purpose, so it is not found.
    Everything else is looked up by content, so a copy anywhere in the library matches.
    """
    full = _on_disk(zotero_dir, attachment, base)
    if attachment["linked"]:
        if full is not None:
            rel = cfg.relative(full.resolve())
            if rel in known_paths:
                return known_paths[rel], full, True
            if config.inside(rel, config.WHOLE):
                return None, None, False
        parts = Path(unicodedata.normalize("NFC", attachment["path"].removeprefix("attachments:"))).parts
        for root in [cfg.library, *cfg.other_folders]:
            whole = root == config.WHOLE
            anchor = cfg.absolute(root).name
            if anchor in parts:
                rel = "/".join([*([] if whole else [root]), *parts[parts.index(anchor) + 1:]])
                if rel in known_paths:
                    return known_paths[rel], cfg.absolute(rel), True
    if full is None or not full.is_file():
        return None, None, False
    digest = _hash(full)
    return digest, full, digest in known_hashes


def _hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# --- Highlights -----------------------------------------------------------------------------

def _drawn(mark: dict, author: str) -> list[tuple[int, object]]:
    """One of Zotero's marks as ordinary PDF annotations, each with its page
    (counted from 0): two when it runs over the page."""
    position, stamp = mark["position"], re.sub(r"\D", "", mark["date"] or "")[:14]
    look = {"paths": position.get("paths") or (), "width": position.get("width") or 1,
            "size": position.get("fontSize") or 11, "content": mark["comment"] or "", "author": author, "id": mark["id"],
            "date": f"D:{stamp}Z" if len(stamp) == 14 else None}
    # (Typed text stays black: Zotero's yellow would be hard to read.)
    if mark["kind"] != "FreeText" and re.fullmatch(r"#[0-9a-fA-F]{6}", mark["color"] or ""):
        look["colour"] = mark["color"]
    return [(page, pdfmarks.draw(mark["kind"], [r[:4] for r in rects], **look))
            for page, rects in ((mark["page"] - 1, position.get("rects") or []),
                                (mark["page"], position.get("nextPageRects")))
            if rects is not None]


def draw_marks(path: Path, marks: list[dict], author: str) -> list[dict]:
    """Draw marks into `path`, a copy refs made. Returns those that could not
    be drawn. The PDF is left as it was if it cannot be saved."""
    left = []
    try:
        with pdf.open(path) as doc:
            pages = doc.page_count
        writer = pdfmarks.Writer(path)
        for mark in marks:
            try:
                drawn = [(page, new) for page, new in _drawn(mark, author) if page < pages]
                if not drawn or drawn[0][0] < 0:
                    raise ValueError("no such page")
            except Exception:                               # noqa: BLE001 (a place that makes no sense)
                left.append(mark)
                continue
            for page, new in drawn:
                writer.add(page, new)
        if len(left) < len(marks):
            writer.save()
    except Exception:                                       # noqa: BLE001 (damaged, or protected)
        return marks
    return left


def _kept(marks: list[dict]) -> list[dict]:
    """Marks as the paper's record keeps them: those with something to read."""
    return [{k: v for k, v in m.items() if k != "position"} for m in marks if m["quote"] or m["comment"]]


# --- What setup shows before you decide ------------------------------------------------------

class Unreadable(Exception):
    """The Zotero library cannot be read; the message says why."""


def _open(zotero_dir: Path) -> Library:
    if not is_library(zotero_dir):
        raise Unreadable(f"there is no zotero.sqlite in {zotero_dir}")
    try:
        with snapshot(zotero_dir) as conn:
            return read_library(conn)
    except (sqlite3.Error, OSError) as error:
        raise Unreadable(f"the Zotero library could not be read ({error}). Quit Zotero and try again") from error


def survey(zotero_dir: Path) -> dict:
    """What there is to bring in (only looks)."""
    found = _open(zotero_dir)
    base = _prefs().get("baseAttachmentPath")
    pdfs = size = 0
    attachments = [a for item in found.items for a in item["attachments"]] + found.loose
    for attachment in attachments:
        path = _on_disk(zotero_dir, attachment, base)
        if path is not None and path.is_file():
            pdfs += 1
            size += path.stat().st_size
    return {"folder": str(zotero_dir), "references": len(found.items), "pdfs": pdfs, "bytes": size,
            "missing": len(attachments) - pdfs,
            "highlights": sum(len(a["marks"]) for a in attachments),
            "notes": sum(len(item["notes"]) for item in found.items),
            "collections": len({c for item in found.items for c in item["collections"]}),
            "other": sum(found.other.values()), "loose_notes": found.loose_notes}


# --- The import -------------------------------------------------------------------------------

def import_library(cfg: Config, conn: sqlite3.Connection, zotero_dir: Path, *, copy_pdfs: bool = True,
                   progress: Callable[[int, int], None] | None = None) -> dict:
    """Bring everything in. The folders have been scanned, and the caller scans
    again afterwards. Each paper is saved as it is done, so an import that is
    cut short loses nothing and can simply be run again."""
    from . import works

    found = _open(zotero_dir)
    base = _prefs().get("baseAttachmentPath")
    known_paths = {r["path"]: r["hash"] for r in conn.execute("SELECT path, hash FROM paths")}
    known_hashes = set(known_paths.values())
    importer = works.Importer(cfg)
    # PDFs copied by an earlier, interrupted run: attachment key -> hash of the copy.
    earlier = {k: h for w in importer.works.values()
               for k, h in ((w["user"].get("zotero") or {}).get("pdfs") or {}).items()}
    state = _load(cfg)
    loose: dict[str, str] = state.get("loose") or {}
    target_dir = cfg.absolute(library.folder(cfg))
    target_dir.mkdir(parents=True, exist_ok=True)
    private = folderimport._private(cfg)
    author = (cfg.annotation_authors or [""])[0]
    count: Counter = Counter()
    made: dict[str, str] = {}               # content in Zotero -> hash of the copy refs made of it

    def bring(attachment: dict, name: str | None, is_wp: bool) -> tuple[str | None, list[dict], bool]:
        """One PDF: (hash of the file in the library, marks still to keep, copied?)."""
        marks = attachment["marks"]
        if attachment["key"] in earlier:
            return earlier[attachment["key"]], [], True
        try:
            digest, source, indexed = locate_attachment(cfg, zotero_dir, attachment, known_paths, known_hashes, base)
        except OSError:
            count["missing"] += 1
            return None, marks, False
        if indexed:
            count["linked"] += 1
            return digest, marks, False
        if source is None:
            count["missing"] += 1
            return None, marks, False
        try:
            if folderimport._inside(str(source.resolve()), private):
                count["missing"] += 1
                return None, marks, False
        except OSError:
            count["missing"] += 1
            return None, marks, False
        if not copy_pdfs:
            count["not_copied"] += 1
            return None, marks, False
        if digest in made:                              # the same PDF under two references
            return made[digest], marks, True
        final = rename.disambiguate_dir(name or unicodedata.normalize("NFC", source.name), target_dir, is_wp)
        temporary = target_dir / f".{final}.{os.getpid()}.{threading.get_ident()}.refs-tmp"
        try:
            shutil.copy2(source, temporary)
            modified = source.stat().st_mtime
            if marks:
                marks = draw_marks(temporary, marks, author)
                os.utime(temporary, (modified, modified))
            made[digest] = _hash(temporary)
            temporary.replace(target_dir / final)
        except OSError:
            count["missing"] += 1
            return None, marks, False
        finally:
            temporary.unlink(missing_ok=True)
        count["copied"] += 1
        return made[digest], marks, True

    total = len(found.items) + len(found.loose)
    for done, item in enumerate(found.items):
        if progress is not None:
            progress(done, total)
        record = to_record(item)
        surnames = [a["family"] for a in record["authors"]]
        is_wp = record["type"] in {"report", "posted-content", "preprint"}
        name = naming.canonical_name(surnames, record["year"], record["title"]) \
            if surnames and naming.slugify(record["title"]) else None
        hashes, kept, copies = [], [], {}
        for attachment in item["attachments"]:
            file_hash, marks, copied = bring(attachment, name, is_wp)
            if file_hash is not None and file_hash not in hashes:
                hashes.append(file_hash)
            if copied:
                copies[attachment["key"]] = file_hash
            kept += _kept(marks)
            count["highlights"] += len(attachment["marks"]) - (len(marks) - len(_kept(marks)))
        work = importer.add(
            record, file_hashes=hashes,
            external={"key": item["key"], "citekey": citation_key(item), "added": item["added"],
                      **({"pdfs": copies} if copies else {})},
            tags=item["tags"], collections=item["collections"], notes=item["notes"], highlights=kept)
        records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work)

    # PDFs without a reference: brought in as files, for refs to identify.
    for done, attachment in enumerate(found.loose, len(found.items)):
        if progress is not None:
            progress(done, total)
        if attachment["key"] in loose:
            continue
        file_hash, marks, copied = bring(attachment, None, False)
        count["highlights"] += len(attachment["marks"]) - len(marks)
        count["marks_left"] += len(marks)               # no paper to keep them with yet
        if copied:
            loose[attachment["key"]] = file_hash
            _store(cfg, {**state, "loose": loose})

    return {"references": len(found.items), "joined": importer.joined, "created": importer.created,
            "loose": len(loose), "loose_notes": found.loose_notes, "other": dict(found.other),
            **{k: count[k] for k in ("linked", "copied", "missing", "not_copied", "highlights", "marks_left")}}


# --- Asked for in setup, done by the first pass ------------------------------------------------

def _state_path(cfg: Config) -> Path:
    # On this Mac only, like the Zotero folder it is about.
    return cfg.index_db.parent / "zotero-import.json"


def _load(cfg: Config) -> dict:
    try:
        return json.loads(_state_path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _store(cfg: Config, state: dict) -> None:
    _state_path(cfg).parent.mkdir(parents=True, exist_ok=True)
    records.write_json(_state_path(cfg), state)


def request(cfg: Config, folder: Path, *, copy_pdfs: bool = True) -> None:
    """Import this library once the folders have been scanned."""
    _store(cfg, {**_load(cfg), "state": "waiting", "folder": str(folder), "copy_pdfs": copy_pdfs, "error": None})


def retry(cfg: Config) -> None:
    """Try an import that failed once more, in the next pass."""
    _store(cfg, {**_load(cfg), "state": "waiting", "error": None})


def cancel(cfg: Config) -> None:
    """Go on without the import that failed."""
    _store(cfg, {**_load(cfg), "state": "cancelled"})


def status(cfg: Config) -> dict | None:
    """Where the import is, for the last page of setup; None if none was asked for."""
    state = _load(cfg)
    if not state.get("state"):
        return None
    return {"state": state["state"], "error": state.get("error"),
            "lines": summary_lines(state["summary"]) if state.get("summary") else []}


def waiting(cfg: Config) -> bool:
    return _load(cfg).get("state") == "waiting"


def run_requested(cfg: Config, conn: sqlite3.Connection,
                  progress: Callable[[int, int], None] | None = None) -> dict | None:
    """Do the import setup asked for, if one waits. Returns its summary, or
    None. A failure is kept to be shown, and is not tried again until you say so."""
    state = _load(cfg)
    if state.get("state") != "waiting":
        return None
    try:
        summary = import_library(cfg, conn, Path(state["folder"]), copy_pdfs=state["copy_pdfs"], progress=progress)
    except Exception as error:                              # noqa: BLE001 (setup goes on without it)
        _store(cfg, {**_load(cfg), "state": "failed",
                     "error": str(error) if isinstance(error, Unreadable) else f"{type(error).__name__}: {error}"})
        return None
    _store(cfg, {**_load(cfg), "state": "done", "summary": summary,
                 "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return summary


def loose_files(cfg: Config) -> set[str]:
    """PDFs that came without a reference. They were not "added" by you, so
    they are read only if you chose to have everything read."""
    return set((_load(cfg).get("loose") or {}).values())


def summary_lines(summary: dict) -> list[str]:
    """What an import did, for the terminal and the last page of setup."""
    def n(key: str, one: str, many: str) -> str:
        return f"{summary[key]:,} {one if summary[key] == 1 else many}"

    lines = [f"{n('references', 'reference', 'references')} from Zotero"
             + (f", {summary['joined']:,} of them joined to papers already here" if summary["joined"] else "") + "."]
    pdfs = [text for key, text in (("copied", "copied into your library folder"),
                                   ("linked", "already in your folders")) if summary[key]
            for text in [f"{summary[key]:,} {text}"]]
    if pdfs:
        lines.append(f"PDFs: {', '.join(pdfs)}.")
    if summary["highlights"]:
        lines.append(f"{n('highlights', 'highlight or comment', 'highlights and comments')} from Zotero's reader.")
    left = [text for key, text in (
        ("missing", n("missing", "PDF whose file is missing or not in a watched folder", "PDFs whose files are missing or not in a watched folder")),
        ("not_copied", n("not_copied", "PDF that is only in Zotero", "PDFs that are only in Zotero")),
        ("loose_notes", n("loose_notes", "note without a reference", "notes without a reference")),
        ("marks_left", n("marks_left", "mark in a PDF without a reference", "marks in PDFs without a reference")),
    ) if summary[key]]
    if other := sum(summary["other"].values()):
        left.append(f"{other:,} {'item' if other == 1 else 'items'} that are not papers or books (web pages, for example)")
    if left:
        lines.append(f"Left in Zotero: {'; '.join(left)}.")
    return lines
