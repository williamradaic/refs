"""Collections: projects as sets of papers, not as folders.

A collection is a name such as `bets` or `220a`; the page calls it a project.
A paper belongs to any number of them, whichever folder its PDF is in.
Sub-collections use a slash (`219a/public-economics`); a parent includes
everything in its children.

Two kinds of membership:

  explicit  stored on the work, `user.collections` (works.py): you put the
            paper there (the page, `refs project add`, a Zotero import).
  implicit  read off the folders (contexts.py): a PDF in a project's folder,
            such as a shared one, is in that collection; it cannot be removed
            except by moving the file.

The registry, `<state>/collections.json`, describes collections: a folder,
whether that folder is shared with coauthors, a project .bib file, an icon and
a color (looks.py). A collection does not have to be in the registry to have
members (a Zotero collection, a project read off the folders); registering it
only adds those details.
"""

from __future__ import annotations

from functools import lru_cache, wraps
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from . import config, contexts, looks, records

if TYPE_CHECKING:
    import sqlite3

    from .config import Config

# Folder-derived collections are not made for these areas: the library folder
# is the library itself, and "other" is whatever no rule recognised.
NO_COLLECTION_AREAS = {"other"}
# One part of a name: lowercase letters, digits, dot, underscore, hyphen.
_PART = r"[a-z0-9][a-z0-9._-]*"
NAME_RE = re.compile(rf"^{_PART}(/{_PART})*$")
_CLEAN_RE = re.compile(r"[^a-z0-9._-]+")


class Invalid(ValueError):
    """A project name or setting that cannot be used; the message says why."""


# The page can send two changes at once, each on its own thread, and a command
# can run beside it. Every function that reads the registry, changes it and
# writes it back waits its turn (records.turn is the same, across programs).
_turn = threading.RLock()


def _in_turn(change):
    @wraps(change)
    def waits(cfg, *args, **kwargs):
        with _turn, records.turn(registry_path(cfg).parent):
            return change(cfg, *args, **kwargs)
    return waits


# --- Names ------------------------------------------------------------------------------

@lru_cache(maxsize=4096)
def clean_name(text: str) -> str:
    """A collection name as stored: "#Econ 220A" -> "econ-220a", "219A / PF" -> "219a/pf"."""
    parts = [_CLEAN_RE.sub("-", part.strip().lower()).strip("-")
             for part in text.strip().lstrip("#").split("/")]
    name = "/".join(parts)
    if not NAME_RE.match(name):
        raise Invalid(f"{text!r} cannot be a project name (use letters, digits, - and /)")
    return name


def topic_part(heading: str) -> str | None:
    """A heading of a reading list as the name of a part: "Demand estimation II"
    -> "demand-estimation-ii"; a number in front goes. None if no name is left."""
    try:
        return clean_name(re.sub(r"^[\d\s&,.+_-]+(?=\D)", "", heading.strip()).replace("/", "-"))
    except Invalid:
        return None


def place_parts(registry: dict[str, dict], project: str, parts: list[dict]) -> None:
    """Give new parts of a project ({"name", "label", "number"}, in the order of
    their reading list) their place and heading. A part that has one keeps it.
    The list's own numbers ("Week 3") count when every part has one; else the
    parts follow the ones already there."""
    known = {n for n, e in registry.items() if parent(n) == project and e.get("order") is not None}
    last = max((registry[n]["order"] for n in known), default=0)
    numbers = [p["number"] for p in parts]
    own = None not in numbers and len(set(numbers)) == len(numbers)
    for at, part in enumerate(parts, start=1):
        entry = registry.setdefault(f"{project}/{part['name']}", _new_entry())
        if entry.get("order") is None:
            last += 1
            entry["order"] = part["number"] if own else last
        if not entry.get("label"):
            entry["label"] = part["label"]


def matches(name: str, wanted: str) -> bool:
    """Is `name` the collection `wanted` or one of its sub-collections?"""
    return name == wanted or name.startswith(wanted + "/")


def parent(name: str) -> str | None:
    return name.rsplit("/", 1)[0] if "/" in name else None


# --- The registry -----------------------------------------------------------------------

