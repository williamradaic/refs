"""Read a PDF: its first pages of text and any identifier printed on them.

Nothing here guesses. An identifier (DOI, arXiv, NBER, SSRN, JSTOR) is either
printed on the opening pages or it is not; when it is, a registry can return
the paper's metadata exactly (see resolve.py).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# How much of the document is read. The model gets three pages (title, abstract,
# start of the introduction). Identifiers are taken from the first two only:
# further in, citations start to carry *other* papers' DOIs.
FIRST_PAGES = 3
ID_PAGES = 2
MAX_CHARS = 10000

# A DOI: "10.", a registrant number, a slash, then anything up to whitespace.
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>{}|\\^`]+)", re.IGNORECASE)
ARXIV_RE = re.compile(r"arXiv:\s?(\d{4}\.\d{4,5})", re.IGNORECASE)
# What arXiv prints in the margin of page 1 of its own PDFs: "arXiv:1608.00060v6
# [stat.ML] 12 Dec 2017". A citation has no version, category and full date together.
ARXIV_STAMP_RE = re.compile(r"arXiv:(\d{4}\.\d{4,5})v\d+\s+\[[\w.-]+\]\s+\d{1,2}\s+[A-Z][a-z]{2}\s+\d{4}")
NBER_URL_RE = re.compile(r"nber\.org/papers/w(\d{3,5})", re.IGNORECASE)
NBER_WP_RE = re.compile(r"Working Paper\s+(?:No\.?\s*)?(\d{3,5})\b", re.IGNORECASE)
_NBER_ORG_RE = re.compile(r"NBER|National Bureau of Economic")
SSRN_RE = re.compile(r"ssrn\.com/abstract(?:_id)?=(\d{5,9})|abstract_id=(\d{5,9})", re.IGNORECASE)
JSTOR_RE = re.compile(r"jstor\.org/stable/(\d{4,10})", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_WS_RE = re.compile(r"\s+")


def _mupdf():
    """Load PyMuPDF lazily so lightweight importers (capture, batch, ask) skip its cost."""
    from .reading import _mupdf as load_mupdf
    return load_mupdf()


@dataclass
class PdfInfo:
    """What was read from one PDF."""

    pages: int = 0
    text: str = ""                    # opening pages, whitespace collapsed
    has_text: bool = False            # False for scans without a text layer
    meta_title: str | None = None     # embedded metadata: often junk, never trusted alone
    meta_author: str | None = None
    ids: dict[str, str] = field(default_factory=dict)
    arxiv_stamp: str | None = None    # the arXiv number stamped on page 1: this PDF's own, not a cited one
    fingerprint: str | None = None    # stable across annotation: hash of the text
    first_page_png: bytes | None = None  # rendered on demand for scans without a text layer
    error: str | None = None


def clean_doi(raw: str) -> str:
    """Trim what the pattern over-captures: trailing punctuation, stray brackets."""
    doi = raw.rstrip(".,;:)]}>'\"")
    # "10.1257/aer.20220276)" inside brackets: drop an unmatched closing bracket.
    while doi.endswith(")") and doi.count("(") < doi.count(")"):
        doi = doi[:-1]
    return doi.lower()


def find_ids(text: str) -> dict[str, str]:
    """Identifiers printed in `text` (the opening pages of a PDF)."""
    ids: dict[str, str] = {}
    if m := DOI_RE.search(text):
        ids["doi"] = clean_doi(m.group(1))
    if m := ARXIV_RE.search(text):
        ids["arxiv"] = m.group(1)
    if m := NBER_URL_RE.search(text):
        ids["nber"] = m.group(1)
    elif (m := NBER_WP_RE.search(text)) and _NBER_ORG_RE.search(text):
        ids["nber"] = m.group(1)
    if m := SSRN_RE.search(text):
        ids["ssrn"] = m.group(1) or m.group(2)
    if m := JSTOR_RE.search(text):
        ids["jstor"] = m.group(1)
    return ids


def fingerprint(text: str) -> str | None:
    """A hash of the opening text with everything but letters and digits removed.

    Highlighting or annotating a PDF changes its bytes (so its SHA-256) but not
    its text, so this still matches the original.
    """
    letters = _NON_ALNUM_RE.sub("", text[:MAX_CHARS].lower())[:3000]
    if len(letters) < 200:           # too little text to be distinctive
        return None
    return hashlib.sha1(letters.encode()).hexdigest()


def clean_text(raw: str) -> str:
    """Normalise text taken from a PDF page.

    NFKC turns typeset ligatures back into letters ("ﬁ" -> "fi"); without it a
    DOI such as 10.1016/j.jfineco... is read with a character no registry knows.
    """
    if len(raw) > MAX_CHARS * 4:
        raw = raw[:MAX_CHARS * 4]
    text = unicodedata.normalize("NFKC", raw)
    return _WS_RE.sub(" ", text).strip()[:MAX_CHARS]


def read_pdf(path: Path, *, render_scan: bool = False, scan_dpi: int = 110) -> PdfInfo:
    """Open a PDF and collect the opening text, metadata and identifiers.

    When `render_scan=True` and the PDF has no text layer, renders page 1 in the
    same open handle so scanned PDFs are never opened twice.
    """
    info = PdfInfo()
    pymupdf = _mupdf()
    try:
        with pymupdf.open(path) as doc:
            info.pages = doc.page_count
            chunks = [doc[i].get_text() for i in range(min(FIRST_PAGES, doc.page_count))]
            id_text = clean_text(" ".join(chunks[:ID_PAGES]))
            rest_text = clean_text(" ".join(chunks[ID_PAGES:])) if len(chunks) > ID_PAGES else ""
            combined = f"{id_text} {rest_text}".strip()[:MAX_CHARS] if rest_text else id_text
            info.text = combined
            info.has_text = len(info.text) >= 200
            if render_scan and not info.has_text and doc.page_count > 0:
                info.first_page_png = doc[0].get_pixmap(dpi=scan_dpi).tobytes("png")
    except Exception as error:        # damaged or password-protected file
        info.error = f"{type(error).__name__}: {error}"
        return info

    info.ids = find_ids(id_text)
    if chunks and (m := ARXIV_STAMP_RE.search(chunks[0])):
        info.arxiv_stamp = info.ids["arxiv"] = m.group(1)    # rather than one cited above it
    info.fingerprint = fingerprint(info.text)
    return info


def first_page_png(path: Path, dpi: int = 110) -> bytes:
    """Render page 1 as a PNG image, for scans that have no text layer."""
    with _mupdf().open(path) as doc:
        if doc.page_count == 0:
            raise ValueError("PDF has no pages")
        return doc[0].get_pixmap(dpi=dpi).tobytes("png")
