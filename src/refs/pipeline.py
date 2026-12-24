"""Process one PDF end to end: read it, look it up, decide how far to trust it.

Result: a "read record", one JSON file per PDF content hash, stored in Dropbox
under <state>/reads/. It holds everything learned about the file, so the model
is paid for once per file, on any machine.

Statuses:
  verified      a registry record was found and agrees with what is printed
  extracted     a paper/book/chapter no registry confirmed: metadata is the
                model's transcription (typical for drafts and job market papers)
  needs-review  something does not add up; a person should look
  classified    not a library item (slides, problem set, ...): kind only
  confidential  in a no-LLM folder: only printed identifiers were used

Without an API key, `identify` stands in for the model: a PDF that prints a DOI,
an arXiv or an NBER number is looked up by it, and the registry's record is used
if its title is printed at the top of the PDF. (An arXiv PDF carries its own
number in the margin, so there two authors are enough: titles change between
versions. It then needs review, unless a published record has the printed title.)
Such a read record carries
`identified_by: "identifier"`; it has no description or tags, and the model
reads the file afresh when asked to.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from . import appendices, extract, llm, naming, providers, records, resolve
from .config import Config
from .records import LIBRARY_KINDS, final_metadata, known_topics, load_read, reads_dir  # noqa: F401

# An identifier-based record must look at least this similar to the printed
# title; otherwise the identifier probably belongs to some other paper.
ID_TITLE_FLOOR = 75


def _is_confidential(cfg: Config, rel: str) -> bool:
    return cfg.is_confidential(rel)


def _match_dict(match: resolve.Match, via: str) -> dict:
    return {
        "via": via,
        "record": match.record.to_dict(),
        "title_similarity": round(match.title_similarity, 1),
        "author_overlap": round(match.author_overlap, 2),
        "year_gap": match.year_gap,
    }


def process_file(cfg: Config, api, file_hash: str, rel: str,
                 known_topics: list[str] | None = None,
                 previous: dict | None = None, hint_ids: dict[str, str] | None = None,
                 refresh: bool = False) -> dict:
    """Run the whole pipeline for one file and save its read record.

    If `previous` (an earlier read record) already holds the model's reading,
    that reading is reused and only the registry lookup is redone, at no cost.
    `hint_ids` (the DOI of the page a PDF was saved from) fill in identifiers
    the PDF does not print; like printed ones, they are dropped if the record
    they lead to has a different title.
    """
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # (What `identify` filled in is the registry's, not a reading of the pages.)
    reusing_reading = bool(previous and previous.get("reading") and not by_identifier(previous))
    prev_pdf = previous.get("pdf") if (reusing_reading and not refresh) else None
    if prev_pdf and isinstance(prev_pdf, dict) and "pages" in prev_pdf:
        # Relookup / retry: reuse the saved PDF scan instead of opening the PDF again.
        info = extract.PdfInfo(
            pages=prev_pdf.get("pages", 0),
            has_text=bool(prev_pdf.get("has_text")),
            ids=dict(prev_pdf.get("ids") or {}),
            fingerprint=prev_pdf.get("fingerprint"),
        )
    else:
        info = extract.read_pdf(cfg.absolute(rel), render_scan=not reusing_reading)
    # Identifiers: those printed on the pages, plus any in the file name ("w32515.pdf").
    ids = {**(hint_ids or {}), **naming.parse_filename(rel.rsplit("/", 1)[-1]).ids, **info.ids}

    result = _blank(file_hash, rel, now, info, ids)

    def save() -> dict:
        return _save(cfg, result)

    if info.error:
        result["issues"].append(f"could not open PDF: {info.error}")
        return save()

    # --- Confidential folders: no text leaves the machine --------------------
    if _is_confidential(cfg, rel):
        result["status"] = "confidential"
        try:
            record, via = resolve.by_ids(ids, refresh=refresh)
        except resolve.Unavailable as error:
            result["issues"].append(f"registry lookup failed: {error}")
            return save()
        if record:
            result["registry"] = {"via": via, "record": record.to_dict()}
        return save()

    # --- Step 1: the model reads the opening pages ----------------------------
    if reusing_reading:
        # Records made before volume/issue/pages (and appendix_to) were transcribed lack those keys.
        reading = llm.Reading(**{"volume": None, "issue": None, "pages": None, "appendix_to": None,
                                 **previous["reading"]})
        result["usage"], result["model"] = previous.get("usage", {}), previous.get("model")
        result["reused_reading"] = True
    else:
        try:
            image_png = None
            if not info.has_text:
                image_png = info.first_page_png if info.first_page_png is not None else extract.first_page_png(cfg.absolute(rel))
            reading, usage = llm.read(
                api, providers.of(cfg), effort=cfg.read_effort,
                text=info.text if info.has_text else None,
                image_png=image_png,
                pages=info.pages, known_topics=known_topics or [],
                fields=cfg.fields, methods=cfg.methods,
            )
        except Exception as error:             # API failure, refusal, cut-off output
            # The service's own errors are already sentences; others need their name.
            what = str(error) if isinstance(error, (llm.ServiceError, llm.ReadingError)) \
                else f"{type(error).__name__}: {error}"
            result["issues"].append(f"reading failed: {what}")
            result["usage"] = getattr(error, "usage", {})
            return save()
        result["usage"], result["model"] = usage, providers.of(cfg).model
    return _look_up(cfg, result, reading, ids, refresh)


def _blank(file_hash: str, rel: str, now: str, info: extract.PdfInfo, ids: dict[str, str]) -> dict:
    """A read record with nothing learned yet."""
    return {
        "hash": file_hash, "path": rel, "processed_at": now,
        "pdf": {"pages": info.pages, "has_text": info.has_text, "ids": ids,
                "fingerprint": info.fingerprint},
        "reading": None, "registry": None, "status": "needs-review",
        "issues": [], "pending": [], "usage": {}, "model": None, "reused_reading": False,
    }


def _save(cfg: Config, result: dict) -> dict:
    records.write_json(reads_dir(cfg) / f"{result['hash']}.json", result)
    return result


def _look_up(cfg: Config, result: dict, reading, ids: dict[str, str], refresh: bool) -> dict:
    """The registry half of the pipeline: find the record for a reading, decide
    how far to trust it, and save."""
    def save() -> dict:
        return _save(cfg, result)

    result["reading"] = reading.model_dump()

    # An appendix is looked up as the paper it belongs to (appendices.py): that
    # record says which work to file it with.
    extra = appendices.detect(result)
    if extra is not None and extra["title"]:
        reading = llm.Reading(**{**reading.model_dump(), "kind": "paper", "title": extra["title"],
                                 "volume": None, "issue": None, "pages": None})
        ids = {k: v for k, v in ids.items() if k in {"doi", "arxiv", "nber", "ssrn"}}
    elif reading.kind not in LIBRARY_KINDS or extra is not None:
        result["status"] = "classified"
        return save()

    title = reading.title or ""
    surnames = [a.family for a in reading.authors if a.family]

    # --- Step 2: look the identifier up, and distrust it if the title differs --
    by_id: resolve.Match | None = None
    try:
        record, via = resolve.by_ids(ids, refresh=refresh)
        if record is not None:
            by_id = resolve.check(record, title, surnames, reading.year)
            if title and by_id.title_similarity < ID_TITLE_FLOOR:
                result["issues"].append(
                    f"identifier {via} points to a different title: {record.title!r}")
                by_id = None

        # --- Step 3: search by title, unless the identifier already gave a
        #     published record. A working paper is searched too, to find the
        #     published version it turned into. ---------------------------------
        found: resolve.Match | None = None
        id_is_published = by_id is not None and resolve.is_published(by_id.record)
        if title and not id_is_published:
            found, skipped = resolve.best_match(
                title, surnames, reading.year, venue=reading.venue,
                is_working_paper=reading.is_working_paper, refresh=refresh)
            # A registry that could not be asked (quota used up) is noted, so
            # this file is looked up again once it is available.
            if found is None and skipped:
                result["pending"] = skipped
    except Exception as error:                 # registry unreachable: keep the reading
        known = isinstance(error, resolve.Unavailable)
        result["issues"].append("registry lookup failed: " + (str(error) if known else f"{type(error).__name__}: {error}"))
        if known:
            result["pending"] = [error.host]   # asked again later (ingest.look_up_again)
        result["status"] = "extracted" if title and reading.confidence != "low" else "needs-review"
        return save()

    # --- Step 4: choose the record and the status ------------------------------
    chosen_record: resolve.Record | None = None
    if found is not None and (by_id is None or resolve.is_published(found.record)):
        result["registry"] = _match_dict(found, "search")
        chosen_record = found.record
        if by_id is not None:                  # keep the working-paper record as well
            result["working_paper"] = _match_dict(by_id, via)
    elif by_id is not None:
        result["registry"] = _match_dict(by_id, via)
        chosen_record = by_id.record

    if result["registry"] is not None and chosen_record is not None:
        result["status"] = "verified"
        # Same work, but only its working-paper record was found although the PDF
        # is the published article: venue and year would be wrong, so flag it.
        if not reading.is_working_paper and reading.venue and not resolve.is_published(chosen_record):
            result["status"] = "needs-review"
            result["issues"].append(
                "only a working-paper record was found for what looks like a published article")
        # Journals that publish "online first" register that date; the issue, and
        # the year everyone cites, can be one later. When the registry has no
        # print date and the PDF itself prints the following year, use the PDF's.
        if (chosen_record.online_date_only and not reading.is_working_paper
                and reading.year and chosen_record.year and reading.year == chosen_record.year + 1):
            result["registry"]["year_printed"] = reading.year
    elif extra is not None and result["reading"]["kind"] not in {*LIBRARY_KINDS, "appendix"}:
        result["status"] = "classified"        # a report or form called "… appendix": of nothing refs knows
    elif title and reading.confidence != "low" and not result["issues"]:
        result["status"] = "extracted"
    else:
        result["status"] = "needs-review"
        if not title:
            result["issues"].append("no title could be read")
        if reading.confidence == "low":
            result["issues"].append("the model was not confident in its reading")
    return save()


# --- Without the model: printed identifiers only ------------------------------------------

# Kinds a file's name or folder suggests (index.guess_kind) that are not papers.
# They often print the DOI of a paper they discuss.
_NOT_PAPERS = {"slides", "syllabus", "problem-set", "notes", "course-material"}
# The same, from the words at the top of the first page.
_NOT_PAPER_RE = re.compile(r"\b(syllabus|reading list|referee report|office hours|problem set|lecture \d+)\b", re.I)
# More different DOIs than this on the opening pages: a list of papers, not one.
_MAX_DOIS = 3
# The record's title must start within this many letters of the top of the PDF
# (past a JSTOR or publisher cover), and an author's name stand near it.
_TITLE_WITHIN = 1500
_AUTHOR_NEAR = 600
_APPENDIX_BEFORE = re.compile(r"(?:appendix|appendices|supplement|supplementa(?:l|ry)(?:materials?|information))[a-z0-9]?"
                              r"(?:to|for|of|accompanying)?(?:the(?:paper|article))?$")
_APPENDIX_AFTER = re.compile(r"(?:online|web|internet|supplementa(?:l|ry)|technical)(?:appendix|materials?|information)")
_REPLY_BEFORE = re.compile(r"(?:comment|reply|erratum|corrigendum|correction|rejoinder|discussion)(?:on|to|of|for)?$")
_REPLY_AFTER = re.compile(r"(?:a)?(?:comment|reply|erratum|corrigendum|correction|rejoinder)")


def by_identifier(read: dict | None) -> bool:
    """Was this file identified without the model, by a printed identifier?"""
    return (read or {}).get("identified_by") == "identifier"


def _letters(text: str) -> str:
    """Letters and digits only: extracted text loses spaces ("BYSTEVENBERRY")."""
    return resolve._plain(text).replace(" ", "")


def _own_record(record: resolve.Record, text: str) -> str | None:
    """Is this record about the document itself, or a paper it cites? "paper" or
    "appendix" when the record's title opens the document and one of its authors
    is named beside it; None otherwise."""
    from rapidfuzz import fuzz

    page = _letters(text)
    titles = [_letters(record.title)]
    main = _letters(re.split(r"[:?]", record.title, maxsplit=1)[0])
    if len(main) >= 20:                            # the subtitle may be set apart, or left out
        titles.append(main)
    for title in titles:
        if len(title) < 5:
            continue
        head = page[:_TITLE_WITHIN + len(title)]
        found = fuzz.partial_ratio_alignment(title, head, score_cutoff=92)
        if found is None or len(head) < len(title):
            continue
        start, end = found.dest_start, found.dest_end
        around = page[max(0, start - _AUTHOR_NEAR):start] + " " + page[end:end + _AUTHOR_NEAR]
        names = [n for s in record.surnames if len(n := _letters(s)) >= 2]
        words = set(resolve._plain(text[:4 * _TITLE_WITHIN]).split())
        # A short name ("Li") must be a word of its own; a longer one may be run together.
        named = any((n in around) if len(n) >= 5 else (n in words) for n in names)
        if not (named or (not names and len(title) >= 30)):
            continue
        before, after = page[max(0, start - 60):start], page[end:end + 60]
        if _APPENDIX_BEFORE.search(before) or _APPENDIX_AFTER.match(after):
            return "appendix"
        if not resolve._REPLY_RE.search(record.title) and (
                _REPLY_BEFORE.search(before) or _REPLY_AFTER.match(after)):
            continue                               # a comment on the paper, not the paper
        return "paper"
    return None


def _names_authors(record: resolve.Record, text: str) -> bool:
    """Are two of the record's authors (or its only one) named at the top of the
    document? Enough for a PDF that arXiv itself stamped with the record's number:
    the title may have changed since, or before, the version the record describes."""
    top = text[:2 * _TITLE_WITHIN]
    page, words = _letters(top)[:_TITLE_WITHIN], set(resolve._plain(top).split())
    names = {n for s in record.surnames if len(n := _letters(s)) >= 2}
    found = sum((n in page) if len(n) >= 5 else (n in words) for n in names)
    return bool(names) and found >= min(2, len(names))


def _reading_from(record: resolve.Record, what: str):
    """The registry's facts in the shape of a reading, for the rest of the pipeline."""
    kind = ("chapter" if record.type in {"book-chapter", "reference-entry"}
            else "book" if record.type in {"book", "monograph", "edited-book", "reference-book"} else "paper")
    appendix = what == "appendix"
    return llm.Reading(
        kind="appendix" if appendix else kind,
        title=f"Online appendix for {record.title}" if appendix else record.title,
        appendix_to=record.title if appendix else None,
        authors=[llm.Author(given=a.get("given") or "", family=a.get("family") or "") for a in record.authors],
        year=record.year, venue=record.venue, volume=None, issue=None, pages=None,
        is_working_paper=not resolve.is_published(record),
        description=None, fields=[], methods=[], topics=[], confidence="high", notes=None)