def registry_path(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / "collections.json"


class _Registry(dict):
    """Collections mapping carrying the collections.json text it was loaded from."""

    _source: tuple[str, str] | None = None


def load(cfg: Config) -> dict[str, dict]:
    """Every registered collection, by name."""
    path = registry_path(cfg)
    data = records.read_json(path)
    if data is None and records.state(path) == "damaged":
        from . import safety
        safety.mend(cfg, path)                     # a copy from an earlier day, if there is one
        data = records.read_json(path)
    source = getattr(data, "source", None)
    data = data or {}
    out = _Registry(_without_courses(dict(data.get("collections") or {})))
    out._source = source
    return out


def _without_courses(registry: dict[str, dict]) -> dict[str, dict]:
    """Until December 2026 a collection was a project or a course, and the page
    listed courses apart, by term. One saved as a course is read as a project:
    it keeps its gray cap, and comes after the projects, the newest term first.
    Its term stays in the file, unused. Written back by the next change."""
    courses = [name for name, entry in registry.items() if entry.get("kind") == "course"]
    if not courses:
        return registry
    registry = {name: dict(entry) for name, entry in registry.items()}
    tops = [name for name in registry if "/" not in name]
    projects = sorted((n for n in tops if n not in courses),
                      key=lambda n: (registry[n].get("order") or float("inf"), n))
    rows = sorted((n for n in tops if n in courses), key=lambda n: (-_term_rank(registry[n].get("term")), n))
    for at, name in enumerate([*projects, *rows], start=1):
        registry[name]["order"] = at
    for name in courses:
        registry[name]["kind"] = "project"
        if "/" not in name:
            registry[name].setdefault("icon", looks.COURSE_ICON)
            registry[name].setdefault("color", looks.GRAY)
    return registry


def _term_rank(term: str | None) -> int:
    """"2026-fall" as a number that grows with time; -1 without a term."""
    year, _, season = (term or "").partition("-")
    return int(year) * 4 + ("winter", "spring", "summer", "fall").index(season) \
        if year.isdigit() and season in ("winter", "spring", "summer", "fall") else -1


def save(cfg: Config, registry: dict[str, dict]) -> None:
    path = registry_path(cfg)
    with _turn, records.turn(path.parent):
        ordered = {name: registry[name] for name in sorted(registry)}
        payload = records.Loaded({"collections": ordered})
        source = getattr(registry, "_source", None)
        if source is not None:
            payload.source = source
        is_new = isinstance(registry, _Registry) and source is None
        records.write_json(path, payload, new=is_new)
        if isinstance(registry, _Registry):
            registry._source = payload.source


@_in_turn
def touch_many(cfg: Config, names: list[str], touched: set[str] | None = None) -> dict[str, dict]:
    """Ensure every name in `names` is registered and update `touched` for those in `touched`."""
    registry = load(cfg)
    dirty = False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for name in names:
        if name not in registry:
            register(cfg, name, registry=registry)
            dirty = True
        if touched and name in touched:
            registry[name]["touched"] = now
            dirty = True
    if dirty:
        save(cfg, registry)
    return registry


@_in_turn
def register(cfg: Config, name: str, *, folder: str | None = None, shared: bool | None = None, bib_file: str | None = None,
             bib_live: bool | None = None, order: int | None = None, label: str | None = None,
             icon: str | None = None, color: str | None = None,
             registry: dict[str, dict] | None = None) -> dict:
    """Add a collection to the registry, or update the details given for one.

    Returns its entry. A detail left as None stays as it was. `folder` is
    a stored path (config.py). `bib_live`: keep
    that .bib file up to date (livebib.py). `order` and `label` place a part
    in its project's reading list (3, "Demand estimation II"); for a project,
    `order` is its place in the sidebar. `icon` and `color` are looks.py's names; "" goes back to the
    default (for a part, what its project has). `registry` lets a caller register several and save once.
    """
    own = registry is None
    registry = load(cfg) if own else registry
    name = clean_name(name)
    if folder:
        folder = folder.strip()
        if ".." in folder.split("/"):
            raise Invalid("give the folder in full, e.g. ~/Dropbox/bets")
        folder = config.stored(folder, cfg.base)
    if bib_file is not None:
        bib_file = bib_file.strip()
        if bib_file:
            if ".." in bib_file.replace("\\", "/").split("/"):
                raise Invalid("give the .bib file in full without '..'")
            if bib_file.endswith(("/", "\\")):
                raise Invalid(f"{bib_file!r} is a folder, not a .bib file")
            resolved_bib = Path(bib_file).expanduser() if bib_file.startswith(("~", "/")) else cfg.absolute(bib_file)
            if resolved_bib.suffix.lower() != ".bib":
                raise Invalid(f"{bib_file!r} is not a .bib file")
            if resolved_bib.is_dir():
                raise Invalid(f"{bib_file!r} is a folder, not a .bib file")
    try:
        looks.check(icon, color)
    except looks.Invalid as error:
        raise Invalid(str(error)) from None
    entry = registry.get(name) or _new_entry()
    if folder is not None:
        entry["folder"] = folder or None
    if shared is not None:
        entry["shared"] = bool(shared)
    if bib_file is not None:
        entry["bib_file"] = bib_file or None
    if bib_live is not None:
        entry["bib_live"] = bool(bib_live)
    if not entry.get("bib_file") or not entry.get("bib_live"):
        entry.pop("bib_live", None)
    if order is not None:
        entry["order"] = order
    if label is not None:
        entry["label"] = label or None
    for key, value in (("icon", icon), ("color", color)):
        if value:
            entry[key] = value
        elif value is not None:
            entry.pop(key, None)
    registry[name] = entry
    if own:
        save(cfg, registry)
    return entry


def _new_entry() -> dict:
    # `kind` is for older versions of refs on your other Macs, which expect it.
    return {"kind": "project", "folder": None, "shared": False, "bib_file": None,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def bib_path(cfg: Config, entry: dict) -> Path | None:
    """A collection's .bib file as a path on this Mac: "~/..." or "/..." as
    given, anything else from the base folder (config.py)."""
    text = (entry or {}).get("bib_file")
    if not text:
        return None
    return Path(text).expanduser() if text.startswith(("~", "/")) else cfg.absolute(text)


# --- Folder-derived (implicit) collections ---------------------------------------------

def implicit(ctx: contexts.Context) -> str | None:
    """The collection a folder context stands for: "bets" for a PDF in
    Research/bets when Research is watched. None for a loose file."""
    if ctx.area in NO_COLLECTION_AREAS or not ctx.slug:
        return None
    try:
        return clean_name(ctx.slug)
    except Invalid:
        return None


# --- Membership on works ------------------------------------------------------------------

def explicit(work: dict) -> list[str]:
    """The collections you put a work in, as names refs uses ("Suburbia" ->
    "suburbia"). Names written elsewhere (a Zotero import before it cleaned
    them, an edited file) are read cleaned, so #suburbia, rename and delete
    find them; put and take write the cleaned list back. A name that cannot
    be cleaned is kept as written."""
    return cleaned((work.get("user") or {}).get("collections") or [])


def cleaned(names: list[str]) -> list[str]:
    """Names as refs uses them, in order, without repeats (see explicit)."""
    out = []
    for raw in names:
        try:
            out.append(clean_name(raw))
        except Invalid:
            out.append(raw)
    return list(dict.fromkeys(out))


def put(work: dict, name: str) -> bool:
    """Add a work to a collection. True if that changed anything."""
    have = explicit(work)
    if name in have:
        return False
    work.setdefault("user", {})["collections"] = [*have, name]    # cleaned, as explicit() reads them
    return True


def take(work: dict, name: str) -> bool:
    """Take a work out of a collection and its parts (its explicit memberships:
    out of 219a also means out of 219a/public-economics). True if it was in."""
    have = explicit(work)
    keep = [n for n in have if not matches(n, name)]
    if keep == have:
        return False
    work["user"]["collections"] = keep
    return True


def _touch(registry: dict[str, dict], name: str) -> None:
    """Ensure `name` is registered and bump its `touched` timestamp in memory."""
    registry.setdefault(name, _new_entry())["touched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")


@_in_turn
def change(cfg: Config, work_ids: list[str], name: str, *, add: bool = True) -> list[str]:
    """Put works into a collection (registering it if new), or take them out.

    Returns the ids of the works that changed. Only those files are written.
    """
    from . import works

    name = clean_name(name)
    unique_ids = list(dict.fromkeys(work_ids))
    all_works = works.load_all(cfg) if len(unique_ids) > 200 else None
    changed = []
    for work_id in unique_ids:
        work = all_works.get(work_id) if all_works is not None else works.load_one(cfg, work_id)
        if work is None:
            continue
        if put(work, name) if add else take(work, name):
            records.write_json(works.works_dir(cfg) / f"{work_id}.json", work)
            changed.append(work_id)
    if add:
        registry = load(cfg)
        fresh = name not in registry
        if fresh:
            register(cfg, name, registry=registry)
        if changed:
            # When papers last went in: the sidebar's "recently added to".
            registry[name]["touched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if fresh or changed:
            save(cfg, registry)
    return changed


@_in_turn
def rename(cfg: Config, old: str, new: str, conn: sqlite3.Connection | None = None,
           order: int | None = None) -> int:
    """Rename a collection (and its sub-collections) everywhere. Returns works changed.

    Only explicit memberships follow; a folder-derived collection is renamed by
    renaming its folder. With `conn`, every project keeps the look it had.
    A name in another project ("220a" -> "coursework/220a") moves it there. Its
    place was one among its old siblings, so it is forgotten, or becomes `order`.
    """
    from . import searches, works

    if conn is not None:
        settle_looks(cfg, conn)
    old, new = clean_name(old), clean_name(new)
    renamed = lambda n: new + n[len(old):] if matches(n, old) else n   # noqa: E731
    count = 0
    for work_id, work in works.load_all_readonly(cfg).items():
        have = explicit(work)
        after = list(dict.fromkeys(renamed(n) for n in have))
        if after != have:
            mutable = works.load_one(cfg, work_id)
            if mutable is not None:
                mutable["user"]["collections"] = after
                records.write_json(works.works_dir(cfg) / f"{work_id}.json", mutable)
                count += 1
    registry = load(cfg)
    moved = {renamed(n): dict(entry) for n, entry in registry.items() if matches(n, old)}
    if new in moved and parent(new) != parent(old):
        moved[new] = {k: v for k, v in moved[new].items() if k != "order"}
        if order is not None:
            moved[new]["order"] = order
    if moved:
        kept = _Registry({n: e for n, e in registry.items() if not matches(n, old)})
        kept._source = getattr(registry, "_source", None)
        for target, entry in moved.items():
            existing = kept.get(target)
            if existing:
                merged_entry = dict(entry)
                for key, value in existing.items():
                    if value is not None and value != "" and value is not False:
                        merged_entry[key] = value
                kept[target] = merged_entry
            else:
                kept[target] = entry
        save(cfg, kept)
    searches.project_renamed(cfg, old, new)
    return count


# --- The sidebar: order and hidden collections --------------------------------------------
# Both are details on registry entries, so they sync with the library, follow
# a rename and go with a delete. `order` is a collection's place among its
# siblings: projects in the sidebar, as a part's `order` is its place in the
# project's reading list. A folder-derived collection is registered when first
# placed or hidden.

def _ensure(cfg: Config, registry: dict[str, dict], name: str) -> dict:
    if name not in registry:
        register(cfg, name, registry=registry)
    return registry[name]


def _ready(cfg: Config, names: list[str], conn: sqlite3.Connection | None) -> dict[str, dict]:
    """The registry, before placing or hiding `names`. Registering a
    folder-derived project would make it the newest, and so deal it another
    color: what the page shows now is saved first."""
    if conn is not None and any(name not in load(cfg) for name in names):
        settle_looks(cfg, conn)
    return load(cfg)


# Which detail holds a place: `order` among the projects, `pinned` among the pins.
PLACES = ("order", "pinned")


@_in_turn
def arrange(cfg: Config, names: list[str], conn: sqlite3.Connection | None = None,
            field: str = "order") -> list[str]:
    """Put collections in this order (1, 2, …) among the projects, or with
    field="pinned" among the pinned ones. Returns the cleaned names."""
    if field not in PLACES:
        raise Invalid(f"no such place: {field}")
    names = list(dict.fromkeys(clean_name(n) for n in names))
    registry = _ready(cfg, names, conn)
    for at, name in enumerate(names, start=1):
        _ensure(cfg, registry, name)[field] = at
    save(cfg, registry)
    return names


@_in_turn
def unarrange(cfg: Config, names: list[str]) -> None:
    """Forget the order of these collections (they go back to A–Z)."""
    registry = load(cfg)
    changed = False
    for name in (clean_name(n) for n in names):
        if "order" in registry.get(name, {}):
            registry[name].pop("order", None)
            changed = True
    if changed:
        save(cfg, registry)


@_in_turn
def pin(cfg: Config, names: list[str], pinned: bool = True,
        conn: sqlite3.Connection | None = None) -> list[str]:
    """Pin collections (any project or part) at the top of the
    sidebar, after the ones pinned before; or unpin them."""
    names = list(dict.fromkeys(clean_name(n) for n in names))
    registry = _ready(cfg, names, conn)
    last = max((e.get("pinned") or 0 for e in registry.values()), default=0)
    changed = False
    for name in names:
        if pinned and not (registry.get(name) or {}).get("pinned"):
            last += 1
            _ensure(cfg, registry, name)["pinned"] = last
            changed = True
        elif not pinned and name in registry and "pinned" in registry[name]:
            registry[name].pop("pinned", None)
            changed = True
    if changed:
        save(cfg, registry)
    return names


@_in_turn
def set_hidden(cfg: Config, names: list[str], hidden: bool = True,
               conn: sqlite3.Connection | None = None) -> list[str]:
    """Hide collections from the sidebar, or show them again. Their papers,
    memberships and search (#name) are untouched. Returns the cleaned names."""
    names = list(dict.fromkeys(clean_name(n) for n in names))
    registry = _ready(cfg, names, conn)
    changed = False
    for name in names:
        if hidden:
            entry = _ensure(cfg, registry, name)
            if not entry.get("hidden"):
                entry["hidden"] = True
                changed = True
        elif name in registry and "hidden" in registry[name]:
            registry[name].pop("hidden", None)
            changed = True
    if changed:
        save(cfg, registry)
    return names


# --- Looks: icon and color (looks.py) ------------------------------------------------------

@_in_turn
def settle_looks(cfg: Config, conn: sqlite3.Connection) -> None:
    """Save the look every project has now by default, before a change that
    could deal the defaults anew (another project taking a color, a rename, a
    delete). A project's color never changes unless you change it."""
    registry, changed = load(cfg), False
    for row in listing(cfg, conn):
        name = row["name"]
        if "/" in name or (row["icon_chosen"] and row["color_chosen"]):
            continue
        if name not in registry:
            entry = _ensure(cfg, registry, name)
            if row["created_at"] is not None:                     # when it began, not now
                entry["created"] = datetime.fromtimestamp(row["created_at"], timezone.utc).isoformat(timespec="seconds")
        registry[name].update(icon=row["icon"], color=row["color"])
        changed = True
    if changed:
        save(cfg, registry)


@_in_turn
def set_look(cfg: Config, name: str, conn: sqlite3.Connection, *,
             icon: str | None = None, color: str | None = None) -> tuple[str, str]:
    """Give a project or part an icon, a color, or both; "" goes back to the
    default (a part's is its project's), None leaves it. Returns the (icon, color) it has now."""
    name = clean_name(name)
    settle_looks(cfg, conn)
    register(cfg, name, icon=icon, color=color)
    return next((r["icon"], r["color"]) for r in listing(cfg, conn) if r["name"] == name)


@_in_turn
def delete(cfg: Config, name: str, conn: sqlite3.Connection | None = None) -> int:
    """Forget a collection and its parts: the registry entries and every paper's
    explicit membership. Returns the number of papers taken out. Papers in it
    because of their folder are untouched (and keep the name alive). With
    `conn`, the other projects keep the looks they had."""
    from . import works

    if conn is not None:
        settle_looks(cfg, conn)
    name = clean_name(name)
    count = 0
    for work_id, work in works.load_all_readonly(cfg).items():
        if any(matches(n, name) for n in explicit(work)):
            mutable = works.load_one(cfg, work_id)
            if mutable is not None and take(mutable, name):
                records.write_json(works.works_dir(cfg) / f"{work_id}.json", mutable)
                count += 1
    registry = load(cfg)
    kept = _Registry({n: e for n, e in registry.items() if not matches(n, name)})
    kept._source = getattr(registry, "_source", None)
    if kept != registry:
        save(cfg, kept)
    return count


# --- Listing -------------------------------------------------------------------------------

def listing(cfg: Config, conn: sqlite3.Connection, all_works: dict | None = None) -> list[dict]:
    """Every collection with at least one paper, or registered: name, folder, shared, bib_file, `works` (papers in it, sub-collections included),
    `own` (papers in it directly), `implicit` (true if it exists only
    because of folders, so it cannot be renamed or emptied from refs),
    `icon` and `color` (looks.py; always given, with `icon_chosen` and
    `color_chosen` false for a default),
    `from_folders` (some papers are in it by their folder), `hidden` (left
    out of the sidebar), `pinned` (its place among the pins) and two dates
    for sorting, `created_at` and `used_at`.
    """
    from . import works

    all_works = works.load_all_readonly(cfg) if all_works is None else all_works
    registry = load(cfg)
    # Members by collection, from the index (explicit and folder-derived alike).
    members: dict[str, set[str]] = {}
    parsed_cols: dict[str, list[str]] = {}
    for row in conn.execute("SELECT DISTINCT work_id, collections FROM files "
                            "WHERE work_id IS NOT NULL AND collections IS NOT NULL "
                            "AND (hash IN (SELECT hash FROM paths) OR hash LIKE 'work:%')"):
        wid = row["work_id"]
        if wid not in all_works:            # removed: the index remembers its files, not to count them
            continue
        raw = row["collections"]
        cols = parsed_cols.get(raw)
        if cols is None:
            cols = cleaned(json.loads(raw)) if raw != "[]" else []
            parsed_cols[raw] = cols
        for name in cols:
            members.setdefault(name, set()).add(wid)
    # Works the index has not seen yet (just added) still count by their own field,
    # and we track which collections have at least one explicit member in O(W).
    explicit_names: set[str] = set()
    for work_id, work in all_works.items():
        for name in explicit(work):
            explicit_names.add(name)
            members.setdefault(name, set()).add(work_id)
    folder_born = derived_names(conn)
    # When each paper entered refs, for the dates below.
    entered = {wid: t for wid, w in all_works.items() if (t := _moment(w.get("created"))) is not None}

    names = set(members) | set(registry)
    # A sub-collection's parent is listed even when it has no paper of its own,
    # and accumulates all descendant memberships in O(C * depth) instead of O(C^2).
    subtree: dict[str, set[str]] = {n: set(ids) for n, ids in members.items()}
    for name in list(names):
        ids = members.get(name)
        cur = name
        while (cur := parent(cur)) is not None:
            names.add(cur)
            if ids:
                subtree.setdefault(cur, set()).update(ids)
    out = []
    for name in sorted(names):
        entry = registry.get(name) or {}
        derived = name in folder_born
        inside = subtree.get(name, set())
        times = [entered[w] for w in inside if w in entered]
        out.append({
            "name": name,
            "folder": entry.get("folder"),
            "shared": bool(entry.get("shared")),
            "bib_file": entry.get("bib_file"),
            "bib_live": bool(entry.get("bib_live")),
            "order": entry.get("order"),
            "label": entry.get("label"),
            "registered": name in registry,
            # Pinning, hiding or coloring it only notes that; it still exists only by its folder.
            "implicit": derived and name not in explicit_names
                        and not any(entry.get(k) for k in ("folder", "bib_file", "shared", "label")),
            # Some papers are in it because of their folder (a rename leaves those).
            "from_folders": derived,
            "hidden": bool(entry.get("hidden")),
            "pinned": entry.get("pinned"),
            # Seconds since 1970, for the sidebar's sorts: when it was made
            # (else when its first paper entered refs), and when papers last
            # went in (else when its newest paper entered refs).
            "created_at": _moment(entry.get("created")) or (min(times) if times else None),
            "used_at": max(filter(None, [_moment(entry.get("touched")), max(times, default=None)]), default=None),
            "works": len(inside),
            "own": len(members.get(name, set())),
            "icon": entry.get("icon"),
            "color": entry.get("color"),
        })
    dealt = looks.deal(out)
    for row in out:
        row["icon_chosen"], row["color_chosen"] = bool(row["icon"]), bool(row["color"])
        row["icon"], row["color"] = dealt[row["name"]]
    return out


def derived_names(conn: sqlite3.Connection) -> set[str]:
    """The folder-derived collections, from the index's paths."""
    rows = conn.execute("SELECT DISTINCT context, area, slug FROM paths WHERE context IS NOT NULL")
    return {name for row in rows
            if (name := implicit(contexts.Context(row["context"], row["area"] or "", row["slug"])))}


def _moment(stamp: str | None) -> float | None:
    """An ISO time stamp (refs', or Zotero's "2023-04-05 12:34:56") as
    seconds; a stamp without a zone is UTC, as both store it."""
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
