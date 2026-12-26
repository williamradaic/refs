"""Works: one library item per paper, however many PDFs of it exist.

A *file* is one PDF content. A *work* is the paper itself. Two downloads of the
same article, or its working paper and its published version, are several files
of one work. Works are stored as small JSON files in the library (<state>/works/),
one per work.

What persists in a work file and is never regenerated:
  id, citekey, created, user (your read status, tags, notes)
What is rebuilt from the read records on every sync:
  meta, description, tags, files, keys
`files` are the paper itself (copies and versions of it); its online appendices
are listed apart, in `appendices` (appendices.py).
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import appendices, naming, records, venues
from .config import Config

_CITEKEY_SKIP = naming.STOPWORDS | {"is", "are", "do", "does", "how", "why", "what", "when", "some"}
_STATUS_RANK = {"verified": 0, "extracted": 1, "needs-review": 2}

_PAGE_RANGE_RE = re.compile(r"\w*\d+-\w*\d+")
_WS_RE = re.compile(r"\s+")

# Per-file stat-validated cache of parsed work dicts for read-only callers:
# works_dir -> {filename: ((ino, size, mtime_ns), work_dict)}
_readonly_cache: dict[str, dict[str, tuple[tuple[int, int, int], dict]]] = {}
_readonly_lock = threading.Lock()


def works_dir(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / "works"


def _own(work: dict | None, name: str) -> bool:
    """Is what the file `name` holds a work, and not a sync service's second
    copy of one? Parts a damaged or hand-edited file lacks are filled in, so
    that one such file never stops the rest of the library."""
    if not work or not isinstance(work.get("id"), str) or records.is_copy(name, work["id"]):
        return False
    whole(work)
    return True


def whole(work: dict) -> dict:
    """A work with the parts every work has, whatever its file left out."""
    for part, empty in (("user", {"read_status": "unread", "tags": [], "notes": ""}), ("files", []), ("keys", [])):
        if not isinstance(work.get(part), type(empty)):
            work[part] = copy.deepcopy(empty)
    if not work.get("citekey"):
        work["citekey"] = work["id"]
    return work


def waiting(cfg: Config) -> bool:
    """Are there work files whose contents cannot be read now (still arriving,
    or in the cloud only)? Then a PDF without a work may have one."""
    try:
        with os.scandir(works_dir(cfg)) as entries:
            names = [e.name for e in entries]
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if any(n.startswith(".") and n.endswith(".json.icloud") for n in names):
        return True
    return any(records.read_json(works_dir(cfg) / n) is None
               and records.state(works_dir(cfg) / n) in {"arriving", "unreadable"}
               for n in names if n.endswith(".json") and not n.startswith("."))


def new_id(cfg: Config, seed: str, taken) -> str:
    """An id for a new work, from what it is made of (a PDF's hash, a DOI): two
    Macs that file the same paper before they hear of each other make one
    record, not two. A random one if that id has been used."""
    wid = "w" + hashlib.sha256(seed.encode()).hexdigest()[:10]
    trash = cfg.absolute(cfg.state_dir) / "trash"
    used = wid in taken or any((trash / f"{before}{wid}.json").exists() for before in ("", "merged-", "appendix-"))
    return "w" + secrets.token_hex(5) if used else wid


def load_one(cfg: Config, work_id: str) -> dict | None:
    """Load a single work by id without scanning the whole works folder."""
    if not work_id or "/" in work_id or "\\" in work_id or ".." in work_id or work_id.startswith("."):
        return None
    work = records.read_json(works_dir(cfg) / f"{work_id}.json")
    if work is not None:
        work.setdefault("id", work_id)
        whole(work)
    return work


def load_all(cfg: Config) -> dict[str, dict]:
    """Every work, keyed by id (fresh mutable dicts, stat-cached against disk)."""
    folder = works_dir(cfg)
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
                work = records.read_json(Path(entry.path), _stat=st)
                if _own(work, entry.name):
                    out[work["id"]] = work
    except FileNotFoundError:
        pass
    return out


def load_all_readonly(cfg: Config) -> dict[str, dict]:
    """Every work, keyed by id, for callers that only read the dicts.

    Stat-validates every file in works/ via a single os.scandir and reuses the
    already-parsed dicts for unchanged files (zero disk reads and zero JSON
    re-parsing when nothing changed). Callers MUST NOT mutate returned dicts.
    """
    # Respect tests that monkeypatch works.load_all.
    if load_all is not _ORIGINAL_LOAD_ALL:
        return load_all(cfg)
    folder = works_dir(cfg)
    if not folder.is_dir():
        return {}
    dir_key = str(folder)
    with _readonly_lock:
        prev = _readonly_cache.get(dir_key, {})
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
                    work = cached[1]
                else:
                    work = records.read_json(Path(entry.path), _stat=st)
                    if not _own(work, entry.name):
                        continue
                fresh[entry.name] = (sig, work)
                out[work["id"]] = work
    except FileNotFoundError:
        pass
    with _readonly_lock:
        _readonly_cache[dir_key] = fresh
    return out


_ORIGINAL_LOAD_ALL = load_all


# --- Deciding which files are the same work -------------------------------------------

def work_keys(read: dict) -> list[str]:
    """Keys that identify the work a file belongs to. Sharing any key = same work.

    A DOI is the strongest key. The title key (title plus first author's surname)
    is what joins a working paper to its published version, and two scans of an
    article that has no DOI.
    """
    meta = records.final_metadata(read)
    keys = []
    if meta["doi"]:
        keys.append(f"doi:{meta['doi']}")
    working_paper = (read.get("working_paper") or {}).get("record") or {}
    if working_paper.get("doi"):
        keys.append(f"doi:{working_paper['doi']}")
    if meta["title"]:
        first_author = naming.slugify(meta["surnames"][0]) if meta["surnames"] else ""
        keys.append(f"title:{naming.slugify(meta['title'])[:80]}|{first_author}")
    return keys


def taken_keys(all_works: dict[str, dict]) -> set[str]:
    """The citekeys in use, also in lowercase: notes are named by citekey, and
    on a Mac BLP95.md and blp95.md are one file."""
    keys = {w["citekey"] for w in all_works.values() if w.get("citekey")}
    return keys | {k.lower() for k in keys}


# A key LaTeX can cite: no spaces, and none of the characters TeX reads as something else.
_CITABLE_RE = re.compile(r"[^\s{}\\\"#%~,'()=$&]+")


def usable_citekey(key: str | None, taken: set[str]) -> bool:
    """Can a new paper be called this? (Its key in the .bib file it came from.)"""
    return bool(key and _CITABLE_RE.fullmatch(key)) and key not in taken and key.lower() not in taken


def _citekey_suffix(n: int) -> str:
    """Collision suffix for n >= 1: 'b'..'z', then 'aa', 'ab', ..., 'az', 'ba', ..."""
    if n <= 25:
        return chr(ord("a") + n)
    m = n
    chars: list[str] = []
    while True:
        m, rem = divmod(m, 26)
        chars.append(chr(ord("a") + rem))
        if m == 0:
            break
        m -= 1
    return "".join(reversed(chars))


def make_citekey(surnames: list[str], year: int | None, title: str, taken: set[str]) -> str:
    """`berry1995automobile`: first surname, year, first meaningful title word.

    If that key is already used by another work, a letter suffix is appended
    (b, c, ..., z, aa, ab, ...).
    """
    surname = naming.slugify(surnames[0]).replace("-", "") if surnames else "anon"
    words = [w for w in naming.slugify(title or "").split("-") if w and w not in _CITEKEY_SKIP]
    base = f"{surname}{year or 'nd'}{words[0] if words else ''}"
    key, n = base, 1
    while key in taken or key.lower() in taken:
        key, n = f"{base}{_citekey_suffix(n)}", n + 1
    return key


# --- Building a work's metadata from its files' read records ---------------------------

def _meta_from(read: dict) -> dict:
    """Full bibliographic metadata of one read record, with provenance."""
    reading = read.get("reading") or {}
    registry = read.get("registry")
    if registry:
        record = registry["record"]
        meta = {k: record.get(k) for k in
                ("title", "authors", "venue", "type", "doi", "volume", "issue", "pages", "publisher")}
        meta["year"] = registry.get("year_printed") or record.get("year")
        meta["source"] = record.get("source")
        # Registries are sometimes incomplete (a first page with no end, no
        # volume). Where the PDF is the published version and prints the missing
        # detail, take it from the PDF, and say so in `from_pdf`.
        meta["from_pdf"] = []
        if not reading.get("is_working_paper"):
            for key in ("volume", "issue"):
                if not meta.get(key) and reading.get(key):
                    meta[key] = str(reading[key])
                    meta["from_pdf"].append(key)
            printed = (reading.get("pages") or "").replace("–", "-").replace(" ", "")
            registered = (meta.get("pages") or "").strip()
            is_range = _PAGE_RANGE_RE.fullmatch(printed) is not None
            # Only complete a range that starts on the page the registry gives.
            if is_range and "-" not in registered and (not registered or printed.startswith(registered + "-")):
                meta["pages"] = printed
                meta["from_pdf"].append("pages")
    else:
        meta = {
            "title": reading.get("title"), "authors": reading.get("authors") or [],
            "year": reading.get("year"), "venue": reading.get("venue"),
            "type": None, "doi": None, "volume": reading.get("volume"),
            "issue": reading.get("issue"), "pages": reading.get("pages"),
            "publisher": None, "source": "pdf",
        }
    meta["kind"] = reading.get("kind")
    meta["status"] = read["status"]
    meta["is_working_paper"] = bool(reading.get("is_working_paper")) and not registry
    # A repository (RePEc, SSRN, a university archive) is where a file is hosted,
    # not where the work was published: drop it and treat the record as a
    # working paper.
    if venues.is_repository(meta["venue"]):
        meta["is_working_paper"] = meta["kind"] == "paper"
        if meta["type"] in {"journal-article", "article"}:
            meta["type"] = "posted-content"
    meta["venue"] = venues.clean(meta["venue"])
    return meta


EDITABLE = ("title", "authors", "year", "venue", "kind", "type", "doi", "volume", "issue",
            "pages", "publisher")


def override_keys(work: dict) -> list[str]:
    """Keys derived from user corrections (DOI, or overridden title/authors).

    Added to `work["keys"]` so a PDF arriving later with the corrected DOI or
    title attaches to this work instead of creating a second one.
    """
    overrides = (work.get("user") or {}).get("overrides") or {}
    if not overrides:
        return []
    meta = work.get("meta") or {}
    keys: list[str] = []
    if doi := (overrides.get("doi") or "").strip().lower():
        keys.append(f"doi:{doi}")
    if "title" in overrides or "authors" in overrides:
        title = overrides.get("title") or meta.get("title") or ""
        authors = overrides.get("authors") or meta.get("authors") or []
        surnames = [a["family"] for a in authors if a.get("family")]
        if title:
            first = naming.slugify(surnames[0]) if surnames else ""
            keys.append(f"title:{naming.slugify(title)[:80]}|{first}")
    return keys


def sync_keys(work: dict) -> None:
    """Ensure override-derived keys are present on `work["keys"]`."""
    have = work.setdefault("keys", [])
    for key in override_keys(work):
        if key not in have:
            have.append(key)


def apply_user_edits(work: dict) -> None:
    """Lay your own corrections over the pipeline's metadata.

    Fields you edited (work["user"]["overrides"]) always win and are never
    overwritten by re-processing. Editing or confirming a work marks it
    "confirmed", which takes it out of the review queue.
    """
    user = work["user"]
    overrides = {k: v for k, v in (user.get("overrides") or {}).items() if k in EDITABLE}
    if overrides:
        # Giving a paper a venue by hand means it is published there.
        if overrides.get("venue") and "type" not in overrides and work["meta"].get("kind") == "paper":
            overrides["type"] = "journal-article"
        work["meta"].update(overrides)
        work["meta"]["source"] = user.get("override_source") or "you"
    if overrides or user.get("confirmed"):
        work["meta"]["status"] = "confirmed"
        work["meta"]["is_working_paper"] = work["meta"].get("type") in {None, "report", "posted-content"} \
            and work["meta"].get("kind") == "paper" and not venues.abbreviation(work["meta"].get("venue"))
    sync_keys(work)


def _filed(works: dict[str, dict]) -> dict[str, str]:
    """File hash -> work id, for every file and appendix the works list."""
    return {h: wid for wid, w in works.items() for h in [*w["files"], *(w.get("appendices") or ())]}


def _join_twins(cfg: Config, works: dict[str, dict]) -> None:
    """One PDF is in one work. Two works that list the same PDF were made by
    two Macs before each heard of the other: they become the older one, with
    everything you did to either."""
    holder: dict[str, str] = {}
    for wid in sorted(works, key=lambda w: (works[w].get("created") or "", w)):
        for file_hash in works[wid]["files"]:
            keep = holder.setdefault(file_hash, wid)
            if keep == wid or wid not in works:
                continue
            try:
                works[keep] = merge(cfg, keep, wid, twins=True)["work"]
            except ValueError:                        # one of them is gone already
                continue
            del works[wid]
            break
        else:
            continue
        for file_hash, held in list(holder.items()):  # what it brought along
            if held == wid:
                holder[file_hash] = keep


def _sync_core(cfg: Config, all_reads: dict[str, dict]) -> tuple[dict[str, str], dict[str, dict]]:
    """Core sync logic returning (file_to_work, all_works_readonly_or_updated).

    Reads and cached works are treated as read-only via copy-on-write: only
    works that actually change are copied, mutated, and written back to disk.
    """
    works = dict(load_all_readonly(cfg))
    # Until December 2026 imported entries that no registry had confirmed were
    # called verified: say what they are.
    for wid, work in list(works.items()):
        meta = work.get("meta") or {}
        if meta.get("source") == "import" and meta.get("status") == "verified":
            works[wid] = copy.deepcopy(work)
            works[wid]["meta"]["status"] = "imported"
            records.write_json(works_dir(cfg) / f"{wid}.json", works[wid])
    if not all_reads:
        return _filed(works), works
    _join_twins(cfg, works)
    # A work file still arriving may be the one a PDF belongs to: no new work is
    # made for a PDF without one until every work can be read.
    hold = None
    made: set[str] = set()

    def on_hold() -> bool:
        nonlocal hold
        if hold is None:
            hold = waiting(cfg)
        return hold

    # Appendices are set apart first: they never count as a copy or version of
    # a paper (appendices.py). A file you said is not one is read as a paper.
    not_appendices = appendices.refused(works)
    held = {h for w in works.values() for h in w.get("appendices") or ()}
    reads: dict[str, dict] = {}
    extras: dict[str, dict] = {}                    # hash -> what appendices.detect found
    for h, read in all_reads.items():
        kind = (read.get("reading") or {}).get("kind")
        if h in held:
            continue
        if h in not_appendices:
            if kind == "appendix":
                read = {**read, "reading": {**read["reading"], "kind": "paper"}}
                kind = "paper"
        elif found := appendices.detect(read):
            extras[h] = found
        if kind in records.LIBRARY_KINDS:
            reads[h] = read
    copied: set[str] = set()

    def _mut(wid: str) -> dict:
        if wid not in copied:
            works[wid] = copy.deepcopy(works[wid])
            copied.add(wid)
        return works[wid]

    by_file = _filed(works)
    by_key = {k: wid for wid, w in works.items() for k in [*w["keys"], *override_keys(w)]}
    taken = taken_keys(works)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    dirty: set[str] = set()

    # An appendix already filed as a version of a paper that has files of its
    # own moves out of them. One that is a work by itself stays (it may carry
    # your notes): the page offers to attach it (appendices.suggestion).
    for h, found in extras.items():
        wid = by_file.get(h)
        if wid is None:
            reads.pop(h, None)                      # filed below, once the papers are
        elif found["sure"] and any(f in reads and f not in extras for f in works[wid]["files"]):
            work = _mut(wid)
            work["files"].remove(h)
            work.setdefault("appendices", {})[h] = appendices.entry(found["label"], "refs")
            reads.pop(h, None)
            dirty.add(wid)

    # 1. Attach every library file to a work: the one it is already in, else one
    #    that shares a key, else a new one. Verified files go first, so a new
    #    work is created from its best record.
    order = sorted(reads, key=lambda h: (_STATUS_RANK.get(reads[h]["status"], 9), h))
    for file_hash in order:
        keys = work_keys(reads[file_hash])
        wid = by_file.get(file_hash) or next((by_key[k] for k in keys if k in by_key), None)
        if wid is None:
            if on_hold():
                continue
            meta = records.final_metadata(reads[file_hash])
            wid = new_id(cfg, file_hash, works)
            made.add(wid)
            works[wid] = {
                "id": wid,
                "citekey": make_citekey(meta["surnames"], meta["year"], meta["title"] or "", taken),
                "created": now, "keys": [], "files": [],
                "user": {"read_status": "unread", "tags": [], "notes": ""},
            }
            copied.add(wid)
            taken |= {works[wid]["citekey"], works[wid]["citekey"].lower()}
            dirty.add(wid)
        work = works[wid]
        if file_hash not in work["files"]:
            work = _mut(wid)
            work["files"].append(file_hash)
            dirty.add(wid)
        for key in keys:
            if key not in work["keys"]:
                work = _mut(wid)
                work["keys"].append(key)
                dirty.add(wid)
            by_key.setdefault(key, wid)
        by_file[file_hash] = wid

    # 1b. File each new appendix with its paper; a paper the library lacks is
    #     saved without a PDF, so the appendix has somewhere to be.
    for file_hash in sorted(h for h in extras if h not in by_file):
        found = extras[file_hash]
        if not found["title"]:
            continue                                # says "Online Appendix" and no more: yours to link
        as_paper = appendices.paper_read(all_reads[file_hash], found)
        meta = records.final_metadata(as_paper)
        keys = work_keys(as_paper)
        printed = [a["family"] for a in as_paper["reading"].get("authors") or [] if a.get("family")]
        wid = next((by_key[k] for k in keys if k in by_key), None) \
            or appendices.find_parent(works, [], found["title"], printed)
        if wid is None:
            printed_kind = all_reads[file_hash]["reading"]["kind"]
            if not meta["surnames"] or not (as_paper.get("registry")
                                            or printed_kind in {*records.LIBRARY_KINDS, "appendix"}):
                continue
            if on_hold():
                continue
            wid = new_id(cfg, file_hash, works)
            made.add(wid)
            full = _meta_from(as_paper)
            works[wid] = {
                "id": wid,
                "citekey": make_citekey(meta["surnames"], meta["year"], meta["title"] or "", taken),
                "created": now, "keys": keys, "files": [],
                "meta": full, "description": None, "tags": [],
                "user": {"read_status": "unread", "tags": [], "notes": ""},
            }
            copied.add(wid)
            taken |= {works[wid]["citekey"], works[wid]["citekey"].lower()}
            for key in keys:
                by_key.setdefault(key, wid)
        work = _mut(wid)
        work.setdefault("appendices", {})[file_hash] = appendices.entry(found["label"], "refs")
        by_file[file_hash] = wid
        dirty.add(wid)

    # 2. Rebuild each work's metadata from its best file: verified beats extracted,
    #    and among equals the published version beats the working paper.
    for wid, work in list(works.items()):
        candidates = [reads[h] for h in work["files"] if h in reads]
        if not candidates:
            continue                      # its files are gone from the reads; keep as is
        if len(candidates) == 1:
            best = candidates[0]
            best_meta = _meta_from(best)
        else:
            scored = [(_STATUS_RANK.get(r["status"], 9), (m := _meta_from(r))["is_working_paper"], r, m)
                      for r in candidates]
            _, _, best, best_meta = min(scored, key=lambda item: (item[0], item[1]))
        # Evaluate user edits on a lightweight scratch dict so unchanged works
        # are never deep-copied or mutated in the read-only cache.
        probe = {
            "meta": best_meta,
            "user": work["user"],
            "keys": list(work.get("keys") or []),
            "aliases": list(work.get("aliases") or []),
        }
        apply_user_edits(probe)
        reading = best.get("reading") or {}
        new_desc = reading.get("description")
        hidden = {t.lower() for t in (work["user"].get("hidden_tags") or [])}
        raw_tags = [*reading.get("fields", []), *reading.get("methods", []),
                    *reading.get("topics", [])]
        new_tags = [t for t in raw_tags if t.lower() not in hidden]
        if (probe["meta"] != work.get("meta")
                or probe["keys"] != (work.get("keys") or [])
                or probe["aliases"] != (work.get("aliases") or [])
                or new_desc != work.get("description")
                or new_tags != work.get("tags")):
            mw = _mut(wid)
            mw["meta"] = probe["meta"]
            mw["keys"] = probe["keys"]
            if probe["aliases"] or "aliases" in mw:
                mw["aliases"] = probe["aliases"]
            mw["description"] = new_desc
            mw["tags"] = new_tags
            dirty.add(wid)

    # 3. Keys that project .bib files use for these works (bibkeys.py).
    from . import bibkeys
    learned, _ = bibkeys.compute(cfg, works)
    for wid, work in list(works.items()):
        new_bk = learned.get(wid)
        old_bk = work.get("bib_keys")
        if new_bk:
            if old_bk != new_bk:
                _mut(wid)["bib_keys"] = new_bk
                dirty.add(wid)
        elif old_bk is not None:
            _mut(wid).pop("bib_keys", None)
            dirty.add(wid)

    # 4. Write only the files that changed (keeps a syncing app quiet).
    wdir = works_dir(cfg)
    for wid in dirty:
        # A new work can be made again: many at once do not wait for the disk.
        records.write_json(wdir / f"{wid}.json", works[wid], new=wid in made, durable=wid not in made)
    return by_file, works


def sync(cfg: Config) -> dict[str, str]:
    """Bring the work files in line with the read records.

    Returns a map from file hash to work id. Safe to run any number of times:
    a file stays in the work it is already in, ids and citekeys never change.
    """
    all_reads = records.load_all_reads_readonly(cfg)
    by_file, _ = _sync_core(cfg, all_reads)
    return by_file


_ORIGINAL_SYNC = sync


def sync_with_state(cfg: Config) -> tuple[dict[str, str], dict[str, dict], dict[str, dict]]:
    """Run sync and return (file_to_work, all_works, all_reads) without reloading disk JSONs."""
    all_reads = records.load_all_reads_readonly(cfg)
    if sync is not _ORIGINAL_SYNC or load_all is not _ORIGINAL_LOAD_ALL:
        return sync(cfg), load_all(cfg), all_reads
    by_file, all_works = _sync_core(cfg, all_reads)
    return by_file, all_works, all_reads


# The registries whose word makes a record "verified". Anything else that comes
# without a PDF (an entry of your .bib file, a line of a reading list) is
# "imported": nobody has checked it.
REGISTRIES = frozenset({"crossref", "openalex", "arxiv"})


def record_keys(record: dict) -> list[str]:
    """The keys (see `work_keys`) of a paper known only by its record."""
    surnames = [a["family"] for a in record.get("authors") or [] if a.get("family")]
    keys = []
    if record.get("doi"):
        keys.append(f"doi:{record['doi']}")
    if record.get("title"):
        first = naming.slugify(surnames[0]) if surnames else ""
        keys.append(f"title:{naming.slugify(record['title'])[:80]}|{first}")
    return keys


def new_stub(record: dict, source_url: str | None, citekey: str, wid: str | None = None) -> dict:
    """A work without a PDF, from a registry's record or an imported entry (not saved here)."""
    record_type = record.get("type")
    return {
        "id": wid or "w" + secrets.token_hex(5),
        "citekey": citekey,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "keys": record_keys(record), "files": [],
        "meta": {**{k: record.get(k) for k in ("title", "authors", "year", "venue", "type", "doi",
                                                "volume", "issue", "pages", "publisher", "source")},
                 "kind": "book" if record_type in {"book", "monograph", "edited-book", "reference-book"}
                         else "chapter" if record_type in {"book-chapter", "reference-entry"} else "paper",
                 "status": "verified" if record.get("source") in REGISTRIES else "imported",
                 "is_working_paper": record_type in {"report", "posted-content", "preprint"}},
        "description": record.get("abstract"), "tags": [],
        "user": {"read_status": "unread", "tags": [], "notes": "", "source_url": source_url},
    }


def create_stub(cfg: Config, record: dict, source_url: str | None) -> dict:
    """Save a work that has no PDF yet (quick add of a paywalled paper).

    Its keys are stored, so when the PDF later lands in the library folder and is
    processed, sync() attaches it here instead of creating a second work.
    """
    surnames = [a["family"] for a in record.get("authors") or [] if a.get("family")]
    keys = record_keys(record)
    existing = load_all(cfg)
    for work in existing.values():                 # already in the library?
        if set(keys) & set(work["keys"]):
            return work
    work = new_stub(record, source_url, make_citekey(
        surnames, record.get("year"), record.get("title") or "", taken_keys(existing)),
        new_id(cfg, keys[0], existing) if keys else None)
    records.write_json(works_dir(cfg) / f"{work['id']}.json", work, new=True)
    return work


class Importer:
    """Adds references from another program (Zotero) to the works, idempotently.

    A reference joins an existing work when one of its PDFs already belongs to
    that work, or when DOI or title-and-author match; otherwise a new work is
    created with the imported metadata (status "imported").
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.works = load_all(cfg)
        self.by_file = {h: wid for wid, w in self.works.items() for h in w["files"]}
        self.by_key = {k: wid for wid, w in self.works.items() for k in w["keys"]}
        self.taken = taken_keys(self.works)
        self.created = self.joined = 0
        self.made: set[str] = set()
        self.dirty: set[str] = set()

    def add(self, record: dict, *, file_hashes: list[str], external: dict,
            tags: list[str], collections: list[str], notes: list[str],
            highlights: list[dict] = ()) -> dict:
        surnames = [a["family"] for a in record.get("authors") or [] if a.get("family")]
        keys = record_keys(record)

        wid = next((self.by_file[h] for h in file_hashes if h in self.by_file), None) \
            or next((self.by_key[k] for k in keys if k in self.by_key), None)
        if wid is None:
            seed = next(iter([*file_hashes, *keys]), None)
            wid = new_id(self.cfg, seed, self.works) if seed else "w" + secrets.token_hex(5)
            self.made.add(wid)
            self.works[wid] = {
                "id": wid,
                # The key you already cite it by, when it can be one.
                "citekey": external["citekey"] if usable_citekey(external.get("citekey"), self.taken)
                else make_citekey(surnames, record.get("year"), record.get("title") or "", self.taken),
                "created": external.get("added") or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "keys": [], "files": [],
                "meta": {**{k: record.get(k) for k in EDITABLE}, "source": record.get("source"),
                         "status": "imported",
                         "is_working_paper": record.get("type") in {"report", "posted-content", "preprint"}},
                "description": record.get("abstract"), "tags": [],
                "user": {"read_status": "unread", "tags": [], "notes": ""},
            }
            self.works[wid]["meta"]["venue"] = venues.clean(record.get("venue"))
            self.taken |= {self.works[wid]["citekey"], self.works[wid]["citekey"].lower()}
            self.created += 1
        else:
            self.joined += 1

        self.dirty.add(wid)
        work = self.works[wid]
        user = work["user"]
        for key in keys:
            if key not in work["keys"]:
                work["keys"].append(key)
            self.by_key.setdefault(key, wid)
        for file_hash in file_hashes:
            if file_hash not in work["files"]:
                work["files"].append(file_hash)
            self.by_file[file_hash] = wid
        # dict.fromkeys keeps order and drops repeats: running the import twice
        # adds nothing the second time.
        user["tags"] = list(dict.fromkeys([*user.get("tags", []), *tags]))
        # Zotero's names ("Card-Dahl style") become names refs uses ("card-dahl-style").
        from .collection import explicit
        user["collections"] = explicit({"user": {"collections": [*user.get("collections", []), *collections]}})
        for note in notes:
            if note not in user.get("notes", ""):
                user["notes"] = (user.get("notes", "") + "\n\n" + note).strip()
        # Marks made in Zotero's reader that are not in a PDF here (zotero.py).
        have = {h["id"] for h in user.get("highlights", [])}
        if new := [h for h in highlights if h["id"] not in have]:
            user["highlights"] = [*user.get("highlights", []), *new]
        # Two references can be one paper: remember the PDFs of both.
        if pdfs := {**((user.get("zotero") or {}).get("pdfs") or {}), **(external.get("pdfs") or {})}:
            external = {**external, "pdfs": pdfs}
        user["zotero"] = external
        if external.get("citekey") and external["citekey"] != work["citekey"]:
            work["aliases"] = list(dict.fromkeys([*work.get("aliases", []), external["citekey"]]))
        return work

    def save(self) -> None:
        for wid in self.dirty:
            work = self.works[wid]
            records.write_json(works_dir(self.cfg) / f"{wid}.json", work,
                               new=wid in self.made, durable=wid not in self.made)
        self.dirty.clear()


# --- User tag editing, merging and removing works -------------------------------------

def _clean_tag(text: str) -> str:
    return _WS_RE.sub(" ", text.strip())


def edit_tags(cfg: Config, work_id: str, *, add_user: list[str] = (),
              remove_user: list[str] = (), hide_auto: list[str] = (),
              restore_auto: bool = False) -> dict:
    """Add or remove personal tags (`user.tags`), or hide/restore model tags.

    Hidden model tags are stored in `user.hidden_tags` so `sync()` does not
    re-add them on the next scan. Returns the updated work.
    """
    work = load_one(cfg, work_id)
    if work is None:
        raise ValueError(f"no work {work_id}")
    change_tags(cfg, work, add_user=add_user, remove_user=remove_user, hide_auto=hide_auto, restore_auto=restore_auto)
    records.write_json(works_dir(cfg) / f"{work_id}.json", work)
    return work


def shown_tags(work: dict) -> list[str]:
    """A work's tags as you see them: the model's you have not hidden, then yours."""
    user = work.get("user") or {}
    hidden = {t.lower() for t in user.get("hidden_tags") or []}
    return list(dict.fromkeys([*(t for t in work.get("tags") or [] if t.lower() not in hidden),
                               *(user.get("tags") or [])]))


def same_tag(tag: str) -> str:
    """A tag as it is compared: "Machine-Learning" and "machine learning" are one."""
    return _WS_RE.sub(" ", tag.lower().replace("-", " ").strip())


def change_tags(cfg: Config, work: dict, *, add_user: list[str] = (),
                remove_user: list[str] = (), hide_auto: list[str] = (),
                restore_auto: bool = False) -> None:
    """What edit_tags does, to a work already loaded; the caller saves it."""
    user = work.setdefault("user", {})
    mine = list(user.get("tags") or [])
    mine_lower = {t.lower() for t in mine}
    for raw in add_user:
        tag = _clean_tag(raw)
        if tag and tag.lower() not in mine_lower:
            mine.append(tag)
            mine_lower.add(tag.lower())
    drop_user = {t.strip().lower() for t in remove_user if t.strip()}
    if drop_user:
        mine = [t for t in mine if t.lower() not in drop_user]
    user["tags"] = mine

    hidden = list(user.get("hidden_tags") or [])
    hidden_lower = {t.lower() for t in hidden}
    if restore_auto:
        hidden, hidden_lower = [], set()
    else:
        for raw in hide_auto:
            tag = _clean_tag(raw)
            if tag and tag.lower() not in hidden_lower:
                hidden.append(tag)
                hidden_lower.add(tag.lower())
    if hidden:
        user["hidden_tags"] = hidden
    else:
        user.pop("hidden_tags", None)

    if restore_auto:
        # Rebuild model tags from the work's read records if available.
        all_reads = [r for h in work.get("files") or [] if (r := records.load_read(cfg, h)) is not None]
        if all_reads:
            best = min(all_reads, key=lambda r: (_STATUS_RANK.get(r["status"], 9),
                                                 _meta_from(r)["is_working_paper"]))
            reading_rec = best.get("reading") or {}
            work["tags"] = [*reading_rec.get("fields", []), *reading_rec.get("methods", []),
                            *reading_rec.get("topics", [])]
    else:
        work["tags"] = [t for t in (work.get("tags") or []) if t.lower() not in hidden_lower]


def merge(cfg: Config, keep_id: str, drop_id: str, *, twins: bool = False) -> dict:
    """Merge `drop_id` into `keep_id`: files, keys, collections, tags, read
    history, queue and notes all move onto `keep_id`, and `drop_id` is moved
    to `<state>/trash/`. `drop_id`'s citekey stays in `keep_id`'s aliases so
    existing references still resolve. `twins`: both are records of the very
    same PDF, so your corrections to `drop_id` hold for `keep_id` too."""
    from . import collection, notes, reading

    if keep_id == drop_id:
        raise ValueError("cannot merge a work into itself")
    keep = load_one(cfg, keep_id)
    drop = load_one(cfg, drop_id)
    if keep is None or drop is None:
        raise ValueError("one of those works no longer exists")

    for h in drop.get("files") or []:
        if h not in keep["files"]:
            keep["files"].append(h)
    if drop.get("appendices"):
        keep["appendices"] = {**drop["appendices"], **(keep.get("appendices") or {})}
    if drop.get("versions"):
        keep["versions"] = {**drop["versions"], **(keep.get("versions") or {})}
    for k in [*drop.get("keys", []), *override_keys(drop)]:
        if k not in keep["keys"]:
            keep["keys"].append(k)
    aliases = [*keep.get("aliases", []), *drop.get("aliases", [])]
    if drop.get("citekey") and drop["citekey"] != keep.get("citekey"):
        aliases.append(drop["citekey"])
    if aliases:
        keep["aliases"] = list(dict.fromkeys(aliases))

    ku, du = keep.setdefault("user", {}), drop.get("user") or {}
    # Collections, personal tags, hidden tags, former names, Zotero notes.
    cols = collection.cleaned([*collection.explicit(keep), *collection.explicit(drop)])
    if cols:
        ku["collections"] = cols
    tags = list(dict.fromkeys([*(ku.get("tags") or []), *(du.get("tags") or [])]))
    ku["tags"] = tags
    if hidden := list(dict.fromkeys([*(ku.get("hidden_tags") or []), *(du.get("hidden_tags") or [])])):
        ku["hidden_tags"] = hidden
    if refused := list(dict.fromkeys([*(ku.get("not_appendices") or []), *(du.get("not_appendices") or [])])):
        ku["not_appendices"] = refused
    if seen := list(dict.fromkeys([*(ku.get("seen_notices") or []), *(du.get("seen_notices") or [])])):
        ku["seen_notices"] = seen
    if former := list(dict.fromkeys([*(ku.get("former_names") or []), *(du.get("former_names") or [])])):
        ku["former_names"] = former
    if du.get("notes") and du["notes"] not in (ku.get("notes") or ""):
        ku["notes"] = ((ku.get("notes") or "") + "\n\n" + du["notes"]).strip()
    if du.get("highlights"):
        have = {h["id"] for h in ku.get("highlights", [])}
        ku["highlights"] = [*ku.get("highlights", []), *(h for h in du["highlights"] if h["id"] not in have)]
    if not ku.get("source_url") and du.get("source_url"):
        ku["source_url"] = du["source_url"]
    if du.get("reads"):
        existing_reads = list(ku.get("reads") or [])
        for entry in du["reads"]:
            if entry not in existing_reads:
                existing_reads.append(entry)
        existing_reads.sort(key=lambda r: r.get("at") or "")
        ku["reads"] = existing_reads

    # Read status: keep the higher effective status (manual wins if set).
    k_stat, _ = reading.effective(keep)
    d_stat, _ = reading.effective(drop)
    if reading.RANK.get(d_stat, 0) > reading.RANK.get(k_stat, 0):
        if du.get("read_set"):
            ku["read_status"] = du.get("read_status", d_stat)
            ku["read_set"] = du["read_set"]
    if drop.get("read_auto"):
        k_auto = (keep.get("read_auto") or {}).get("status")
        d_auto = drop["read_auto"].get("status")
        if reading.RANK.get(d_auto, -1) > reading.RANK.get(k_auto, -1):
            keep["read_auto"] = drop["read_auto"]

    # Queue: preserve queue info if keep was not queued.
    if not ku.get("queued") and du.get("queued"):
        for qkey in ("queued", "queue_note", "queue_for", "queue_priority"):
            if qkey in du:
                ku[qkey] = du[qkey]

    if twins:
        if du.get("overrides"):
            ku["overrides"] = {**du["overrides"], **(ku.get("overrides") or {})}
        for key, value in du.items():
            if key not in {"queued", "queue_note", "queue_for", "queue_priority"}:
                ku.setdefault(key, value)
        if "meta" not in keep and "meta" in drop:
            keep["meta"] = drop["meta"]

    # Notes: if drop has a note and keep does not, copy drop's note body over.
    note_status = "none"
    if notes.enabled(cfg):
        k_note = notes.read(cfg, keep)
        d_note = notes.read(cfg, drop)
        if d_note["exists"] and d_note["body"].strip():
            if not k_note["exists"] or not k_note["body"].strip():
                notes.write(cfg, keep, d_note["body"], k_note["version"])
                note_status = "copied"
            else:
                note_status = "both"

    records.write_json(works_dir(cfg) / f"{keep_id}.json", keep)
    trash_dir = cfg.absolute(cfg.state_dir) / "trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    drop_file = works_dir(cfg) / f"{drop_id}.json"
    if drop_file.exists():
        drop_file.replace(trash_dir / f"merged-{drop_id}.json")
    return {"work": keep, "dropped": drop_id, "dropped_citekey": drop.get("citekey"),
            "note_status": note_status}


def remove(cfg: Config, conn, work_id: str, *, trash_files: bool = True) -> dict:
    """Remove a work from the library: move its PDFs (if any and `trash_files`)
    to the macOS Trash and archive its work record in `<state>/trash/`.
    Managed folders (Git, Overleaf) are skipped rather than touched.

    The read records of its files are archived too: `sync` makes a work for
    every read record, so one left behind would bring the paper back without
    its PDF. The record of a file that is still on disk stays, as the library
    lists every PDF it can see. `restore` undoes this when a PDF comes back."""
    from . import index, library, organize, rename

    work = load_one(cfg, work_id)
    if work is None:
        raise ValueError(f"no work {work_id}")
    paths = library.paths_of(conn, work_id, appendices=True)       # its appendices go with it
    trashed: list[str] = []
    skipped: list[tuple[str, str]] = []
    if trash_files and paths:
        for rel in paths:
            if reason := rename.blocked_reason(cfg, rel):
                skipped.append((rel, reason))
                continue
            full = cfg.absolute(rel)
            if full.exists():
                rename.to_trash(full)
                trashed.append(rel)
        if paths and not trashed and skipped:
            raise organize.Refused(f"cannot remove files: {skipped[0][1]}")

    # Reads go first: if this stops halfway the work is still there to remove again.
    mine = {*(work.get("files") or []), *(work.get("appendices") or {})}
    supersedes = dict(conn.execute("SELECT hash, supersedes FROM files").fetchall())
    on_disk: set[str] = set()
    for rel, file_hash in conn.execute("SELECT path, hash FROM paths").fetchall():
        chain = mine.intersection(index._ancestors(file_hash, supersedes))
        if chain and cfg.absolute(rel).exists():
            on_disk |= chain
    trash_dir = cfg.absolute(cfg.state_dir) / "trash"
    (trash_dir / "reads").mkdir(parents=True, exist_ok=True)
    for file_hash in mine - on_disk:
        read_file = records.reads_dir(cfg) / f"{file_hash}.json"
        if read_file.exists():
            read_file.replace(trash_dir / "reads" / read_file.name)
    work_file = works_dir(cfg) / f"{work_id}.json"
    if work_file.exists():
        work_file.replace(trash_dir / f"{work_id}.json")
    conn.execute("DELETE FROM files WHERE hash=?", (f"work:{work_id}",))
    conn.execute("DELETE FROM search WHERE hash=?", (f"work:{work_id}",))
    conn.commit()
    return {"id": work_id, "citekey": work.get("citekey"), "trashed": trashed,
            "skipped": [{"path": p, "why": why} for p, why in skipped]}


def restore(cfg: Config, conn, hashes: set[str]) -> list[str]:
    """Undo `remove` for PDFs that are back on disk (dragged out of the Trash,
    or added again): their read records return, so nothing is read twice, and
    so does the work, with its citekey, notes and collections. If the paper was
    added again meanwhile, the PDF joins that one instead. Returns the ids of
    the works brought back. The scan calls this before `sync`."""
    from . import index

    trash_dir = cfg.absolute(cfg.state_dir) / "trash"
    try:
        archived = {name[:-5] for name in os.listdir(trash_dir / "reads") if name.endswith(".json")}
    except FileNotFoundError:
        return []
    if not archived or not hashes:
        return []
    supersedes = dict(conn.execute("SELECT hash, supersedes FROM files").fetchall())
    back = archived.intersection(h for new in hashes for h in index._ancestors(new, supersedes))
    if not back:
        return []

    # The work first: if this stops halfway, the next sync cannot make a blank one.
    live = load_all(cfg)
    held = {h for w in live.values() for h in [*w["files"], *(w.get("appendices") or ())]}
    keys = {k for w in live.values() for k in [*w["keys"], *override_keys(w)]}
    taken = taken_keys(live)
    removed = [w for path in trash_dir.glob("w*.json") if (w := records.read_json(path)) and "id" in w]
    restored: list[str] = []
    # Oldest first: a paper removed twice has its notes in the first record.
    for work in sorted(removed, key=lambda w: w.get("created") or ""):
        files = {*(work.get("files") or []), *(work.get("appendices") or {})}
        own = {*(work.get("keys") or []), *override_keys(work)}
        if work["id"] in live or not files & back or files & held or own & keys:
            continue
        if work["citekey"].lower() in taken:                   # another paper took it meanwhile
            meta = work.get("meta") or {}
            work["citekey"] = make_citekey(
                [a["family"] for a in meta.get("authors") or [] if a.get("family")],
                meta.get("year"), meta.get("title") or "", taken)
        records.write_json(works_dir(cfg) / f"{work['id']}.json", work)
        (trash_dir / f"{work['id']}.json").unlink()
        held |= files
        keys |= own
        ck = work["citekey"]
        taken |= {ck, ck.lower()}
        restored.append(work["id"])

    records.reads_dir(cfg).mkdir(parents=True, exist_ok=True)
    for file_hash in back:
        target = records.reads_dir(cfg) / f"{file_hash}.json"
        if not target.exists():
            (trash_dir / "reads" / target.name).replace(target)
    return restored
