"""Small, deterministic judgements about a search query.

Three questions, answered from the words alone (no model, no index):

  * abbreviation()  what a field or method abbreviation ("IO", "RDD") stands for
  * is_lookup()     is a word an identifier (citekey, DOI, NBER number, initials)
                    rather than an ordinary word?
  * sentence_like() does the query read like a description of a paper
                    ("IO paper on ice cream") rather than a lookup ("blp 1995")?

ask.py uses sentence_like() as the first of its two signals for sending a
search to the model (ask.py); index.py uses abbreviation() and is_lookup() to shape the search.
"""

from __future__ import annotations

import re

# --- Abbreviations ------------------------------------------------------------------

# What economists abbreviate. Matching ignores case, except for the entries in
# UPPERCASE_ONLY, which are also ordinary English words ("be", "did") and are
# expanded only when typed in capitals ("BE", "DiD").
ABBREVIATIONS = {
    "io": "industrial organization",
    "pf": "public finance",
    "pe": "public economics",
    "be": "behavioral economics",
    "macro": "macroeconomics",
    "micro": "microeconomics",
    "metrics": "econometrics",
    "dev": "development economics",
    "did": "difference-in-differences",
    "rd": "regression discontinuity",
    "rdd": "regression discontinuity",
    "iv": "instrumental variables",
    "rct": "randomized controlled trial",
    "ge": "general equilibrium",
    "dsge": "dynamic stochastic general equilibrium",
    "ui": "unemployment insurance",
    "eitc": "earned income tax credit",
    "blp": "Berry Levinsohn Pakes demand estimation",
}
UPPERCASE_ONLY = {"be", "did", "pe", "dev", "ge"}


def abbreviation(word: str) -> str | None:
    """The expansion of one word, or None if it is not an abbreviation we know."""
    key = word.lower()
    if key not in ABBREVIATIONS:
        return None
    if key in UPPERCASE_ONLY and not any(c.isupper() for c in word):
        return None
    return ABBREVIATIONS[key]


# --- Identifiers ----------------------------------------------------------------------

_ID_PATTERNS = [
    re.compile(r"^[a-z'\-]+\d{4}[a-z]*$", re.I),     # citekey: odonoghue2006optimal, BLP95-style keys too
    re.compile(r"^[a-z]+\d{2}$", re.I),               # short project keys: blp95, dk11
    re.compile(r"^10\.\d{4,}/\S+$"),                  # DOI
    re.compile(r"^w\d{4,5}$", re.I),                  # NBER working paper
    re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$"),           # arXiv
    re.compile(r"^(18|19|20)\d{2}$"),                 # a year
]
_VOWELS = frozenset("aeiouy")


def strip_force(words: list[str]) -> tuple[list[str], bool]:
    """A leading "?" (alone or on the first word) means: ask, whatever the signals say."""
    if words and words[0].startswith("?"):
        first = words[0][1:]
        return ([first] if first else []) + words[1:], True
    return words, False


def is_lookup(word: str, surnames: set[str] | frozenset[str] = frozenset()) -> bool:
    """Is this word an identifier or a name rather than an ordinary word?

    `surnames` is the set of author surnames in the library (lowercase), so
    that "chetty" counts as a name and not as a word to understand.
    """
    w = word.lower().strip(".,;:!?\"'()")
    if not w:
        return True
    if w in surnames:
        return True
    # Every pattern in _ID_PATTERNS requires a digit: skip them on pure words.
    if not w.isalpha() and any(p.match(w) for p in _ID_PATTERNS):
        return True
    # Author initials ("blp", "ddk"): short and without vowels.
    return 2 <= len(w) <= 5 and w.isalpha() and _VOWELS.isdisjoint(w)


# --- Quotes -----------------------------------------------------------------------

def phrases(terms: list[str]) -> tuple[list[str], bool]:
    """Words between quotes as one term, to be found as they stand; and whether
    there were any. An open quote runs to the end: you may still be typing."""
    out, inside, quoted = [], None, False
    for piece in re.split(r'(["“”„])', " ".join(terms)) if any(re.search('["“”„]', t) for t in terms) else ():
        if piece and piece in '"“”„':
            inside = None if inside is not None else True
        elif inside:
            if phrase := " ".join(piece.split()):
                out.append(phrase)
                quoted = True
        else:
            out += piece.split()
    return (out, True) if quoted else (terms, False)


# --- Does the query describe a paper? ---------------------------------------------

# Words people use when describing rather than naming ("the paper on ...").
FILLER = {
    "paper", "papers", "article", "study", "one", "about", "on", "that", "which",
    "where", "with", "the", "a", "an", "of", "for", "in", "by", "some", "using",
    "shows", "showing", "finds", "find", "looks", "at", "how", "why", "what",
    "whether", "is", "was", "and", "to", "from",
}


def sentence_like(terms: list[str], surnames: set[str] | frozenset[str] = frozenset()) -> bool:
    """True when the query reads like a description, not a lookup.

    It needs at least two content words (neither identifiers, names, nor
    describing words), and either three words in all or a describing word
    such as "on" or "about": "IO paper on ice cream" and "salience tax
    experiment" qualify; "blp", "chetty 2009", "present bias" do not.
    """
    words = [stripped for t in terms if (stripped := t.lstrip("?"))]
    content = 0
    has_filler = False
    for w in words:
        wl = w.lower()
        if wl in FILLER:
            has_filler = True
        elif not is_lookup(w, surnames):
            content += 1
    return content >= 2 and (len(words) >= 3 or has_filler)
