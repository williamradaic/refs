"""Semantic search: each item's text as a vector, compared with the query's.

A small model that runs on this Mac (BAAI/bge-small-en-v1.5 by default,
run by bert.py; `embedding_model` in config.toml) turns text into 384 numbers such
that texts with similar meaning get similar numbers. "IO paper on ice cream"
then lands near a summary about "demand for frozen desserts", with no word
in common. Nothing leaves the machine, and nothing is paid for.

What is embedded, per item (a work, or a file that belongs to no work):
  part 0     title, authors, venue, year, tags, the summary from the reading step
  part 1..n  your reading note, in pieces of about a paragraph or two

Vectors live in the `vectors` table of the index, with a fingerprint of the
text they came from. refresh() runs after every scan and embeds only what is
new or changed, so after the first run (about a minute) it costs next to
nothing. The model is loaded only when something needs embedding, or when a
query does.

Scores are cosine similarities: 1 = same meaning, around 0.5 = unrelated for
this model. An item's score is that of its best-matching part.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import bert, highlights, notes
from .config import Config

if TYPE_CHECKING:
    import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (
    unit    TEXT NOT NULL,          -- work id, or file hash for a file without a work
    part    INTEGER NOT NULL,       -- 0 = the record, 1.. = pieces of the note
    digest  TEXT NOT NULL,          -- fingerprint of model + text
    vector  BLOB NOT NULL,          -- float32, length 1
    PRIMARY KEY (unit, part)
);
"""

# Models in the bge family are trained to find passages for a query written
# with this instruction in front; documents are embedded without it.
QUERY_INSTRUCTION = {
    "BAAI/bge-small-en-v1.5": "Represent this sentence for searching relevant passages: ",
    "BAAI/bge-base-en-v1.5": "Represent this sentence for searching relevant passages: ",
    "BAAI/bge-large-en-v1.5": "Represent this sentence for searching relevant passages: ",
}

# Where the model files are kept, a folder per model.
CACHE_DIR = Path.home() / "Library" / "Caches" / "refs" / "models"

NOTE_PIECE_CHARS = 1200     # about 300 tokens; the model reads at most 512


# --- The model ------------------------------------------------------------------

# An encoder takes texts and whether they are queries, and returns one
# unit-length row per text. Tests swap in a tiny fake with set_encoder().
Encoder = Callable[[list[str], bool], "np.ndarray"]
_encoders: dict[str, Encoder] = {}
_encoders_lock = threading.Lock()
_override: Encoder | None = None


def set_encoder(encoder: Encoder | None) -> None:
    """Use this function instead of the real model (tests), or None to undo."""
    global _override
    _override = encoder
    with _matrices_lock:
        _matrices.clear()


def _bert(model_name: str) -> Encoder:
    model = bert.Bert(bert.download(CACHE_DIR, model_name))
    # Until December 2026 refs ran the same models with fastembed, which kept its own copy.
    shutil.rmtree(CACHE_DIR.parent / "fastembed", ignore_errors=True)
    instruction = QUERY_INSTRUCTION.get(model_name, "")

    def encode(texts: list[str], query: bool) -> np.ndarray:
        if query:
            texts = [instruction + t for t in texts]
        return model.embed(texts)

    return encode


def encoder(model_name: str) -> Encoder:
    if _override is not None:
        return _override
    with _encoders_lock:
        enc = _encoders.get(model_name)
        if enc is None:                      # loaded once per process
            enc = _bert(model_name)
            _encoders[model_name] = enc
        return enc


# --- What each item says -------------------------------------------------------

def _pieces(text: str, size: int = NOTE_PIECE_CHARS) -> list[str]:
    """Split a note at paragraph breaks into pieces of at most about `size` characters."""
    pieces: list[str] = []
    current = ""
    for raw in text.split("\n\n"):
        paragraph = raw.strip()
        if not paragraph:
            continue
        if len(paragraph) > size:                 # one very long paragraph: flush, then chunk
            if current:
                pieces.append(current)
                current = ""
            for start in range(0, len(paragraph), size):
                chunk = paragraph[start:start + size]
                if start + size < len(paragraph):
                    pieces.append(chunk)
                else:
                    current = chunk
            continue
        if current and len(current) + len(paragraph) > size:
            pieces.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        pieces.append(current)
    return pieces


def unit_of(row: sqlite3.Row | dict) -> str:
    """The item a file row belongs to: its work if it has one, else the file itself."""
    return row["work_id"] or row["hash"]


