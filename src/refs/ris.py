"""RIS files: the exchange format of EndNote, Mendeley, Zotero, RefWorks and
most journal databases. Reading one gives the batch importer's entries
(batch.py), writing one gives a file those programs import.

A record runs from a `TY  - ` line to an `ER  - ` line, one field per line,
repeated for several authors. The format was never pinned down, so the reader
accepts what is really in circulation: several tags for the same thing (AU or
A1, T2 or JO), "841-890" as a start page, DOIs in the notes, no final ER.
"""

from __future__ import annotations

import html
import re
import unicodedata

from . import bib, bibfiles, venues

# --- Reading ----------------------------------------------------------------------------

_TAGS = ("TY ER A1 A2 A3 A4 AB AD AN AU AV BT C1 C2 C3 C4 C5 C6 C7 C8 CA CN CP CR CT CY DA DB DI DO DP DS ED EP ET "
         "ID IP IS J1 J2 JA JF JO KW L1 L2 L3 L4 LA LB LK M1 M2 M3 N1 N2 NO NV OP PB PMID PP PY RI RN RP SE SF SN SP "
         "ST SV T1 T2 T3 TA TI TT U1 U2 U3 U4 U5 U6 UR VL VO Y1 Y2").split()
# Two spaces, a dash and a space; one space where a web page has squeezed them.
_LINE = re.compile(rf"^\s*({'|'.join(_TAGS)})\s{{1,2}}-(?:\s+(.*))?$")
_START = re.compile(r"^[\s\ufeff]*TY\s{1,2}-\s+[A-Z]", re.MULTILINE)
_MARKUP = re.compile(r"</?[A-Za-z][^<>]*>")
_WS = re.compile(r"\s+")
_DOI_ALONE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:?\s*)?(10\.\d{4,9}/\S+)", re.IGNORECASE)
_SERIAL = re.compile(r"\d{4}-?\d{3}[\dXx]|(?:97[89])?\d{9}[\dXx]")          # an ISSN or ISBN
# An ID that reads like a citation key (Smith2020, BLP95) rather than a
# database's number for the record (ref1, SMITH2020123, 10.2307/2171802).
_NUMBERED = re.compile(r"(?:ref|reference|rec|record|cite|citation|id|item|entry)[-_.]?\d+", re.IGNORECASE)
_KEY = re.compile(r"(?!.*\d{5})[^\W\d_][\w.:+-]*")

# RIS type -> the registries' word for it. What is not here is a draft.
_TYPES = {
    **dict.fromkeys(("JOUR", "EJOUR", "JFULL", "MGZN", "NEWS", "ABST", "INPR"), "journal-article"),
    **dict.fromkeys(("BOOK", "EBOOK", "WHOLE", "CLSWK"), "book"),
    "EDBOOK": "edited-book",
    **dict.fromkeys(("CHAP", "ECHAP"), "book-chapter"),
    **dict.fromkeys(("ENCYC", "DICT"), "reference-entry"),
    **dict.fromkeys(("CONF", "CPAPER"), "proceedings-article"),
    **dict.fromkeys(("RPRT", "GOVDOC"), "report"),
    "THES": "dissertation",
    **dict.fromkeys(("ELEC", "WEB", "ICOMM"), "webpage"),
    "MANSCPT": "archive",
}


def is_ris(text: str) -> bool:
    return bool(_START.search(text))


def _records(text: str) -> list[dict[str, list[str]]]:
    """Each record's values by tag, in order. A line without a tag continues the one before."""
    found: list[dict[str, list[str]]] = []
    current: dict[str, list[str]] | None = None
    values: list[str] | None = None
    for line in text.lstrip("\ufeff").splitlines():
        if m := _LINE.match(line):
            tag, value = m.group(1), (m.group(2) or "").strip()
            if tag == "TY":
                current = {}
                found.append(current)
            elif tag == "ER":
                current = None
            values = None
            if current is not None:
                values = current.setdefault(tag, [])
                values.append(value)
        elif values and line.strip():
            values[-1] = f"{values[-1]} {line.strip()}".strip()
    return found


def _plain(text: str) -> str:
    """Publishers leave HTML in: <i>, &amp;. Accents come as one letter each."""
    text = _MARKUP.sub("", html.unescape(text))
    return unicodedata.normalize("NFC", _WS.sub(" ", text)).strip()


def _people(values: list[str]) -> list[dict]:
    """"Berry, Steven" and "King, Martin Luther, Jr."; a name without a comma is
    an organisation's, unless it starts with an initial."""
    out = []
    for name in (n for value in values for n in _plain(value).split(";")):
        family, *rest = [part.strip() for part in name.split(",")]
        given = ", ".join(part for part in rest if part)
        if not given and re.match(r"[^\W\d_]\.\s*\S", family):       # "S. T. Berry"
            given, _, family = family.rpartition(" ") if " " in family else family.rpartition(".")
        if family and family.lower().rstrip(".") not in {"et al", "others"}:
            out.append({"given": given, "family": family})
    return out


def _pages(start: str | None, end: str | None) -> str | None:
    start = re.sub(r"\s*[-–—]+\s*", "-", start or "")
    if not start or not end or "-" in start or end == start:
        return start or end or None
    return f"{start}-{end}"


