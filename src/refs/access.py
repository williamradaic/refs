"""Folders this Mac will not let refs read.

macOS guards Documents, Desktop, Downloads, iCloud Drive and other synced
folders: each program needs your permission to look inside. A folder it guards
can still be seen (`is_dir()` says yes), but listing it fails with "Operation
not permitted" (EPERM). A program started at login, as `refs serve` is, is often
refused without any question on the screen. So a refusal is never read as an
empty folder: the walks (storage.py, onboarding.py) collect what they could not
open here, and the page says so and how to allow it.

macOS may also ask on the screen first. Until the question is answered, opening
the folder does not fail: it waits, for as long as that takes. `answers` finds
that out without making a page wait with it.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import host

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


# Folders being opened to see whether they answer: path -> (when it began, done).
_opening: dict[str, tuple[float, threading.Event]] = {}
_opening_lock = threading.Lock()


def answers(folder: Path, seconds: float = 0.5) -> bool:
    """Does opening this folder give an answer (its contents or a refusal)
    within `seconds`? False while macOS holds it back, as it does while its
    permission question is on the screen. However often this is asked, one
    thread per folder waits; a folder already waiting that long gets False at once."""
    path = str(folder)

    def look() -> None:
        try:
            check(folder, path)
        finally:
            with _opening_lock:
                del _opening[path]
            done.set()

    with _opening_lock:
        if path in _opening:
            began, done = _opening[path]
        else:
            began, done = _opening[path] = (time.monotonic(), threading.Event())
            threading.Thread(target=look, daemon=True).start()
    return done.wait(max(0.0, began + seconds - time.monotonic()))


def program() -> str:
    """The program macOS must allow: the desktop app, or the Python that runs
    refs, links resolved."""
    return str(host.app() or os.path.realpath(sys.executable))


def open_settings() -> None:
    subprocess.run(["open", SETTINGS_URL], capture_output=True, timeout=15)


def show_program() -> None:
    """Show the program in Finder, to drag it into the System Settings list."""
    subprocess.run(["open", "-R", program()], capture_output=True, timeout=15)


def advice(blocked: list[dict]) -> str:
    """How to fix it, in a sentence or two, for the terminal and doctor."""
    if any(b["by"] == "macos" for b in blocked):
        return ("allow it in System Settings > Privacy & Security > Full Disk Access: "
                f"add {program()}, then {host.restart()}")
    return "check the folder's permissions in Finder (Get Info)"