def unit_texts(
    cfg: Config, conn: sqlite3.Connection, *,
    note_text: dict[str, str] | None = None,
    hl_text: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """The texts to embed for every item in the index, part 0 first."""
    from . import library, works

    if note_text is None:
        note_text = notes.bodies(cfg)
    if hl_text is None:
        hl_text = highlights.all_text_by_hash(conn)

    kept_by_work: dict[str, str] = {}
    for wid, work in works.load_all_readonly(cfg).items():
        if text := highlights.kept_text(work):
            kept_by_work[wid] = text

    lib_prefix = library.folder(cfg) + "/"
    lib_hashes = {
        r[0] for r in conn.execute("SELECT DISTINCT hash FROM paths WHERE path LIKE ?", (lib_prefix + "%",))
    }

    # Your highlights in a paper's appendices count for the paper.
    extras: dict[str, list[str]] = {}
    for row in conn.execute("SELECT hash, work_id FROM files WHERE appendix IS NOT NULL "
                            "AND hash IN (SELECT hash FROM paths) ORDER BY hash"):
        if hl := hl_text.get(row["hash"]):
            extras.setdefault(row["work_id"], []).append(hl)

    unit_rows: dict[str, sqlite3.Row] = {}
    unit_hl_hashes: dict[str, list[str]] = {}
    for row in conn.execute(
        "SELECT hash, work_id, citekey, g_title, g_authors, venue, g_year, tags, description "
        "FROM files WHERE appendix IS NULL AND (hash IN (SELECT hash FROM paths) OR hash LIKE 'work:%') ORDER BY hash"
    ):
        unit = unit_of(row)
        if unit not in unit_rows:
            unit_rows[unit] = row
        if hl_text.get(row["hash"]):
            unit_hl_hashes.setdefault(unit, []).append(row["hash"])

    texts: dict[str, list[str]] = {}
    for unit, row in unit_rows.items():
        authors = json.loads(row["g_authors"] or "[]")
        tags = json.loads(row["tags"] or "[]")
        record = ". ".join(filter(None, [
            row["g_title"],
            ", ".join(authors),
            " ".join(filter(None, [row["venue"], str(row["g_year"] or "")])),
            ", ".join(tags),
            row["description"],
        ]))
        parts = [record]
        title = row["g_title"] or row["citekey"] or ""
        if row["citekey"] and (body := note_text.get(row["citekey"])):
            parts += [f"{title}. My notes: {piece}" for piece in _pieces(body)]

        # Aggregate highlights across all non-appendix hashes (library copy first) plus kept Zotero highlights.
        hl_hashes = sorted(unit_hl_hashes.get(unit, ()), key=lambda h: (h not in lib_hashes, h))
        hl_chunks = [hl_text[h] for h in hl_hashes if hl_text.get(h)]
        if kept := kept_by_work.get(unit):
            hl_chunks.append(kept)
        combined_hl = "\n".join(dict.fromkeys(hl_chunks))
        if combined_hl:
            parts += [f"{title}. My highlights: {piece}" for piece in _pieces(combined_hl)[:6]]
        for hl in extras.get(unit, ()):
            parts += [f"{title}. My highlights in its appendix: {piece}" for piece in _pieces(hl)[:3]]
        texts[unit] = parts
    return texts


# --- Keeping the vectors current --------------------------------------------------

def _digest(model_name: str, text: str) -> str:
    return hashlib.sha256(f"{model_name}\n{text}".encode()).hexdigest()[:20]


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA.strip())


def refresh(
    cfg: Config, conn: sqlite3.Connection, *,
    note_text: dict[str, str] | None = None,
    hl_text: dict[str, str] | None = None,
) -> int:
    """Embed what is new or changed, drop what is gone. Returns how many texts it embedded."""
    ensure_schema(conn)
    model_name = cfg.embedding_model
    row = conn.execute("SELECT value FROM meta WHERE key='embed_model'").fetchone()
    model_changed = row is None or row["value"] != model_name
    if model_changed:
        conn.execute("DELETE FROM vectors")       # another model: its vectors do not compare
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('embed_model', ?)", (model_name,))
        conn.commit()

    wanted = {(unit, part): text
              for unit, parts in unit_texts(cfg, conn, note_text=note_text, hl_text=hl_text).items()
              for part, text in enumerate(parts)}
    have = {(r["unit"], r["part"]): r["digest"]
            for r in conn.execute("SELECT unit, part, digest FROM vectors")}

    stale = [key for key in have if key not in wanted]
    todo = [(key, text, digest) for key, text in wanted.items()
            if have.get(key) != (digest := _digest(model_name, text))]
    if stale:
        conn.executemany("DELETE FROM vectors WHERE unit=? AND part=?", stale)
        conn.commit()

    # Load/download the model and compute embeddings outside any SQLite write transaction
    # so concurrent readers/writers never hit "database is locked".
    if wanted and _override is None and not bert.downloaded(CACHE_DIR, model_name):
        encoder(model_name)                       # downloads it, also when only searches need it
    if todo:
        import numpy as np
        encode = encoder(model_name)
        for start in range(0, len(todo), 256):
            batch = todo[start:start + 256]
            rows = np.asarray(encode([text for _, text, _ in batch], False), dtype=np.float32)
            conn.executemany(
                "INSERT OR REPLACE INTO vectors (unit, part, digest, vector) VALUES (?,?,?,?)",
                [(unit, part, digest, rows[i].tobytes())
                 for i, ((unit, part), _, digest) in enumerate(batch)],
            )
            conn.commit()
            if sys.stderr.isatty() and len(todo) > 256:
                print(f"\r  embedding {min(start + 256, len(todo)):,}/{len(todo):,}",
                      end="" if start + 256 < len(todo) else "\n", file=sys.stderr)
    if todo or stale or model_changed:
        # Tells running processes that their copy of the vectors is out of date.
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('vectors_version', ?)",
                     (os.urandom(6).hex(),))
        conn.commit()
    return len(todo)


