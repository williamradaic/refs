"""Resilient batch import: `.bib` and `.ris` files, lists of DOIs/URLs, and syllabus reading lists.

Design principle: decouple reconciliation from PDF acquisition.
  1. Parse the input (`.bib`, RIS, identifiers/URLs, or plain-text reading list).
  2. Preview against the existing library + Crossref/OpenAlex: papers already in
     refs are matched and simply tagged into the target collection; new papers
     show whether an open-access PDF was found or whether they will enter as
     `no-file` stubs, and whether a registry confirmed them ("verified") or
     they stand as your file has them ("imported").
  3. Commit: existing papers are tagged and new stubs are created immediately.
     Only reliable open-access PDFs (arXiv, NBER, OpenAlex OA, direct .pdf) are
     downloaded in the background; any blocked/paywalled paper stays cleanly as
     a stub with a one-click library-proxy link.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from typing import TYPE_CHECKING

from . import bib, bibfiles, collection, index, latex, naming, reading, records, ris, shared, venues, works

if TYPE_CHECKING:
    from .config import Config


# As in pipeline.py: below this title similarity an identifier is another paper's.
ID_TITLE_FLOOR = 75


# --- 1. Parsing inputs ------------------------------------------------------------------

_ENTRY_START = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.I)
_FIELD_NAME = re.compile(r"\s*([A-Za-z][A-Za-z0-9_-]*)\s*=\s*")
# "Week 3" alone, and "Week 3: Auctions" (the number, for the order of the headings).
_BARE_HEADING_RE = re.compile(r"^#{0,4}\s*((?:week|lecture|module|topic|part|section)\s+(\d+))[:.]?$", re.I)
_HEADING_NUMBER_RE = re.compile(r"^#{0,4}\s*(?:week|lecture|module|topic|part|section)\s+(\d+)", re.I)
_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s+(?:(?:week|lecture|module|topic|part|section)\s+\d*[:.\s-]+)?|"
    r"(?:week|lecture|module|topic|part|section)\s+\d*[:.\s-]+)(.+)$",
    re.I,
)
_PLAIN_CITE_RE = re.compile(
    r"^(?:[-*•\d.)]+\s+)?"
    r"(?P<authors>[A-Z][^()]{1,90}?)\s*"
    r"\((?P<year>(?:19|20)\d{2})[a-z]?\)[.,:\s]+"
    r"[\"“]?(?P<title>.+?)[\"”]?\.?$"
)
_STRING_START = re.compile(r"@string\s*[{(]\s*([^\s={}]+)\s*=\s*", re.I)
_WS_RE = re.compile(r"\s+")
_AND_RE = re.compile(r"\s+and\s+", re.I)
# BibTeX entry type -> the registries' word for it. What is not here is a draft.
_BIB_TYPES = {
    "article": "journal-article", "book": "book", "mvbook": "book", "booklet": "book",
    "proceedings": "edited-book", "collection": "edited-book", "mvcollection": "edited-book",
    "incollection": "book-chapter", "inbook": "book-chapter", "inreference": "reference-entry",
    "inproceedings": "proceedings-article", "conference": "proceedings-article",
    "techreport": "report", "report": "report",
    "online": "webpage", "electronic": "webpage", "www": "webpage", "webpage": "webpage",
    "phdthesis": "dissertation", "mastersthesis": "dissertation", "thesis": "dissertation",
}
_ARXIV_EPRINT_RE = re.compile(r"\d{4}\.\d{4,5}(?:v\d+)?")
_ARXIV_VER_RE = re.compile(r"v\d+$")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_ET_AL_RE = re.compile(r"\bet\s+al\.?", re.I)
_OTHERS_RE = re.compile(r"\band\s+others\s*$", re.I)
_PLAIN_AUTHOR_SPLIT_RE = re.compile(r"\s*(?:,|&|\band\b)\s*")
_BULLET_PREFIX_RE = re.compile(r"^[-*•\d.)]+\s+")

_syllabus_models_lock = threading.Lock()
_syllabus_parsed_cls: type | None = None


def _syllabus_parsed_model() -> type:
    global _syllabus_parsed_cls
    if _syllabus_parsed_cls is not None:
        return _syllabus_parsed_cls
    with _syllabus_models_lock:
        if _syllabus_parsed_cls is not None:
            return _syllabus_parsed_cls
        from pydantic import BaseModel

        class SyllabusEntry(BaseModel):
            title: str
            authors: list[str]
            year: int | None = None
            topic: str | None = None

        class SyllabusParsed(BaseModel):
            items: list[SyllabusEntry]

        _syllabus_parsed_cls = SyllabusParsed
        return _syllabus_parsed_cls


def _read_braced(text: str, pos: int) -> tuple[str, int]:
    """Read a `{...}` or `"..."` or bare BibTeX value starting at `pos`."""
    n = len(text)
    while pos < n and text[pos].isspace():
        pos += 1
    if pos >= n:
        return "", pos
    if text[pos] == "{":
        depth = 0
        start = pos + 1
        while pos < n:
            if text[pos] == "{":
                depth += 1
            elif text[pos] == "}":
                depth -= 1
                if depth == 0:
                    return text[start:pos], pos + 1
            pos += 1
        return text[start:], n
    if text[pos] == '"':
        pos += 1
        start = pos
        depth = 0                              # a quote inside braces ({\"o}) does not end it
        while pos < n and (text[pos] != '"' or depth > 0):
            if text[pos] == "\\" and pos + 1 < n:
                pos += 2
                continue
            depth += {"{": 1, "}": -1}.get(text[pos], 0)
            pos += 1
        return text[start:pos], min(n, pos + 1)
    start = pos
    while pos < n and text[pos] not in ",}#\n":
        pos += 1
    return text[start:pos].strip(), pos


def _read_value(text: str, pos: int, strings: dict[str, str]) -> tuple[str, int]:
    """A whole field value: pieces joined by `#`, with @string names filled in."""
    pieces: list[str] = []
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        bare = pos < len(text) and text[pos] not in '{"'
        piece, pos = _read_braced(text, pos)
        pieces.append(strings.get(piece.lower(), piece) if bare else piece)
        after = pos
        while after < len(text) and text[after].isspace():
            after += 1
        if after >= len(text) or text[after] != "#":
            return "".join(pieces), pos
        pos = after + 1


def _split_outside_braces(text: str, separator: re.Pattern) -> list[str]:
    """`text` cut at each `separator` that is not inside braces."""
    parts, start, pos = [], 0, 0
    while pos < len(text):
        if text[pos] == "\\":                 # \\{ or an accent: not a group of its own
            pos += 2
        elif text[pos] == "{":
            pos = latex.group_end(text, pos)
        elif m := separator.match(text, pos):
            parts.append(text[start:pos])
            start = pos = m.end()
        else:
            pos += 1
    return [*parts, text[start:]]


_COMMA_RE = re.compile(",")
_SPACE_TILDE_RE = re.compile(r"[\s~]+")


def _parse_bib_authors(raw: str) -> list[dict]:
    """The people of an author field. Braces keep a name whole, so
    {Organisation for Economic Co-operation and Development} is one author."""
    out = []
    for part in _split_outside_braces(raw.strip(), _AND_RE):
        part = part.strip()
        if not part or part.lower() == "others":
            continue
        if part.startswith("{") and not part.startswith("{\\") and latex.group_end(part, 0) == len(part):
            given, family = "", latex.decode(part)
        elif len(halves := _split_outside_braces(part, _COMMA_RE)) > 1:
            family, given = latex.decode(halves[0]), latex.decode(",".join(halves[1:]))
        else:
            words = [latex.decode(w) for w in _split_outside_braces(part, _SPACE_TILDE_RE)]
            words = [w for w in words if w]
            # "Ludwig van Beethoven": the surname starts at the first small letter.
            at = next((n for n, w in enumerate(words[:-1]) if n and w[0].islower()), len(words) - 1)
            given, family = " ".join(words[:at]), " ".join(words[at:])
        if family:
            out.append({"given": given, "family": family})
    return out


_ARCHIVE_RE = re.compile(r"archiv|\brecord office|\bmanuscript|\bpapers of\b|\bbox \d|\bfolder \d|\bfonds?\b|\bcollections?\b", re.I)


def _unpublished_type(fields: dict[str, str]) -> str:
    """What an entry that is neither a book, an article nor a report is. BibTeX has
    one name (@misc) for preprints, websites and documents in an archive."""
    where = " ".join(fields.get(k) or "" for k in ("howpublished", "note", "library", "institution", "journal", "publisher"))
    server = " ".join(fields.get(k) or "" for k in ("archiveprefix", "eprinttype", "eprint")) + f" {where}"
    if re.search(r"arxiv|\w+rxiv|preprint", server, re.I) or _ARXIV_EPRINT_RE.fullmatch(fields.get("eprint") or ""):
        return "preprint"
    if _ARCHIVE_RE.search(where):
        return "archive"
    return "webpage" if (fields.get("url") or re.search(r"https?://", where)) and not fields.get("doi") else "posted-content"


def _place(text: str | None) -> str | None:
    """Where a document is, unless the field only repeats its address."""
    return None if not text or re.search(r"https?:|\\url", text) else text


def parse_bibtex(text: str) -> list[dict]:
    """Parse BibTeX entries into raw import items."""
    from . import capture

    starts = list(_ENTRY_START.finditer(text))
    items: list[dict] = []
    strings: dict[str, str] = {}               # @string{aer = "American Economic Review"}
    for m in _STRING_START.finditer(text):
        strings[m.group(1).lower()] = _read_value(text, m.end(), strings)[0]
    for idx, match in enumerate(starts):
        entry_type = match.group(1).lower()
        if entry_type in {"string", "comment", "preamble"}:
            continue
        end = starts[idx + 1].start() if idx + 1 < len(starts) else len(text)
        body = text[match.end():end]
        fields: dict[str, str] = {}
        pos = 0
        while pos < len(body) and body[pos] != "}":       # the brace that closes the entry
            m = _FIELD_NAME.match(body, pos)
            if not m:
                pos += 1
                continue
            name = m.group(1).lower()
            fields[name], pos = _read_value(body, m.end(), strings)
            while pos < len(body) and body[pos] in " \t\r\n,":
                pos += 1

        def said(*names: str) -> str | None:
            return next((v for name in names if (v := latex.decode(fields.get(name) or ""))), None)

        doi = bib.clean_doi(fields.get("doi") or "")
        ids: dict[str, str] = {}
        if doi:
            ids["doi"] = doi
        if eprint := latex.verbatim(fields.get("eprint") or ""):
            if _ARXIV_EPRINT_RE.fullmatch(eprint):
                ids["arxiv"] = _ARXIV_VER_RE.sub("", eprint)
        url = latex.verbatim(fields.get("url") or "")
        if url:
            parsed = capture.parse(url)
            for k, v in parsed.ids.items():
                ids.setdefault(k, v)
        year_str = said("year", "date") or ""
        record_type = _BIB_TYPES.get(entry_type, "posted-content")
        if entry_type in {"misc", "unpublished"}:
            record_type = _unpublished_type(fields)
        people = fields.get("author") or fields.get("editor") or ""
        year = int(m_yr.group(0)) if (m_yr := _YEAR_RE.search(year_str)) else None
        items.append({
            "raw": match.group(2),
            "key": match.group(2),
            "title": said("title") or "",
            "authors": _parse_bib_authors(people),
            "others": bool(_OTHERS_RE.search(people)),        # the list of authors is cut short
            "year": year,
            "venue": said("journal", "journaltitle", "booktitle", "institution", "school")
            or (_place(said("howpublished", "library", "organization")) if record_type in {"webpage", "archive"} else None),
            "volume": said("volume"),
            "issue": said("number", "issue"),
            "pages": re.sub(r"\s*[-–—]+\s*", "-", said("pages") or "") or None,
            "publisher": said("publisher"),
            "type": record_type,
            "typed": entry_type in _BIB_TYPES,                # (@misc says nothing about what it is)
            "ids": ids,
            "url": url or None,
            "files": bibfiles.paths(fields),                  # the PDFs it names (bibfiles.py)
            "topic": None,
        })
    return items


def _parse_plain_authors(raw: str) -> list[dict]:
    # "Berry, Levinsohn and Pakes" or "O'Donoghue & Rabin" -> surname list
    cleaned = _ET_AL_RE.sub("", raw)
    parts = [p.strip(" .") for p in _PLAIN_AUTHOR_SPLIT_RE.split(cleaned) if p.strip(" .")]
    out = []
    for p in parts:
        words = p.split()
        if not words:
            continue
        # Skip single-letter initials standing alone ("Berry, S., Levinsohn, J.")
        if len(words) == 1 and len(words[0].rstrip(".")) == 1:
            continue
        out.append({"given": " ".join(words[:-1]), "family": words[-1]})
    return out


def _llm_parse_syllabus(cfg: Config, text: str) -> list[dict]:
    """Use the chosen model to parse an unstructured syllabus reading list."""
    from . import budget, llm, providers

    try:
        api = llm.client(cfg)
    except SystemExit:                          # no API key
        return []
    try:
        parsed, usage, _ = llm.complete(
            api, providers.of(cfg), output=_syllabus_parsed_model(), effort="low", max_tokens=8000,
            system=[
                "Extract academic papers, books, or chapters from this syllabus or reading list. "
                "For each item, return its title, author surnames (in order), year (if present), "
                "and the section/topic heading it falls under (short lowercase label, or null). "
                "Skip course logistics, office hours, and grading notes."
            ],
            text=text[:20000],
        )
    except llm.ServiceError:
        return []
    if cost := llm.cost(usage):
        try:
            with index.connect(cfg) as conn:
                budget.record(conn, cost)
        except Exception:                       # noqa: BLE001 (don't fail parsing on ledger error)
            pass
    if parsed is None:
        return []
    out = []
    for entry in parsed.items:
        if not entry.title.strip():
            continue
        out.append({
            "raw": entry.title.strip(),
            "title": entry.title.strip(),
            "authors": [{"given": "", "family": a.strip()} for a in entry.authors if a.strip()],
            "year": entry.year,
            "venue": None,
            "ids": {},
            "url": None,
            "topic": entry.topic.strip() if entry.topic else None,
        })
    return out


def parse_input(text: str, *, use_llm: Config | None = None) -> list[dict]:
    """Parse `.bib`, RIS, DOI/URL lines, or a plain-text syllabus into raw items."""
    from . import capture

    text = (text or "").strip()
    if not text:
        return []
    if ris.is_ris(text):
        return ris.parse(text)
    if _ENTRY_START.search(text):
        return parse_bibtex(text)

    items: list[dict] = []
    unparsed_lines: list[str] = []
    current_topic: str | None = None
    current_number: int | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if bare_heading := _BARE_HEADING_RE.match(line):
            current_topic, current_number = bare_heading[1].capitalize(), int(bare_heading[2])
            continue
        if (hm := _HEADING_RE.match(line)) and not _YEAR_RE.search(line):
            number = _HEADING_NUMBER_RE.match(line)
            current_number = int(number[1]) if number else None
            current_topic = hm.group(1).strip(" :-")
            continue
        # Strip leading markdown bullets for URL/DOI detection.
        bare = _BULLET_PREFIX_RE.sub("", line).strip()
        target = capture.parse(bare)
        if target.ids or target.pdf_url or target.page_url:
            items.append({
                "raw": bare,
                "title": "",
                "authors": [],
                "year": None,
                "venue": None,
                "ids": dict(target.ids),
                "url": target.pdf_url or target.page_url,
                "pdf_urls": list(target.pdf_urls),
                "topic": current_topic,
                "topic_number": current_number,
            })
            continue
        if m := _PLAIN_CITE_RE.match(line):
            title = m.group("title").strip(" .\"“”")
            # Trim trailing journal/venue after a sentence break if title has a clear period.
            title = title.split(". ", 1)[0].strip()
            items.append({
                "raw": line,
                "title": title,
                "authors": _parse_plain_authors(m.group("authors")),
                "others": bool(_ET_AL_RE.search(m.group("authors"))),
                "year": int(m.group("year")),
                "venue": None,
                "ids": {},
                "url": None,
                "topic": current_topic,
                "topic_number": current_number,
            })
            continue
        unparsed_lines.append(line)

    if use_llm and (unparsed_lines and not items or len(unparsed_lines) >= 3):
        llm_items = _llm_parse_syllabus(use_llm, "\n".join(unparsed_lines))
        if llm_items:
            seen_titles = {bib._norm_title(i["title"]) for i in items if i.get("title")}
            for item in llm_items:
                norm = bib._norm_title(item.get("title") or "")
                if not norm or norm not in seen_titles:
                    items.append(item)
                    if norm:
                        seen_titles.add(norm)
    return items


# --- 2. Preview & reconcile against existing library ------------------------------------

def _existing_lookup(all_works: dict[str, dict]) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    by_doi: dict[str, str] = {}
    by_title_author: dict[str, str] = {}
    by_title: dict[str, str] = {}
    for wid, w in all_works.items():
        meta = w.get("meta") or {}
        if doi := (meta.get("doi") or "").lower():
            by_doi[doi] = wid
        for key in w.get("keys") or []:
            if key.startswith("doi:"):
                by_doi.setdefault(key[4:].lower(), wid)
        title = bib._norm_title(meta.get("title") or "")
        if title:
            by_title.setdefault(title, wid)
            surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
            if surnames:
                by_title_author.setdefault(f"{title}|{naming.slugify(surnames[0])}", wid)
    return by_doi, by_title_author, by_title


def _match_existing(record: dict, by_doi: dict, by_title_author: dict, by_title: dict) -> str | None:
    if doi := (record.get("doi") or "").lower():
        if wid := by_doi.get(doi):
            return wid
    title = bib._norm_title(record.get("title") or "")
    if not title:
        return None
    surnames = [a["family"] for a in record.get("authors") or [] if a.get("family")]
    if surnames:
        if wid := by_title_author.get(f"{title}|{naming.slugify(surnames[0])}"):
            return wid
    return by_title.get(title)


_NOT_ITS_DOI = "its DOI or link belongs to another paper"
_REGISTRY = {"crossref": "Crossref", "openalex": "OpenAlex", "arxiv": "arXiv"}


def _kind_of(entry: dict) -> str | None:
    return "book" if entry.get("typed") and _KINDS.get(entry["type"]) == "a book" else None


# What kind of thing a registry's type is. An entry of one kind is not a record of another.
_KINDS = {**dict.fromkeys(("book", "monograph", "edited-book", "reference-book"), "a book"),
          **dict.fromkeys(("book-chapter", "reference-entry"), "a chapter"),
          **dict.fromkeys(("journal-article", "proceedings-article", "article", "review", "letter"), "an article"),
          "book-review": "a book review", "dissertation": "a dissertation",
          **dict.fromkeys(("report", "posted-content", "preprint"), "a working paper"),
          "webpage": "a website", "archive": "an archive document"}


def _differences(entry: dict, record) -> list[str]:
    """Where a registry's record and the entry you gave disagree on what the work
    is: its kind, year or authors. Empty when they describe the same thing."""
    from . import resolve

    out = []
    kind = _KINDS.get(record.type or "")
    if entry.get("typed") and kind and kind != _KINDS.get(entry["type"]):
        out.append(kind)
    if entry.get("year") and record.year and abs(entry["year"] - record.year) > 1:
        out.append(f"from {record.year}")
    mine = [a["family"] for a in entry.get("authors") or [] if a.get("family")]
    theirs = record.surnames
    if mine and theirs:
        extra = [s for s in theirs if not resolve.surname_overlap([s], mine)]
        if extra and not entry.get("others"):
            out.append(f"also by {', '.join(extra[:3])}")
        elif resolve.surname_overlap(mine, theirs) < 1:
            out.append(f"by {', '.join(theirs[:3])}")
    return out


def _with_yours(record: dict, raw: dict) -> dict:
    """A registry's record of the entry, with what only your file says: its year,
    the end of a page range, and whatever the registry leaves blank."""
    for key in ("authors", "venue", "volume", "issue", "pages", "publisher", "abstract"):
        record[key] = record.get(key) or raw[key]
    if raw["year"]:
        record["year"] = raw["year"]
    if raw["pages"] and str(raw["pages"]).startswith(f"{record['pages']}-"):
        record["pages"] = raw["pages"]
    return record


def _existing_item(idx: int, wid: str, work: dict, fallback_title: str | None,
                   heading: dict, url: str | None, key: str | None) -> dict:
    meta = work.get("meta") or {}
    known = {work.get("citekey"), *(work.get("aliases") or []), *(work.get("bib_keys") or {})}
    return {
        "idx": idx,
        "status": "existing",
        "work_id": wid,
        "citekey": work.get("citekey"),
        "key": key,
        "note": f"your key {key} will find it too" if key and key not in known else None,
        "title": meta.get("title") or fallback_title,
        "authors": [a["family"] for a in meta.get("authors") or [] if a.get("family")],
        "year": meta.get("year"),
        "venue": venues.label(meta),
        **heading,
        "collections": collection.explicit(work),
        "pdf_urls": [],
        "record": None,
        "source_url": url,
    }


def preview(cfg: Config, conn: sqlite3.Connection, entries: list[dict],
            *, resolve_online: bool = True) -> dict:
    """Reconcile parsed entries against the library and registries without writing anything.

    A new paper's `record` is a registry's when one matched (`checked`), else
    the entry as you gave it. `trouble` says why some could not be looked up."""
    all_works = works.load_all_readonly(cfg)
    by_doi, by_title_author, by_title = _existing_lookup(all_works)
    out: list[dict] = []
    counts = {"existing": 0, "new_oa": 0, "new_stub": 0, "unresolved": 0}
    capture_mod = resolve_mod = None
    # Deduplicate online lookups within the same batch.
    resolved_cache: dict[tuple, tuple[dict | None, list[str], str | None, bool]] = {}
    trouble: dict[str, None] = {}              # what kept registries from answering, each once
    unasked = 0                                # entries that this left unchecked
    taken = works.taken_keys(all_works)

    for idx, entry in enumerate(entries):
        ids = dict(entry.get("ids") or {})
        url = entry.get("url")
        topic = entry.get("topic")
        topic_slug = collection.topic_part(topic) if topic else None
        heading = {"topic": topic_slug, "topic_label": topic if topic_slug else None,
                   "topic_number": entry.get("topic_number")}
        key = entry.get("key")                  # its citation key in your file
        # The same, for a paper refs has under another name (and no other paper has as its key).
        other = key if key and key.lower() not in taken else None
        note: str | None = None
        incomplete = False                      # some registry could not be asked

        # First try matching raw entry directly against existing library (zero network).
        raw_rec = {
            "title": entry.get("title") or "",
            "authors": entry.get("authors") or [],
            "year": entry.get("year"),
            "venue": venues.clean(entry.get("venue")),
            "type": entry.get("type") or "journal-article",
            "doi": ids.get("doi"),
            "volume": entry.get("volume"),
            "issue": entry.get("issue"),
            "pages": entry.get("pages"),
            "publisher": entry.get("publisher"),
            "abstract": entry.get("abstract"),
            "source": "import",
        }
        existing_id = _match_existing(raw_rec, by_doi, by_title_author, by_title)
        if existing_id is None and ids.get("nber"):
            existing_id = by_doi.get(f"10.3386/w{ids['nber']}")
        if existing_id is None and ids.get("arxiv"):
            existing_id = by_doi.get(f"10.48550/arxiv.{ids['arxiv']}")

        # A DOI copied from another entry must not file this paper under that one
        # (online, the lookup below settles it; so it does for a paper since retitled).
        if existing_id is not None and resolve_online and raw_rec["title"]:
            theirs = (all_works[existing_id].get("meta") or {}).get("title") or ""
            if bib._norm_title(theirs) != bib._norm_title(raw_rec["title"]):
                from . import resolve
                if resolve.title_similarity(raw_rec["title"], theirs) < ID_TITLE_FLOOR:
                    existing_id = None

        if existing_id is not None:
            out.append(_existing_item(idx, existing_id, all_works[existing_id], raw_rec["title"], heading, url, other))
            counts["existing"] += 1
            continue

        # Not in library yet: try resolving metadata & OA PDF links.
        resolved_rec: dict | None = None
        pdf_urls: list[str] = list(entry.get("pdf_urls") or [])
        if resolve_online:
            if capture_mod is None:
                from . import capture as capture_mod, resolve as resolve_mod
            cache_key = (
                tuple(sorted(ids.items())),
                url or "",
                bib._norm_title(raw_rec["title"]),
                raw_rec["year"],
            )
            if cache_key in resolved_cache:
                cached_rec, cached_urls, note, incomplete = resolved_cache[cache_key]
                resolved_rec = dict(cached_rec) if cached_rec is not None else None
                pdf_urls = list(cached_urls)
                if note and note.startswith(_NOT_ITS_DOI):
                    raw_rec["doi"] = None
            else:
                try:
                    target = capture_mod.Target(ids=dict(ids), page_url=url if url and not pdf_urls else None,
                                                pdf_urls=list(pdf_urls))
                    if target.pdf_urls:
                        target.pdf_url = target.pdf_urls[0]
                    capture_mod.discover(target, fetch_page=bool(url and not ids and not raw_rec["title"]))
                    ids.update(target.ids)
                    pdf_urls = list(target.pdf_urls)

                    surnames = [a["family"] for a in raw_rec["authors"] if a.get("family")]
                    reasons: list[str] = []
                    rec_obj = None
                    try:
                        rec_obj, _ = resolve_mod.by_ids(ids) if ids else (None, None)
                    except resolve_mod.Unavailable as error:
                        reasons.append(str(error))
                    # A DOI copied from another entry must not turn this paper into that one.
                    if rec_obj is not None and raw_rec["title"] and resolve_mod.check(
                            rec_obj, raw_rec["title"], surnames, raw_rec["year"]).title_similarity < ID_TITLE_FLOOR:
                        note = f"{_NOT_ITS_DOI}: {rec_obj.title}"
                        rec_obj, raw_rec["doi"], pdf_urls = None, None, []
                    # (No registry has websites or documents: a match would be another work.)
                    if rec_obj is None and raw_rec["title"] and raw_rec["type"] not in {"webpage", "archive"}:
                        match, skipped = resolve_mod.best_match(raw_rec["title"], surnames, raw_rec["year"],
                                                                venue=raw_rec["venue"],
                                                                kind=_kind_of(entry))
                        if match is not None:
                            rec_obj = match.record
                        elif skipped:
                            reasons.append(str(resolve_mod.trouble_with(skipped)))
                    if rec_obj is None and reasons:
                        incomplete = True
                        trouble.update(dict.fromkeys(reasons))
                    if rec_obj is not None and raw_rec["title"] and (differs := _differences(entry, rec_obj)):
                        # Your file knows what you cite: a reprint or a review is another thing.
                        reg_name = _REGISTRY.get(rec_obj.source, rec_obj.source or "the registry")
                        note = f"kept as in your file: {reg_name} has it as " + ", ".join(differs)
                        rec_obj = None
                    if rec_obj is not None:
                        resolved_rec = rec_obj.to_dict()
                        resolved_rec["venue"] = venues.clean(resolved_rec.get("venue"))
                        resolved_rec = _with_yours(resolved_rec, raw_rec)
                        if resolved_rec.get("doi") and not pdf_urls:
                            pdf_urls = capture_mod.open_copies(resolved_rec["doi"])
                except Exception as error:  # noqa: BLE001 (keep batch resilient)
                    resolved_rec, incomplete = None, True
                    trouble[f"a lookup failed ({type(error).__name__})"] = None
                resolved_cache[cache_key] = (resolved_rec, list(pdf_urls), note, incomplete)
            unasked += incomplete

        final_rec = resolved_rec or (raw_rec if raw_rec["title"] else None)
        if final_rec is not None:
            # Re-check against existing works after resolution (e.g. a URL resolved to a paper we own).
            if (existing_id := _match_existing(final_rec, by_doi, by_title_author, by_title)) is not None:
                out.append(_existing_item(idx, existing_id, all_works[existing_id], final_rec.get("title"),
                                          heading, url, other))
                counts["existing"] += 1
                continue

            status = "new_oa" if pdf_urls else "new_stub"
            source_url = url or (f"https://doi.org/{final_rec['doi']}" if final_rec.get("doi") else None)
            citekey = _citekey_for(final_rec, key, taken)
            taken |= {citekey, citekey.lower()}
            if key and citekey != key:
                note = "; ".join(filter(None, [note, f"your key {key} is taken, so it becomes {citekey}"]))
            out.append({
                "idx": idx,
                "status": status,
                "work_id": None,
                "citekey": citekey,
                "key": key,
                "note": note,
                "checked": final_rec.get("source") in works.REGISTRIES,
                "title": final_rec.get("title"),
                "authors": [a["family"] for a in final_rec.get("authors") or [] if a.get("family")],
                "year": final_rec.get("year"),
                "venue": final_rec.get("venue"),
                "doi": final_rec.get("doi"),
                **heading,
                "pdf_urls": pdf_urls,
                "record": final_rec,
                "source_url": source_url,
            })
            counts[status] += 1
        else:
            out.append({
                "idx": idx,
                "status": "unresolved",
                "work_id": None,
                "citekey": None,
                "title": entry.get("raw") or url or "",
                "authors": [],
                "year": None,
                "venue": None,
                **heading,
                "pdf_urls": pdf_urls,
                "record": None,
                "source_url": url,
            })
            counts["unresolved"] += 1

    for item in out:
        if files := entries[item["idx"]].get("files"):
            item["files"] = files
    return {"items": out, "counts": counts, "trouble": list(trouble), "unasked": unasked}


def _citekey_for(record: dict, key: str | None, taken: set[str]) -> str:
    """The citekey of a new paper: the one your file gives it, so that the
    \\cite commands you have keep working, unless another paper has it."""
    if works.usable_citekey(key, taken):
        return key
    surnames = [a["family"] for a in record.get("authors") or [] if a.get("family")]
    return works.make_citekey(surnames, record.get("year"), record.get("title") or "", taken)


# --- 3. Commit selected items -----------------------------------------------------------

def commit(cfg: Config, conn: sqlite3.Connection, items: list[dict], *,
           collection_name: str | None = None, queue: bool = False) -> dict:
    """Tag existing papers and create stubs for new ones immediately.

    Loads all works once, creates/updates every work in memory, writes each
    touched work file once, and updates collections & index in a single pass.

    An item's `found` are its PDFs on this Mac (bibfiles.locate). Returns them as
    `pdf_targets`, for bibfiles.bring, and `download_targets` (OA PDF URLs + target collections) for the caller
    to fetch sequentially in the background; failures leave clean stubs behind.
    """
    from . import ingest, scan as scanner

    base_col = collection.clean_name(collection_name) if collection_name else None
    tagged: list[str] = []
    created: list[dict] = []
    download_targets: list[dict] = []
    pdf_targets: list[dict] = []

    with ingest.exclusive(cfg):
        all_works = works.load_all(cfg)
        by_key = {k: wid for wid, w in all_works.items() for k in w.get("keys") or ()}
        taken_citekeys = works.taken_keys(all_works)
        dirty: set[str] = set()
        used_cols: dict[str, list[str]] = {}   # cleaned collection name -> list of work_ids added

        def _add_alias(work: dict, key: str | None) -> None:
            """The key a paper has in your file finds it too, unless it is another paper's."""
            if key and key.lower() not in taken_citekeys and key not in work.get("aliases", []):
                work["aliases"] = [*work.get("aliases", []), key]
                taken_citekeys.add(key)
                taken_citekeys.add(key.lower())
                dirty.add(work["id"])

        def _add_col_in_memory(work: dict, col_name: str) -> None:
            clean = collection.clean_name(col_name)
            current = collection.explicit(work)
            if clean not in current:
                current.append(clean)
                work["user"]["collections"] = current
                dirty.add(work["id"])
            used_cols.setdefault(clean, []).append(work["id"])

        for item in items:
            status = item.get("status")
            topic = item.get("topic")
            target_col = f"{base_col}/{topic}" if (base_col and topic) else base_col
            cols = [target_col] if target_col else []

            if status == "existing" and item.get("work_id"):
                wid = item["work_id"]
                work = all_works.get(wid)
                if work is not None:
                    _add_alias(work, item.get("key"))
                    for c in cols:
                        _add_col_in_memory(work, c)
                    if queue:
                        reading.set_queued(work, True, for_collection=base_col)
                        dirty.add(wid)
                    if item.get("found"):
                        pdf_targets.append({"work_id": wid, "paths": item["found"]})
                tagged.append(wid)
            elif status in {"new_oa", "new_stub"} and item.get("record"):
                rec = item["record"]
                keys = works.record_keys(rec)
                existing_wid = next((by_key[k] for k in keys if k in by_key), None)
                if existing_wid is not None:
                    work = all_works[existing_wid]
                    wid = existing_wid
                    _add_alias(work, item.get("key"))
                else:
                    citekey = _citekey_for(rec, item.get("key"), taken_citekeys)
                    taken_citekeys |= {citekey, citekey.lower()}
                    work = works.new_stub(rec, item.get("source_url"), citekey)
                    wid = work["id"]
                    all_works[wid] = work
                    for k in keys:
                        by_key.setdefault(k, wid)
                    dirty.add(wid)
                for c in cols:
                    _add_col_in_memory(work, c)
                if queue:
                    reading.set_queued(work, True, for_collection=base_col)
                    dirty.add(wid)
                created.append({"work_id": wid, "citekey": work["citekey"], "title": item.get("title")})
                if item.get("found"):
                    pdf_targets.append({"work_id": wid, "paths": item["found"]})
                elif item.get("pdf_urls"):
                    download_targets.append({
                        "work_id": wid,
                        "citekey": work["citekey"],
                        "title": item.get("title") or work["citekey"],
                        "pdf_urls": item["pdf_urls"],
                        "collections": cols,
                        "doi": rec.get("doi"),
                    })

        # Write every touched/created work JSON once.
        wdir = works.works_dir(cfg)
        for wid in dirty:
            records.write_json(wdir / f"{wid}.json", all_works[wid])

        # Update collections.json timestamps once for all target collections.
        if used_cols:
            with collection._turn, records.turn(collection.registry_path(cfg).parent):
                registry = collection.load(cfg)
                if base_col:                     # the list's headings, in its order
                    parts: dict[str, dict] = {}
                    for item in items:
                        if (topic := item.get("topic")) and f"{base_col}/{topic}" in used_cols:
                            parts.setdefault(topic, {"name": topic, "label": item.get("topic_label") or topic,
                                                     "number": item.get("topic_number")})
                    collection.place_parts(registry, base_col, list(parts.values()))
                for col_name in used_cols:
                    collection._touch(registry, col_name)
                collection.save(cfg, registry)

            # If any target collection is shared, copy existing PDFs once and scan once.
            shared_map = shared.folders(cfg)
            copied_any = False
            if any(c in shared_map for c in used_cols):
                for col_name, wids in used_cols.items():
                    if col_name in shared_map:
                        res = shared.copy_in(cfg, conn, list(dict.fromkeys(wids)), col_name)
                        if res["copied"]:
                            copied_any = True
                if copied_any:
                    scanner.scan(cfg, conn)
            if not copied_any:
                index.refresh_derived(cfg, conn)
                conn.commit()
        else:
            index.refresh_derived(cfg, conn)
            conn.commit()

    return {
        "tagged": len(tagged),
        "created": len(created),
        "stubs": created,
        "download_targets": download_targets,
        "pdf_targets": pdf_targets,
    }
