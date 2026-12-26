"""BibTeX entries from works.

Written for biblatex with biber and UTF-8 input (the setup in tex-style/wrp.sty),
so accented letters are left as they are rather than turned into LaTeX escapes.
"""

from __future__ import annotations

import os
import re
import unicodedata

from . import latex, venues

_SPECIAL = str.maketrans({"&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_"})


def _tex(text: str) -> str:
    """Escape the characters that would break a .bib field (including unbalanced {/}/$)."""
    s = str(text).translate(_SPECIAL)
    if "{" not in s and "}" not in s and "$" not in s:
        return s
    # Find unbalanced braces and unescaped dollar signs.
    chars = list(s)
    open_braces: list[int] = []
    unbalanced: set[int] = set()
    dollars: list[int] = []
    i, n = 0, len(chars)
    while i < n:
        ch = chars[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            open_braces.append(i)
        elif ch == "}":
            if open_braces:
                open_braces.pop()
            else:
                unbalanced.add(i)
        elif ch == "$":
            dollars.append(i)
        i += 1
    unbalanced.update(open_braces)
    if len(dollars) % 2 == 1:
        unbalanced.update(dollars)
    if not unbalanced:
        return s
    return "".join(f"\\{ch}" if idx in unbalanced else ch for idx, ch in enumerate(chars))


# Acronyms or mixed-case tokens (US, GDP, AI, OLS, COVID-19, PhD, R&D, iPhone)
# that sentence-casing BibTeX/biblatex styles would otherwise lowercase.
_ACRONYM_WORD = re.compile(r"\$[^$\n]+\$|\{[^{}]*\}|[A-Za-z0-9&'-]+")


def _needs_bracing(word: str) -> bool:
    """True when a word contains an acronym (2+ uppercase letters) or internal capital."""
    letters = [ch for ch in word if ch.isalpha()]
    if len(letters) < 2:
        return False
    # Skip words that are already ALL CAPS only if the entire title isn't all caps (caller checks).
    if any(ch.isupper() for ch in letters[1:]):
        return True
    return False


def _protect_title(title: str) -> str:
    """Escape TeX specials and wrap acronyms/internal-cap tokens in `{...}`."""
    if not title:
        return ""
    # If the whole title is ALL CAPS, don't brace every word.
    alpha = [ch for ch in title if ch.isalpha()]
    if alpha and all(ch.isupper() for ch in alpha):
        return _tex(title)

    def repl(match: re.Match) -> str:
        tok = match.group(0)
        if tok.startswith("{") and tok.endswith("}"):
            return tok
        if tok.startswith("$") and tok.endswith("$"):
            return tok
        escaped = _tex(tok)
        return f"{{{escaped}}}" if _needs_bracing(tok) else escaped

    # Apply token bracing, escaping any remaining special characters outside tokens.
    out: list[str] = []
    pos = 0
    for m in _ACRONYM_WORD.finditer(title):
        if m.start() > pos:
            out.append(_tex(title[pos:m.start()]))
        out.append(repl(m))
        pos = m.end()
    if pos < len(title):
        out.append(_tex(title[pos:]))
    return "".join(out)


_ARXIV_DOI_RE = re.compile(r"10\.48550/arxiv\.(\S+)", re.I)


def _entry_type(meta: dict) -> str:
    kind, record_type = meta.get("kind"), meta.get("type") or ""
    if kind == "book":
        return "book"
    if record_type == "journal-article" and not meta.get("is_working_paper"):
        return "article"
    if record_type in {"book", "monograph", "edited-book", "reference-book"}:
        return "book"
    if record_type in {"book-chapter", "reference-entry"} or kind == "chapter":
        return "incollection"
    if record_type == "proceedings-article":
        return "inproceedings"
    if record_type == "dissertation":
        return "phdthesis"
    if record_type in {"report", "posted-content"} and meta.get("venue") is None and \
            (meta.get("doi") or "").startswith("10.3386/"):
        return "techreport"
    if record_type == "report" and (meta.get("venue") or meta.get("publisher")):
        return "techreport"
    # (OpenAlex calls some journal articles just that; with no journal it is a draft.)
    if record_type == "journal-article" or (record_type in {"article", "review", "letter"} and meta.get("venue")):
        return "article"
    return "unpublished" if venues.nature(meta) == venues.WORKING else "misc"


def _person(author: dict) -> str:
    """One name of an author field. An organisation is kept whole by braces:
    without them "Organisation for Economic Co-operation and Development" is
    read as two people."""
    family, given = _tex(author["family"]), _tex(author.get("given") or "")
    whole = " and " in f" {family} ".lower() or "," in family or (not given and " " in family.strip())
    if whole:
        family = f"{{{family}}}"
    if " and " in f" {given} ".lower():
        given = f"{{{given}}}"
    return f"{family}, {given}" if given else family


def _misc_fields(work: dict) -> list[tuple[str, str]]:
    """What a preprint, a website or an archive document needs to be found."""
    meta = work["meta"]
    what, venue = venues.nature(meta), meta.get("venue") or ""
    url = (work.get("user") or {}).get("source_url") or ""
    if what == venues.PREPRINT:
        if m := _ARXIV_DOI_RE.match(meta.get("doi") or ""):
            return [("howpublished", f"arXiv preprint arXiv:{m[1]}"), ("eprint", m[1]), ("archiveprefix", "arXiv")]
        return [("howpublished", ", ".join(p for p in ("Preprint", _tex(venue)) if p))]
    if what == venues.WEBSITE:
        return [("howpublished", _tex(venue) or "Website"), ("url", url)]
    return [("howpublished", _tex(venue)), ("note", "Archive document")]


def entry(work: dict, extra: list[tuple[str, str]] | None = None) -> str:
    """One BibTeX entry for a work. `extra` fields (name, value) go at the end
    as given, unescaped (library.bib's `file` and `keywords`)."""
    meta = work["meta"]
    kind = _entry_type(meta)
    fields: list[tuple[str, str]] = []

    authors = " and ".join(_person(a) for a in meta.get("authors") or [] if a.get("family"))
    if authors:
        fields.append(("author", authors))
    fields.append(("title", _protect_title(meta.get("title") or "")))
    if meta.get("year"):
        fields.append(("year", str(meta["year"])))

    doi = meta.get("doi") or ""
    if kind == "article":
        fields += [("journal", _tex(meta.get("venue") or ""))]
    elif kind in {"incollection", "inproceedings"}:
        fields += [("booktitle", _tex(meta.get("venue") or ""))]
    elif kind == "phdthesis":
        fields += [("school", _tex(meta.get("venue") or meta.get("publisher") or ""))]
    elif kind == "techreport" and not doi.startswith("10.3386/"):
        fields += [("institution", _tex(meta.get("venue") or meta.get("publisher") or "")),
                   ("number", _tex(meta.get("issue") or ""))]
    elif kind == "techreport":
        # NBER registers working paper NNNNN as DOI 10.3386/wNNNNN.
        fields += [("institution", "National Bureau of Economic Research"),
                   ("type", "Working Paper"), ("number", doi.rsplit("/w", 1)[-1])]
    elif kind == "misc":
        fields += _misc_fields(work)
    elif kind == "unpublished":
        fields.append(("note", _tex(meta.get("venue") or "Working paper")))

    for name, key in (("volume", "volume"), ("number", "issue"), ("publisher", "publisher")):
        if meta.get(key) and kind not in {"techreport", "unpublished", "misc", "phdthesis"} \
                and not (name == "publisher" and kind == "article"):
            fields.append((name, _tex(meta[key])))
    if meta.get("pages") and kind in {"article", "incollection", "inproceedings"}:
        fields.append(("pages", _PAGES_DASH_RE.sub("--", str(meta["pages"]))))
    if doi:
        fields.append(("doi", doi))            # verbatim: biblatex prints DOIs as-is
    fields += extra or []

    width = max(len(name) for name, _ in fields)
    body = ",\n".join(f"  {name:<{width}} = {{{value}}}" for name, value in fields if value)
    return f"@{kind}{{{work['citekey']},\n{body}\n}}"


# --- Appending to a project's .bib file --------------------------------------------
# A project's .bib is yours (and often also edited on Overleaf), so refs only
# ever adds entries at the end, and never one for a paper that is already in
# the file, whatever key it is under there.

_ENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.IGNORECASE)
# A field value in braces (two levels of nested braces allowed: {Garc{\'{\i}}a}) or in quotes.
_VALUE = r"\s*=\s*(\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}|\"(?:[^\"{}]|\{[^{}]*\})*\")"
_DOI_FIELD_RE = re.compile(rf"\bdoi{_VALUE}", re.IGNORECASE)
_TITLE_FIELD_RE = re.compile(rf"\btitle{_VALUE}", re.IGNORECASE)
_PAGES_DASH_RE = re.compile(r"\s*[-–]+\s*")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_DOI_LINK_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)")


