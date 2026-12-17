"""BibTeX entries from works.

Written for biblatex with biber and UTF-8 input (the setup in tex-style/wrp.sty),
so accented letters are left as they are rather than turned into LaTeX escapes.
"""

from __future__ import annotations

import re

_SPECIAL = str.maketrans({"&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_"})


def _tex(text: str) -> str:
    """Escape the few characters that would break a .bib field."""
    return str(text).translate(_SPECIAL)


# Acronyms or mixed-case tokens (US, GDP, AI, OLS, COVID-19, PhD, R&D, iPhone)
# that sentence-casing BibTeX/biblatex styles would otherwise lowercase.
_ACRONYM_WORD = re.compile(r"\{[^{}]*\}|[A-Za-z0-9&'-]+")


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


def _entry_type(meta: dict) -> str:
    kind, record_type = meta.get("kind"), meta.get("type") or ""
    if kind == "book":
        return "book"
    if record_type == "journal-article" and not meta.get("is_working_paper"):
        return "article"
    if record_type in {"book", "monograph", "edited-book", "reference-book"}:
        return "book"
    if record_type == "book-chapter" or kind == "chapter":
        return "incollection"
    if record_type in {"report", "posted-content"} and meta.get("venue") is None and \
            (meta.get("doi") or "").startswith("10.3386/"):
        return "techreport"
    return "unpublished" if record_type != "journal-article" else "article"


def entry(work: dict, extra: list[tuple[str, str]] | None = None) -> str:
    """One BibTeX entry for a work. `extra` fields (name, value) go at the end
    as given, unescaped (library.bib's `file` and `keywords`)."""
    meta = work["meta"]
    kind = _entry_type(meta)
    fields: list[tuple[str, str]] = []

    authors = " and ".join(
        f"{a['family']}, {a['given']}" if a.get("given") else a["family"]
        for a in meta.get("authors") or [] if a.get("family")
    )
    if authors:
        fields.append(("author", _tex(authors)))
    fields.append(("title", _protect_title(meta.get("title") or "")))
    if meta.get("year"):
        fields.append(("year", str(meta["year"])))

    doi = meta.get("doi") or ""
    if kind == "article":
        fields += [("journal", _tex(meta.get("venue") or ""))]
    elif kind == "incollection":
        fields += [("booktitle", _tex(meta.get("venue") or ""))]
    elif kind == "techreport":
        # NBER registers working paper NNNNN as DOI 10.3386/wNNNNN.
        fields += [("institution", "National Bureau of Economic Research"),
                   ("type", "Working Paper"), ("number", doi.rsplit("/w", 1)[-1])]
    elif kind == "unpublished":
        fields.append(("note", _tex(meta.get("venue") or "Working paper")))

    for name, key in (("volume", "volume"), ("number", "issue"), ("publisher", "publisher")):
        if meta.get(key) and not (kind in {"techreport", "unpublished"}) \
                and not (name == "publisher" and kind == "article"):
            fields.append((name, _tex(meta[key])))
    if meta.get("pages") and kind in {"article", "incollection"}:
        fields.append(("pages", _PAGES_DASH_RE.sub("--", meta["pages"])))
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
# A field value in braces (one level of nested braces allowed) or in quotes.
_VALUE = r"\s*=\s*(\{(?:[^{}]|\{[^{}]*\})*\}|\"[^\"]*\")"
_DOI_FIELD_RE = re.compile(rf"\bdoi{_VALUE}", re.IGNORECASE)
_TITLE_FIELD_RE = re.compile(rf"\btitle{_VALUE}", re.IGNORECASE)
_PAGES_DASH_RE = re.compile(r"\s*[-–]+\s*")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")


def _norm_title(title: str) -> str:
    """Lowercase letters and digits only: "{The} Case for {AI}" == "the case for ai"."""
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
        doi = (doi_m.group(1)[1:-1].replace("{", "").replace("}", "").strip().lower()
               .removeprefix("https://doi.org/") if doi_m else "") or None
        title = (_norm_title(title_m.group(1)[1:-1].replace("{", "").replace("}", "").strip())
                 if title_m else "") or None
        entries.append({"key": match.group(2), "doi": doi, "title": title})
    return entries


def already_in(work: dict, entries: list[dict]) -> str | None:
    """The key under which a .bib file already holds this work, or None.

    Same key, same DOI, or the same title (ignoring case, braces and punctuation).
    """
    meta = work.get("meta") or {}
    doi = (meta.get("doi") or "").lower()
    title = _norm_title(meta.get("title") or "")
    citekey = work["citekey"]
    for existing in entries:
        if existing["key"] == citekey or (doi and existing["doi"] == doi) \
                or (title and existing["title"] == title):
            return existing["key"]
    return None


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
        with path.open("a", encoding="utf-8") as handle:
            handle.write(separator + block)
    return added, present
