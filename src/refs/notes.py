"""Reading notes: one Markdown file per work, in a folder you choose.

The note for a work is `<notes_folder>/<citekey>.md`. Citekeys never change
(works.py), so the file name is a stable link to the paper from any other note,
as `[[citekey]]` or `[text](citekey.md)`.

Any folder works, with any editor. When it is inside an Obsidian vault (a
folder above it, or itself, has `.obsidian`), notes open in Obsidian and the
whole vault is searched for links to a paper; otherwise they open in the Mac's
own editor for .md files, and links are looked for in the notes folder.

refs writes the YAML front matter (the "properties" Obsidian shows) when it
creates the file, and later updates only its own keys: properties you add
stay. The web page shows and edits only the text below it.

Two programs edit the same file, so every save says which version of the file
it started from (a hash of its bytes). If the file changed in between, say
because you edited it in Obsidian, the save is refused instead of overwriting.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import quote, unquote

from . import collection, reading, records
from .config import Config, short_home

# Front matter: a first line of exactly `---`, then everything up to the next `---` line.
_FRONT = re.compile(r"\A---\n.*?\n---\n?", re.S)
HIGHLIGHTS_START = "<!-- refs:highlights:start -->"
HIGHLIGHTS_END = "<!-- refs:highlights:end -->"
_HIGHLIGHTS_BLOCK = re.compile(
    rf"{re.escape(HIGHLIGHTS_START)}.*?{re.escape(HIGHLIGHTS_END)}", re.S
)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
# An ordinary Markdown link to a note: [text](citekey.md), [text](<../a b.md#part>).
_MDLINK_RE = re.compile(r"\]\((?:<([^<>\n]+?\.md)(?:#[^<>\n]*)?>|([^()<>\s]+?\.md)(?:#[^()\s]*)?)[^()\n]*\)", re.I)
_SKIP_VAULT_DIRS = {".obsidian", ".trash", ".git", "node_modules"}

# Stat-validated cache of reading note bodies: notes_dir -> {filename: ((ino, size, mtime_ns), body)}
_bodies_cache: dict[str, dict[str, tuple[tuple[int, int, int], str]]] = {}
_bodies_lock = threading.Lock()

# Inverted backlink index per vault (or plain notes folder), stat-validated via os.scandir (no Path.resolve per file):
# vault_str -> (files: {rel: ((ino, size, mtime_ns), frozenset[target])}, inverted: {target: set[rel]})
_vault_backlinks: dict[str, tuple[dict[str, tuple[tuple[int, int, int], frozenset[str]]], dict[str, set[str]]]] = {}
_backlink_lock = threading.Lock()


class Conflict(Exception):
    """The file changed after the page loaded it."""


def enabled(cfg: Config) -> bool:
    """Notes are on when their folder is there. One that went missing (moved, or
    on a disk that is not connected) is not made again, except inside a vault
    that is there: the first note makes its folder."""
    return cfg.notes_folder is not None and (cfg.notes_folder.is_dir() or vault(cfg) is not None)


def folder(cfg: Config) -> Path | None:
    """The folder that holds the notes; None when notes are off."""
    return cfg.notes_folder


def vault_of(place: Path) -> Path | None:
    """The Obsidian vault this folder is in (or is), if any."""
    return next((p for p in [place, *place.parents] if (p / ".obsidian").is_dir()), None)


def vault(cfg: Config) -> Path | None:
    return vault_of(cfg.notes_folder) if cfg.notes_folder else None


def problem(cfg: Config) -> str:
    """Why notes cannot be used now; "" when they can."""
    if cfg.notes_folder is None:
        return "notes are off: no folder is set for them"
    return "" if enabled(cfg) else f"the notes folder {short_home(cfg.notes_folder)} was not found"


# What a file name or an Obsidian [[link]] cannot hold. Only keys brought in
# from a .bib file have such characters (DBLP:conf/nips/VaswaniSPUJGKP17).
_NOT_IN_NAMES = re.compile(r'[\\/:*?"<>|#^\[\]]|^\.')


def stem(citekey: str | None) -> str:
    """The name of a paper's note: its citekey, with a short code added when
    some characters had to go, so that two such keys never share a note."""
    clean = _NOT_IN_NAMES.sub("-", citekey or "")
    return clean if clean == (citekey or "") else f"{clean}-{hashlib.sha256(citekey.encode()).hexdigest()[:4]}"


def path_for(cfg: Config, work: dict) -> Path:
    return folder(cfg) / f"{stem(work['citekey'])}.md"


def _version(raw: bytes | None) -> str:
    """A short fingerprint of the file's bytes; "" for a file that does not exist."""
    return hashlib.sha256(raw).hexdigest()[:16] if raw is not None else ""


