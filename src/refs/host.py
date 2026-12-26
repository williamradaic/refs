"""How refs was installed: the `refs` command (uv), or inside the desktop app.

The app (desktop/) carries its own Python and starts it with REFS_APP set to
where the app is. What to do to restart, update or remove refs differs, and
macOS then asks about the app, not about the Python in it.
"""

from __future__ import annotations

import os
import signal
import threading
import time
from pathlib import Path


def app() -> Path | None:
    """The desktop app this refs runs in. None: the installed command, or a checkout."""
    where = os.environ.get("REFS_APP")
    return Path(where) if where else None


def restart() -> str:
    where = app()
    return f"quit {where.stem} and open it again" if where else "run `refs service restart`"


def update() -> str:
    where = app()
    return f"get the newest {where.stem}" if where else "`uv tool upgrade refs`"


def remove() -> str:
    where = app()
    return f"move {where.name} to the Trash" if where else "uv tool uninstall refs"


def leftovers() -> list[tuple[str, Path]]:
    """What the app made outside itself, for `refs uninstall`: its window's data and
    the `refs` command it linked to itself."""
    where = app()
    if not where:
        return []
    link = Path.home() / ".local/bin/refs"
    ours = link.is_symlink() and Path(os.readlink(link)).is_relative_to(where)
    return [("the app's window data", Path.home() / "Library/Application Support/refs-desktop"),
            *([("the refs command", link)] if ours else [])]


def stop_with(parent: int) -> None:
    """End this server when `parent`, the app that started it, is gone without having
    said so (it crashed, or was forced to quit): nobody would stop it otherwise."""
    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(2)
        os.kill(os.getpid(), signal.SIGTERM)
    threading.Thread(target=watch, daemon=True, name="app").start()
