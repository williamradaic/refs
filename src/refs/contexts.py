"""Folder awareness: turn a file's path into the project it belongs to.

A PDF's context is read off the folders it sits in, so moving the file in
Finder is the same as re-filing it in the app. The rules, tried in order:

  1. a folder shared with coauthors is its project (shared.py);
  2. each folder directly inside the library folder, or inside another watched
     folder, is a project; files loose in it belong to the folder itself. With
     one watched folder inside another, the inner one counts.

Example, with "Research" watched:
    Research/bets/readings/03-demand-estimation-ii/blp.pdf
    -> key "Research/bets", area "Research", slug "bets",
       below "readings/03-demand-estimation-ii"

The folders below a project are only words to search by. Headings in a project
come from the projects inside it (collection.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from .config import WHOLE

if TYPE_CHECKING:
    from .config import Config


@dataclass(frozen=True)
class Context:
    """Where a file lives, in the vocabulary of projects."""

    key: str                        # stable identifier, e.g. "Research/bets"
    area: str                       # the watched folder's name, or library, shared, other
    slug: str | None = None         # the project's folder: "bets"
    below: str = ""                 # the folders inside it: "readings/03-demand"

    @property
    def in_readings(self) -> bool:
        """In a folder of a "readings" folder (also "Required Readings")?"""
        return any("reading" in folder.lower() for folder in self.below.split("/")[:-1])


# --- The layout of one library -----------------------------------------------

def _parts(folder: str) -> tuple[str, ...]:
    return PurePosixPath(folder).parts


class Layout:
    """The library folder, the other watched folders and the shared ones."""

    def __init__(self, library: str, others: list[str], shared: dict[str, str] | None = None,
                 base: str = "") -> None:
        # The base folder's own name, when it is watched as a whole.
        self.whole = base if WHOLE in others else ""
        # Folders shared with coauthors, and their collections (collection.py).
        self.shared = {_parts(folder): name for folder, name in (shared or {}).items()}
        # The names they have as areas; the inner of two watched folders first.
        named = {_parts(folder): _parts(folder)[-1] for folder in others if folder != WHOLE}
        named[_parts(library)] = "library"
        self.watched = sorted(named.items(), key=lambda item: -len(item[0]))

    def derive(self, rel_path: str) -> Context:
        """Work out the context of a file from its stored path."""
        dirs = PurePosixPath(rel_path).parts[:-1]   # folders only, file name dropped

        key, area, slug = "other", "other", None
        used = 0   # number of leading folders that belong to the context itself

        def inside(parts: tuple[str, ...]) -> bool:
            return bool(parts) and dirs[:len(parts)] == parts

        shared = next(((parts, name) for parts, name in self.shared.items() if inside(parts)), None)
        watched = next(((parts, name) for parts, name in self.watched if inside(parts)), None)
        if shared is not None:
            parts, slug = shared
            key, area, used = f"shared/{slug}", "shared", len(parts)
        elif watched is not None:
            parts, area = watched
            key, used = area, len(parts)
            if len(dirs) > used:                    # a folder in the watched folder
                slug = dirs[used]
                key, used = f"{area}/{slug}", used + 1
        elif self.whole:                            # the whole base folder is watched
            key = area = self.whole
            if dirs:
                slug = dirs[0]
                key, used = f"{area}/{slug}", 1
        elif dirs:                                  # outside every watched folder
            area = key = dirs[0]
            used = 1

        return Context(key, area, slug, "/".join(dirs[used:]))


@lru_cache(maxsize=64)
def _cached_layout(library: str, others: tuple[str, ...], shared: tuple[tuple[str, str], ...], base: str) -> Layout:
    return Layout(library, list(others), dict(shared), base)


def layout_for(cfg: Config) -> Layout:
    """The layout of this library's folders (`library`, `other_folders`, shared collections)."""
    return _cached_layout(cfg.library, tuple(cfg.other_folders), tuple(sorted(cfg.shared_collections.items())),
                          cfg.base.name)