def _text(raw: bytes) -> str:
    """A note's text, whatever program wrote it. refs works with "\\n" line ends
    and saves UTF-8; `_as_written` gives a file from Windows its own back."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:                 # an old file: Western European, one byte a letter
            text = raw.decode("cp1252", errors="replace")
    return text.replace("\r\n", "\n")


def _as_written(text: str, raw: bytes | None) -> str:
    """`text` with the line ends the note had."""
    return text.replace("\n", "\r\n") if raw is not None and b"\r\n" in raw else text


def _split(text: str) -> tuple[str, str]:
    """(front matter including its `---` lines, the rest)."""
    match = _FRONT.match(text)
    return (match.group(0), text[match.end():]) if match else ("", text)


def _note_response(cfg: Config, work: dict, raw: bytes | None, *, available: bool | None = None) -> dict:
    body = _split(_text(raw))[1].lstrip("\n") if raw is not None else ""
    path = path_for(cfg, work)
    home = vault(cfg)
    return {
        "body": body, "version": _version(raw), "exists": raw is not None,
        "available": enabled(cfg) if available is None else available,
        "problem": problem(cfg) if available is None else "",
        "file": path.relative_to(home).as_posix() if home else short_home(path),
        **_link(path, home, folder(cfg)),
    }


def _link(path: Path, home: Path | None, base: Path) -> dict:
    """How the page opens a note: `uri` in Obsidian (which creates a missing
    one), or for a plain folder `open`, what open_path() takes."""
    if home is None:
        return {"uri": "", "open": path.relative_to(base).as_posix()}
    # Not with_suffix: a citekey can have a dot in it.
    inside = path.relative_to(home).as_posix().removesuffix(".md")
    return {"uri": f"obsidian://open?vault={quote(home.name)}&file={quote(inside)}", "open": ""}


def open_path(cfg: Config, name: str) -> Path | None:
    """The Markdown file `name` in the notes folder, or None: only files in
    there can be opened from the page."""
    base = folder(cfg)
    if base is None or not name.endswith(".md"):
        return None
    path = (base / name).resolve()
    return path if path.is_relative_to(base.resolve()) and path.is_file() else None


def _atomic_write_text(path: Path, text: str) -> bytes:
    """Write a note via a hidden PID/thread-scoped temp file so Obsidian never sees a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = text.encode("utf-8")
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_bytes(raw)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return raw


def read(cfg: Config, work: dict) -> dict:
    """What the page needs: the text below the front matter, the version, a link."""
    if cfg.notes_folder is None:
        # The page says notes are off and how to turn them on.
        return {"body": "", "version": "", "exists": False, "available": False,
                "problem": problem(cfg), "file": "", "uri": "", "open": ""}
    path = path_for(cfg, work)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = None
    return _note_response(cfg, work, raw)


def existing_citekeys(cfg: Config) -> set[str]:
    """Citekeys that have a reading note file on disk (single scandir, fast)."""
    note_dir = folder(cfg)
    if note_dir is None or not note_dir.is_dir():
        return set()
    found: set[str] = set()
    try:
        with os.scandir(note_dir) as entries:
            for entry in entries:
                if entry.name.endswith(".md") and not entry.name.startswith("."):
                    found.add(entry.name[:-3])
    except OSError:
        pass
    return found


def bodies(cfg: Config) -> dict[str, str]:
    """The text of every note, by citekey (front matter left out), for searching.

    Hidden files (the temporary file of a save in progress) are skipped. A
    folder that is missing or unreadable simply yields no notes.
    """
    note_dir = folder(cfg)
    if note_dir is None:
        return {}
    dir_key = str(note_dir)
    with _bodies_lock:
        prev = _bodies_cache.get(dir_key, {})
    fresh: dict[str, tuple[tuple[int, int, int], str]] = {}
    found: dict[str, str] = {}
    try:
        with os.scandir(note_dir) as entries:
            for entry in entries:
                name = entry.name
                if not name.endswith(".md") or name.startswith("."):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                sig = (st.st_ino, st.st_size, st.st_mtime_ns)
                cached = prev.get(name)
                if cached is not None and cached[0] == sig:
                    body = cached[1]
                else:
                    try:
                        text = _text(Path(entry.path).read_bytes())
                    except OSError:
                        continue
                    body = _split(text)[1].strip()
                fresh[name] = (sig, body)
                if body:
                    found[name[:-3]] = body
    except OSError:
        return {}
    with _bodies_lock:
        _bodies_cache[dir_key] = fresh
    return found


