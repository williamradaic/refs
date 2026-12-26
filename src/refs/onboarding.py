"""First run: what the onboarding (web page and `refs init`) needs to ask.

Onboarding runs while refs is not set up (no library folder, config.not_set_up)
and asks, in order: the library folder, the other folders that hold papers (shown
as a tree with PDF counts), private folders, the folder for notes, and the API key and how much to read. The answers are saved with
settings.save(), like any change on the settings page.

Everything here only looks: it lists folders and counts PDFs, nothing more.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import access, config, storage

# How deep the tree the page shows goes (counts still include everything below).
TREE_DEPTH = 3
# A large library: stop counting after this many seconds and say so.
TIME_LIMIT = 20.0
# The notes folder suggested in the library when there is no Obsidian vault.
NOTES_FOLDER = "paper-notes"

# Folder names that suggest paperwork (leave out entirely) or confidential
# work (never send to the AI). Whole words only, so "taxation" is not "tax".
# The "likely" ones are ticked for you; the others are only offered.
_PAPERWORK_LIKELY = re.compile(r"\b(visa|passports?|immigration|i-?20|ds-?2019)\b", re.I)
_PAPERWORK = re.compile(r"\b(taxes|tax-returns?|insurance|medical|banking|payroll|paystubs?|"
                        r"lease|receipts?|reimbursements?|contracts?|admin|personal|private)\b", re.I)
_CONFIDENTIAL = re.compile(r"\b(referee|refereeing|referee-reports?|confidential)\b", re.I)
_LEADING_NUM_RE = re.compile(r"^\d+[\s_\-.]+")
_WORD_SPLIT_RE = re.compile(r"[\s_\-]+")


def _classify_private(rel: str, name: str) -> tuple[str, bool] | None:
    """Classify a folder named like paperwork or confidential work as
    (kind, ticked) or None. Only short names count ("Taxes", "visa", "referee"):
    a long one is a paper or a topic, and nothing inside a readings folder is
    paperwork."""
    if "reading" in rel.lower():
        return None
    words = [w for w in _WORD_SPLIT_RE.split(_LEADING_NUM_RE.sub("", name)) if w]
    if len(words) > 2:
        return None
    if _CONFIDENTIAL.search(name):
        return ("no_llm", True)
    if _PAPERWORK_LIKELY.search(name):
        return ("exclude", True)
    if _PAPERWORK.search(name):
        return ("exclude", False)
    return None


@dataclass
class Folder:
    """One folder of the tree: its PDFs include every folder below it."""

    name: str
    path: str                                   # relative to the folder looked in
    pdfs: int = 0
    children: list[Folder] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"name": self.name, "path": self.path, "pdfs": self.pdfs,
                "children": [c.as_dict() for c in sorted(self.children, key=lambda c: c.name.lower())]}


def shared_places() -> set[Path]:
    """Folders that hold everything you have, so none of them is a library folder."""
    return {Path.home().resolve(), *(Path(p["path"]) for p in places())}


def places() -> list[dict]:
    """Folders on this Mac where a library folder could be, most likely first."""
    home = Path.home()
    cloud = home / "Library" / "CloudStorage"
    found: list[tuple[str, Path]] = []
    if (dropbox := config.find_dropbox()) is not None:
        found.append(("Dropbox", dropbox))
    found.append(("iCloud Drive", home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"))
    if cloud.is_dir():
        for entry in sorted(cloud.iterdir()):
            if entry.name.startswith("GoogleDrive-"):
                found.append(("Google Drive", entry / "My Drive"))
            elif entry.name.startswith("OneDrive"):
                found.append(("OneDrive", entry))
            elif entry.name.startswith("Box"):
                found.append(("Box", entry))
    found.append(("Documents", home / "Documents"))
    seen: set[Path] = set()
    out = []
    for label, path in found:
        if path.is_dir():
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                out.append({"label": label, "path": str(resolved)})
    return out


def survey(root: Path, ignore_dirs: frozenset[str] | None = None,
           time_limit: float = TIME_LIMIT) -> dict:
    """Walk a folder once: the tree of folders with PDF counts (to
    TREE_DEPTH levels), folders whose names suggest they are private, and
    whether the walk finished in time. Hidden folders, app bundles and the
    usual ignored names (.git, node_modules, ...) are skipped."""
    ignore = ignore_dirs if ignore_dirs is not None else frozenset(
        n.lower() for n in config.DEFAULTS["ignore_dirs"])
    top = Folder(name=root.name, path="")
    nodes: dict[str, Folder] = {"": top}
    suggestions: list[dict] = []
    started = time.monotonic()
    complete = True

    root_str = str(root).rstrip(os.sep)
    prefix_len = len(root_str) + 1
    # Folders that cannot be opened (macOS refused, say): said, never counted as empty.
    blocked: list[dict] = []

    def refused(error: OSError) -> None:
        folder = os.fsdecode(error.filename or root_str)
        if (found := access.refusal(folder[prefix_len:], error)) is not None:
            blocked.append(found)

    for current, dirs, files in os.walk(root_str, onerror=refused):
        if time.monotonic() - started > time_limit:
            complete = False
            break
        rel = "" if current == root_str else current[prefix_len:]
        depth = 0 if not rel else rel.count(os.sep) + 1
        # Prune in place: os.walk then never enters these.
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ignore
                   and not d.endswith(storage.BUNDLES)]
        for d in dirs:
            child_rel = f"{rel}/{d}" if rel else d
            if depth < TREE_DEPTH:
                node = Folder(name=d, path=child_rel)
                nodes[rel].children.append(node)
                nodes[child_rel] = node
            classified = _classify_private(child_rel, d)
            if classified is not None:
                kind, ticked = classified
                suggestions.append({"path": child_rel, "kind": kind, "ticked": ticked})
        pdfs = sum(1 for f in files if f.lower().endswith(".pdf") and not f.startswith("._"))
        if pdfs:
            # Add to this folder's count and to every shown folder above it.
            parts = rel.split(os.sep) if rel else []
            for i in range(min(len(parts), TREE_DEPTH) + 1):
                nodes["/".join(parts[:i])].pdfs += pdfs

    # A suggested folder inside another suggested one adds nothing, unless it is
    # ticked and its parent is not ("Personal" offered, "Personal/visa" ticked).
    by_path = {s["path"]: s["ticked"] for s in suggestions}
    kept = []
    for s in suggestions:
        path = s["path"]
        ticked = s["ticked"]
        covered = False
        idx = path.rfind("/")
        while idx != -1:
            parent = path[:idx]
            parent_ticked = by_path.get(parent)
            if parent_ticked is not None and (parent_ticked or not ticked):
                covered = True
                break
            idx = path.rfind("/", 0, idx)
        if not covered:
            kept.append(s)
    return {"tree": top.as_dict(), "suggestions": kept, "complete": complete,
            "blocked": blocked, "program": access.program(),
            "seconds": round(time.monotonic() - started, 1)}


def estimate(pdfs: int, per_pdf: float) -> dict:
    """What reading this many PDFs costs, roughly (`per_pdf`: providers.py)."""
    dollars = pdfs * per_pdf
    return {"pdfs": pdfs, "dollars": round(dollars, 2),
            "minutes": max(1, round(pdfs * 4 / 60))}       # about 4 s a PDF, one at a time


def pdfs_in(tree: dict, folders: list[str], exclude: list[str] = ()) -> int:
    """PDFs in the chosen folders, from a survey's tree (as the page counts them)."""
    path = tree["path"]
    if any(config.inside(path or config.WHOLE, f) for f in folders) and not any(config.inside(path, f) for f in exclude):
        return tree["pdfs"]
    return sum(pdfs_in(child, folders, exclude) for child in tree["children"])
