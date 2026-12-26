"""Saved searches: the ones you keep in the sidebar.

A saved search is a name and the text of a search, as you would type it; what
was open when you saved it (a project, a tag, a reading status) is part of that
text. It holds no papers: opening it searches again.

They are in <state>/searches.json, by an id of their own, so that changes made
on two Macs are combined (records.merge).
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from . import collection, query, records
from .config import Config

LONGEST_NAME = 80


class Invalid(ValueError):
    """A saved search that cannot be saved; the message says why."""


def path(cfg: Config) -> Path:
    return cfg.absolute(cfg.state_dir) / "searches.json"


def _load(cfg: Config) -> dict:
    """The file as read, to be changed in place and written back (records.py)."""
    file = path(cfg)
    data = records.read_json(file)
    if data is None and records.state(file) == "damaged":
        from . import safety
        safety.mend(cfg, file)                     # a copy from an earlier day, if there is one
        data = records.read_json(file)
    data = data if data is not None else {}
    data.setdefault("searches", {})
    return data


def listing(cfg: Config) -> list[dict]:
    """Every saved search, in your order: id, name, query."""
    found = _load(cfg)["searches"].items()
    return [{"id": key, "name": entry["name"], "query": entry["query"]}
            for key, entry in sorted(found, key=lambda kv: (kv[1].get("order") or 0, kv[1].get("created") or "", kv[0]))]


def save(cfg: Config, name: str, text: str, search_id: str | None = None) -> dict:
    """Save a search after the others, or change the one with this id. One that
    was deleted comes back under its id, in its place if `arrange` says so."""
    name, text = " ".join(name.split()), " ".join(text.split())
    if not name:
        raise Invalid("Type a name first.")
    if len(name) > LONGEST_NAME:
        raise Invalid(f"The name is too long: {LONGEST_NAME} characters at most.")
    if not text:
        raise Invalid("Type what to search for.")
    with records.turn(path(cfg).parent):
        data = _load(cfg)
        kept = data["searches"]
        if any(entry["name"].casefold() == name.casefold() for key, entry in kept.items() if key != search_id):
            raise Invalid(f"There is a saved search called {name} already.")
        search_id = search_id or secrets.token_hex(6)
        entry = kept.setdefault(search_id, {
            "order": max((e.get("order") or 0 for e in kept.values()), default=0) + 1,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        entry.update(name=name, query=text)
        records.write_json(path(cfg), data)
    return {"id": search_id, "name": name, "query": text}


def delete(cfg: Config, search_id: str) -> bool:
    """Forget a saved search. False if it is gone already."""
    with records.turn(path(cfg).parent):
        data = _load(cfg)
        if data["searches"].pop(search_id, None) is None:
            return False
        records.write_json(path(cfg), data)
    return True


def arrange(cfg: Config, ids: list[str]) -> None:
    """Put the saved searches in this order (1, 2, …)."""
    with records.turn(path(cfg).parent):
        data = _load(cfg)
        known = [key for key in dict.fromkeys(ids) if key in data["searches"]]
        for at, key in enumerate(known, start=1):
            data["searches"][key]["order"] = at
        if known:
            records.write_json(path(cfg), data)


# A project in a search: #bets, -#bets, project:bets.
_PROJECT = re.compile(rf"(?<!\S)([{''.join(re.escape(m) for m in query.MINUS)}]?(?:#|(?:project|collection|course):))(\S+)", re.I)


def project_renamed(cfg: Config, old: str, new: str) -> None:
    """A project has a new name: the searches that name it, or a part of it, follow."""
    def renamed(found: re.Match) -> str:
        parts = found[2].split(",")
        out = []
        changed_part = False
        for raw in parts:
            name = raw.lower()
            if collection.matches(name, old):
                out.append(new + name[len(old):])
                changed_part = True
            else:
                out.append(raw)
        return found[1] + ",".join(out) if changed_part else found[0]

    if not path(cfg).exists():
        return
    with records.turn(path(cfg).parent):
        data = _load(cfg)
        changed = False
        for entry in data["searches"].values():
            text = _PROJECT.sub(renamed, entry["query"])
            changed |= text != entry["query"]
            entry["query"] = text
        if changed:
            records.write_json(path(cfg), data)