def identify(cfg: Config, file_hash: str, rel: str, *, kind: str | None = None,
             hint_ids: dict[str, str] | None = None) -> tuple[dict | None, str | None]:
    """Identify a PDF without the model, by an identifier it prints (or that its
    name or the page it came from gives). Free; only the identifier, and then the
    registry's own title, is sent anywhere.

    Returns (read record, None), or (None, why not): then nothing is saved, and
    the file stays "not identified" for the model to read one day. Raises if a
    registry cannot be reached. `kind`: what the file's name suggests it is.
    """
    if kind in _NOT_PAPERS:
        return None, f"its name or folder suggests {kind.replace('-', ' ')}, not a paper"
    info = extract.read_pdf(cfg.absolute(rel))
    if info.error:
        return None, f"could not open the PDF ({info.error})"
    given = {**(hint_ids or {}), **naming.parse_filename(rel.rsplit("/", 1)[-1]).ids}
    ids = {**given, **info.ids}
    if (doi := ids.get("doi", "")).startswith("10.48550/arxiv."):    # arXiv's own DOIs are not in Crossref
        ids.setdefault("arxiv", doi.removeprefix("10.48550/arxiv."))
    usable = [k for k in ("doi", "nber", "arxiv", "jstor") if ids.get(k)]
    if not usable:
        return None, "no DOI, arXiv or NBER number is printed on its first pages"
    if _NOT_PAPER_RE.search(info.text[:_TITLE_WITHIN]) \
            or len({extract.clean_doi(d) for d in extract.DOI_RE.findall(info.text)}) > _MAX_DOIS:
        return None, "it looks like a list or notes about papers, not a paper"

    refused = None                                 # the first record that is not this document's
    for key in usable:
        record, _ = resolve.by_ids({key: ids[key]})
        if record is None or not record.title:
            continue
        what = _own_record(record, info.text) if info.has_text else "paper"
        retitled = (what is None and key == "arxiv" and ids[key] == info.arxiv_stamp
                    and _names_authors(record, info.text))
        if retitled:
            what = "paper"
        if what is None:
            label = {"doi": "DOI ", "arxiv": "arXiv ", "nber": "NBER w", "jstor": "JSTOR "}[key]
            refused = refused or (f"{label}{ids[key]} is registered as \"{record.title}\", "
                                  "and refs does not find that title and an author at the top of this PDF")
            continue
        result = _blank(file_hash, rel, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        info, {k: v for k, v in ids.items() if k == key or k not in usable})
        result["identified_by"] = "identifier"
        if not info.has_text:                      # a scan: only its name or its page says what it is
            result["issues"].append("a scan with no text: refs could not check that the title matches")
        read = _look_up(cfg, result, _reading_from(record, what), result["pdf"]["ids"], False)
        if not info.has_text and read["status"] == "verified":
            read["status"] = "needs-review"
            _save(cfg, read)
        if retitled:
            # The published version often has the title that is printed here; if so, all is well.
            match = (read["registry"] or {}).get("record")
            if match is None or _own_record(resolve.Record(**match), info.text) != "paper":
                read["status"] = "needs-review"
                read["issues"].append(f"arXiv {ids[key]} is this PDF's own number, but arXiv's title for it, "
                                      f"\"{record.title}\", is not the one printed here")
                _save(cfg, read)
        return read, None
    return None, refused or "the registries do not know the identifier it prints"