def clean_doi(text: str) -> str:
    """A .bib file's DOI, however it is written: bare, as a link, with escapes."""
    return _DOI_LINK_RE.sub("", latex.verbatim(text).lower()).strip()


def _norm_title(title: str) -> str:
    """Lowercase letters and digits only: "{The} Case for {AI}" == "the case for ai".
    Accents go too, so an entry that spells them differently still matches."""
    if not title.isascii():
        title = "".join(ch for ch in unicodedata.normalize("NFKD", title) if not unicodedata.combining(ch))
    return _NON_ALNUM_RE.sub("", title.lower())


def read_entries(text: str) -> list[dict]:
    """The entries of a .bib file: key, DOI and title of each (as far as present)."""
    entries = []
    starts = list(_ENTRY.finditer(text))
    n_starts = len(starts)
    text_len = len(text)
    for n, match in enumerate(starts):
        if match.group(1).lower() in {"string", "comment", "preamble"}:
            continue
        start = match.end()
        end = starts[n + 1].start() if n + 1 < n_starts else text_len
        doi_m = _DOI_FIELD_RE.search(text, start, end)
        title_m = _TITLE_FIELD_RE.search(text, start, end)
        doi = (clean_doi(doi_m.group(1)[1:-1]) if doi_m else "") or None
        title = (_norm_title(latex.decode(title_m.group(1)[1:-1])) if title_m else "") or None
        entries.append({"key": match.group(2), "doi": doi, "title": title})
    return entries