def _yaml(key: str) -> str:
    """A citekey as a YAML value: quoted only if it needs to be."""
    return key if re.fullmatch(r"[A-Za-z][\w-]*", key) else json.dumps(key, ensure_ascii=False)


def _front_matter(work: dict) -> str:
    """Properties for a new note. Values are written as JSON, which is valid YAML."""
    meta = work.get("meta") or {}
    authors = [" ".join(filter(None, [a.get("given"), a.get("family")]))
               for a in meta.get("authors") or []]
    surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
    # An alias like "O'Donoghue and Rabin (2006)" lets Obsidian's link
    # autocomplete find the note by author and year, not only by citekey.
    names = " and ".join(surnames) if len(surnames) <= 2 else f"{surnames[0]} et al."
    lines = ["---", f"title: {json.dumps(meta.get('title') or '', ensure_ascii=False)}"]
    if authors:
        lines += ["authors:", *(f"  - {json.dumps(a, ensure_ascii=False)}" for a in authors)]
    if meta.get("year"):
        lines.append(f"year: {meta['year']}")
    if meta.get("doi"):
        lines.append(f"doi: {json.dumps(meta['doi'])}")
    lines.append(f"citekey: {_yaml(work['citekey'])}")
    lines.append(f"refs: {work['id']}")
    if names:
        lines += ["aliases:", f"  - {json.dumps(f'{names} ({meta.get('year') or 'n.d.'})', ensure_ascii=False)}"]
    return "\n".join(lines) + "\n---\n"


def write(cfg: Config, work: dict, body: str, version: str) -> dict:
    """Save the text of a note, keeping its front matter. Returns read()'s answer.

    `version` is what read() gave the page. Raises Conflict if the file is no
    longer that version. An empty note that does not exist yet is not created.
    """
    if not enabled(cfg):
        raise FileNotFoundError(problem(cfg))
    path = path_for(cfg, work)
    with records.turn(path.parent):
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raw = None
        if _version(raw) != version:
            raise Conflict(str(path))
        if raw is None and not body.strip():
            return _note_response(cfg, work, None, available=True)

        front = _split(_text(raw))[0] if raw is not None else _front_matter(work)
        text = front + "\n" + body.strip("\n") + "\n" if body.strip() else front
        written = _atomic_write_text(path, _as_written(text, raw))
        return _note_response(cfg, work, written, available=True)


# --- Safe managed front-matter sync --------------------------------------------------------

_MANAGED_KEYS = ("title", "authors", "year", "venue", "doi", "citekey", "refs",
                 "collections", "read_status", "aliases")
_YAML_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:(.*)$")


def _parse_flow_items(inner: str) -> list[str]:
    """Parse items from a YAML flow sequence (`a, "b, c", 'd'`)."""
    items: list[str] = []
    buf: list[str] = []
    quote_char: str | None = None
    escape = False
    for ch in inner:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if quote_char is not None:
            if ch == "\\" and quote_char == '"':
                escape = True
            elif ch == quote_char:
                quote_char = None
            else:
                buf.append(ch)
        elif ch in ('"', "'") and not "".join(buf).strip():
            buf.clear()
            quote_char = ch
        elif ch == ",":
            val = "".join(buf).strip()
            if val:
                items.append(val)
            buf.clear()
        else:
            buf.append(ch)
    val = "".join(buf).strip()
    if val:
        items.append(val)
    return items