# --- Ranking ------------------------------------------------------------------------

# The vectors of one index, kept in memory between queries (the web server
# answers many). Reloaded when vectors_version or embed_model changes.
# db -> (version, embed_model, unique_units, group_starts, matrix)
_matrices: dict[str, tuple[str, str, list[str], "np.ndarray", "np.ndarray"]] = {}
_matrices_lock = threading.Lock()


def _matrix(conn: sqlite3.Connection) -> tuple[str, list[str], "np.ndarray", "np.ndarray"]:
    """(embed_model, unique_units, group_starts, matrix) for the whole index."""
    import numpy as np
    db = conn.execute("PRAGMA database_list").fetchone()["file"]
    meta = dict(conn.execute(
        "SELECT key, value FROM meta WHERE key IN ('vectors_version', 'embed_model')"
    ).fetchall())
    version = meta.get("vectors_version", "")
    model_name = meta.get("embed_model", "")
    if db:
        with _matrices_lock:
            cached = _matrices.get(db)
        if cached is not None and cached[0] == version and cached[1] == model_name:
            return cached[1], cached[2], cached[3], cached[4]
    unique_units: list[str] = []
    starts: list[int] = []
    blobs: list[bytes] = []
    last_unit: str | None = None
    try:
        cursor = conn.execute("SELECT unit, vector FROM vectors ORDER BY unit, part")
    except sqlite3.OperationalError:
        empty = np.zeros((0, 1), dtype=np.float32)
        return model_name, [], np.zeros(0, dtype=np.int64), empty
    for idx, row in enumerate(cursor):
        u = row["unit"]
        if u != last_unit:
            unique_units.append(u)
            starts.append(idx)
            last_unit = u
        blobs.append(bytes(row["vector"]))
    if len({len(blob) for blob in blobs}) > 1:
        # Made by two different models, which cannot be compared: search by words
        # until the index is made again, rather than fail.
        print("refs: searching by words only, the search index mixes two models", file=sys.stderr)
        unique_units, starts, blobs = [], [], []
    if blobs:
        n = len(blobs)
        matrix = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(n, -1)
    else:
        matrix = np.zeros((0, 1), dtype=np.float32)
    group_starts = np.array(starts, dtype=np.int64)
    if db:
        with _matrices_lock:
            _matrices[db] = (version, model_name, unique_units, group_starts, matrix)
    return model_name, unique_units, group_starts, matrix


def rank(conn: sqlite3.Connection, text: str) -> list[tuple[str, float]]:
    """Every item, most similar to `text` first, as (unit, cosine similarity).

    Empty if the library has not been embedded yet, or the model is not here
    yet: the next scan fetches it, and a search does not wait for that.
    """
    import numpy as np
    model_name, unique_units, group_starts, matrix = _matrix(conn)
    if not unique_units or not model_name:
        return []
    if _override is None and not bert.downloaded(CACHE_DIR, model_name):
        return []
    try:
        query = encoder(model_name)([text], True)[0]
    except Exception as error:                       # noqa: BLE001 (the words still find papers)
        print(f"refs: searching by words only, the search model failed ({type(error).__name__}: {error})",
              file=sys.stderr)
        return []
    scores = matrix @ query
    # Each unit's rows are contiguous (ORDER BY unit, part): reduce in C.
    unit_scores = np.maximum.reduceat(scores, group_starts) if len(group_starts) < len(scores) else scores
    order = np.argsort(-unit_scores, kind="mergesort")
    score_list = unit_scores.tolist()
    return [(unique_units[i], score_list[i]) for i in order.tolist()]
