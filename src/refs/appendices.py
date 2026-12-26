"""Appendices: PDFs that belong to a paper without being the paper.

An online appendix (Econometrica's "Supplement to …", the AER's "Online
Appendix", a finance journal's "Internet Appendix") is logged with its paper:
it has no citekey, reading status or BibTeX of its own, and it is never taken
for another version of the paper. A work file keeps the two apart:

  files       the paper itself: every copy and version of it
  appendices  {content hash: {"label", "by" ("refs" or "you"), "added", …}}

refs files an appendix by itself when it recognises one (`detect`) and can
tell which paper it belongs to (`find_parent`); if that paper is not in the
library yet, it is saved without a PDF and the appendix waits with it. `link`
and `unlink` are your own say, which always wins: a file you said is not an
appendix is listed in `user.not_appendices` and is never filed as one again.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone

from . import records
from .config import Config

DEFAULT_LABEL = "Online appendix"

# What journals call them: "Online Appendix", "Supplemental Material",
# "Internet Appendix B", "Technical Appendix", "Supplement".
_KIND = (r"(?:(?:online|web|internet|on-line|electronic|supplementa(?:l|ry)|technical|mathematical|"
         r"additional|data|theory|theoretical|empirical|statistical|unpublished)\s+)")
_LABEL = (rf"(?:{_KIND}*(?:appendix|appendices|supplement)"
          r"|(?:online\s+)?supplementa(?:l|ry)\s+(?:materials?|information))"
          r"(?:\s+(?:[A-Z]|\d{1,2}))?")
_QUOTES = "\"'“”‘’«»"
# "Supplement to “X”", "Online Appendix for: X"
_OF_RE = re.compile(rf"^(?P<label>{_LABEL})\s+(?:to|for|of|accompanying)\b\s*:?\s*(?P<title>.+)$", re.IGNORECASE)
# "Online Appendix: X", "Supplementary Materials — X" (never a bare "Appendix: X")
_COLON_RE = re.compile(rf"^(?P<label>(?={_KIND}|supplement){_LABEL})\s*[:\-–—]\s*(?P<title>.+)$", re.IGNORECASE)
# "X: Online Appendix", "X (Supplemental Material)"
_TAIL_RE = re.compile(rf"^(?P<title>.+?)\s*[:\-–—,(\[]\s*(?P<label>{_LABEL})\s*[)\]]?$", re.IGNORECASE)
_BARE_RE = re.compile(rf"^(?P<label>{_LABEL})$", re.IGNORECASE)
# File names publishers and authors use: "ecta200103-sup-0001-OnlineAppendix.pdf",
# "smith_online_appendix.pdf"; not "paper-with-appendix.pdf", which holds both.
_NAME_RE = re.compile(r"(?:online|web|internet|supp\w*)[-_ ]*(?:appendix|appendices|material)|[-_]sup(?:p)?[-_]?\d+"
                      r"|(?:^|[-_ ])appendi(?:x|ces)(?:[-_ ]?[a-z0-9]{1,2})?$", re.IGNORECASE)
_BOTH_RE = re.compile(r"(?:with|incl\w*|and|main|full)[-_ ]*(?:online|web|supp\w*)?[-_ ]*append", re.IGNORECASE)
_HINT_RE = re.compile(r"append|supp?l", re.IGNORECASE)       # cheap test before the patterns above

# Kinds a reading may have given an appendix before "appendix" was one of them.
_MISTAKEN = {"paper", "chapter", "report", "other"}


def split_title(title: str | None) -> tuple[str | None, str | None]:
    """(the paper's title, the label) from an appendix's printed title. The
    label is None when the title is not an appendix's; the paper's title is
    None when only the label is printed."""
    text = " ".join((title or "").split())
    if not text or not _HINT_RE.search(text):
        return None, None
    bare = text.strip(_QUOTES + " .")
    if m := _BARE_RE.match(bare):
        return None, _tidy(m["label"])
    for pattern in (_OF_RE, _COLON_RE, _TAIL_RE):
        if m := pattern.match(bare):
            paper = m["title"].strip(_QUOTES + " .,")
            return paper or None, _tidy(m["label"])
    return None, None


def _tidy(label: str) -> str:
    """"ONLINE APPENDIX b" -> "Online appendix B"."""
    words = label.split()
    last = words[-1]
    if len(words) > 1 and (len(last) == 1 or last.isdigit()):
        return f"{' '.join(words[:-1]).capitalize()} {last.upper()}"
    return label.capitalize()


def named_like_one(filename: str) -> bool:
    """Does the file name say this is an appendix on its own?"""
    stem = re.sub(r"\.pdf$", "", filename.rsplit("/", 1)[-1], flags=re.IGNORECASE)
    return bool(_NAME_RE.search(stem)) and not _BOTH_RE.search(stem)


def detect(read: dict | None) -> dict | None:
    """What a read record says about being an appendix: {"label", "title" (the
    paper's, None if not printed), "sure" (the pages say so, not only the file
    name)}, or None for anything else."""
    if read is None:
        return None
    reading = read.get("reading") or {}
    kind = reading.get("kind")
    if kind != "appendix" and kind not in _MISTAKEN:
        return None
    paper, label = split_title(reading.get("title"))
    if kind == "appendix":
        # The title page of an appendix often prints the paper's title alone.
        paper = split_title(reading.get("appendix_to"))[0] or reading.get("appendix_to") or paper \
            or (None if label else reading.get("title"))
        return {"label": label or DEFAULT_LABEL, "title": paper, "sure": True}
    if label:
        return {"label": label, "title": paper, "sure": True}
    if kind == "paper" and reading.get("title") and named_like_one(read.get("path") or ""):
        return {"label": DEFAULT_LABEL, "title": reading["title"], "sure": False}
    return None


def paper_read(read: dict, found: dict) -> dict:
    """The read record as if it were the paper's: its title, no page numbers
    (those are the appendix's), no summary. Used to look the paper up and, when
    the library lacks it, to save it without a PDF."""
    reading = {**(read.get("reading") or {}), "kind": "paper", "title": found["title"],
               "volume": None, "issue": None, "pages": None, "description": None}
    return {**read, "reading": reading}


def find_parent(all_works: dict[str, dict], keys: list[str], title: str | None,
                surnames: list[str]) -> str | None:
    """The id of the work an appendix belongs to: one sharing a key (DOI, or
    title and first author), else the closest title by one of its authors."""
    if keys:
        wanted = set(keys)
        for wid, work in all_works.items():
            if wanted.intersection(work.get("keys") or ()):
                return wid
    if not title:
        return None
    from . import resolve
    best, best_score = None, 90.0
    for wid, work in all_works.items():
        meta = work.get("meta") or {}
        if not meta.get("title") or split_title(meta["title"])[1]:
            continue                                   # an appendix saved as a paper is not a parent
        score = resolve.title_similarity(title, meta["title"])
        if score < best_score or (not surnames and score < 96):
            continue
        theirs = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
        if surnames and resolve.surname_overlap(surnames, theirs) < 0.5:
            continue
        best, best_score = wid, score
    return best


def entry(label: str | None, by: str) -> dict:
    return {"label": (label or "").strip() or DEFAULT_LABEL, "by": by,
            "added": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def refused(all_works: dict[str, dict]) -> set[str]:
    """Files you said are not appendices."""
    return {h for w in all_works.values() for h in (w.get("user") or {}).get("not_appendices") or ()}


def suggestion(cfg: Config, work: dict, all_works: dict[str, dict]) -> dict | None:
    """For a work saved as a paper of its own that looks like the appendix of
    another one in the library: that paper, for the page to offer."""
    from . import works
    if not work.get("files") or work.get("appendices"):
        return None
    said_no = set((work.get("user") or {}).get("not_appendices") or ())
    for file_hash in work["files"]:
        read = records.load_read(cfg, file_hash)
        if read is None or file_hash in said_no or not (found := detect(read)) or not found["title"]:
            continue
        as_paper = paper_read(read, found)
        others = {wid: w for wid, w in all_works.items() if wid != work["id"]}
        surnames = [a["family"] for a in as_paper["reading"].get("authors") or [] if a.get("family")]
        parent = find_parent(others, works.work_keys(as_paper), found["title"], surnames)
        if parent:
            other = all_works[parent]
            return {"id": parent, "citekey": other["citekey"], "title": other["meta"].get("title"),
                    "label": found["label"]}
    return None


# --- What the index knows --------------------------------------------------------------

def of_work(conn: sqlite3.Connection, work_id: str) -> list[dict]:
    """A work's appendices on disk: path, hash, label, pages and marks."""
    return [dict(r) for r in conn.execute(
        "SELECT p.path, f.hash, f.appendix AS label, f.pages, f.marks, f.marked_pages "
        "FROM paths p JOIN files f ON f.hash = p.hash "
        "WHERE f.work_id = ? AND f.appendix IS NOT NULL ORDER BY f.appendix, p.path", (work_id,))]


def is_one(conn: sqlite3.Connection, file_hash: str | None) -> bool:
    """Is this file indexed as an appendix of some paper?"""
    return conn.execute("SELECT 1 FROM files WHERE hash=? AND appendix IS NOT NULL",
                        (file_hash,)).fetchone() is not None


# --- Your say -----------------------------------------------------------------------------

class Refused(Exception):
    """A link refs will not make; the message says why."""


def _versions(conn: sqlite3.Connection, file_hash: str) -> list[str]:
    """This content and the versions it replaced (annotating a PDF changes its hash)."""
    from . import index
    return index._ancestors(file_hash, dict(conn.execute("SELECT hash, supersedes FROM files").fetchall()))


def _save(cfg: Config, work: dict) -> None:
    from . import works
    records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work)


def link(cfg: Config, conn: sqlite3.Connection, work_id: str, file_hash: str, *,
         label: str | None = None) -> dict:
    """Make a file an appendix of `work_id`. The caller holds the ingest lock
    and scans afterwards. If the file was a paper of its own, that work goes:
    its collections and tags join the paper, its citekey becomes an alias, and
    its record is archived so `unlink` can bring it back. Returns {"work",
    "absorbed" (that work's citekey or None)}."""
    from . import collection, works

    all_works = works.load_all(cfg)
    target = all_works.get(work_id)
    if target is None:
        raise Refused("that paper is no longer in the library")
    chain = _versions(conn, file_hash)
    source = next((w for w in all_works.values()
                   if any(h in w["files"] or h in (w.get("appendices") or {}) for h in chain)), None)
    existing = next(((w.get("appendices") or {}).get(h) for w in all_works.values() for h in chain
                     if h in (w.get("appendices") or {})), None)
    if label is None:
        found = detect(next((r for h in chain if (r := records.load_read(cfg, h))), None))
        label = (existing or found or {}).get("label")
    new = {**(existing or {}), **entry(label, "you")}

    absorbed = None
    moved = [h for h in chain if source and h in source["files"]] or [file_hash]
    if source is not None:
        source["files"] = [h for h in source["files"] if h not in chain]
        for h in chain:
            if (source.get("appendices") or {}).pop(h, None) is not None and h not in moved:
                moved.append(h)
        if source is not target:
            if not source["files"] and not existing:
                if source.get("appendices"):
                    raise Refused(f"@{source['citekey']} has appendices of its own; take those off first")
                # A paper of its own until now: fold its record into the paper's.
                absorbed = source["citekey"]
                new["was"] = {"id": source["id"], "citekey": absorbed}
                target["aliases"] = list(dict.fromkeys([*target.get("aliases", []), absorbed]))
                mine, theirs = target.setdefault("user", {}), source.get("user") or {}
                if cols := collection.cleaned([*collection.explicit(target), *collection.explicit(source)]):
                    mine["collections"] = cols
                mine["tags"] = list(dict.fromkeys([*(mine.get("tags") or []), *(theirs.get("tags") or [])]))
            else:
                _save(cfg, source)
    said_no = [h for h in target.get("user", {}).get("not_appendices") or [] if h not in chain]
    target["user"].pop("not_appendices", None)
    if said_no:
        target["user"]["not_appendices"] = said_no
    held = target.setdefault("appendices", {})
    for h in moved:
        held[h] = dict(new)
    _save(cfg, target)
    if absorbed and source is not None:                # archived last: never lost if a write fails
        archive = _archive(cfg, source["id"])
        archive.parent.mkdir(parents=True, exist_ok=True)
        (works.works_dir(cfg) / f"{source['id']}.json").replace(archive)
    return {"work": target, "absorbed": absorbed}


def link_work(cfg: Config, conn: sqlite3.Connection, work_id: str, other_id: str, *,
              label: str | None = None) -> dict:
    """Make a paper that is really an appendix (`other_id`) one of `work_id`:
    every PDF it has goes over, as `link` does."""
    from . import collection, works

    if work_id == other_id:
        raise Refused("a paper cannot be its own appendix")
    all_works = works.load_all(cfg)
    target = all_works.get(work_id)
    if target is None:
        raise Refused("that paper is no longer in the library")
    other = all_works.get(other_id)
    if other is None or not other.get("files"):
        raise Refused("that paper is no longer in the library" if other is None else "that one has no PDF to attach")
    if other.get("appendices"):
        raise Refused(f"@{other['citekey']} has appendices of its own; take those off first")

    all_chains: list[str] = []
    for file_hash in other["files"]:
        for h in _versions(conn, file_hash):
            if h not in all_chains:
                all_chains.append(h)
    if label is None:
        found = detect(next((r for h in all_chains if (r := records.load_read(cfg, h))), None))
        label = (found or {}).get("label")
    absorbed = other["citekey"]
    new = {**entry(label, "you"), "was": {"id": other["id"], "citekey": absorbed}}

    target["aliases"] = list(dict.fromkeys([*target.get("aliases", []), absorbed]))
    mine, theirs = target.setdefault("user", {}), other.get("user") or {}
    if cols := collection.cleaned([*collection.explicit(target), *collection.explicit(other)]):
        mine["collections"] = cols
    mine["tags"] = list(dict.fromkeys([*(mine.get("tags") or []), *(theirs.get("tags") or [])]))
    said_no = [h for h in mine.get("not_appendices") or [] if h not in all_chains]
    mine.pop("not_appendices", None)
    if said_no:
        mine["not_appendices"] = said_no
    held = target.setdefault("appendices", {})
    for file_hash in other["files"]:
        held[file_hash] = dict(new)
    _save(cfg, target)
    archive = _archive(cfg, other["id"])
    archive.parent.mkdir(parents=True, exist_ok=True)
    (works.works_dir(cfg) / f"{other['id']}.json").replace(archive)
    return {"work": target, "absorbed": absorbed}


def _archive(cfg: Config, work_id: str):
    return cfg.absolute(cfg.state_dir) / "trash" / f"appendix-{work_id}.json"


def unlink(cfg: Config, conn: sqlite3.Connection, work_id: str, file_hash: str) -> dict:
    """Say a file is not an appendix of `work_id`. The caller holds the ingest
    lock and scans afterwards. The paper it was before comes back if there was
    one; otherwise the file is filed as any PDF is, by what it prints. Returns
    {"work", "restored" (citekey or None)}."""
    from . import works

    work = works.load_one(cfg, work_id)
    if work is None:
        raise Refused("that paper is no longer in the library")
    held = work.get("appendices") or {}
    chain = [h for h in _versions(conn, file_hash) if h in held]
    if not chain:
        raise Refused("that file is not one of this paper's appendices")
    was = held[chain[0]].get("was")
    removed = list(chain)
    for h in chain:
        held.pop(h)
    restored = None
    archive = _archive(cfg, was["id"]) if was else None
    if was and archive is not None and archive.exists():
        target = works.works_dir(cfg) / f"{was['id']}.json"
        if not target.exists():
            archived = records.read_json(archive)
            if archived is not None:
                # Any other files from the same absorbed work go back with it.
                for h in [k for k, v in held.items() if (v.get("was") or {}).get("id") == was["id"]]:
                    held.pop(h)
                    if h not in removed:
                        removed.append(h)
                existing_works = works.load_all_readonly(cfg)
                taken = {k for w in existing_works.values() if w.get("citekey")
                         for k in (w["citekey"], w["citekey"].lower())}
                ck = archived.get("citekey") or ""
                if ck and ck.lower() in taken:
                    meta = archived.get("meta") or {}
                    surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
                    archived["citekey"] = works.make_citekey(surnames, meta.get("year"), meta.get("title") or "", taken)
                    records.write_json(target, archived, new=True)
                    archive.unlink(missing_ok=True)
                else:
                    archive.replace(target)
                restored = archived.get("citekey") or was["citekey"]
                work["aliases"] = [a for a in work.get("aliases", []) if a != was["citekey"]]
    if not held:
        work.pop("appendices", None)
    user = work.setdefault("user", {})
    user["not_appendices"] = list(dict.fromkeys([*(user.get("not_appendices") or []), *removed]))
    _save(cfg, work)
    return {"work": work, "restored": restored}


def relabel(cfg: Config, conn: sqlite3.Connection, work_id: str, file_hash: str, label: str) -> dict:
    """Give an appendix another label ("Data appendix")."""
    from . import works

    work = works.load_one(cfg, work_id)
    held = (work or {}).get("appendices") or {}
    chain = [h for h in _versions(conn, file_hash) if h in held]
    label = " ".join(label.split())[:60]
    if work is None or not chain or not label:
        raise Refused("that file is not one of this paper's appendices" if label else "a label needs some text")
    for h in chain:
        held[h]["label"] = label
    _save(cfg, work)
    conn.execute(f"UPDATE files SET appendix=? WHERE work_id=? AND hash IN ({','.join('?' * (len(chain) + 1))})",
                 (label, work_id, file_hash, *chain))
    conn.commit()
    return work
