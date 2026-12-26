"""Taking back what you changed about a paper on the page: its reading status,
queue, tags and details.

Before a change is saved, the page's server remembers what it replaced, and
gives the page a token for it. Kept in memory: a change can be undone until the
server restarts. Files that were renamed or moved have a journal of their own
(rename.py).
"""

from __future__ import annotations

import copy
import secrets
import threading

KEPT = 5000                  # changes remembered; one action on many papers makes one for each


class _NOTHING:              # the key was not there (a class: copying it gives itself)
    pass


class Changes:
    def __init__(self) -> None:
        self._all: dict[str, dict] = {}
        self._lock = threading.Lock()

    def remember(self, before: dict, work: dict) -> str | None:
        """What was done to `work`, which was `before` (a deep copy) and is not
        saved yet. A token for undo(), or None when nothing changed."""
        old, new = before.get("user") or {}, work.get("user") or {}
        user = {key: (copy.deepcopy(old.get(key, _NOTHING)), copy.deepcopy(new.get(key, _NOTHING)))
                for key in {*old, *new} if old.get(key, _NOTHING) != new.get(key, _NOTHING)}
        if not user:
            return None
        change = {"work": work["id"], "user": user, "meta": copy.deepcopy(before.get("meta")),
                  "tags": (copy.deepcopy(before.get("tags")), copy.deepcopy(work.get("tags"))),
                  "keys": [key for key in work.get("keys") or [] if key not in (before.get("keys") or [])]}
        token = secrets.token_hex(8)
        with self._lock:
            self._all[token] = change
            while len(self._all) > KEPT:
                del self._all[next(iter(self._all))]
        return token

    def take(self, token: str) -> dict | None:
        """The change of a token, which is then forgotten."""
        with self._lock:
            return self._all.pop(token, None)


def put_back(work: dict, change: dict) -> bool:
    """Reverse a change on `work`, as it is now; the caller saves it. False, and
    nothing is touched, when what was changed has been changed again since."""
    user = work["user"]
    if any(user.get(key, _NOTHING) != after for key, (_, after) in change["user"].items()):
        return False
    for key, (before, _) in change["user"].items():
        if before is _NOTHING:
            user.pop(key, None)
        else:
            user[key] = before
    if change["user"].keys() & {"overrides", "confirmed"} and change["meta"] is not None:
        work["meta"] = change["meta"]        # derived again from the PDF's reading, if it has one
    before, after = change["tags"]
    if before != after and work.get("tags") == after:
        work["tags"] = before
    if change["keys"]:
        work["keys"] = [key for key in work.get("keys") or [] if key not in change["keys"]]
    return True
