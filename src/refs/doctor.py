"""`refs doctor` (is everything in order?) and `refs uninstall` (take refs off this Mac).

Doctor's report is what to send when asking for help: it names folders and
states, never the API key or any paper.

Uninstall removes only what refs itself created on this Mac, file by file:
the login service, the index and its lock files, the caches, the log, and
(unless kept) the settings file and the Keychain key. It never touches your
PDFs, refs' records in the library folder (works, reads: a reinstall picks
them up again), or your notes.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__, config, safety

OK, WARN, BAD = "✓", "!", "✗"
OPENALEX_KEY = "the OpenAlex key in the Keychain"
API_KEY = " API key in the Keychain"
CHATGPT = "the connection in the settings of ChatGPT and Codex"


@dataclass
class Check:
    state: str          # OK, WARN or BAD
    name: str
    detail: str
    fix: str = ""


_home = config.short_home


def checks(online: bool = True) -> list[Check]:
    """Everything doctor looks at, in order. `online` also asks the AI service
    whether the key works (free) and the local server whether it answers."""
    from . import access, bert, budget, embed, fulltext, index, keys, notes, providers, records, resolve, service
    from . import ask as asking

    out: list[Check] = [Check(OK, "refs", f"{__version__}, Python {sys.version.split()[0]}, "
                                         f"running from {_home(Path(__file__).parent)}")]
    path = config.config_path()
    try:
        cfg = config.load()
    except SystemExit as error:
        out.append(Check(BAD, "settings", f"{_home(path)}: {error}", "fix the file, or move it away and run `refs init`"))
        return out
    out.append(Check(OK if path.is_file() else WARN, "settings",
                     _home(path) if path.is_file() else "no settings file yet",
                     "" if path.is_file() else "run `refs init`, or open the page"))

    server_status = _status(service.PORT) if online else None

    # The library and its folders.
    if problem := config.not_set_up(cfg):
        out.append(Check(BAD, "library", problem, "run `refs init`, or open the page"))
    else:
        missing = [r for r in cfg.other_folders if not cfg.absolute(r).is_dir()]
        out.append(Check(BAD if missing else OK, "library",
                         ", ".join(cfg.watched_names())
                         + (f"; missing: {', '.join(missing)}" if missing else ""),
                         "fix the other folders on the settings page" if missing else ""))
        # Can they be read? macOS answers per program: this command (run from your
        # terminal) and the background service can get different answers.
        blocked = [b for r in cfg.watched if (b := access.check(cfg.absolute(r), r))]
        if blocked:
            out.append(Check(BAD, "folder access", f"this terminal cannot read {', '.join(b['path'] for b in blocked)} "
                                                   f"({blocked[0]['why']})",
                             "allow your terminal app under System Settings > Privacy & Security > Files and Folders"))
        theirs = ((server_status or {}).get("blocked") or []) if online else []
        if theirs:
            out.append(Check(BAD, "folder access", f"the running refs cannot read {', '.join(b['path'] for b in theirs[:5])} "
                                                   f"({theirs[0]['why']})", access.advice(theirs)))

    # The index and what it holds.
    conn = None
    pdfs = 0
    try:
        try:
            conn = index.connect(cfg)
            pdfs = conn.execute("SELECT COUNT(DISTINCT hash) FROM paths").fetchone()[0]
            unread = conn.execute("SELECT COUNT(*) FROM files WHERE status IS NULL "
                                  "AND hash IN (SELECT hash FROM paths)").fetchone()[0]
            out.append(Check(OK if pdfs else WARN, "index",
                             f"{pdfs:,} PDF{'' if pdfs == 1 else 's'}, {unread:,} not identified "
                             f"({_home(cfg.index_db)})",
                             "" if pdfs else "run `refs scan`"))
        except Exception as error:                          # noqa: BLE001 (report, do not crash)
            out.append(Check(BAD, "index", f"cannot open {_home(cfg.index_db)}: {error}",
                             "delete the index file; `refs scan` rebuilds it"))

        # Data written by a newer refs (records.SCHEMA).
        state = cfg.absolute(cfg.state_dir)
        newer = 0
        works_dir = state / "works"
        try:
            with os.scandir(works_dir) as entries:
                for entry in entries:
                    if entry.name.endswith(".json") and entry.is_file():
                        data = records.read_json(Path(entry.path))
                        newer += bool(data and int(data.get("schema", 0)) > records.SCHEMA)
        except FileNotFoundError:
            pass
        review_file = state / "review.json"
        if review_file.is_file():
            data = records.read_json(review_file)
            newer += bool(data and int(data.get("schema", 0)) > records.SCHEMA)
        if newer:
            out.append(Check(BAD, "data", f"{newer} records were written by a newer refs",
                             "update: `uv tool upgrade refs`"))

        # What was damaged or in conflict, and the daily copies (safety.py).
        said = safety.messages(cfg)
        if said:
            # (Not what they say: that names papers, and this output may be shared.)
            out.append(Check(WARN, "records", f"{len(said)} message{'s' if len(said) > 1 else ''} about damaged or "
                                              "conflicting records", "open the page to read them"))
        kept = safety.copies(cfg)
        out.append(Check(OK if kept or not pdfs else WARN, "daily copies",
                         f"{len(kept)} of the records, the newest from {kept[0].stem[:10]}" if kept else "none yet",
                         "" if kept or not pdfs else "run `refs scan`"))

        # The AI service's key.
        choice = providers.of(cfg)
        service_name = choice.provider.company
        state = keys.api_key_status(choice.provider.id)
        if choice.provider.local:
            from . import local
            problem = local.problem_with(choice) if choice.model else "no model is chosen"
            out.append(Check(WARN if problem else OK, "AI model", f"on this Mac: {choice.model or 'none'}"
                             + (f", but {problem}" if problem else ""),
                             "settings page, under AI service" if problem else ""))
        elif state == "missing":
            out.append(Check(WARN, "API key", f"none for {service_name}: only PDFs that print a DOI, arXiv or NBER number are identified",
                             "settings page, or `refs setup-key`"))
        else:
            where = choice.provider.key_env if state == "environment" else "the Keychain"
            problem = providers.problem_with(choice, keys.get_api_key(choice.provider.id)) if online else None
            out.append(Check(WARN if problem else OK, "API key",
                             f"in {where}" + (f", but {problem}" if problem else f", accepted by {service_name}" if online else "") + f" ({choice.model})",
                             "check the key and the model on the settings page" if problem else ""))

        # OpenAlex, the second registry: its key is optional.
        openalex = keys.openalex_status()
        limited = resolve.blocked_for(resolve.OPENALEX) > 0
        problem = keys.problem_with_openalex(keys.get_openalex_key()) if online and openalex != "missing" else None
        said = "no key (optional)" if openalex == "missing" else \
            "key in " + ("OPENALEX_API_KEY" if openalex == "environment" else "the Keychain")
        out.append(Check(WARN if limited or problem else OK, "OpenAlex",
                         said + (f", but {problem}" if problem else "")
                         + ("; today's allowance is used up, lookups that need it wait" if limited else ""),
                         "replace it on the settings page" if problem else
                         f"a free key allows ten times more: {keys.OPENALEX_PAGE}, then `refs setup-key --openalex`"
                         if limited and openalex == "missing" else ""))

        # Spending this month.
        if conn is not None:
            read, ask = budget.spent_this_month(conn), asking.spent_this_month(conn)
            full = read >= cfg.read_monthly_cap
            out.append(Check(WARN if full else OK, "spending",
                             f"reading ${read:.2f} of ${cfg.read_monthly_cap:.2f} this month; "
                             f"asking ${ask:.2f} of ${cfg.ask_monthly_cap:.2f}",
                             "raise read_monthly_cap on the settings page" if full else ""))

        # Notes.
        if cfg.notes_folder is None:
            out.append(Check(OK, "notes", "off (no folder set)"))
        else:
            missing = notes.problem(cfg)
            out.append(Check(WARN if missing else OK, "notes",
                             missing or _home(cfg.notes_folder) + (" (in an Obsidian vault)" if notes.vault(cfg) else ""),
                             "put it back, or choose another on the settings page" if missing else ""))

        # The search model (downloaded once).
        model_here = bert.downloaded(embed.CACHE_DIR, cfg.embedding_model)
        out.append(Check(OK if model_here else WARN, "search model",
                         cfg.embedding_model + ("" if model_here else ": not downloaded yet"),
                         "" if model_here else "the next scan downloads it (about 130 MB)"))

        # The text inside the PDFs.
        if conn is not None:
            n = fulltext.counts(conn)
            out.append(Check(OK, "search inside PDFs", f"{n['searchable']} can be searched"
                             + (f", {n['without_text']} have no text (scans, or damaged)" if n["without_text"] else "")
                             + (f", {n['waiting']} not read yet" if n["waiting"] else "")))

        # The background service and the page.
        loaded = service.is_loaded()
        answering = (server_status is not None) if online else None
        if loaded and service.outdated():
            out.append(Check(WARN, "service", "set up by an older refs (runs slower than it should)",
                             "`refs service restart` updates it"))
        elif loaded:
            out.append(Check(OK if answering is not False else BAD, "service",
                             f"running at login; http://refs.localhost:{service.PORT}"
                             + (" answers" if answering else " does NOT answer" if answering is False else ""),
                             "" if answering is not False else f"see {_home(service.LOG)}; `refs service restart`"))
        else:
            out.append(Check(WARN, "service", "not running in the background",
                             "`refs service install` starts it now and at login"))
        # The agent skill (optional): a copy older than this refs should be refreshed.
        from . import agents
        states = agents.status()
        old = [name for name, _, state in states if state == "old"]
        have = [name for name, _, state in states if state in {"current", "linked"}]
        if old:
            out.append(Check(WARN, "agent skill", f"out of date for {', '.join(old)}", "`refs skill install`"))
        elif have:
            out.append(Check(OK, "agent skill", f"installed for {', '.join(have)}"))
        else:
            out.append(Check(OK, "agent skill", "not installed (optional): `refs skill install` "
                                                "teaches Claude Code and Codex to use refs"))
        out.append(Check(OK, "log", _home(service.LOG)))
        return out
    finally:
        if conn is not None:
            conn.close()


def _answers(port: int) -> bool:
    """Does refs (not something else) answer on this port?"""
    return _status(port) is not None


def _status(port: int) -> dict | None:
    """What the running refs says about its folders (/api/changes); None if it is not running."""
    import json
    import urllib.request
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/changes",
                                     headers={"Host": "localhost"})
        with urllib.request.urlopen(req, timeout=2) as response:
            answer = json.loads(response.read())
            return answer if response.status == 200 and "generation" in answer else None
    except Exception:                                   # noqa: BLE001 (not answering)
        return None


# --- uninstall ---------------------------------------------------------------------

def leftovers(cfg: config.Config, keep_settings: bool, keep_key: bool) -> list[tuple[str, Path | None]]:
    """What uninstall removes: (description, path) pairs; path None = not a file."""
    from . import chatapps, embed, keys, providers, service
    support = cfg.index_db.parent
    items: list[tuple[str, Path | None]] = [("the login service", service.PLIST)]
    for name in [cfg.index_db.name, cfg.index_db.name + "-wal", cfg.index_db.name + "-shm",
                 cfg.index_db.name + ".lock",
                 "ingest.lock", "watch.lock"]:
        items.append(("the index" if name.startswith(cfg.index_db.name) else "a lock file", support / name))
    items.append(("caches (search model, registry answers)", embed.CACHE_DIR.parent))
    items.append(("the log", service.LOG))
    items.append(("the daily copies of your records (the records themselves stay in the library)", safety.copies_dir(cfg).parent))
    items.append(("the extension made for Claude (take it out of Claude in its settings, under Extensions)", chatapps.extension_path(cfg)))
    if chatapps.chatgpt_status() in {"connected", "old"}:
        items.append((CHATGPT, None))
    if not keep_settings:
        path = config.config_path()
        items += [("your settings", path), ("the settings backup", path.with_name(path.name + ".bak"))]
    if not keep_key:
        items += [(f"the {providers.PROVIDERS[p].company}{API_KEY}", None) for p in keys.stored_api_keys()]
    if not keep_key and keys.openalex_status() == "set":
        items.append((OPENALEX_KEY, None))
    return [(what, p) for what, p in items if p is None or p.exists()]


def uninstall(cfg: config.Config, keep_settings: bool, keep_key: bool) -> list[str]:
    """Remove what refs created on this Mac. Returns what was removed."""
    from . import chatapps, embed, keys, providers, service
    done = []
    for what, path in leftovers(cfg, keep_settings, keep_key):
        if what == OPENALEX_KEY:
            keys.set_openalex_key(None)
        elif what == CHATGPT:
            chatapps.connect_chatgpt(False)
        elif path is None:
            for p in keys.stored_api_keys():
                if what == f"the {providers.PROVIDERS[p].company}{API_KEY}":
                    keys.delete_api_key(p)
        elif path == service.PLIST:
            service.uninstall()
        elif path == embed.CACHE_DIR.parent and path.name == "refs":
            shutil.rmtree(path)                     # ~/Library/Caches/refs, refs' own
        elif path == safety.copies_dir(cfg).parent:
            shutil.rmtree(path)
        else:
            path.unlink()
        done.append(f"{what}" + (f": {_home(path)}" if path is not None else ""))
    # The support folder goes too, if refs' files were all that was in it.
    support = cfg.index_db.parent
    if support.name == "refs" and support.is_dir() and not any(support.iterdir()):
        support.rmdir()
    return done