def parse(text: str) -> list[dict]:
    """The records of an RIS file as raw import items (see batch.parse_bibtex)."""
    from . import capture

    items = []
    for fields in _records(text):
        def said(*tags: str) -> str | None:
            return next((v for tag in tags for raw in fields.get(tag, ()) if (v := _plain(raw))), None)

        ris_type = (said("TY") or "").upper()
        record_type = _TYPES.get(ris_type, "posted-content")
        if ris_type in {"GEN", "GENERIC"}:         # Crossref's word for a chapter, a database's for anything
            if said("VL", "IS"):
                record_type = "journal-article"
            elif said("T2", "BT") and said("SP"):
                record_type = "book-chapter"
        whole = record_type in {"book", "edited-book"}

        ids: dict[str, str] = {}
        if doi := bib.clean_doi(said("DO", "DI") or ""):
            ids["doi"] = doi
        # Older exports have the DOI among the notes; anything else there is not one.
        for value in (v for tag in ("M3", "L3", "N1", "ID", "AN") for v in fields.get(tag, ())):
            if m := _DOI_ALONE.fullmatch(_plain(value)):
                ids.setdefault("doi", bib.clean_doi(m.group(1)))
        links = [link for tag in ("UR", "LK", "L1", "L2") for value in fields.get(tag, ())
                 for link in html.unescape(value).split() if link.lower().startswith(("http://", "https://"))]
        for link in links:
            for name, value in capture.parse(link).ids.items():
                ids.setdefault(name, value)

        venue = None
        if not whole:
            venue = said(*(("T2", "BT", "JF", "JO") if record_type in {"book-chapter", "reference-entry"}
                           else ("T2", "JF", "BT", "C3", "JO", "T3") if record_type == "proceedings-article"
                           else ("T2", "JF", "T3") if record_type in {"report", "dissertation"}
                           else ("JF", "T2", "JO", "JA", "J2", "J1", "TA")))
        publisher = said("PB")
        if venue is None and record_type in {"report", "dissertation"}:      # its institution, its university
            venue, publisher = publisher, None
        issue = said("IS", "IP")
        if issue is None and record_type == "report":
            issue = next((v for v in (said("SN"), said("M1")) if v and not _SERIAL.fullmatch(v)), None)
        year = next((int(m.group(1)) for tag in ("PY", "Y1", "DA") for value in fields.get(tag, ())
                     if (m := re.match(r"\D*(\d{4})(?!\d)", value))), None)
        title = said("TI", "T1", "CT", *(("BT", "T2") if whole else ())) or ""
        key = said("ID")
        items.append({
            "raw": title or ids.get("doi") or (links[0] if links else "") or key or "(a record without a title)",
            "key": key if key and _KEY.fullmatch(key) and not _NUMBERED.fullmatch(key) else None,
            "title": title,
            "authors": _people(fields.get("AU") or fields.get("A1") or fields.get("ED") or fields.get("A2") or []),
            "year": year,
            "venue": venue,
            "volume": said("VL", "VO"),
            "issue": issue,
            "pages": _pages(said("SP", "PP"), said("EP")),
            "publisher": publisher,
            "abstract": said("AB", "N2"),
            "type": record_type,
            "typed": ris_type in _TYPES,
            "ids": ids,
            "url": links[0] if links else None,
            "files": bibfiles.links(fields.get("L1", [])),
            "topic": None,
        })
    return items


# --- Writing ----------------------------------------------------------------------------

_WRITTEN = {"article": "JOUR", "book": "BOOK", "incollection": "CHAP", "inproceedings": "CONF",
            "phdthesis": "THES", "techreport": "RPRT", "unpublished": "UNPB",
            venues.PREPRINT: "UNPB", venues.WEBSITE: "ELEC", venues.ARCHIVE: "MANSCPT"}
_NBER = re.compile(r"10\.3386/w(\d+)", re.IGNORECASE)


def entry(work: dict) -> str:
    """One work as an RIS record: the same facts, and the same reading of what
    kind of work it is, as its BibTeX entry."""
    meta = work["meta"]
    kind = bib._entry_type(meta)
    venue, publisher, number, doi = (meta.get(k) for k in ("venue", "publisher", "issue", "doi"))
    lines: list[tuple[str, object]] = [("TY", _WRITTEN[venues.nature(meta) if kind == "misc" else kind]), ("TI", meta.get("title"))]
    for author in meta.get("authors") or []:
        if author.get("family"):
            lines.append(("AU", ", ".join(p for p in (author["family"], author.get("given")) if p)))
    lines.append(("PY", meta.get("year")))
    if kind == "techreport" and (nber := _NBER.fullmatch(doi or "")):
        venue, publisher, number = "NBER Working Paper", "National Bureau of Economic Research", nber.group(1)
    elif kind in {"techreport", "phdthesis"} and not publisher:
        venue, publisher = None, venue                       # RIS has the institution as the publisher
    if kind != "book":
        lines.append(("T2", venue))
    lines.append(("VL", meta.get("volume")))
    lines.append(("SN" if kind == "techreport" else "IS", number))      # where a report's number goes
    if kind not in {"book", "phdthesis"}:
        first, *last = re.split(r"\s*[-–—]+\s*", str(meta.get("pages") or ""))
        lines += [("SP", first), ("EP", last[0])] if len(last) == 1 else [("SP", meta.get("pages"))]
    if kind != "article":
        lines.append(("PB", publisher))
    if kind == "misc" and not doi:
        lines.append(("UR", (work.get("user") or {}).get("source_url")))
    lines += [("DO", doi), ("ID", work["citekey"])]
    text = [f"{tag}  - {value}" for tag, raw in lines if (value := _WS.sub(" ", str(raw or "")).strip())]
    return "\n".join([*text, "ER  - "]) + "\n"


def dump(works: list[dict]) -> str:
    """An RIS file, with the line ends the format asks for."""
    return "\n".join(entry(w) for w in works).replace("\n", "\r\n")
