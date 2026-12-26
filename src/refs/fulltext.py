"""Search inside the PDFs: the text of every page, and the sentence that matches.

Everything stays on this computer: the text is read with PDFium (pdf.py), kept
in the index, and never sent anywhere, so confidential folders are searched too.

  texts        one row per page: its text (compressed), and whether it lies in
               the list of references
  texts_index  the full-text index over them. It holds no text of its own
               (`content=''`), so a page is stored once; taking one out needs
               the exact text that went in, which `texts` has
  texts_done   one row per PDF read, by content hash, so each is read once

`Reader` fills these in the background after each pass of the watcher, and
`refs scan` does it itself. index.search asks `find` which PDFs hold the words,
and `show` picks the sentence for the results that are shown.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
import unicodedata
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING

from . import pdf, query, storage

if TYPE_CHECKING:
    from .config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS texts (
    id        INTEGER PRIMARY KEY,
    hash      TEXT NOT NULL,
    page      INTEGER NOT NULL,         -- from 1
    reference INTEGER NOT NULL,         -- 1 = inside the list of references
    body      BLOB NOT NULL             -- the text as indexed, compressed with zlib
);
CREATE INDEX IF NOT EXISTS texts_hash ON texts(hash);
CREATE VIRTUAL TABLE IF NOT EXISTS texts_index USING fts5(
    body, content = '', tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS texts_done (
    hash    TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    pages   INTEGER NOT NULL,
    why     TEXT                        -- why there is nothing to search: 'scan' (pictures
);                                      --   of pages, without text), or what is wrong with it
"""

# Raised when text is read differently, so that every PDF is read again.
VERSION = 1

# A PDF is open this many pages at a time: other PDFs wait while one is (pdf.py).
PAGES_AT_ONCE = 25
# Fewer letters than this a page, and the PDF is a scan.
SCAN_LETTERS = 40
# Results that only mention the words inside: never more than this.
SHOWN = 100
# A page where the words stand together, or near each other, counts this much more;
# one in the list of references, this much less.
TOGETHER, NEAR, NEAR_WORDS, IN_REFERENCES = 4.0, 2.0, 12, 0.2


# --- The text of a PDF ------------------------------------------------------------------

_LIGATURES = {0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi", 0xFB04: "ffl", 0xFB05: "st",
              0xFB06: "st", 0xAD: None, 0: None}
_BROKEN = re.compile(r"([^\W\d_]+)-[ \t]{0,4}\n[ \t]{0,4}([^\W\d_]+)")
# (Bounded, and kept to one line: a page of dots would otherwise take seconds.)
_REFERENCES = re.compile(r"^[^\w\n]{0,6}(?:\d{1,2}[^\w\n]{1,4})?(?:references|bibliography|works cited|literature cited)"
                         r"[^\w\n]{0,6}$", re.I | re.M)
_AFTER_REFERENCES = re.compile(r"^[^\w\n]{0,6}(?:(?:online|internet|supplementary|technical)[ ]+)?append(?:ix|ices)\b"
                               r"|^[^\w\n]{0,6}(?:figures|tables)[^\w\n]{0,6}$", re.I | re.M)
_YEAR = re.compile(r"(?<!\d)(?:18|19|20)\d\d(?!\d)")
# What some LaTeX fonts leave of "ff" and of "ü" and "é".
_ODD_FF = re.compile(r"(?<=[A-Za-z])\u21b5|\b\u21b5(?=[a-z])")
_LOOSE_ACCENT = re.compile(r"(?<=[^\W\d_])([\u00a8\u00b4])([A-Za-z])")
_ACCENTS = {"\u00a8": "\u0308", "\u00b4": "\u0301"}


def _letters(page: str) -> str:
    page = _ODD_FF.sub("ff", page.translate(_LIGATURES))
    page = _LOOSE_ACCENT.sub(lambda m: m[2] + _ACCENTS[m[1]], page)
    return unicodedata.normalize("NFC", page)


def tidy(pages: list[str]) -> list[str]:
    """Pages as they are kept: ligatures as letters, broken words whole again,
    and a line break only where a heading or a paragraph ends."""
    pages = [_letters(page) for page in pages]
    # "well-\nknown" keeps its hyphen if the paper writes it so elsewhere.
    whole = {word.lower() for page in pages for word in re.findall(r"[^\W\d_]+-[^\W\d_]+", page)}

    def join(m: re.Match) -> str:
        first, second = m[1], m[2]
        keep = second[0].isupper() or f"{first}-{second}".lower() in whole
        return f"{first}-{second}" if keep else first + second

    return [_flow(_BROKEN.sub(join, page)) for page in pages]


