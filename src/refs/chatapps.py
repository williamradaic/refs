"""Connecting chat apps to refs: how each is told to start `refs mcp` (mcp_server.py).

- Claude Desktop installs an extension, a small `.mcpb` file. refs makes one that
  names this very program and opens it; Claude then asks the person. (Its other
  way, claude_desktop_config.json, is not used: Claude rewrites that file while
  it runs, and has been losing what others put in it.)
- ChatGPT's desktop app and Codex share `~/.codex/config.toml`. refs adds one
  table to it, or takes it out, and leaves the rest as it is.
- Any other app that runs local MCP servers takes the command (`command`).

The command is this Python with `-m refs.cli mcp`, not `refs`, so it is right for
an installed `refs` and for the copy inside the desktop app alike. `-P` keeps
the folder it is started in out of what Python loads.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import zipfile
from pathlib import Path

from . import __version__, config
from .brand import APP

NAME = "refs"                                    # what the server is called in the apps' settings
# What tells one library, or the desktop app, from another (config.load).
_ENVIRONMENT = ("REFS_CONFIG", "REFS_BASE_FOLDER", "REFS_INDEX_DB", "REFS_APP")


class Refused(Exception):
    """It could not be connected; the message says why."""


def command() -> dict:
    """What starts the server, as apps write it down."""
    env = {name: value for name in _ENVIRONMENT if (value := os.environ.get(name))}
    return {"command": sys.executable, "args": ["-P", "-m", "refs.cli", "mcp"], **({"env": env} if env else {})}


def as_json() -> str:
    """The form most apps accept in their settings file."""
    return json.dumps({"mcpServers": {NAME: command()}}, indent=2)


# --- Claude Desktop ------------------------------------------------------------------

def extension_path(cfg: config.Config) -> Path:
    return cfg.index_db.parent / f"{APP} for Claude.mcpb"


def make_extension(cfg: config.Config) -> Path:
    """Write the file Claude Desktop installs."""
    from .mcp_server import TOOLS

    start = command()
    manifest = {
        "manifest_version": "0.3",
        "name": NAME,
        "display_name": APP,
        "version": __version__,
        "description": "Search, read and cite the papers in your library.",
        "long_description": f"Lets Claude look up the papers in your {APP} library, read them and make references. It cannot "
                            "change anything. What Claude looks up is sent to Anthropic as part of your chat. Papers in "
                            f"folders you marked as never sent to the AI are left out.\n\nIt works on this computer only. If {APP} "
                            f"is moved or installed again, add it to Claude again from {APP}'s settings.",
        "author": {"name": "William Radaic"},
        "icon": "icon.png",
        "server": {"type": "binary", "entry_point": "server/start.json", "mcp_config": start},
        "tools": [{"name": tool.__name__, "description": title} for title, tool in TOOLS.items()],
        "compatibility": {"platforms": [sys.platform]},
        "license": "MIT",
    }
    path = extension_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
            bundle.writestr("server/start.json", json.dumps(start, indent=2))      # (the format wants a file here)
            bundle.write(Path(__file__).parent / "web/static/icons/app-512.png", "icon.png")
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return path


def open_in_claude(cfg: config.Config) -> None:
    """Hand the extension to Claude Desktop, which asks whether to install it."""
    path = make_extension(cfg)
    try:
        done = subprocess.run(["open", "-a", "Claude", str(path)], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        raise Refused(f"Claude could not be opened. The file for it is {config.short_home(path)}.") from None
    if done.returncode:
        raise Refused("Claude is not on this Mac. Get the desktop app from claude.com/download, then try again.")


# --- ChatGPT and Codex ---------------------------------------------------------------

def _chatgpt_file() -> Path:
    return (Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml").resolve()


def _chatgpt_settings():
    import tomlkit

    path = _chatgpt_file()
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8")) if path.is_file() else tomlkit.document()
    except (OSError, ValueError) as error:       # (tomlkit's errors are ValueErrors)
        raise Refused(f"{config.short_home(path)} cannot be read: {error}") from None


def chatgpt_status() -> str:
    """ "none", "connected", "old" (another copy of refs is), or "unreadable"."""
    try:
        servers = _chatgpt_settings().unwrap().get("mcp_servers")
    except Refused:
        return "unreadable"
    ours = servers.get(NAME) if isinstance(servers, dict) else None
    if not isinstance(ours, dict):
        return "none"
    now = command()
    return "connected" if all(ours.get(key) == now.get(key) for key in ("command", "args", "env")) else "old"


def connect_chatgpt(on: bool = True) -> None:
    """Add refs to the settings of ChatGPT and Codex, or take it out."""
    import tomlkit

    path, document = _chatgpt_file(), _chatgpt_settings()
    servers = document.get("mcp_servers")
    if servers is not None and not isinstance(servers, dict):
        raise Refused(f"{config.short_home(path)} has an mcp_servers that is not a table.")
    if on:
        if servers is None:
            servers = document["mcp_servers"] = tomlkit.table(is_super_table=True)
        ours = servers.get(NAME)
        if isinstance(ours, dict):               # keeps what the person set besides
            ours.pop("env", None)
            ours.update(command())
        else:
            servers[NAME] = command()
    elif servers and NAME in servers:
        del servers[NAME]
        if not servers:
            del document["mcp_servers"]
    else:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o777       # it can hold secrets of other servers
    except OSError:
        mode = 0o600
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.refs.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                fd = -1
                handle.write(tomlkit.dumps(document))
        finally:
            if fd >= 0:
                os.close(fd)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def about() -> dict:
    """What the settings window shows."""
    return {"chatgpt": chatgpt_status(), "config": as_json()}