def _unquote_yaml_scalar(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        if text[0] == '"':
            try:
                val = json.loads(text)
                if isinstance(val, str):
                    return val
            except ValueError:
                pass
        return text[1:-1]
    return text


def _managed_blocks(work: dict, collections: list[str] | None = None) -> dict[str, list[str]]:
    """Build YAML line blocks for each refs-managed front-matter property."""
    meta = work.get("meta") or {}
    authors = [" ".join(filter(None, [a.get("given"), a.get("family")]))
               for a in meta.get("authors") or []]
    surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
    names = " and ".join(surnames) if len(surnames) <= 2 else f"{surnames[0]} et al."
    cols = collections if collections is not None else collection.explicit(work)
    read_stat, _ = reading.effective(work)

    blocks: dict[str, list[str]] = {
        "title": [f"title: {json.dumps(meta.get('title') or '', ensure_ascii=False)}"],
    }
    if authors:
        blocks["authors"] = ["authors:", *(f"  - {json.dumps(a, ensure_ascii=False)}" for a in authors)]
    if meta.get("year"):
        blocks["year"] = [f"year: {meta['year']}"]
    if meta.get("venue"):
        blocks["venue"] = [f"venue: {json.dumps(meta['venue'], ensure_ascii=False)}"]
    if meta.get("doi"):
        blocks["doi"] = [f"doi: {json.dumps(meta['doi'])}"]
    blocks["citekey"] = [f"citekey: {_yaml(work['citekey'])}"]
    blocks["refs"] = [f"refs: {work['id']}"]
    if cols:
        blocks["collections"] = ["collections:", *(f"  - {json.dumps(c, ensure_ascii=False)}" for c in cols)]
    if read_stat:
        blocks["read_status"] = [f"read_status: {read_stat}"]
    if names:
        blocks["aliases"] = ["aliases:", f"  - {json.dumps(f'{names} ({meta.get('year') or 'n.d.'})', ensure_ascii=False)}"]
    return blocks


def _merge_front_matter(existing_front: str, work: dict, collections: list[str] | None = None) -> str:
    """Update only refs-managed keys in YAML front matter, preserving all user keys and order."""
    managed = _managed_blocks(work, collections)
    if not existing_front.startswith("---\n"):
        lines = ["---"]
        for key in _MANAGED_KEYS:
            if key in managed:
                lines += managed[key]
        return "\n".join(lines) + "\n---\n"

    inner = existing_front[4:]
    if inner.endswith("---\n"):
        inner = inner[:-4]
    elif inner.endswith("---"):
        inner = inner[:-3]

    # Parse top-level key blocks while preserving user lines and comments verbatim.
    raw_lines = inner.splitlines()
    entries: list[tuple[str | None, list[str]]] = []
    for line in raw_lines:
        m = _YAML_KEY_RE.match(line)
        if m and not line.startswith((" ", "\t", "-")):
            entries.append((m.group(1), [line]))
        elif entries:
            entries[-1][1].append(line)
        else:
            entries.append((None, [line]))

    out_lines = ["---"]
    placed: set[str] = set()
    for key, lines in entries:
        if key in _MANAGED_KEYS:
            if key in placed:
                continue
            placed.add(key)
            if key == "aliases" and key in managed:
                # Preserve any extra user aliases while keeping the refs alias.
                new_alias = managed["aliases"][1]
                rest = lines[0].split(":", 1)[1].strip()
                if rest:
                    if rest.startswith("[") and rest.endswith("]"):
                        parsed = _parse_flow_items(rest[1:-1])
                    else:
                        parsed = [_unquote_yaml_scalar(rest)]
                    kept = ["aliases:", *(f"  - {json.dumps(item, ensure_ascii=False)}" for item in parsed if item),
                            *(l for l in lines[1:] if l.strip())]
                else:
                    kept = [l for l in lines if l.strip()]
                if new_alias not in kept:
                    kept.append(new_alias)
                out_lines += kept
            elif key in managed:
                out_lines += managed[key]
        else:
            out_lines += lines

    # Append managed keys that were missing before.
    for key in _MANAGED_KEYS:
        if key not in placed and key in managed:
            out_lines += managed[key]

    return "\n".join(out_lines) + "\n---\n"


def sync_front_matter(cfg: Config, work: dict, *, collections: list[str] | None = None) -> dict:
    """Update refs-managed YAML properties on an existing note without touching user keys or prose."""
    if not enabled(cfg):
        raise FileNotFoundError(problem(cfg))
    path = path_for(cfg, work)
    with records.turn(path.parent):
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raw = None
        if raw is None:
            text = _merge_front_matter("", work, collections)
            written = _atomic_write_text(path, text)
            return _note_response(cfg, work, written, available=True)
        front, body = _split(_text(raw))
        new_front = _merge_front_matter(front, work, collections)
        if new_front == front:
            return _note_response(cfg, work, raw, available=True)
        written = _atomic_write_text(path, _as_written(new_front + body, raw))
        return _note_response(cfg, work, written, available=True)


# --- Pulling PDF highlights into a note (idempotent delimited block) ----------------------

def pull_highlights(cfg: Config, work: dict, items: list[dict], version: str,
                    *, collections: list[str] | None = None) -> dict:
    """Insert or refresh the delimited PDF Highlights block in the paper's note."""
    from . import highlights

    if not enabled(cfg):
        raise FileNotFoundError(problem(cfg))
    if not items:
        return read(cfg, work)
    path = path_for(cfg, work)
    with records.turn(path.parent):
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raw = None
        if _version(raw) != version:
            raise Conflict(str(path))

        block = f"{HIGHLIGHTS_START}\n{highlights.format_markdown(items)}\n{HIGHLIGHTS_END}"
        if raw is None:
            front = _merge_front_matter("", work, collections)
            body = block
        else:
            front, existing_body = _split(_text(raw))
            existing_body = existing_body.lstrip("\n")
            if _HIGHLIGHTS_BLOCK.search(existing_body):
                body = _HIGHLIGHTS_BLOCK.sub(lambda _: block, existing_body, count=1)
            elif existing_body.strip():
                body = existing_body.rstrip("\n") + "\n\n" + block
            else:
                body = block

        text = front + "\n" + body.strip("\n") + "\n"
        written = _atomic_write_text(path, _as_written(text, raw))
        return _note_response(cfg, work, written, available=True)


# --- Backlinks (other notes that link to a paper's note) ------------------------------------

def _parse_links(path: str) -> frozenset[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return frozenset()
    if "[[" not in text and "](" not in text:
        return frozenset()
    targets: set[str] = set()
    for match in _WIKILINK_RE.finditer(text):
        target = match.group(1).strip().lower()
        if target:
            targets.add(target)
            if "/" in target:
                targets.add(target.rsplit("/", 1)[-1])
    for match in _MDLINK_RE.finditer(text):
        target = match.group(1) or match.group(2)
        if "://" not in target:                  # a web page, not a note
            targets.add(unquote(target)[:-3].rsplit("/", 1)[-1].lower())
    return frozenset(targets)


def _refresh_vault_backlinks(vault: Path) -> dict[str, set[str]]:
    """Refresh and return the vault's (or plain folder's) inverted link index (target -> set[rel_path]).

    Caller holds `_backlink_lock`. Uses iterative os.scandir + entry.stat(follow_symlinks=False)
    with zero Path.resolve() calls per file, updating only files whose (ino, size, mtime_ns)
    changed and pruning deleted files.
    """
    vault_str = str(vault)
    state = _vault_backlinks.get(vault_str)
    if state is None:
        files_map: dict[str, tuple[tuple[int, int, int], frozenset[str]]] = {}
        inverted: dict[str, set[str]] = {}
        _vault_backlinks[vault_str] = (files_map, inverted)
    else:
        files_map, inverted = state

    seen: set[str] = set()
    stack: list[tuple[str, str]] = [(vault_str, "")]
    while stack:
        cur_dir, rel_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as entries:
                for entry in entries:
                    name = entry.name
                    if name.startswith(".") or name in _SKIP_VAULT_DIRS:
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    rel = f"{rel_dir}/{name}" if rel_dir else name
                    if is_dir:
                        stack.append((entry.path, rel))
                        continue
                    if not name.endswith(".md"):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    seen.add(rel)
                    sig = (st.st_ino, st.st_size, st.st_mtime_ns)
                    cached = files_map.get(rel)
                    if cached is not None and cached[0] == sig:
                        continue
                    if cached is not None:
                        for old_t in cached[1]:
                            bucket = inverted.get(old_t)
                            if bucket is not None:
                                bucket.discard(rel)
                                if not bucket:
                                    del inverted[old_t]
                    targets = _parse_links(entry.path)
                    files_map[rel] = (sig, targets)
                    for t in targets:
                        inverted.setdefault(t, set()).add(rel)
        except OSError:
            continue

    # Prune notes that disappeared since the last refresh.
    if len(files_map) != len(seen):
        for gone in [r for r in files_map if r not in seen]:
            _, old_targets = files_map.pop(gone)
            for old_t in old_targets:
                bucket = inverted.get(old_t)
                if bucket is not None:
                    bucket.discard(gone)
                    if not bucket:
                        del inverted[old_t]
    return inverted


def backlinks(cfg: Config, citekey: str) -> list[dict]:
    """Other Markdown notes that link to this paper's: in the whole Obsidian
    vault, or in the notes folder when it is a plain one."""
    if not citekey or not enabled(cfg):
        return []
    home = vault(cfg)
    base = home or folder(cfg)
    own_rel_lower = (folder(cfg) / f"{stem(citekey)}.md").relative_to(base).as_posix().lower()
    wanted = stem(citekey.strip()).lower()
    with _backlink_lock:
        inverted = _refresh_vault_backlinks(base)
        rels = list(inverted.get(wanted) or ())
    if not rels:
        return []
    found: list[dict] = []
    for rel in rels:
        if rel.lower() == own_rel_lower:
            continue
        found.append({"title": rel[:-3].rsplit("/", 1)[-1], "file": rel, **_link(base / rel, home, base)})
    found.sort(key=lambda item: item["file"].lower())
    return found