def _flow(page: str) -> str:
    lines = [" ".join(line.split()) for line in page.split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    short = 0.6 * median(map(len, lines))
    out = []
    for line in lines:
        out.append(line)
        out.append("\n" if len(line) < short else " ")
    return "".join(out).strip()


def _in_references(raw: list[str]) -> set[int]:
    """The pages (from 0) that are mostly the list of references: from the one
    with its heading, if that is near the top, as long as they are full of years."""
    start = next((n for n in range(len(raw) - 1, len(raw) // 3 - 1, -1) if _REFERENCES.search(raw[n])), None)
    if start is None:
        return set()
    end = next((n for n in range(start + 1, len(raw)) if _AFTER_REFERENCES.search(raw[n])
                or len(_YEAR.findall(raw[n])) < 5), len(raw))
    near_top = _REFERENCES.search(raw[start]).start() < len(raw[start]) / 3
    return set(range(start if near_top else start + 1, end))


def read(path: Path) -> list[str]:
    """Each page's text, as PDFium gives it. PdfError when the PDF cannot be read."""
    raw: list[str] = []
    count = 1
    while len(raw) < count:
        with pdf.open(path) as doc:
            count = doc.page_count
            for number in range(len(raw), min(count, len(raw) + PAGES_AT_ONCE)):
                try:
                    raw.append(doc.text(number))
                except pdf.PdfError:            # one damaged page: the others can be read
                    raw.append("")
        time.sleep(0.002)                       # let whoever waits for a PDF have it
    return raw


# --- Keeping it in the index --------------------------------------------------------------

def _begin(conn: sqlite3.Connection) -> None:
    """Take the index for writing before reading what is to be replaced: `refs
    scan` and the watcher may be at the same PDF."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def forget(conn: sqlite3.Connection, file_hash: str) -> None:
    """Take a PDF's text out of the index."""
    _begin(conn)
    conn.executemany("INSERT INTO texts_index (texts_index, rowid, body) VALUES ('delete', ?, ?)",
                     [(row["id"], _unpack(row["body"])) for row in
                      conn.execute("SELECT id, body FROM texts WHERE hash=?", (file_hash,)).fetchall()])
    conn.execute("DELETE FROM texts WHERE hash=?", (file_hash,))
    conn.execute("DELETE FROM texts_done WHERE hash=?", (file_hash,))


def store(conn: sqlite3.Connection, file_hash: str, raw: list[str], why: str | None = None) -> None:
    """Put a PDF's pages into the index, in place of what was there."""
    if why is None and (not raw or sum(len(page.strip()) for page in raw) < SCAN_LETTERS * len(raw)):
        why = "scan"
    references = _in_references(raw)
    forget(conn, file_hash)
    for number, body in enumerate(tidy(raw)):
        if body:
            row = conn.execute("INSERT INTO texts (hash, page, reference, body) VALUES (?,?,?,?)",
                               (file_hash, number + 1, int(number in references), zlib.compress(body.encode())))
            conn.execute("INSERT INTO texts_index (rowid, body) VALUES (?,?)", (row.lastrowid, body))
    conn.execute("INSERT INTO texts_done (hash, version, pages, why) VALUES (?,?,?,?)",
                 (file_hash, VERSION, len(raw), why))


def _unpack(body: bytes) -> str:
    return zlib.decompress(body).decode()


# Papers, their appendices, and PDFs not identified yet; not what was set aside as no paper.
_WANTED = """SELECT hash FROM files WHERE (work_id IS NOT NULL OR status IS NULL)
             AND hash IN (SELECT hash FROM paths)"""


def waiting(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """The PDFs whose text is not in the index yet: {hash: its paths}."""
    found: dict[str, list[str]] = {}
    for row in conn.execute(f"SELECT hash, path FROM paths WHERE hash IN ({_WANTED}) AND hash NOT IN "
                            "(SELECT hash FROM texts_done WHERE version=?) ORDER BY path", (VERSION,)):
        found.setdefault(row["hash"], []).append(row["path"])
    return found


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many PDFs can be searched inside, have no text to search, and wait."""
    done = conn.execute("SELECT COUNT(*) - COUNT(why), COUNT(why) FROM texts_done").fetchone()
    return {"searchable": done[0], "without_text": done[1], "waiting": len(waiting(conn))}


def refresh(cfg: Config, conn: sqlite3.Connection, *, progress: Callable[[int, int], None] | None = None,
            halted: Callable[[], bool] = lambda: False) -> int:
    """Read the PDFs that are new, and forget those that are gone. Each PDF is
    saved by itself, so this can stop anywhere, and never holds the index for
    long. Returns how many were read."""
    gone = conn.execute(f"SELECT hash FROM texts_done WHERE hash NOT IN ({_WANTED})").fetchall()
    for (file_hash,) in gone:
        forget(conn, file_hash)
        conn.commit()
    todo = waiting(conn)
    count = 0
    for n, (file_hash, paths) in enumerate(todo.items()):
        if halted():
            break
        if progress:
            progress(n, len(todo))
        for rel in paths:
            path = cfg.absolute(rel)
            try:
                if getattr(os.lstat(path), "st_flags", 0) & storage.SF_DATALESS:
                    continue                    # online only: reading it would download it
                raw, why = read(path), None
            except OSError:
                continue                        # gone, or not allowed: tried again next time
            except pdf.PdfError as error:
                raw, why = [], str(error)
            store(conn, file_hash, raw, why)
            conn.commit()
            count += 1
            break
    if progress and todo:
        progress(len(todo), len(todo))
    return count


class Reader:
    """Runs `refresh` in the background after a `poke()`, for the one process
    per computer that watches the folders (watch.py). The library can be used
    meanwhile: what is read so far is found."""

    def __init__(self, cfg: Config, *, log: Callable[[str], None] | None = None) -> None:
        self.cfg = cfg
        self.progress: dict | None = None       # {"done", "total"} while it reads
        self._log = log or (lambda message: None)
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None

    def poke(self) -> None:
        self._wake.set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="refs-fulltext", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def run_once(self) -> int:
        from . import index                     # it uses this module too
        conn = index.connect(self.cfg)
        try:
            return refresh(self.cfg, conn, progress=self._at, halted=self._halt.is_set)
        finally:
            conn.close()
            self.progress = None

    def _at(self, done: int, total: int) -> None:
        self.progress = {"done": done, "total": total}

    def _loop(self) -> None:
        while True:
            self._wake.wait()
            if self._halt.is_set():
                return
            self._wake.clear()
            try:
                if count := self.run_once():
                    self._log(f"read the text of {count} PDF{'s' if count != 1 else ''} for search")
            except Exception as error:          # noqa: BLE001 (tried again after the next pass)
                self._log(f"reading the text of PDFs failed: {type(error).__name__}: {error}")


# --- Finding ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Hit:
    """The best page of one PDF for a search."""

    hash: str
    row: int                                    # texts.id
    page: int
    score: float
    pages: int = 1                              # how many of its pages have the words


@dataclass(frozen=True)
class _Word:
    """One word (or quoted phrase) of a search, as its parts: what the index
    calls words. The start of a longer word is enough ("auction" finds
    "auctions"), but not for a short one ("tax" is not "taxi")."""

    parts: tuple[str, ...]
    full: tuple[str, ...] = ()                  # what it abbreviates, if anything

    @property
    def open(self) -> bool:
        return len(self.parts[-1]) >= 4 and not self.parts[-1].isdigit()

    @property
    def quoted(self) -> str:
        return f'"{" ".join(self.parts)}"' + ("*" if self.open else "")


def _words(terms: Iterable[str], economics: bool) -> list[_Word]:
    """The words to look for: without those that only describe ("paper", "on"),
    and none when what is left is too little to look for ("a", "2009")."""
    terms = [t for t in terms if t.lower() not in query.FILLER]
    found = []
    for term in terms:
        if parts := _parts(term):
            full = query.abbreviation(term) if economics else None
            found.append(_Word(parts, _parts(full) if full else ()))
    enough = any(w.full or any(len(p) >= 3 and not p.isdigit() for p in w.parts) for w in found)
    return found if enough else []


def _parts(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", _fold(text)))


def _matching(words: list[_Word]) -> str:
    return " AND ".join(f'({w.quoted} OR "{" ".join(w.full)}")' if w.full else w.quoted for w in words)


def _pages(conn: sqlite3.Connection, words: list[_Word], hashes: Iterable[str] | None = None) -> list[tuple]:
    """(score, id, hash, page) of every page with all the words."""
    if not words:
        return []
    hashes_list = list(hashes) if hashes is not None else None
    if hashes_list is not None and not hashes_list:
        return []
    ph = ",".join("?" * len(hashes_list)) if hashes_list is not None else ""
    closer: dict[int, float] = {}
    if len(words) > 1:
        near = f"NEAR({' '.join(w.quoted for w in words)}, {NEAR_WORDS})"
        last = words[-1]
        together = _Word(tuple(p for w in words[:-1] for p in w.parts) + last.parts).quoted
        if hashes_list is not None:
            near_sql = (f"SELECT texts_index.rowid FROM texts_index "
                        f"JOIN texts t ON t.id = texts_index.rowid "
                        f"WHERE texts_index MATCH ? AND t.hash IN ({ph})")
        else:
            near_sql = "SELECT rowid FROM texts_index WHERE texts_index MATCH ?"
        for expression, factor in ((near, NEAR), (together, TOGETHER)):
            near_params = (expression, *hashes_list) if hashes_list is not None else (expression,)
            for (row,) in conn.execute(near_sql, near_params):
                closer[row] = factor
    sql = ("SELECT t.id, t.hash, t.page, t.reference, -bm25(texts_index) AS score "
           "FROM texts_index JOIN texts t ON t.id = texts_index.rowid WHERE texts_index MATCH ?")
    params: list = [_matching(words)]
    if hashes_list is not None:
        sql += f" AND t.hash IN ({ph})"
        params += hashes_list
    return [(score * closer.get(row, 1.0) * (IN_REFERENCES if reference else 1.0), row, file_hash, page)
            for row, file_hash, page, reference, score in conn.execute(sql, params)]


def find(conn: sqlite3.Connection, terms: list[str], *, economics: bool = True) -> dict[str, Hit]:
    """The PDFs that have all the words on one page: {hash: its best page}."""
    best: dict[str, tuple] = {}
    pages: dict[str, int] = {}
    for found in _pages(conn, _words(terms, economics)):
        file_hash = found[2]
        pages[file_hash] = pages.get(file_hash, 0) + 1
        if file_hash not in best or (found[0], -found[3]) > (best[file_hash][0], -best[file_hash][3]):
            best[file_hash] = found
    return {h: Hit(h, row, page, score, pages[h]) for h, (score, row, _, page) in best.items()}


def show(conn: sqlite3.Connection, terms: list[str], items: list[dict], *, economics: bool = True) -> tuple[list[dict], int]:
    """Results as they are shown: the ones found only inside their PDF get the
    sentence and its place (`passage`), and are kept to the best SHOWN. Also
    returns how many those were before."""
    inside = [i for i in items if i.get("match") == "text"]
    dropped = {id(i) for i in inside[SHOWN:]}
    shown = inside[:SHOWN]
    words = _words(query.phrases(terms)[0], economics)
    if shown:
        tuples = [(item["inside"].score, item["inside"].row, item["inside"].hash, item["inside"].page) for item in shown]
        built = _passages(conn, words, tuples, lead=40)
        for item, p in zip(shown, built):
            item["passage"] = p | {"pages": item["inside"].pages}
    kept = [i for i in items if id(i) not in dropped]
    for item in kept:
        item.pop("inside", None)
    return kept, len(inside)


def of_paper(conn: sqlite3.Connection, terms: list[str], unit: str, *, economics: bool = True, limit: int = 6) -> dict:
    """The best passages of one paper (a work's id, or the hash of a PDF not
    identified), in the order of its pages, then those of its appendices; and
    on how many pages the words are. Of several copies or versions, the one
    that matches best speaks for all."""
    hashes = conn.execute("SELECT hash, appendix IS NOT NULL FROM files WHERE (work_id=? OR hash=?) "
                          "AND hash IN (SELECT hash FROM paths)", (unit, unit)).fetchall()
    appendix = {h: bool(extra) for h, extra in hashes}
    words = _words(query.phrases(terms)[0], economics)
    found = _pages(conn, words, appendix) if appendix else []
    if found:
        found_hashes = list({p[2] for p in found})
        ph = ",".join("?" * len(found_hashes))
        library = {h for (h,) in conn.execute(f"SELECT hash FROM paths WHERE area='library' AND hash IN ({ph})", found_hashes)}
    else:
        library = set()
    paper = max((p for p in found if not appendix[p[2]]), key=lambda p: (p[0], p[2] in library), default=None)
    found = [p for p in found if appendix[p[2]] or (paper is not None and p[2] == paper[2])]
    best = sorted(found, key=lambda p: (-p[0], p[3]))[:limit]
    ordered = sorted(best, key=lambda p: (appendix[p[2]], p[2], p[3]))
    return {"pages": len(found), "passages": _passages(conn, words, ordered, lead=140)}


def _passages(conn: sqlite3.Connection, words: list[_Word], items: list[tuple], *, lead: int) -> list[dict]:
    if not items:
        return []
    row_ids = list({row for _, row, _, _ in items})
    file_hashes = list({file_hash for _, _, file_hash, _ in items})
    bodies = {
        r["id"]: r["body"]
        for r in conn.execute(f"SELECT id, body FROM texts WHERE id IN ({','.join('?' * len(row_ids))})", row_ids)
    }
    where_by_hash: dict[str, tuple[str, str | None]] = {}
    for r in conn.execute(
        f"SELECT p.hash, p.path, f.appendix FROM paths p JOIN files f ON f.hash = p.hash "
        f"WHERE p.hash IN ({','.join('?' * len(file_hashes))}) ORDER BY p.area <> 'library', p.path",
        file_hashes,
    ):
        where_by_hash.setdefault(r["hash"], (r["path"], r["appendix"]))
    patterns = _compiled(words)
    out = []
    for _, row, file_hash, page in items:
        body = bodies.get(row)
        where = where_by_hash.get(file_hash)
        out.append({
            "page": page,
            "path": where[0] if where else None,
            "appendix": where[1] if where else None,
            "parts": passage(_unpack(body), words, lead=lead, _patterns=patterns) if body else [],
        })
    return out


def _passage(conn: sqlite3.Connection, words: list[_Word], found: tuple, *, lead: int) -> dict:
    return _passages(conn, words, [found], lead=lead)[0]


# --- The sentence -----------------------------------------------------------------------------

class _Fold(dict):
    """For str.translate: every character as one plain lowercase letter, so that
    places in the folded text are places in the text."""

    def __missing__(self, code: int) -> str:
        plain = unicodedata.normalize("NFKD", chr(code))[0].lower()
        self[code] = plain if len(plain) == 1 else chr(code)
        return self[code]


_folded = _Fold()
_END = re.compile(r"\n|(?<=[.!?])[\"'”’)\]]*\s+(?=[\"'“‘(\[]*[A-Z0-9])")
# A full stop after these does not end a sentence, nor after an initial ("J. Tirole").
_GOES_ON = re.compile(r"(?:^|[\s(\[])(?:[A-Z]|et al|e\.g|i\.e|cf|vs|figs?|eqs?|no|nos|pp?|vol|secs?|ch|eds?|dr|mr|ms|mrs|prof|st"
                      r"|jr|approx|resp|see|theorems?|props?|defs?|assn)\.$", re.I)
LONGEST = 320


def _fold(text: str) -> str:
    return text.lower() if text.isascii() else text.translate(_folded)


def _sentences(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for m in _END.finditer(text):
        if m[0] != "\n" and _GOES_ON.search(text[max(0, m.start() - 12):m.start()]):
            continue
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return [(a, b) for a, b in spans if b > a]


def _pattern(parts: tuple[str, ...], is_open: bool) -> str:
    return r"[\W_]+".join(map(re.escape, parts)) + (r"[^\W_]*" if is_open else "")


def _compiled(words: list[_Word]) -> list[re.Pattern[str]]:
    patterns = []
    for word in words:
        either = [_pattern(word.parts, word.open), *([_pattern(word.full, False)] if word.full else [])]
        patterns.append(re.compile(rf"(?<![^\W_])(?:{'|'.join(either)})(?![^\W_])"))
    return patterns


def passage(text: str, words: list[_Word], *, lead: int,
            _patterns: list[re.Pattern[str]] | None = None) -> list[str]:
    """The sentence that says it, as parts: plain, matched, plain, matched, ...
    When the match comes late, the start is cut, to `lead` characters before it."""
    plain = _fold(text)
    spots: list[tuple[int, int, int]] = []              # start, end, which word
    for n, pat in enumerate(_patterns if _patterns is not None else _compiled(words)):
        for m in pat.finditer(plain):
            spots.append((m.start(), m.end(), n))
    if not spots:
        return [text[:LONGEST]]
    spots.sort()

    def worth(span: tuple[int, int]) -> tuple:
        here = [n for a, b, n in spots if a < span[1] and b > span[0]]
        return len(set(here)), span[1] - span[0] >= 40, -span[0]    # a heading says less than a sentence

    start, end = max(_sentences(text), key=worth)
    first = next(a for a, b, _ in spots if a < end and b > start)
    cut_before = cut_after = False
    if first - start > 2 * lead:
        space = text.rfind(" ", start, max(start, first - lead) + 1)
        start, cut_before = (space + 1 if space > start else first), True
    if end - start > LONGEST:
        space = text.rfind(" ", start, start + LONGEST)
        end, cut_after = (space if space > first else start + LONGEST), True

    parts, at = [], start
    for a, b, _ in spots:
        if a < at or a >= end:
            continue
        parts += [text[at:a], text[a:min(b, end)]]
        at = min(b, end)
    parts.append(text[at:end].rstrip() + (" …" if cut_after else ""))
    if cut_before:
        parts[0] = "… " + parts[0]
    return [part.replace("\n", " ") for part in parts]
