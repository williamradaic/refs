"""Folder awareness: turn a file's path into the project it belongs to.

A PDF's context is read off the folders it sits in, so moving the file in
Finder is the same as re-filing it in the app. The rules, tried in order:

  1. a folder shared with coauthors is its project (shared.py);
  2. the quick-add folder is the library itself, not a project;
  3. each folder directly inside a watched folder is a project; files loose in
     a watched folder belong to the folder itself. With one watched folder
     inside another, the inner one counts.

Example, with "Research" watched:
    Research/bets/readings/03-demand-estimation-ii/blp.pdf
    -> key "Research/bets", area "Research", slug "bets", section "readings",
       topic "Demand estimation II", order 3
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config

# "03-demand-estimation-ii" -> order 3, name "demand-estimation-ii"
ORDERED_RE = re.compile(r"^(\d{1,3})[-_ .]+(.+)$")
_TOPIC_SPLIT_RE = re.compile(r"[-_\s]+")

ROMAN = {"ii", "iii", "iv", "vi", "vii", "viii", "ix"}


@dataclass(frozen=True)
class Context:
    """Where a file lives, in the vocabulary of projects."""

    key: str                        # stable identifier, e.g. "Research/bets"
    area: str                       # the watched folder's name, or dump, shared, other
    slug: str | None = None         # the project's folder: "bets"
    section: str | None = None      # first folder below the project: "readings"
    topic: str | None = None        # "Demand estimation II"
    topic_order: int | None = None  # 3


def pretty_topic(folder: str) -> tuple[str, int | None]:
    """"03-demand-estimation-ii" -> ("Demand estimation II", 3)."""
    order: int | None = None
    name = folder
    ordered = ORDERED_RE.match(folder)
    if ordered:
        order, name = int(ordered.group(1)), ordered.group(2)
    words = _TOPIC_SPLIT_RE.split(name.strip())
    # Roman numerals are upper-cased; "i" only when it is the last word, since
    # elsewhere it is more likely part of a phrase.
    words = [
        w.upper() if (w.lower() in ROMAN or (w.lower() == "i" and i == len(words) - 1 and i > 0)) else w
        for i, w in enumerate(words)
    ]
    label = " ".join(w for w in words if w)
    return (label[:1].upper() + label[1:] if label else folder), order


# --- The layout of one library -----------------------------------------------

def _parts(folder: str) -> tuple[str, ...]:
    return tuple(p for p in folder.split("/") if p)


class Layout:
    """The watched folders of one library, the quick-add folder and the shared ones."""

    def __init__(self, roots: list[str], dump: str, shared: dict[str, str] | None = None,
                 library: str = "") -> None:
        # The library folder's own name, when it is watched as a whole.
        self.library = library if "." in roots else ""
        # Folders shared with coauthors, and their collections (collection.py).
        self.shared = {_parts(folder): name for folder, name in (shared or {}).items()}
        self.dump = _parts(dump)
        self.roots = [parts for root in roots if root != "." and (parts := _parts(root)) and parts != self.dump]
        self.roots.sort(key=len, reverse=True)           # the inner of two watched folders first

    def derive(self, rel_path: str) -> Context:
        """Work out the context of a file from its library-relative path."""
        dirs = PurePosixPath(rel_path).parts[:-1]   # folders only, file name dropped

        # --- Step 1: find the context and how many folders it uses up -------
        key, area, slug = "other", "other", None
        used = 0   # number of leading folders that belong to the context itself

        def inside(parts: tuple[str, ...]) -> bool:
            return bool(parts) and dirs[:len(parts)] == parts

        shared = next(((parts, name) for parts, name in self.shared.items() if inside(parts)), None)
        root = next((parts for parts in self.roots if inside(parts)), None)
        if shared is not None:
            parts, slug = shared
            key, area, used = f"shared/{slug}", "shared", len(parts)
        elif inside(self.dump):
            key, area, used = "dump", "dump", len(self.dump)
        elif root is not None:
            key = area = root[-1]
            used = len(root)
            if len(dirs) > used:                    # a folder in the watched folder
                slug = dirs[used]
                key, used = f"{area}/{slug}", used + 1
        elif self.library:                          # the whole library folder is watched
            key = area = self.library
            if dirs:
                slug = dirs[0]
                key, used = f"{area}/{slug}", 1
        elif dirs:                                  # outside every watched folder
            area = key = dirs[0]
            used = 1

        # --- Step 2: read section and topic from the folders below the context
        below = dirs[used:]
        section = below[0] if below else None

        topic, topic_order = None, None
        for i, folder in enumerate(below):
            # A "readings" folder (also "Required Readings") groups papers by topic:
            # the folder right under it names the topic.
            if "reading" in folder.lower() and i + 1 < len(below):
                topic, topic_order = pretty_topic(below[i + 1])
                break

        return Context(key, area, slug, section, topic, topic_order)


@lru_cache(maxsize=64)
def _cached_layout(roots: tuple[str, ...], dump: str, shared: tuple[tuple[str, str], ...], library: str) -> Layout:
    return Layout(list(roots), dump, dict(shared), library)


def layout_for(cfg: Config) -> Layout:
    """The layout of this library's folders (`roots`, `dump`, shared collections)."""
    return _cached_layout(tuple(cfg.roots), cfg.dump, tuple(sorted(cfg.shared_collections.items())),
                          cfg.dropbox_root.name)