def append(path, works: list[dict]) -> tuple[list[dict], list[tuple[dict, str]]]:
    """Add the works that are not in the .bib file yet, at its end.

    Returns (works added, [(work, key it already has in the file)]).
    """
    from pathlib import Path
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    entries = read_entries(text)
    # O(E + W) index lookup instead of O(W * (E + W)) linear scan.
    by_key: dict[str, str] = {}
    by_doi: dict[str, str] = {}
    by_title: dict[str, str] = {}
    for e in entries:
        k = e["key"]
        by_key.setdefault(k, k)
        if e["doi"]:
            by_doi.setdefault(e["doi"], k)
        if e["title"]:
            by_title.setdefault(e["title"], k)

    added, present = [], []
    for work in works:
        meta = work.get("meta") or {}
        ck = work["citekey"]
        doi = (meta.get("doi") or "").lower() or None
        title = _norm_title(meta.get("title") or "") or None
        key = by_key.get(ck) or (by_doi.get(doi) if doi else None) or (by_title.get(title) if title else None)
        if key:
            present.append((work, key))
            continue
        added.append(work)
        by_key.setdefault(ck, ck)
        if doi:
            by_doi.setdefault(doi, ck)
        if title:
            by_title.setdefault(title, ck)
    if added:
        block = "\n\n".join(entry(w) for w in added) + "\n"
        # Finish the file's last line if needed, then one blank line before the new entries.
        separator = ("" if not text or text.endswith("\n") else "\n") + ("\n" if text.strip() else "")
        size = path.stat().st_size if path.exists() else 0
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(separator + block)
        except OSError:                                    # a full disk: leave no half entry
            if path.exists():
                os.truncate(path, size)
            raise
    return added, present
