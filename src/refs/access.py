"""Folders this Mac will not let refs read.

macOS guards Documents, Desktop, Downloads, iCloud Drive and other synced
folders: each program needs your permission to look inside. A folder it guards
can still be seen (`is_dir()` says yes), but listing it fails with "Operation
not permitted" (EPERM). A program started at login, as `refs serve` is, is often
refused without any question on the screen. So a refusal is never read as an
empty folder: the walks (storage.py, onboarding.py) collect what they could not
open here, and the page says so and how to allow it.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

# Full Disk Access in System Settings. On a macOS that does not know the last
# part, this opens Privacy & Security itself, so the page also names the entry.
SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"

# Not a refusal: the folder went away (or never was).
_GONE = {errno.ENOENT, errno.ENOTDIR}


def refusal(path: str, error: OSError) -> dict | None:
    """What to report for a folder or file that could not be read: {"path",
    "by" ("macos" for its privacy guard, else "permissions" or "error"),
    "why"}. None when it is simply gone."""
    if error.errno in _GONE:
        return None
    by = ("macos" if error.errno == errno.EPERM
          else "permissions" if error.errno == errno.EACCES else "error")
    return {"path": path, "by": by, "why": error.strerror or type(error).__name__}


def check(folder: Path, name: str) -> dict | None:
    """Try to list a folder: the refusal, or None if it can be read (or is gone)."""
    try:
        with os.scandir(folder) as entries:
            next(entries, None)
        return None
    except OSError as error:
        return refusal(name, error)


def program() -> str:
    """The program macOS must allow: the Python that runs refs, links resolved."""
    return os.path.realpath(sys.executable)


def open_settings() -> None:
    subprocess.run(["open", SETTINGS_URL], capture_output=True, timeout=15)


def show_program() -> None:
    """Show the program in Finder, to drag it into the System Settings list."""
    subprocess.run(["open", "-R", program()], capture_output=True, timeout=15)


def advice(blocked: list[dict]) -> str:
    """How to fix it, in a sentence or two, for the terminal and doctor."""
    if any(b["by"] == "macos" for b in blocked):
        return ("allow it in System Settings > Privacy & Security > Full Disk Access: "
                f"add {program()}, then `refs service restart`")
    return "check the folder's permissions in Finder (Get Info)"
