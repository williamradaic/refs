"""What a search that finds nothing probably meant: "mortage" -> "mortgage".

Compared only with what the library has: the words of its papers' details, its
authors, tags and projects. A word is left alone when some paper has it, or a
word that begins with it.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable

from . import index, query


def _plain(text: str) -> str:
    """Lowercase and without accents, as the index keeps words."""
    apart = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in apart if not unicodedata.combining(c))


def distance(a: str, b: str, most: int) -> int:
    """How many letters to add, drop, change or swap with the next to turn `a`
    into `b`; `most` + 1 when it takes more."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before, row = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        older, before, row = before, row, [i]
        for j, y in enumerate(b, 1):
            cost = min(before[j] + 1, row[j - 1] + 1, before[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        if min(row) > most:
            return most + 1
    return min(row[-1], most + 1)


def nearest(word: str, known: Iterable[tuple[str, int]]) -> str | None:
    """The word of `known` (each with how often it is used) that `word` is most
    likely a slip for: one letter away, or two when it is long."""
    word_len = len(word)
    most = 1 if word_len < 8 else 2
    first_ch = word[:1]
    letters = tuple(dict.fromkeys(word))
    best = None
    for other, uses in known:
        if abs(len(other) - word_len) > most:
            continue
        missing = 0
        for ch in letters:
            if ch not in other:
                missing += 1
                if missing > most:
                    break
        if missing > most:
            continue
        away = distance(word, other, most)
        if away <= most:
            rank = (away, other[:1] != first_ch, -uses, other)
            if best is None or rank < best:
                best = rank
    return best[-1] if best else None


def _words(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    """Every word of the papers' details, and how many papers have it."""
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.search_words USING fts5vocab(main, search, row)")
    return [(term, uses) for term, uses in conn.execute("SELECT term, doc FROM temp.search_words")]


def _listed(conn: sqlite3.Connection, column: str) -> list[tuple[str, int]]:
    """The names in a column that holds lists: tags or collections."""
    uses: dict[str, int] = {}
    for (raw,) in conn.execute(f"SELECT {column} FROM files WHERE {column} IS NOT NULL"):
        for name in json.loads(raw or "[]"):
            uses[name.lower()] = uses.get(name.lower(), 0) + 1
    return list(uses.items())


def _slips(conn: sqlite3.Connection, terms: list[str], filters: dict) -> list[tuple[str, str]]:
    """(as typed, as probably meant) for each word or name the library does not have."""
    found = []
    known = None
    for term in terms:
        word = _plain(term.strip(".,;:!?()'\"“”„"))
        if len(word) < 4 or not re.fullmatch(r"[^\W\d_]+", word) or word in query.FILLER or query.abbreviation(term):
            continue
        known = known if known is not None else _words(conn)
        if not any(other.startswith(word) for other, _ in known) and (meant := nearest(word, known)):
            found.append((term, meant))
    author = filters.get("author", "")
    if len(author) >= 4:
        names = index.surnames(conn)
        if not any(author.lower() in name for name in names) and (meant := nearest(author.lower(), ((n, 1) for n in names))):
            found.append((f"author:{author}", f"author:{meant}"))
    if len(tag := filters.get("tag", "").lower().replace("-", " ")) >= 4:
        tags = [(name.replace("-", " "), uses) for name, uses in _listed(conn, "tags")]
        if not any(tag in name for name, _ in tags) and (meant := nearest(tag, tags)):
            found.append((f"tag:{filters['tag']}", f"tag:{meant.replace(' ', '-')}"))
    col_names = [n for n in filter(None, filters.get("collection", "").split(",")) if len(n) >= 4]
    if col_names:
        names = _listed(conn, "collections")
        names += [(n.rsplit("/", i)[0], 1) for n, _ in names for i in range(1, n.count("/") + 1)]
        known_cols = {n for n, _ in names}
        for name in col_names:
            if name not in known_cols and (meant := nearest(name, names)):
                found.append((f"#{name}", f"#{meant}"))
    return found


def better(conn: sqlite3.Connection, typed: list[str], results: list[dict],
           keep: Callable[[dict], bool] = lambda item: True, within: dict | None = None) -> dict | None:
    """What a search probably meant, as {"query": all of it, "words": the ones
    that change}, when it found no paper with the words typed and this finds
    some (that pass `keep`). Papers found by meaning alone do not count as found.
    `within`: more filters that hold, but were not typed."""
    if any(item.get("match") != "meaning" for item in results):
        return None
    terms, filters = query.split(typed)
    if query.phrases(terms)[1]:                      # between quotes: exactly that
        return None
    slips = {word.lower(): meant for word, meant in _slips(conn, terms, filters)}
    if not slips:
        return None
    words = [slips.get(word.lower(), word) for word in typed]
    terms, filters = query.split(words)
    if not any(keep(item) for item in index.search(conn, terms, query.narrowed(filters, within or {}), limit=None)):
        return None
    return {"query": " ".join(words), "words": list(slips.values())}
