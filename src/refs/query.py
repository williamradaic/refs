"""Small, deterministic judgements about a search query.

Questions answered from the words alone (no model, no index):

  * split()         which words are filters, and which are left out with a minus
  * years()         what `year:2010-2015` or `year:>2015` stands for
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


# --- Words, filters and what to leave out -------------------------------------------

# A minus in front leaves something out: -survey, -"field experiment", -author:smith, -#bets.
# The longer sign is what some keyboards and pasted text make of it, and how
# the command line passes one on (cli.main).
MINUS = ("-", "\u2212")
_QUOTE = re.compile('["“”„]')


def split(words: list[str]) -> tuple[list[str], dict]:
    """Separate free text from `key:value` filters. `#220a` names a project;
    several (`#220a #bets`) must all hold.

    What a minus leaves out is under the key "-": pairs of a filter's name
    ("" for a word) and its value. Between quotes everything is a word.
    """
    terms: list[str] = []
    filters: dict = {}
    without: list[tuple[str, str]] = []
    quoted = False                      # inside quotes that began in an earlier word
    phrase: list[str] | None = None     # the words of a phrase to leave out, while in it
    for word in words:
        closes = len(_QUOTE.findall(word)) % 2 == 1
        if phrase is not None:
            phrase.append(word)
            if closes:
                without.append(("", _QUOTE.sub("", " ".join(phrase))))
                phrase = None
            continue
        if quoted:
            terms.append(word)
            quoted = not closes
            continue
        minus = word.startswith(MINUS)
        bare = word[1:] if minus else word
        if minus and _QUOTE.match(bare):
            if closes:
                phrase = [bare]
            else:
                without.append(("", _QUOTE.sub("", bare)))
            continue
        key, sep, value = bare.partition(":")
        if len(bare) > 1 and bare.startswith("#"):
            name = bare[1:].lower()
            if minus:
                without.append(("collection", name))
            else:
                filters["collection"] = f"{filters['collection']},{name}" if "collection" in filters else name
        elif sep and value and key.isalpha():
            k = key.lower()
            if minus:
                without.append((k, value))
            elif k == "collection" and "collection" in filters:
                filters["collection"] = f"{filters['collection']},{value}"
            else:
                filters[k] = value
        elif minus:
            if not (sep and key.isalpha()):        # "-author:", with the name still to come
                without.append(("", bare))
        else:
            terms.append(word)
            quoted = closes
    if phrase:                                     # still being typed
        without.append(("", _QUOTE.sub("", " ".join(phrase))))
    without = [(key, " ".join(value.split())) for key, value in without if value.strip(' "#')]
    if without:
        filters["-"] = tuple(without)
    return terms, filters


def narrowed(filters: dict, more: dict) -> dict:
    """`filters` and `more` together: every project and negation of both, otherwise `more` wins."""
    both = {**filters, **more}
    if "collection" in filters and "collection" in more:
        both["collection"] = f"{filters['collection']},{more['collection']}"
    if "-" in filters and "-" in more:
        both["-"] = tuple(dict.fromkeys([*filters["-"], *more["-"]]))
    return both


def years(text: str) -> tuple[int, int] | None:
    """The first and last year a `year:` filter stands for: 2019, 2010-2015,
    2010-15, 2010-, -2015, >2015, <=2015. None while it is not finished."""
    asked = re.sub(r"[–—]|\.\.", "-", text.strip())
    first, last = 0, 9999
    if sign := re.fullmatch(r"([<>]=?)(\d{0,4})", asked):
        if len(sign[2]) < 4:
            return None
        year = int(sign[2])
        return {">": (year + 1, last), ">=": (year, last), "<": (first, year - 1), "<=": (first, year)}[sign[1]]
    ends = re.fullmatch(r"(\d{0,4})(?:(-)(\d{0,4}))?", asked)
    if not ends:
        raise ValueError(f"{text} is not a year: try year:2019, year:2010-2015 or year:>2015")
    start, dash, end = ends.groups()
    if not dash:
        return (int(start), int(start)) if len(start) == 4 else None
    if len(start) == 4 and end and len(end) == 2:  # 2010-15, and 1998-02
        end = str(int(start[:2] + end) + (100 if int(end) < int(start[2:]) else 0))
    if not (start or end) or any(part and len(part) < 4 for part in (start, end)):
        return None
    low, high = int(start or first), int(end or last)
    return min(low, high), max(low, high)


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
