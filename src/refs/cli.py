"""The `refs` command.

    refs init                 set refs up (the first-run questions; the web page asks them too)
    refs doctor               check that everything is in order
    refs scan                 bring the index in line with your folders
    refs status               what the library holds
    refs find blp             search; add filters like #bets kind:paper
    refs ask "IO paper on ice cream"   let the AI rank the candidates (about $0.0005)
    refs project              your projects; add papers to them, rename them, ...
    refs project new bets     a new project (optionally with a folder)
    refs dupes                the same file stored twice
    refs open blp             open the best match in the default PDF viewer
    refs path blp             print its full path (handy inside scripts)

`find`, `status` and `dupes` accept --json, which is what lets
coding agents use the library.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import shlex
import subprocess
import sys
from contextlib import closing
from pathlib import PurePosixPath

from . import __version__, config, fulltext, index, providers, query, records, storage
from . import scan as scanner


# --- Small display helpers -----------------------------------------------------

def _plural(n: int, word: str) -> str:
    plural = word + ("es" if word.endswith(("ch", "s", "x")) else "s")
    return f"{n:,} {word if n == 1 else plural}"


def _headline(item: dict) -> str:
    """One line describing a file: "Berry, Levinsohn, Pakes (1995) automobile prices..."."""
    authors = ", ".join(a.capitalize() if a.islower() else a for a in item["authors"])
    if not item["title"] and not item["ids"]:
        # Nothing better than the file name itself, which already says it all.
        return PurePosixPath(item["locations"][0]["path"]).stem
    title = item["title"] or ""
    if item["ids"] and not item["authors"]:
        title = " ".join(f"{k.upper()} {v}" for k, v in item["ids"].items())
    year = f" ({item['year']})" if item["year"] else ""
    return f"{authors}{year} {title}".strip() if authors else f"{title}{year}"


_split_query = query.split


def _cfg(args: argparse.Namespace) -> config.Config:
    """Reuse the config already loaded in main(), or load it when a command is called directly."""
    return getattr(args, "_cfg", None) or config.load()


# --- Commands --------------------------------------------------------------------

def cmd_scan(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    if problem := config.not_set_up(cfg):
        print(problem, file=sys.stderr)
        return 1
    # A progress line while hashing, only when a person is watching.
    def progress(done: int, total: int) -> None:
        if sys.stderr.isatty() and (done % 25 == 0 or done == total):
            print(f"\r  reading {done:,}/{total:,} files", end="", file=sys.stderr)
            if done == total:
                print(file=sys.stderr)

    def inside(done: int, total: int) -> None:
        if sys.stderr.isatty() and (done % 5 == 0 or done == total):
            print(f"\r  reading the text of {done:,}/{total:,} PDFs", end="" if done < total else "\n", file=sys.stderr)

    with closing(index.connect(cfg)) as conn:
        report = scanner.scan(cfg, conn, progress)
        texts = fulltext.refresh(cfg, conn, progress=inside)

    if args.json:
        print(json.dumps({**report.__dict__, "texts_read": texts}, indent=2))
        return 0

    print(f"Scanned {_plural(report.seen, 'PDF')} in {report.seconds:.1f}s "
          f"({_plural(report.unchanged, 'unchanged file')}).")
    sections = [
        ("New", report.added), ("Back again", report.restored),
        ("Extra copy of a known file", report.copies),
        ("Moved or renamed", [f"{old}  ->  {new}" for old, new in report.moved]),
        ("Edited in place", report.modified), ("Gone", report.removed),
        ("Online-only, skipped", report.online_only),
        ("Could not be read", [f"{b['path']}  ({b['why']})" for b in report.blocked]),
    ]
    for label, items in sections:
        if not items:
            continue
        print(f"\n{label}: {len(items):,}")
        shown = items if args.verbose else items[:10]
        for item in shown:
            print(f"  {item}")
        if len(items) > len(shown):
            print(f"  ... and {len(items) - len(shown):,} more (use -v to list all)")
    if report.blocked:
        from . import access
        print(f"What is in there is unknown. To let refs read it: {access.advice(report.blocked)}.")
    if not report.changes and not report.online_only and not report.blocked:
        print("Nothing changed.")
    if report.embedded:
        print(f"Semantic search: embedded {_plural(report.embedded, 'new or changed text')}.")
    if texts:
        print(f"Search inside PDFs: read the text of {_plural(texts, 'PDF')}.")
    if report.embed_error:
        print(f"Semantic search not updated ({report.embed_error}); keyword search is unaffected.",
              file=sys.stderr)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        one = lambda sql: conn.execute(sql).fetchone()[0]   # noqa: E731  (tiny helper)
        data = {
            "library": str(cfg.absolute(cfg.library)),
            "other_folders": [str(cfg.absolute(f)) for f in cfg.other_folders],
            "never_sent_to_ai": [str(cfg.absolute(f)) for f in cfg.no_llm],     # confidential
            "index": str(cfg.index_db),
            "last_scan": (conn.execute("SELECT value FROM meta WHERE key='last_scan'").fetchone() or [None])[0],
            "locations": one("SELECT COUNT(*) FROM paths"),
            "files": one("SELECT COUNT(DISTINCT hash) FROM paths"),
            "duplicated_files": one(
                "SELECT COUNT(*) FROM (SELECT hash FROM paths GROUP BY hash HAVING COUNT(*) > 1)"),
            "by_kind": dict(conn.execute(
                "SELECT COALESCE(kind,'unknown'), COUNT(*) FROM files "
                "WHERE hash IN (SELECT hash FROM paths) GROUP BY 1 ORDER BY 2 DESC").fetchall()),
            "by_status": dict(conn.execute(
                "SELECT COALESCE(status,'not processed'), COUNT(*) FROM files "
                "WHERE hash IN (SELECT hash FROM paths) GROUP BY 1 ORDER BY 2 DESC").fetchall()),
            "by_area": dict(conn.execute(
                "SELECT area, COUNT(DISTINCT hash) FROM paths GROUP BY 1 ORDER BY 2 DESC").fetchall()),
        }
    # Citation keys learned from project .bib files (bibkeys.py).
    from . import bibkeys, works
    all_works = works.load_all_readonly(cfg)
    data["bib_files"] = [bibkeys.label(cfg, p) for p in bibkeys.bib_paths(cfg)]
    data["works_with_project_keys"] = sum(1 for w in all_works.values() if w.get("bib_keys"))
    if args.json:
        print(json.dumps(data, indent=2))
        return 0

    if data["last_scan"] is None:
        print("The index is empty. Run `refs scan` first.")
        return 0
    names = lambda folders: ", ".join(config.short_home(f) for f in folders)   # noqa: E731
    print(f"Library at  {names([data['library']])}")
    if data["other_folders"]:
        print(f"Also in     {names(data['other_folders'])}")
    if data["never_sent_to_ai"]:
        print(f"Private     {names(data['never_sent_to_ai'])} (never sent to an AI)")
    print(f"Last scan   {data['last_scan']}")
    print(f"Holds       {_plural(data['files'], 'distinct file')} in "
          f"{_plural(data['locations'], 'location')} "
          f"({data['duplicated_files']:,} stored in more than one place)")
    print("\nBy kind")
    for kind, count in data["by_kind"].items():
        print(f"  {count:>6,}  {kind}")
    print("\nBy status")
    for status, count in data["by_status"].items():
        print(f"  {count:>6,}  {status}")
    print("\nBy area")
    for area, count in data["by_area"].items():
        print(f"  {count:>6,}  {area}")
    print(f"\nProject .bib files ({data['works_with_project_keys']:,} works have keys from them)")
    for name in data["bib_files"]:
        print(f"  {name}")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    from . import notices, suggest

    cfg = _cfg(args)
    words, forced = query.strip_force(args.query)
    terms, filters = _split_query(words)
    # The model is asked automatically only for a person at the terminal: --json
    # (scripts, coding agents) and --local never ask unless the query starts
    # with "?", and `refs ask` always does.
    mode = ("force" if forced or getattr(args, "force", False)
            else "off" if args.json or args.local else "auto")
    with closing(index.connect(cfg)) as conn:
        try:
            if mode == "off" or not terms:
                # Avoid importing anthropic/pydantic for local & --json queries.
                found = index.search(conn, terms, filters, limit=None, semantic=True, inside=True)
                message = ""
            else:
                from . import ask
                outcome = ask.search(cfg, conn, terms, filters, mode=mode, inside=True)
                found, message = outcome.results, outcome.message
        except ValueError as error:
            print(f"refs: {error}. Filters: #project, area, in, "
                  "kind, year, author, status, tag, read, queued, has.", file=sys.stderr)
            return 2
        # What was read and is no paper: only when asked for.
        aside = {"kind", "status"} & set(filters)
        keep = lambda i: bool(aside or i["work_id"] or i["status"] != "classified")  # noqa: E731
        found = [i for i in found if keep(i)]
        better = None if args.json else suggest.better(conn, words, found, keep)
        found, _ = fulltext.show(conn, terms, found, economics=conn.economics)
    results = found if args.all else found[:args.limit]

    if args.json:
        # Absolute paths included so a script can open the file directly.
        for item in results:
            for loc in filter(None, [*item["locations"], *item["appendices"], item.get("passage")]):
                loc["absolute_path"] = str(cfg.absolute(loc["path"]))
        print(json.dumps(results, indent=2, ensure_ascii=False))
        if message:
            print(f"refs: {message}", file=sys.stderr)
        return 0

    if not results:
        print(f"No matches{f' ({message})' if message else ''}.")
        if better:
            print(f"Did you mean: refs find {shlex.join(better['query'].split())}")
        return 1
    if better:
        print(f"None has all these words; these are close in meaning. Did you mean: refs find {shlex.join(better['query'].split())}\n")
    for item in results:
        label = item["kind"] + (f", {item['status']}" if item["status"] else ", not processed")
        if item["notices"]:
            label += f", {notices.WORDS[item['notices'][0]['kind']].upper()}"
        if item.get("read_status") and item["read_status"] != "unread":
            label += f", {item['read_status']}"
        if item.get("queued"):
            label += ", queued"
        print(f"{_headline(item)}   [{label}]" + (f"  @{item['citekey']}" if item["citekey"] else ""))
        if item.get("why"):
            print(f"    ✦ {item['why']}")
        if said := item.get("passage"):
            place = f"{said['appendix']}, p. {said['page']}" if said["appendix"] else f"p. {said['page']}"
            print(f"    inside, {place}: “{''.join(said['parts'])}”")
        if item["venue"] or item["tags"]:
            print("    " + " · ".join(filter(None, [item["venue"], ", ".join(item["tags"][:6])])))
        for loc in item["locations"]:
            print(f"    {loc['context'] or ''}")
            print(f"      {loc['path']}")
        for extra in item["appendices"]:
            print(f"    + {extra['label']}")
            print(f"      {extra['path']}")
    print(f"\n{_plural(len(results), 'match')}" + ("" if args.all else f" (showing up to {args.limit})"))
    if message:
        print(f"✦ {message}")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    """`refs ask ...` is `refs find ...` that always asks the model."""
    args.force, args.local = True, False
    return cmd_find(args)


def _warn_retracted(cfg: config.Config, chosen: list[dict]) -> None:
    """Say on stderr which of the works being cited are retracted."""
    from . import notices

    for line in notices.warnings(chosen, notices.load(cfg)):
        print(line, file=sys.stderr)


def cmd_cite(args: argparse.Namespace) -> int:
    """Print finished references for the works a query selects."""
    from . import cite, works

    cfg = _cfg(args)
    terms, filters = _split_query(args.query)
    all_works = works.load_all_readonly(cfg)
    with closing(index.connect(cfg)) as conn:
        found = [w for r in index.search(conn, terms, filters, limit=None, semantic=True)
                 if "meta" in (w := all_works.get(r["work_id"]) or {})]
    chosen = list({w["id"]: w for w in found}.values())
    if terms:
        chosen = chosen[:args.limit]
    if not chosen:
        print("No library works match.", file=sys.stderr)
        return 1
    print(cite.references(chosen, args.style)["text"])
    _warn_retracted(cfg, chosen)
    return 0


def cmd_bib(args: argparse.Namespace) -> int:
    """Print BibTeX entries for the works a query selects."""
    from . import bib, librarybib, works

    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        if args.library:
            written = librarybib.write(cfg, conn)
            print(f"{librarybib.path(cfg)} {'written' if written else 'already up to date'}.")
            return 0
        if not args.query:
            print("Say which papers (`refs bib blp`, `refs bib project:bets`), or --library.", file=sys.stderr)
            return 2
        terms, filters = _split_query(args.query)
        all_works = works.load_all_readonly(cfg)
        # Only library works have BibTeX; with search words, keep the best `--limit`.
        results = [r for r in index.search(conn, terms, filters, limit=None, semantic=True)
                   if r["work_id"] in all_works and "meta" in all_works[r["work_id"]]]
    if terms:
        results = results[:args.limit]
    # One entry per work, even when several of its files matched.
    chosen = list({r["work_id"]: all_works[r["work_id"]] for r in results}.values())
    if not chosen:
        print("No library works match.", file=sys.stderr)
        return 1
    _warn_retracted(cfg, chosen)
    if args.append is None:
        print("\n\n".join(bib.entry(w) for w in chosen))
        return 0

    # --append: add to a project's .bib, skipping papers it already holds
    # under any key (matched by key, DOI or title). With no file named, the
    # .bib of the project the query names (`refs bib #bets --append`).
    from pathlib import Path

    from . import collection
    if args.append == "":
        names = [n for key in ("collection", "project", "course") if key in filters
                 for n in filters[key].lower().split(",")]
        registry = collection.load(cfg)
        target = next((path for n in names if (path := collection.bib_path(cfg, registry.get(n)))), None)
        if target is None:
            print("Say which .bib file (--append FILE.bib), or name a project that has one "
                  "(`refs project new <name> --bib FILE.bib`).", file=sys.stderr)
            return 2
    else:
        target = Path(args.append).expanduser()
    if target.suffix != ".bib":
        print(f"{target} is not a .bib file.", file=sys.stderr)
        return 2
    added, present = bib.append(target, chosen)
    for work in added:
        print(f"added    @{work['citekey']}")
    for work, key in present:
        note = "" if key == work["citekey"] else f"  (refs calls it @{work['citekey']})"
        print(f"present  @{key}{note}")
    print(f"{len(added)} added to {target}, {len(present)} already there.")
    if added and "overleaf" in target.parts:
        print("This file is in an Overleaf repository: commit and push it there.")
    return 0


def cmd_ris(args: argparse.Namespace) -> int:
    """Print, or save, RIS records for the works a query selects, or for every work."""
    from pathlib import Path

    from . import ris, works

    if bool(args.query) == args.library:
        print("Say which papers (`refs ris blp`, `refs ris '#bets'`), or --library for all of them.", file=sys.stderr)
        return 2
    target = Path(args.out).expanduser() if args.out else None
    if target and target.suffix.lower() != ".ris":
        print(f"{target} is not a .ris file.", file=sys.stderr)
        return 2
    if target and target.exists():
        print(f"{target} already exists. Pick another name, or remove it first.", file=sys.stderr)
        return 2
    cfg = _cfg(args)
    all_works = works.load_all_readonly(cfg)
    if args.library:
        chosen = sorted((w for w in all_works.values() if "meta" in w), key=lambda w: w["citekey"])
    else:
        terms, filters = _split_query(args.query)
        with closing(index.connect(cfg)) as conn:
            found = [w for r in index.search(conn, terms, filters, limit=None, semantic=True)
                     if "meta" in (w := all_works.get(r["work_id"]) or {})]
        chosen = list({w["id"]: w for w in found}.values())
        if terms:
            chosen = chosen[:args.limit]
    if not chosen:
        print("No library works match.", file=sys.stderr)
        return 1
    if target is None:
        print("\n".join(ris.entry(w) for w in chosen), end="")
        return 0
    target.write_text(ris.dump(chosen), encoding="utf-8", newline="")
    print(f"{len(chosen):,} {'paper' if len(chosen) == 1 else 'papers'} saved to {target}.")
    return 0


def _print_collections(rows: list[dict]) -> None:
    for r in rows:
        notes = ["shared" if r["shared"] else "",
                 "from folders" if r["implicit"] else "",
                 f"folder {r['folder']}" if r["folder"] else "",
                 f"bib {r['bib_file']}" if r["bib_file"] else ""]
        depth = r["name"].count("/")
        print(f"{'  ' * depth}{r['name']:<{28 - 2 * depth}} {r['works']:>5}  " + " · ".join(n for n in notes if n))


def cmd_collection(args: argparse.Namespace) -> int:
    """`refs project`: list projects (called collections in the code). `add`/`remove`
    a paper (the best match of a search, or every match with --all), `rename`,
    `new` or `delete` one. `refs collection` is its older name, and still works."""
    from . import collection, works

    cfg = _cfg(args)
    if args.action == "new":
        return _new_collection(cfg, args)
    with closing(index.connect(cfg)) as conn:
        if args.action == "list":
            rows = collection.listing(cfg, conn)
            if args.json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            elif rows:
                _print_collections(rows)
            else:
                print("No projects yet. `refs project new <name>` makes one; "
                      "`refs project add <name> <search>` puts a paper in one.")
            return 0
        try:
            if args.action == "delete":
                if len(args.words) != 1:
                    print("Usage: refs project delete NAME", file=sys.stderr)
                    return 2
                count = collection.delete(cfg, args.words[0], conn)
                index.refresh_derived(cfg, conn)
                conn.commit()
                print(f"Deleted {collection.clean_name(args.words[0])} (taken out of {_plural(count, 'paper')}). "
                      "Papers in it only because of their folder stay as they are.")
                return 0
            if args.action == "rename":
                if len(args.words) != 2:
                    print("Usage: refs project rename OLD NEW", file=sys.stderr)
                    return 2
                count = collection.rename(cfg, *args.words, conn=conn)
                index.refresh_derived(cfg, conn)
                conn.commit()
                print(f"Renamed {args.words[0]} to {collection.clean_name(args.words[1])} "
                      f"({_plural(count, 'paper')}). Papers in it only because of their folder stay as they are.")
                return 0
            # add / remove NAME SEARCH...
            if len(args.words) < 2:
                print(f"Usage: refs project {args.action} NAME SEARCH...", file=sys.stderr)
                return 2
            name = collection.clean_name(args.words[0])
        except collection.Invalid as error:
            print(f"refs: {error}.", file=sys.stderr)
            return 2
        all_works = works.load_all_readonly(cfg)
        terms, filters = _split_query(args.words[1:])
        found = [r for r in index.search(conn, terms, filters, limit=None, semantic=bool(terms))
                 if r["work_id"] in all_works and "meta" in all_works[r["work_id"]]]
        if not args.all:
            found = found[:1]
        if not found:
            print("No matching paper.", file=sys.stderr)
            return 1
        adding = args.action == "add"
        changed = set(collection.change(cfg, [r["work_id"] for r in found], name, add=adding))
        _after_collect(cfg, conn, [r["work_id"] for r in found], name, adding, changed)
        for item in found:
            updated = works.load_one(cfg, item["work_id"])
            if updated is not None:
                index.update_collections(conn, updated)
            state = ("added to " if adding else "taken out of ") if item["work_id"] in changed \
                else ("already in " if adding else "not in ")
            print(f"{state}{name}: {_headline(item)}  @{item['citekey']}")
        if not adding and any(name in r["collections"] and r["work_id"] not in changed for r in found):
            print("(A paper in it because of its folder stays in it until the file moves.)")
        return 0


def _after_collect(cfg, conn, work_ids: list[str], name: str, adding: bool, changed) -> None:
    """A shared project (shared.py): adding copies each paper into its
    folder; taking out leaves the copies there, and says so."""
    from . import ingest, shared

    if name not in shared.folders(cfg):
        return
    if adding:
        with ingest.exclusive(cfg):
            result = shared.copy_in(cfg, conn, work_ids, name)
            if result["copied"]:
                scanner.scan(cfg, conn)
        for _, path in result["copied"]:
            print(f"copied for coauthors: {path}")
        for _, why in result["refused"]:
            print(f"not copied to the shared folder: {why}")
    else:
        for path in shared.copies_of(cfg, conn, list(changed), name):
            print(f"left in the shared folder (coauthors may use it; trash it on the page if not): {path}")


def _new_collection(cfg, args: argparse.Namespace) -> int:
    """`refs project new`: register a project, and
    with --make-folder create its folder."""
    from . import collection, livebib, organize

    try:
        name = collection.clean_name(args.name)
    except collection.Invalid as error:
        print(f"refs: {error}.", file=sys.stderr)
        return 2
    folder = args.folder
    if args.make_folder and not folder:
        print("Say which folder to make with --folder, like ~/Dropbox/bets.", file=sys.stderr)
        return 2
    if args.shared and not folder:
        print("A shared project needs its shared folder: --folder 'Shared with Jane/<name>'.",
              file=sys.stderr)
        return 2
    try:
        old = collection.load(cfg).get(name)
        existed = old is not None
        if args.update_bib:
            livebib.check(cfg, collection.bib_path(cfg, {"bib_file": args.bib or (old or {}).get("bib_file")}))
        if args.make_folder:
            # Inside the watched folders, never a managed one; made first, so a
            # refused folder saves nothing.
            folder = organize.make_folder(cfg, folder, anywhere=args.shared)
        with closing(index.connect(cfg)) as conn:      # the other projects keep their colors
            collection.settle_looks(cfg, conn)
        entry = collection.register(cfg, name, folder=folder,
                                    shared=True if args.shared else None, bib_file=args.bib,
                                    bib_live=args.update_bib,
                                    icon=args.icon, color=args.color)
    except (collection.Invalid, livebib.CannotWrite, organize.Refused) as error:
        print(f"refs: {error}.", file=sys.stderr)
        return 2
    print(f"{'Updated' if existed else 'New'} project {name}")
    if entry["folder"]:
        made = " (made)" if args.make_folder else ""
        print(f"  folder  {entry['folder']}{made}" + ("  · shared with coauthors" if entry["shared"] else ""))
        if not cfg.is_watched(entry["folder"]):
            print("  (refs does not watch this folder: it is outside the watched folders)")
    if entry.get("bib_live"):
        try:
            with closing(index.connect(cfg)) as conn:
                done = livebib.update(cfg, conn, name)
            print(f"  bib     {entry['bib_file']}  (kept up to date: {len(done['added'])} added, "
                  f"{len(done['updated'])} updated)")
        except (livebib.CannotWrite, OSError) as error:
            print(f"  bib     {entry['bib_file']}  (not updated: {error})")
    elif entry["bib_file"]:
        print(f"  bib     {entry['bib_file']}  (`refs bib '#{name}' --append` adds to it)")
    print(f"Add papers with `refs project add {name} <search>`, or on the page.")
    return 0


def cmd_marks(args: argparse.Namespace) -> int:
    """`refs marks <search>`: each copy of the best match, with whose marks it
    holds; `--pull FROM` brings one copy's marks into the library copy
    (FROM: a shared project, #bets, or a path)."""
    from . import annotations, ingest, works

    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        terms, filters = _split_query(args.query)
        all_works = works.load_all_readonly(cfg)
        found = [r for r in index.search(conn, terms, filters, limit=None, semantic=True) if r["work_id"] in all_works]
        if not found:
            print("No matching paper.", file=sys.stderr)
            return 1
        item = found[0]
        copies = annotations.copies(cfg, conn, item["work_id"])
        if not args.pull:
            print(_headline(item) + f"  @{item['citekey']}")
            for c in copies:
                others = ", ".join(f"{n} by {a or 'no name'}" for a, n in c["others"].items())
                mine = f"your marks on {c['your_pages']} pages" if c["your_pages"] else ""
                print(f"  {c['where']:<20} {' · '.join(x for x in (mine, others) if x) or 'no marks'}"
                      + (f" · last {c['latest'][:10]}" if c["latest"] else "") + (f"  ⚑ {c['flag']}" if c["flag"] else ""))
                print(f"    {c['path']}")
            return 0
        wanted = args.pull.lstrip("#")
        source = next((c["path"] for c in copies if c["path"] == args.pull or c["shared"] == wanted), None)
        if source is None:
            print(f"No copy of this paper in {args.pull}.", file=sys.stderr)
            return 1
        with ingest.exclusive(cfg):
            try:
                result = annotations.pull(cfg, conn, item["work_id"], source)
            except annotations.Refused as error:
                print(f"refs: {error}.", file=sys.stderr)
                return 1
            if result["added"]:
                scanner.scan(cfg, conn)
        print(f"Brought {result['added']} marks into the library copy"
              + (f" ({result['skipped']} could not be copied)" if result["skipped"] else "")
              + (f"; the previous version is in {result['backup']}." if result["backup"] else "."))
        return 0


def cmd_dupes(args: argparse.Namespace) -> int:
    from . import organize

    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        results, kept = organize.copies_split(cfg, conn)          # as under Copies on the page
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0
    for item in results:
        print(f"{_headline(item)}   [{item['kind']}]")
        for loc in item["locations"]:
            print(f"    {loc['path']}")
    print(f"\n{_plural(len(results), 'file')} stored in more than one place."
          + (f" {len(kept)} more kept on purpose." if kept else ""))
    return 0


def _best_match(args: argparse.Namespace) -> tuple[config.Config, dict | None]:
    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        terms, filters = _split_query(args.query)
        results = index.search(conn, terms, filters, limit=1, semantic=True)
    return cfg, (results[0] if results else None)


def cmd_path(args: argparse.Namespace) -> int:
    cfg, item = _best_match(args)
    if item is None:
        print("No matches.", file=sys.stderr)
        return 1
    print(cfg.absolute(item["locations"][0]["path"]))
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    cfg, item = _best_match(args)
    if item is None:
        print("No matches.", file=sys.stderr)
        return 1
    target = cfg.absolute(item["locations"][0]["path"])
    print(f"Opening {_headline(item)}")
    # `open` is the macOS command behind a double-click in Finder.
    return subprocess.run(["open", str(target)]).returncode


def cmd_process(args: argparse.Namespace) -> int:
    """Run the reading + lookup pipeline on the files a query selects."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from . import ingest, llm, pipeline, resolve

    cfg = _cfg(args)
    with_key = ingest.reader(cfg) is not None
    terms, filters = _split_query(args.query)
    if not terms and not filters and not args.all:
        print("Say which files (e.g. `refs process project:bets kind:paper`), or pass --all.",
              file=sys.stderr)
        return 2
    with closing(index.connect(cfg)) as conn:
        # Works without a PDF have nothing to read.
        files = [f for f in index.search(conn, terms, filters, limit=None) if f["locations"]]
        # Each file is paid for once. A file is (re)done when it has no read record,
        # when an earlier attempt failed part-way, or when asked: --relookup repeats
        # only the free registry step, --redo starts from scratch.
        previous = {f["hash"]: pipeline.load_read(cfg, f["hash"]) for f in files}

        def needs_work(f: dict) -> bool:
            old = previous[f["hash"]]
            if args.relookup:                 # only files the model has already read
                return old is not None and bool(old.get("reading")) and not pipeline.by_identifier(old)
            if old is None or args.redo:
                return True
            # Identified without a key, by its DOI alone: the model adds a summary and tags.
            if with_key and pipeline.by_identifier(old) and not pipeline.by_you(old):
                return True
            # A lookup that was skipped because OpenAlex's quota was used up is
            # retried once OpenAlex is available again (the saved reading is reused).
            waiting = old.get("pending") and not resolve.blocked_for("api.openalex.org")
            return bool(waiting) or any("failed" in issue for issue in old["issues"])

        todo = [f for f in files if needs_work(f)]
        if args.limit:
            todo = todo[:args.limit]
        print(f"{_plural(len(files), 'file')} selected, {len(todo):,} to process.")
        if not todo:
            return 0
        if not with_key:
            return _process_free(cfg, conn, [f for f in todo if previous[f["hash"]] is None])
        # A large run says what it costs first (budget.py); --yes skips the question.
        from . import budget
        if len(todo) > budget.BULK and not args.yes and not args.relookup:
            costs = "is free, and can keep this Mac busy for hours" if cfg.ai_provider == providers.LOCAL \
                else f"costs about ${budget.estimate(cfg, len(todo)):.2f}"
            question = f"Reading {len(todo):,} PDFs {costs}. Go ahead? [y/N] "
            if not sys.stdin.isatty():
                print(f"{question.split(' Go')[0]} Run again with --yes to go ahead.", file=sys.stderr)
                return 1
            if not input(question).strip().lower().startswith("y"):
                print("Nothing was read.")
                return 1

        api = llm.client(cfg)
        if problem := llm.not_ready(api, providers.of(cfg)):
            print(f"refs: {problem}. Nothing was read.", file=sys.stderr)
            return 1
        topics = pipeline.known_topics(cfg)
        totals = {"input_tokens": 0, "output_tokens": 0}
        dollars = 0.0
        statuses: dict[str, int] = {}

        # A few files at a time: most of the wait is the network, not this computer.
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            jobs = {
                pool.submit(pipeline.process_file, cfg, api, f["hash"], f["locations"][0]["path"],
                            topics, None if args.redo else previous[f["hash"]]): f
                for f in todo
            }
            for job in as_completed(jobs):
                read = job.result()
                statuses[read["status"]] = statuses.get(read["status"], 0) + 1
                if not read["reused_reading"]:      # a reused reading costs nothing now
                    for key in totals:
                        totals[key] += read["usage"].get(key, 0)
                    dollars += (cost := llm.cost(read["usage"]))
                    budget.record(conn, cost)     # counts toward the month
                meta = pipeline.final_metadata(read)
                kind = (read.get("reading") or {}).get("kind") or "?"
                who = ", ".join(meta["surnames"][:3]) + (" et al." if len(meta["surnames"]) > 3 else "")
                print(f"  {read['status']:<12} {kind:<11} {who} ({meta['year']}) {meta['title']}"
                      if meta["title"] else
                      f"  {read['status']:<12} {kind:<11} {read['path'].rsplit('/', 1)[-1]}")
                for issue in read["issues"]:
                    print(f"      ! {issue}")

        print("\n" + ", ".join(f"{n} {status}" for status, n in sorted(statuses.items())))
        print(f"Tokens: {totals['input_tokens']:,} in, {totals['output_tokens']:,} out. "
              f"Cost at list price: ${dollars:.4f} "
              f"(${dollars / len(todo):.5f} per file).")
        return 0


def _process_free(cfg, conn, files: list[dict]) -> int:
    """`refs process` without an API key: look PDFs up by the identifiers they print."""
    from . import ingest

    print("No API key: looking up the DOI, arXiv or NBER number each PDF prints (free).")
    with ingest.exclusive(cfg):
        results = ingest.ingest(cfg, conn, [(f["locations"][0]["path"], f["hash"]) for f in files],
                                on_result=lambda item: print(f"  {ingest.headline(item)}"))
    found = sum(item.processed_now for item in results)
    print(f"\nIdentified {found:,} of {_plural(len(files), 'file')}."
          + ("" if found == len(files) else " With an API key (`refs setup-key`), the AI can read the rest."))
    return 0


def _which_local(cfg: config.Config, ask) -> str:
    """`refs init`: which of the models on this Mac to use, or "" when there is none."""
    from . import local
    found = local.offered(cfg.ai_address)
    names = [m["name"] for m in found["models"]]
    if not names:
        print(f"  {(why := found['problem'] or found['server'] + ' has no model yet')[0].upper()}{why[1:]}. "
              "Choose a model later on the settings page, under AI service.")
        return ""
    for m in found["models"]:
        print(f"  {m['name']}" + ("" if m["vision"] is not False else " (cannot read scanned PDFs)"))
    wanted = ask(f"Which model in {found['server']}?", names[0])
    return wanted if wanted in names else names[0]


def cmd_compare(args: argparse.Namespace) -> int:
    """Read some of your papers at several effort levels (or with other models)
    and score each against the registries' records. The library is not changed."""
    from . import budget, compare, keys

    cfg = _cfg(args)
    choices = [providers.of(cfg)]
    if args.model:
        choices = []
        for name in args.model:                # "openai:gpt-6-luna", or "openai" for its default
            service, _, model = name.partition(":")
            if service not in providers.PROVIDERS:
                print(f"refs: {name!r} does not start with a service: {', '.join(providers.PROVIDERS)}.", file=sys.stderr)
                return 2
            chosen = providers.of(dataclasses.replace(cfg, ai_provider=service, ai_model=model))
            if not chosen.model:
                print("refs: say which model, like local:qwen3.5:4b.", file=sys.stderr)
                return 2
            choices.append(chosen)
    todo = []
    for choice in choices:
        key = "" if choice.provider.local else keys.get_api_key(choice.provider.id)
        if choice.provider.local and (problem := providers.problem_with(choice, "")):
            print(f"refs: {problem}.", file=sys.stderr)
            return 1
        if key is None:
            print(f"refs: no {choice.provider.company} API key (`refs setup-key --provider {choice.provider.id}`).",
                  file=sys.stderr)
            return 1
        todo += [(providers.client(choice.provider, key), choice, effort) for effort in args.effort]

    with closing(index.connect(cfg)) as conn:
        papers = compare.sample(cfg, conn, args.limit)
        if not papers:
            print("No verified papers to compare with yet.")
            return 1
        cost = len(papers) * sum(choice.per_pdf for _, choice, _ in todo)
        costs = f"costs about ${max(cost, 0.01):.2f}" if cost else "is free, and can keep this Mac busy for a while"
        question = (f"Reading {_plural(len(papers), 'paper')} {len(todo)} times {costs}. "
                    "Go ahead? [y/N] ")
        if not args.yes:
            if not sys.stdin.isatty():
                print(f"{question.split(' Go')[0]} Run again with --yes to go ahead.", file=sys.stderr)
                return 1
            if not input(question).strip().lower().startswith("y"):
                print("Nothing was read.")
                return 1
        scores = compare.run(cfg, papers, todo, workers=args.workers, tell=print)
        budget.record(conn, sum(s.dollars for s in scores))      # counts toward the month
    print(f"\nOf {_plural(len(papers), 'paper')}, how many each setting read as the registry has them:\n")
    print("\n".join(compare.table(scores, len(papers))))
    for s in scores:
        if not s.read and not args.misses:           # a refused key, no credit: say why
            print(f"\n{s.choice.model} read none. {s.misses[0] if s.misses else ''}")
    if args.misses:
        for s in scores:
            print(f"\n{s.choice.model}, effort {s.effort}: {len(s.misses)} differ")
            print("\n".join(f"  {line}" for line in s.misses))
    print("\nSet the one you want on the settings page (AI: model, effort for reading).")
    return 0


def _is_private_local(cfg: config.Config, local) -> bool:
    """True if `local` (or what it resolves to) lies inside a no_llm or exclude_paths folder."""
    for candidate in (local.absolute(), local.resolve()):
        rel = cfg.relative(candidate)
        if cfg.is_confidential(rel) or any(config.inside(rel, folder) for folder in cfg.exclude_paths):
            return True
    return False


def cmd_add(args: argparse.Namespace) -> int:
    """Quick add: a link, identifier or local PDF goes into the library folder and the index."""
    from pathlib import Path

    from . import capture, ingest, resolve, works

    cfg = _cfg(args)
    if args.appendix_of:
        return _add_appendix(cfg, args)
    folder = cfg.absolute(cfg.library)
    thing, source_url, target = args.thing, args.source_url, None
    # What the browser read off the page (the bookmarklet), if anything: the
    # page's DOI, which also helps identify a PDF that does not print one.
    hint_ids = capture.hinted(capture.Target(), doi=args.doi).ids

    # 1. Get a PDF into the library folder: copy a local file, or download an open copy.
    local = Path(thing).expanduser()
    if local.is_file() and local.suffix.lower() == ".pdf":
        if _is_private_local(cfg, local):
            print("That PDF is in a private or excluded folder and will not be copied into the library.",
                  file=sys.stderr)
            return 1
        resolved = local.resolve()
        if cfg.is_watched(cfg.relative(resolved)):
            path = resolved                              # refs sees it already: use it where it is
        else:
            folder.mkdir(parents=True, exist_ok=True)
            path, number = folder / local.name, 2
            while path.exists():                         # never overwrite or silently reuse another file
                path = folder / f"{local.stem}-{number}.pdf"
                number += 1
            storage.copy_file(local, path)
    else:
        # Each candidate link in turn (the page's PDF link, arXiv, NBER), then
        # an open-access copy elsewhere if those are paywalled.
        target = capture.hinted(capture.parse(thing), doi=args.doi, pdf_url=args.pdf_url)
        target = capture.discover(target, fetch_page=not args.no_page)
        source_url = source_url or target.page_url or target.pdf_url
        path = capture.download_first(target.pdf_urls, folder)
        if path is None and (doi := target.ids.get("doi")):
            path = capture.download_first(capture.open_copies(doi), folder)
        hint_ids = {**target.ids, **hint_ids}

    with closing(index.connect(cfg)) as conn:
        # 2. No PDF could be fetched: save the paper itself, to be completed later.
        if path is None:
            try:
                record, _ = resolve.by_ids(target.ids) if target.ids else (None, None)
            except resolve.Unavailable as error:
                print(f"Nothing was added: {error}. Try again later.")
                return 1
            if record is None:
                print("Could not identify a paper or find an open PDF from that. "
                      f"Download the PDF yourself and save it into {config.short_home(folder)}.")
                return 1
            work = works.create_stub(cfg, record.to_dict(), source_url)
            if args.queue:
                _queue(cfg, work, conn=conn)
            # Index the stub now: its search row and vectors are only (re)built by
            # a scan, and the folder watcher ignores .refs/, so without this the
            # paper stays out of the list and search until something else scans.
            with ingest.exclusive(cfg):
                scanner.scan(cfg, conn)
            _collect_on_add(cfg, conn, work, args.to)
            print(f"Saved without a PDF (no open copy found): {record.title} ({record.year})"
                  + ("  [queued]" if args.queue else ""))
            print(f"  @{work['citekey']} . Save the PDF into {config.short_home(folder)} and it will attach itself.")
            return 0

        # 3. Index the new file, then read it, file it under its work and, inside
        #    the library folder, rename it (ingest.py; the folder watcher runs the same steps).
        #    The lock keeps the watcher from reading the same new file in parallel.
        rel = cfg.relative(path)
        with ingest.exclusive(cfg):
            scanner.scan(cfg, conn)
            row = conn.execute("SELECT hash FROM paths WHERE path=?", (rel,)).fetchone()
            if row is None:
                print(f"The file was saved to {rel} but could not be indexed.")
                return 1
            [item] = ingest.ingest(cfg, conn, [(rel, row["hash"])], source_url=source_url,
                                   check_complete=False, hint_ids=hint_ids)
        if item.read is None:
            print(f"Saved to {item.rel}, but not read: {item.skipped}.")
            return 1

        if args.queue and item.work:
            _queue(cfg, item.work, conn=conn)
        print(f"Added {ingest.headline(item)}" + ("  [queued]" if args.queue and item.work else ""))
        print(f"  {item.rel}" + (f"   @{item.work['citekey']}" if item.work else ""))
        if item.work:
            _collect_on_add(cfg, conn, item.work, args.to)
        for issue in item.read["issues"]:
            print(f"  ! {issue}")
        return 0


def _paper_for(cfg, conn, words: str) -> dict | None:
    """The paper meant by a work id, or by a search (its best match)."""
    from . import works

    if (work := works.load_one(cfg, words)) is not None:
        return work
    terms, filters = _split_query(words.split())
    found = [r for r in index.search(conn, terms, filters, limit=None, semantic=True) if r["work_id"]]
    return works.load_one(cfg, found[0]["work_id"]) if found else None


def _add_appendix(cfg, args: argparse.Namespace) -> int:
    """`refs add <pdf or link> --appendix-of <paper>`: file a PDF with a paper
    you name. Nothing is read or looked up, so it is free."""
    from pathlib import Path

    from . import appendices, capture, ingest

    folder = cfg.absolute(cfg.library)
    with closing(index.connect(cfg)) as conn:
        paper = _paper_for(cfg, conn, args.appendix_of)
        if paper is None:
            print(f"No paper in refs matches {args.appendix_of!r}.")
            return 1
        local = Path(args.thing).expanduser()
        if local.is_file() and local.suffix.lower() == ".pdf":
            if _is_private_local(cfg, local):
                print("That PDF is in a private or excluded folder and will not be copied into the library.",
                      file=sys.stderr)
                return 1
            path = local.resolve()
            if not cfg.is_watched(cfg.relative(path)):
                folder.mkdir(parents=True, exist_ok=True)
                path, number = folder / local.name, 2
                while path.exists():                       # never overwrite another file
                    path = folder / f"{local.stem}-{number}.pdf"
                    number += 1
                storage.copy_file(local, path)
        elif args.thing.lower().startswith(("http://", "https://")):
            # Only the link itself: the page around it leads to the paper's PDF.
            path = capture.download(args.thing, folder)
            if path is None:
                print("That link did not give a PDF. Download the appendix yourself and add the file.")
                return 1
        else:
            print("An appendix is added from a PDF file or a direct link to one.")
            return 1
        rel = cfg.relative(path)
        with ingest.exclusive(cfg):
            scanner.scan(cfg, conn)
            row = conn.execute("SELECT hash FROM paths WHERE path=?", (rel,)).fetchone()
            if row is None:
                print(f"The file was saved to {rel} but could not be indexed.")
                return 1
            try:
                rel = ingest.add_appendix(cfg, conn, rel, row["hash"], paper["id"], args.label)
            except appendices.Refused as error:
                print(f"refs: {error}.", file=sys.stderr)
                return 1
        print(f"Added as an appendix of @{paper['citekey']}: {paper['meta'].get('title')}")
        print(f"  {rel}")
        return 0


def cmd_appendix(args: argparse.Namespace) -> int:
    """List a paper's appendices, or say that a file is (or is not) one."""
    from pathlib import Path

    from . import appendices, ingest

    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        paper = _paper_for(cfg, conn, " ".join(args.query))
        if paper is None:
            print("No matches.")
            return 1
        wanted = args.link or args.unlink
        if wanted:
            rel = wanted
            full = Path(wanted).expanduser()
            if full.is_file():
                rel = cfg.relative(full.resolve())
            row = conn.execute("SELECT hash FROM paths WHERE path=?", (rel,)).fetchone()
            if row is None:
                print(f"refs does not know the file {wanted}.", file=sys.stderr)
                return 1
            try:
                with ingest.exclusive(cfg):
                    if args.link:
                        ingest.add_appendix(cfg, conn, rel, row["hash"], paper["id"], args.label)
                    else:
                        appendices.unlink(cfg, conn, paper["id"], row["hash"])
                        scanner.scan(cfg, conn)
            except appendices.Refused as error:
                print(f"refs: {error}.", file=sys.stderr)
                return 1
        rows = appendices.of_work(conn, paper["id"])
    if args.json:
        print(json.dumps({"work_id": paper["id"], "citekey": paper["citekey"], "appendices": [
            {**r, "absolute_path": str(cfg.absolute(r["path"]))} for r in rows]}, indent=2, ensure_ascii=False))
        return 0
    print(f"@{paper['citekey']}  {paper['meta'].get('title')}")
    for r in rows:
        print(f"  {r['label']}" + (f", {_plural(r['pages'], 'page')}" if r["pages"] else ""))
        print(f"    {r['path']}")
    if not rows:
        print("  no appendices")
    return 0


def _collect_on_add(cfg, conn, work: dict, names: list[str] | None) -> None:
    """`refs add ... --to 220a --to bets`: put the new paper in those projects."""
    from . import collection, works

    for raw in names or []:
        try:
            name = collection.clean_name(raw)
        except collection.Invalid as error:
            print(f"  ! {error}")
            continue
        changed = collection.change(cfg, [work["id"]], name)
        _after_collect(cfg, conn, [work["id"]], name, True, changed)
        print(f"  in #{name}")
    if names:
        updated = works.load_one(cfg, work["id"])
        if updated:
            index.update_collections(conn, updated)


def _queue(cfg, work: dict, on: bool = True, *, note: str | None = None,
           for_collection: str | None = None, priority: str | None = None, conn=None) -> None:
    """Put a work on the reading queue (or take it off), in its file and the index."""
    from . import reading, works

    reading.set_queued(work, on, note=note, for_collection=for_collection, priority=priority)
    records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work)
    if conn is not None:
        conn.execute("UPDATE files SET queued=? WHERE work_id=?", (work["user"].get("queued"), work["id"]))
        conn.commit()
    else:
        with closing(index.connect(cfg)) as c:
            c.execute("UPDATE files SET queued=? WHERE work_id=?", (work["user"].get("queued"), work["id"]))
            c.commit()


def cmd_queue(args: argparse.Namespace) -> int:
    """`refs queue`: list the reading queue. `refs queue blp`: queue the best
    match. `refs queue --remove blp`: take it off."""
    from . import reading, works

    cfg = _cfg(args)
    all_works = works.load_all_readonly(cfg)
    if args.query:
        with closing(index.connect(cfg)) as conn:
            terms, filters = _split_query(args.query)
            found = [r for r in index.search(conn, terms, filters, limit=None, semantic=True)
                     if r["work_id"] in all_works and "meta" in all_works[r["work_id"]]]
            if not found:
                print("No matching paper.", file=sys.stderr)
                return 1
            work = works.load_one(cfg, found[0]["work_id"])
            if work is None:
                print("No matching paper.", file=sys.stderr)
                return 1
            _queue(cfg, work, on=not args.remove, note=args.note,
                   for_collection=args.for_collection, priority="next" if args.next else None, conn=conn)
        print(("Off the queue: " if args.remove else "Queued: ") + _headline(found[0])
              + f"  @{work['citekey']}")
        return 0

    queued = sorted((w for w in all_works.values() if w["user"].get("queued") and "meta" in w),
                    key=lambda w: (w["user"].get("queue_priority") != "next", w["user"]["queued"]))
    if args.json:
        print(json.dumps([{"work_id": w["id"], "citekey": w["citekey"], "title": w["meta"].get("title"),
                           "year": w["meta"].get("year"), "queued": w["user"]["queued"],
                           "queue_note": w["user"].get("queue_note"),
                           "queue_for": w["user"].get("queue_for"),
                           "queue_priority": w["user"].get("queue_priority"),
                           "read_status": reading.effective(w)[0]} for w in queued],
                         indent=2, ensure_ascii=False))
        return 0
    if not queued:
        print("The queue is empty. Add a paper with `refs queue <search>` or `refs add <link> --queue`.")
        return 0
    for n, w in enumerate(queued, 1):
        meta = w["meta"]
        who = ", ".join(a.get("family", "") for a in (meta.get("authors") or [])[:3])
        status = reading.effective(w)[0]
        star = "★ " if w["user"].get("queue_priority") == "next" else ""
        print(f"{n:>3}. {star}{who} ({meta.get('year') or 'n.d.'}) {meta.get('title') or ''}"
              f"{f'   [{status}]' if status != 'unread' else ''}   @{w['citekey']}")
        bits = [f"queued {w['user']['queued'][:10]}"]
        if w["user"].get("queue_for"):
            bits.append(f"#{w['user']['queue_for']}")
        if w["user"].get("queue_note"):
            bits.append(w["user"]["queue_note"])
        if not w["files"]:
            bits.append("no pdf yet")
        print("     " + " · ".join(bits))
    return 0


def cmd_highlights(args: argparse.Namespace) -> int:
    """Print (or pull into its note) your PDF highlights and margin comments for a paper."""
    from . import highlights, notes, works

    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        all_works = works.load_all_readonly(cfg)
        terms, filters = _split_query(args.query)
        found = [r for r in index.search(conn, terms, filters, limit=5, semantic=True)
                 if r["work_id"] in all_works]
        if not found:
            print("No matching paper.", file=sys.stderr)
            return 1
        work = all_works[found[0]["work_id"]]
        items = highlights.for_work(cfg, conn, work["id"])
        if args.json:
            print(json.dumps({"work_id": work["id"], "citekey": work["citekey"], "highlights": items},
                             indent=2, ensure_ascii=False))
            return 0
        if not items:
            print(f"No highlights or comments found for @{work['citekey']}.")
            return 0
        if args.to_note:
            cur = notes.read(cfg, work)
            cols = index.update_collections(conn, work)
            notes.pull_highlights(cfg, work, items, cur["version"], collections=cols)
            print(f"Pulled {len(items)} highlights into {cur['file']}.")
            return 0
        print(highlights.format_markdown(items))
        return 0


def cmd_updates(args: argparse.Namespace) -> int:
    """List (or check for) published versions of working papers in your library."""
    from . import updates

    cfg = _cfg(args)
    if args.check:
        def step(done: int, total: int, label: str) -> None:
            if sys.stderr.isatty():
                print(f"\r  checking {done}/{total}: {label:<30}", end="", file=sys.stderr)
        data = updates.check_all(cfg, refresh=True, progress=step)
        if sys.stderr.isatty():
            print(file=sys.stderr)
    else:
        data = updates.load(cfg)
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    items = data.get("items") or []
    if args.check and data.get("errors"):
        print(f"{_plural(data['errors'], 'paper')} could not be checked: {data['trouble']}.", file=sys.stderr)
    if not items:
        hint = "" if args.check else " Run `refs updates --check` to query Crossref and OpenAlex."
        print(f"No published-version updates waiting.{hint}")
        return 0
    for item in items:
        cur, prop = item["current"], item["proposed"]
        print(f"@{item['citekey']}  {item['title']}")
        print(f"  now:   {cur.get('venue') or 'working paper'} ({cur.get('year') or 'n.d.'})")
        print(f"  found: {prop.get('venue')} ({prop.get('year') or 'n.d.'})  {prop.get('doi') or ''}")
    return 0


def cmd_notices(args: argparse.Namespace) -> int:
    """List the library's retracted and corrected papers, or ask Crossref again."""
    from . import notices, works

    cfg = _cfg(args)
    trouble = 0
    if args.check:
        def step(done: int, total: int) -> None:
            if sys.stderr.isatty():
                print(f"\r  asked Crossref about {done} of {total} papers", end="", file=sys.stderr)
        result = notices.check(cfg, everything=True, progress=step)
        if sys.stderr.isatty() and result["checked"]:
            print(file=sys.stderr)
        with closing(index.connect(cfg)) as conn:
            notices.update_index(cfg, conn)
            conn.commit()
        if result["trouble"]:
            trouble = 1
            print(f"{_plural(result['left'], 'paper')} could not be checked: {result['trouble']}.", file=sys.stderr)
    papers = notices.load(cfg)
    all_works = [w for w in works.load_all_readonly(cfg).values() if "meta" in w]
    asked = [papers[d]["checked"] for w in all_works if (d := notices.doi_of(w)) in papers]
    found = [(w, n) for w in all_works if (n := notices.of(w, papers))]
    found.sort(key=lambda pair: (notices.RANK[pair[1][0]["kind"]], pair[0]["citekey"]))
    if args.json:
        print(json.dumps({"checked": len(asked), "not_checked": len(all_works) - len(asked), "items": [
            {"work_id": w["id"], "citekey": w["citekey"], "title": w["meta"].get("title"),
             "doi": w["meta"].get("doi"), "seen": not notices.unseen(w, papers), "notices": n}
            for w, n in found]}, indent=2, ensure_ascii=False))
        return trouble
    for work, items in found:
        print(f"@{work['citekey']}  {work['meta'].get('title')}")
        for n in items:
            print(f"  {notices.describe(n)}" + (f"  https://doi.org/{n['doi']}" if n["doi"] else ""))
    if not asked:
        print("No paper has been checked yet." + ("" if args.check else " Run `refs notices --check`."))
        return trouble
    rest = len(all_works) - len(asked)
    print(f"{len(found)} of {_plural(len(asked), 'checked paper')} retracted or corrected (last check "
          f"{max(asked)[:10]})." + (f" {_plural(rest, 'paper')} not checked: no DOI, or not one of Crossref's."
                                    if rest else ""))
    return trouble


def cmd_backups(args: argparse.Namespace) -> int:
    """List the daily copies of the records, make one now, or go back to one."""
    from . import ingest, safety

    cfg = _cfg(args)
    if args.action == "now":
        from datetime import datetime
        with ingest.exclusive(cfg):
            made = safety.make_copy(cfg, f"{datetime.now():%Y-%m-%d-%H%M%S}")
        print(f"Copied the records of {_plural(safety.holds(made), 'paper')} to {config.short_home(made)}" if made
              else "There are no records to copy yet.")
        return 0 if made else 1
    kept = safety.copies(cfg)
    if args.action == "restore":
        chosen = next((p for p in kept if p.stem == args.name), None)
        if chosen is None:
            print(f"No copy called {args.name!r}. `refs backups` lists them." if args.name
                  else "Say which one, e.g. `refs backups restore 2026-12-20`.", file=sys.stderr)
            return 2
        if not args.yes:
            answer = input(f"Put tags, projects, corrections and reading history back as they were on {chosen.stem}? "
                           "Papers added since stay. [y/N] ")
            if answer.strip().lower() not in {"y", "yes"}:
                return 1
        with ingest.exclusive(cfg), closing(index.connect(cfg)) as conn:
            count = safety.restore(cfg, chosen)
            scanner.scan(cfg, conn)
        print(f"Restored {_plural(count, 'paper')} from {chosen.stem}. "
              "A copy from just before is kept too (`refs backups`).")
        return 0
    if not kept:
        print("No copies yet. The first is made by the next scan.")
        return 0
    print(f"Copies of the records in {config.short_home(safety.copies_dir(cfg))}:")
    for path in kept:
        print(f"  {path.stem:<34} {_plural(safety.holds(path), 'paper')}")
    print("Go back to one with `refs backups restore <name>`. PDFs and notes are not in them.")
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    """Propose (default) or apply canonical file names for the files a query selects."""
    from . import rename, works

    cfg = _cfg(args)
    with closing(index.connect(cfg)) as conn:
        if args.undo:
            problem = None
            try:
                restored = rename.undo(cfg, args.undo)
            except rename.CannotUndo as error:
                restored, problem = error.restored, str(error)
            for original, was, action in restored:
                if action == "copy":
                    print(f"trashed copy  {was}  (original stays at {original})")
                else:
                    print(f"restored  {was}  ->  {original}")
            scanner.scan(cfg, conn)
            if problem:
                print(problem, file=sys.stderr)
            return 1 if problem else 0

        terms, filters = _split_query(args.query)
        if not terms and not filters:
            print("Say which files, e.g. `refs rename in:library`.", file=sys.stderr)
            return 2
        all_works = works.load_all_readonly(cfg)
        items = index.search(conn, terms, filters, limit=None)
        proposals, copies, protected = rename.plan(cfg, conn, items, all_works)

        if args.apply:
            done = rename.apply_many(cfg, proposals)
            scanner.scan(cfg, conn)
            print(f"Renamed {len(done):,} of {len(proposals):,} files. "
                  f"Undo with `refs rename --undo {len(done)}`.")
        else:
            for proposal in proposals:
                print(f"{proposal.path}\n    -> {proposal.new_name}")
            print(f"\n{_plural(len(proposals), 'file')} would be renamed"
                  f"{f', {len(protected)} protected' if protected else ''}. "
                  "Nothing was changed; add --apply to rename.")
        if copies:
            print(f"\nIdentical copies left as they are ({len(copies)}); you may want to delete them:")
            for rel in copies:
                print(f"  {rel}")
        return 0


def cmd_wanted(args: argparse.Namespace) -> int:
    """Works saved without a PDF yet."""
    from . import works

    cfg = _cfg(args)
    waiting = [w for w in works.load_all_readonly(cfg).values() if not w["files"]]
    for work in sorted(waiting, key=lambda w: w["created"], reverse=True):
        meta = work["meta"]
        names = ", ".join(a["family"] for a in (meta.get("authors") or [])[:3])
        print(f"{names} ({meta.get('year')}) {meta.get('title')}   @{work['citekey']}")
        if work["user"].get("source_url"):
            print(f"    {work['user']['source_url']}")
    print(f"\n{_plural(len(waiting), 'work')} waiting for a PDF.")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Start the web interface on this computer only."""
    import uvicorn

    from .web import peer
    from .web.app import create_app

    # Not set up yet: still serve (the page works, just empty), but say why.
    if problem := config.not_set_up(config.load()):
        print(problem, file=sys.stderr, flush=True)
    url = f"http://refs.localhost:{args.port}"
    print(f"refs is running at {url}  (Ctrl-C to stop)", flush=True)
    if args.open:
        subprocess.Popen(["open", url])
    # Always 127.0.0.1: the server is reachable from this Mac only, never from
    # the network. (That is also why the address keeps its port number: without
    # admin rights, macOS only allows port 80 on all network interfaces.)
    uvicorn.run(create_app(watch=not args.no_watch), host="127.0.0.1", port=args.port, http=peer.Protocol,
                log_level="warning")
    return 0


def cmd_service(args: argparse.Namespace) -> int:
    """Install, remove or check the background service that runs refs at login."""
    from . import service

    actions = {"install": service.install, "uninstall": service.uninstall,
               "restart": service.restart, "status": service.status}
    print(actions[args.action]())
    # Not set up yet: the page's first-run screens ask the questions.
    if args.action == "install" and service.is_loaded() and config.not_set_up(config.load()):
        url = f"http://refs.localhost:{service.PORT}"
        print(f"Opening {url} to set refs up (or run `refs init` here).")
        subprocess.Popen(["open", url])
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    """Set refs up in the terminal: the questions of the first-run page."""
    import getpass
    import os
    from pathlib import Path

    from . import keys, onboarding, service, settings, subjects, zotero

    cfg = config.load()
    if config.not_set_up(cfg) is None and not args.again:
        print(f"refs is already set up (watching {', '.join(cfg.watched_names())}). Change settings on the "
              "settings page (key `,`), or start over with `refs init --again`.")
        return 0

    def ask(prompt: str, default: str = "") -> str:
        shown = f" [{default}]" if default else ""
        return input(f"{prompt}{shown}: ").strip() or default

    def pick(answer: str, options: list[str]) -> list[str]:
        """Numbers from a printed list, or the texts themselves."""
        chosen = []
        for token in answer.replace(",", " ").split():
            chosen.append(options[int(token) - 1] if token.isdigit() and 0 < int(token) <= len(options)
                          else token.strip("/"))
        return chosen

    print("Set up refs. Enter takes the [default]; Ctrl-C stops without saving anything.\n")
    try:
        # 1. The library folder.
        places = onboarding.places()
        if cfg.base != Path.home().resolve() and all(p["path"] != str(cfg.base) for p in places):
            places.insert(0, {"label": cfg.base.name, "path": str(cfg.base)})
        print("Which folder should hold your papers? The papers you add are saved in it, and refs gives the PDFs in it")
        print("tidy names. In Dropbox or iCloud Drive, it is also on your other devices.")
        for i, p in enumerate(places, 1):
            print(f"  {i}. New folder in {p['label']:<13} {p['path']}/{config.LIBRARY_NAME}")
        answer = ask("Number, or a path", "1" if places else f"~/{config.LIBRARY_NAME}")
        # Not pick(): one path, which can have spaces in it.
        library = Path(places[int(answer) - 1]["path"]) / config.LIBRARY_NAME \
            if answer.isdigit() and 0 < int(answer) <= len(places) else Path(answer).expanduser().resolve()
        if library in onboarding.shared_places():
            library = library / config.LIBRARY_NAME

        # 2. The other folders with papers: in the Dropbox (say) that holds it, or anywhere.
        place = max((Path(p["path"]) for p in places if library.is_relative_to(p["path"])),
                    key=lambda path: len(path.parts), default=library)
        def paths(answer: str) -> list[str]:
            """Folders, with commas between them, in full."""
            return [str((place / Path(text.strip()).expanduser()).resolve()) for text in answer.split(",") if text.strip()]

        print("\nCounting PDFs …")
        found = onboarding.survey(place)
        if found["blocked"]:
            print("Could not be read, so their PDFs are not counted:")
            for b in found["blocked"][:10]:
                print(f"  {b['path'] or place}  ({b['why']})")
            print("If System Settings > Privacy & Security > Files and Folders lists your terminal app, "
                  "allow the folder there, then run `refs init` again.")
        own = str(library.relative_to(place))
        if held := onboarding.pdfs_in(found["tree"], [own]):
            print(f"{library} has {held:,} PDFs already. refs renames them once they are identified. To keep the names")
            print("you gave, stop here (Ctrl-C), start again with a new folder, and list this one as another folder.")
        top = [] if own == "." else sorted((c for c in found["tree"]["children"] if c["pdfs"] and c["path"] != own),
                                           key=lambda c: -c["pdfs"])
        loose = 0 if own == "." else found["tree"]["pdfs"] - sum(c["pdfs"] for c in found["tree"]["children"])
        for i, c in enumerate(top, 1):
            print(f"  {i:>2}. {c['pdfs']:>7,}  {c['name']}")
        if loose:
            print(f"   *. {found['tree']['pdfs']:>7,}  everything in {place}, with {loose:,} PDFs that are in no folder")
        print("If you keep papers in other folders too, refs can list them from where they are.")
        answer = ask(f"Other folders ({'numbers like `1 3`, or ' if top else ''}paths with commas between them; "
                     "Enter for none)")
        others = [str(place)] if answer in {"*", config.WHOLE} else []
        if not others:
            numbers = answer.replace(",", " ").split()
            if numbers and all(n.isdigit() and 0 < int(n) <= len(top) for n in numbers):
                others = [str(place / top[int(n) - 1]["path"]) for n in numbers]
            else:
                others = paths(answer)
        inside = [os.path.relpath(f, place) for f in [str(library), *others]]

        # 3. Private folders: suggestions from folder names, then any others.
        exclude: list[str] = []
        no_llm: list[str] = []
        offered = [s for s in found["suggestions"] if any(config.inside(s["path"], f) for f in inside)]
        if offered:
            print("\nFolders whose names suggest they are private:")
            for i, s in enumerate(offered, 1):
                what = "never send to the AI" if s["kind"] == "no_llm" else "leave out entirely"
                print(f"  {i}. [{'x' if s['ticked'] else ' '}] {s['path']}  ({what})")
            ticked = " ".join(str(i) for i, s in enumerate(offered, 1) if s["ticked"])
            answer = ask("Which to use (numbers; `none` for none)", ticked or "none")
            for path in pick("" if answer == "none" else answer, [s["path"] for s in offered]):
                kind = next((s["kind"] for s in offered if s["path"] == path), "exclude")
                (no_llm if kind == "no_llm" else exclude).append(str(place / path))

        exclude += paths(ask("Other folders to leave out entirely (paths, or Enter)"))
        no_llm += paths(ask("Other folders to keep from the AI (paths, or Enter)"))

        # 4. The folder for reading notes.
        places = [f"{v}/{settings.NOTES_IN_VAULT}" for v in settings.obsidian_vaults()]
        in_vaults = len(places)
        places.append(f"{library}/{onboarding.NOTES_FOLDER}")
        print("\nYour notes on a paper are a Markdown file, in any folder (created if new).")
        for i, place in enumerate(places):
            print(f"  {i + 1}. {place}{'  (Obsidian vault)' if i < in_vaults else ''}")
        answer = ask("Notes folder (number or path; `none` for no notes)", "1")
        # Not pick(): one path, which can have spaces in it.
        notes_folder = "" if answer == "none" else places[int(answer) - 1] \
            if answer.isdigit() and 0 < int(answer) <= len(places) else answer

        # 5. A Zotero library, once.
        bring = None
        if (folder := zotero.find()) is not None:
            try:
                holds = zotero.survey(folder)
            except zotero.Unreadable as error:
                print(f"\nZotero is on this Mac, but {error}.")
                print("To bring that library in, stop here (Ctrl-C) and run `refs init` again: setup is the only time.")
            else:
                print(f"\nZotero library in {folder}: {holds['references']:,} references, {holds['pdfs']:,} PDFs, "
                      f"{holds['highlights']:,} highlights and comments.")
                print("refs can bring it in now, and only now. Zotero itself is not changed.")
                if ask("Bring it in? [Y/n]", "y").lower().startswith("y"):
                    bring = {"copy_pdfs": holds["pdfs"] > 0 and ask(
                        f"Copy PDFs that are only in Zotero into {library}? (up to {holds['bytes'] / 1e6:,.0f} MB) [Y/n]",
                        "y").lower().startswith("y")}

        # 6. The API key and what to read.
        print("\nTo tell what each PDF is, refs sends the text of its first three pages (an image of")
        print("page one for scans) to an AI service, then checks Crossref and OpenAlex. Never file")
        print("names, notes or private folders. It runs on your own API key for the service, or with a")
        print("model on this Mac (LM Studio, Ollama), which sends nothing to an AI service and is free.")
        print("Without a key, refs identifies the PDFs that print a DOI, arXiv or NBER number, for free.")
        choice = providers.of(cfg)
        if settings.api_key_status(cfg) == "missing":
            for p in providers.PROVIDERS.values():
                each = providers.Choice(p, p.model)
                print(f"  {p.id:<11} {p.label}, " + ("free" if p.local else f"about ${each.per_pdf:.4f} a PDF with {p.model}"))
            wanted = ask("Which service?", choice.provider.id).lower()
            if wanted in providers.PROVIDERS and wanted != choice.provider.id:
                cfg = dataclasses.replace(cfg, ai_provider=wanted, ai_model="")
                choice = providers.of(cfg)
            if choice.provider.local:
                cfg = dataclasses.replace(cfg, ai_model=_which_local(cfg, ask))
                choice = providers.of(cfg)
            for _ in range(0 if choice.provider.local else 2):
                key = getpass.getpass(f"{choice.provider.company} API key (hidden; Enter to skip for now): ").strip()
                if not key:
                    break
                if problem := providers.problem_with(choice, key):
                    print(f"  {problem}.")
                    continue
                keys.set_api_key(key, choice.provider.id)
                print("  Saved in the macOS Keychain.")
                break
        print("\nThe AI tags papers with fields and methods from your subject's lists (edit them in the settings).")
        for i, s in enumerate(subjects.SUBJECTS, 1):
            print(f"  {i}. {s.name}")
        now = subjects.matching(cfg.fields, cfg.methods)
        names = [s.name for s in subjects.SUBJECTS]
        answer = ask("Which subject?", str(names.index(now) + 1) if now else "keep my own lists")
        subject = subjects.SUBJECTS[int(answer) - 1] if answer.isdigit() and 0 < int(answer) <= len(names) \
            else next((s for s in subjects.SUBJECTS if s.name.lower() == answer.lower()), None)
        n = onboarding.pdfs_in(found["tree"], inside, [os.path.relpath(f, place) for f in exclude]) + (holds["pdfs"] if bring and bring["copy_pdfs"] else 0)
        cost = onboarding.estimate(n, choice.per_pdf)
        if choice.provider.local and choice.model:
            answer = ask(f"Read [a]ll {n:,} PDFs now (free, but it can take hours), only papers you a[d]d "
                         "from now on, or [n]othing", "d").lower()[:1]
        elif settings.api_key_status(cfg) == "missing":
            answer = ask(f"Look up [a]ll {n:,} PDFs now (free), only papers you a[d]d from now on, "
                         "or [n]othing", "a").lower()[:1]
        else:
            answer = ask(f"Read [a]ll {n:,} PDFs now (about ${cost['dollars']:.2f}), only papers you a[d]d "
                         "from now on, or [n]othing", "d").lower()[:1]
        auto = {"a": "all", "n": "none"}.get(answer, "library")
    except (KeyboardInterrupt, EOFError):
        print("\nStopped; nothing was saved.")
        return 1

    changes = {"library": str(library), "other_folders": others, "exclude_paths": exclude,
               "no_llm": no_llm, "notes_folder": notes_folder, "auto_process": auto,
               "ai_provider": choice.provider.id}
    if choice.provider.local:
        changes["ai_model"] = choice.model
    if subject and subject.name != now:
        changes |= {"fields": subject.fields, "methods": subject.methods}
    try:
        saved = settings.save(changes)
    except settings.SettingError as error:
        print(f"Not saved: {error}. Run `refs init` again.")
        return 1
    print(f"\nSaved {config.config_path()}.")
    if bring:
        # Now, not in the background: whatever runs refs later finds it done.
        from . import ingest
        print("\nIndexing your folders and bringing in the Zotero library …", flush=True)
        zotero.request(saved, folder, copy_pdfs=bring["copy_pdfs"])
        with ingest.exclusive(saved), closing(index.connect(saved)) as conn:
            scanner.scan(saved, conn)
            summary = zotero.run_requested(saved, conn)
            scanner.scan(saved, conn)
        for line in zotero.summary_lines(summary) if summary else [
                f"The import failed: {zotero.status(saved)['error']}. Run `refs init --again` to try once more."]:
            print(f"  {line}")

    # 7. Running in the background: a running refs must restart to see the new settings.
    # The login service reads the default settings file only; with another one
    # (REFS_CONFIG), it is left alone.
    if os.environ.get("REFS_CONFIG"):
        print("These settings are not the default file, so the background service was left alone.")
    elif service.is_loaded():
        print(service.restart(), "refs is following your folders at", f"http://refs.localhost:{service.PORT}")
    elif ask("\nStart refs in the background now and at login? [Y/n]", "y").lower().startswith("y"):
        print(service.install())
    else:
        print("Start it with `refs serve --open`, or index now with `refs scan`.")
    if auto == "all":
        print("Reading happens in the background; the page shows each paper as it is read.")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check settings, library, index, key, spending, notes, model and service."""
    from . import doctor

    found = doctor.checks(online=not args.offline)
    for check in found:
        print(f"  {check.state} {check.name:<13} {check.detail}")
        if check.fix:
            print(f"    {'':<13} → {check.fix}")
    bad = sum(c.state == doctor.BAD for c in found)
    print("\nAll in order." if not bad else f"\n{bad} problem{'s' if bad > 1 else ''} above.")
    return 1 if bad else 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Take refs off this Mac: service, index, caches, log, settings, key."""
    from . import doctor

    cfg = config.load()
    items = doctor.leftovers(cfg, args.keep_settings, args.keep_key)
    print("This removes from this Mac:")
    for what, path in items:
        print(f"  - {what}" + (f"  ({doctor._home(path)})" if path else ""))
    print("It keeps your PDFs, your notes, and refs' records in "
          f"{doctor._home(cfg.absolute(cfg.state_dir))} (a reinstall picks them up again;")
    print("delete that folder yourself if you will not).")
    if not items:
        print("Nothing to remove.")
    elif not args.yes:
        if not sys.stdin.isatty():
            print("Run again with --yes to go ahead.", file=sys.stderr)
            return 1
        if not input("Go ahead? [y/N] ").strip().lower().startswith("y"):
            print("Nothing was removed.")
            return 1
    for line in doctor.uninstall(cfg, args.keep_settings, args.keep_key):
        print(f"  removed {line}")
    print("Last step, to remove the program itself: uv tool uninstall refs")
    return 0


def cmd_skill(args: argparse.Namespace) -> int:
    """Install the agent skill, or say where it is installed."""
    from . import agents

    if args.action == "install":
        for line in agents.install():
            print(line)
        print("Agents now know to look papers up with refs (start a new agent session).")
    else:
        for name, dest, state in agents.status():
            print(f"{name:<13} {state:<8} {dest}")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    """Serve chat apps, or connect one."""
    from . import chatapps

    if args.app and args.app != "chatgpt" and args.remove:
        print("Only for chatgpt. In Claude: Settings, Extensions.", file=sys.stderr)
        return 2
    try:
        if args.app == "claude":
            chatapps.open_in_claude(config.load())
            print("Claude is asking whether to install it. Then ask it about a paper in your library.")
        elif args.app == "chatgpt":
            chatapps.connect_chatgpt(not args.remove)
            print("Removed." if args.remove else "Added, for the ChatGPT app and Codex.", "Quit and open them again.")
        elif args.app == "config":
            print(chatapps.as_json())
        elif sys.stdin.isatty():
            print("This is what a chat app starts, to look papers up. To connect one: refs mcp claude, "
                  "refs mcp chatgpt, or refs mcp config for another.")
        else:
            from . import mcp_server
            mcp_server.run()
    except chatapps.Refused as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def cmd_setup_key(args: argparse.Namespace) -> int:
    """Store an AI service's API key in the macOS Keychain and check that it works."""
    import getpass

    from . import keys

    if args.openalex:
        key = getpass.getpass(f"Paste your OpenAlex key ({keys.OPENALEX_PAGE}; it will not be shown): ").strip()
        if problem := keys.problem_with_openalex(key):
            print(f"{problem[0].upper()}{problem[1:]}. Nothing was saved.")
            return 1
        keys.set_openalex_key(key)
        print("Key saved to the macOS Keychain and verified.")
        return 0
    cfg = config.load()
    provider = providers.PROVIDERS[args.provider or cfg.ai_provider]
    if provider.local:
        print("A model on this Mac needs no key. Name a service: --provider anthropic, openai, google or openrouter.")
        return 1
    choice = providers.of(cfg) if provider.id == cfg.ai_provider else providers.Choice(provider, provider.model)
    key = getpass.getpass(f"Paste your {provider.company} API key (it will not be shown): ").strip()
    if problem := providers.problem_with(choice, key):
        print(f"{problem[0].upper()}{problem[1:]}. Nothing was saved.")
        return 1
    keys.set_api_key(key, provider.id)
    print("Key saved to the macOS Keychain (item \"refs\") and verified.")
    if provider.id != cfg.ai_provider:
        from . import service, settings
        settings.save({"ai_provider": provider.id})
        print(f"refs now uses {provider.company} ({choice.model}). Change it on the settings page.")
        if service.is_loaded():
            print(service.restart())
    return 0


# --- Entry point -----------------------------------------------------------------

def _project_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "add", "remove", "rename", "new", "delete"])
    p.add_argument("words", nargs="*",
                   help="add/remove: NAME SEARCH...; rename: OLD NEW; new/delete: NAME")
    p.add_argument("--all", action="store_true", help="add/remove every match, not only the best")
    p.add_argument("--json", action="store_true")
    p.add_argument("--folder", help="its folder, like ~/Dropbox/bets")
    p.add_argument("--make-folder", action="store_true",
                   help="create the folder")
    p.add_argument("--shared", action="store_true", help="the folder is shared with coauthors")
    p.add_argument("--bib", help="the project's .bib file (~/...)")
    p.add_argument("--update-bib", action=argparse.BooleanOptionalAction, default=None,
                   help="keep that .bib file up to date: new papers are added, and entries refs wrote follow their record")
    p.add_argument("--icon", help="its icon on the page, e.g. house, coins, scales")
    p.add_argument("--color", help="its color, e.g. teal, teal-light or teal-dark")
    p.set_defaults(run=_collection_entry)


def _collection_entry(args: argparse.Namespace) -> int:
    """`refs project new NAME` takes the name from the words."""
    if args.action == "new":
        if len(args.words) != 1:
            print("Usage: refs project new NAME [--folder ...]", file=sys.stderr)
            return 2
        args.name = args.words[0]
    return cmd_collection(args)


# Commands that work while the library folder is not there.
_WITHOUT_LIBRARY = {"serve", "watch", "service", "setup-key", "doctor", "uninstall", "skill", "mcp", "init"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="refs", description="A folder-aware reference manager.")
    parser.add_argument("--version", action="version", version=f"refs {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("scan", help="bring the index in line with your folders")
    p.add_argument("-v", "--verbose", action="store_true", help="list every change")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_scan)

    p = sub.add_parser("status", help="what the library holds")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_status)

    p = sub.add_parser("find", help="search, e.g. `refs find demand '#bets'`")
    p.add_argument("query", nargs="*", help="words and key:value filters")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--all", action="store_true", help="no limit")
    p.add_argument("--json", action="store_true")
    p.add_argument("--local", action="store_true",
                   help="never ask the AI (it is asked only when a query reads like a "
                        "description and the local results look unsure)")
    p.set_defaults(run=cmd_find)

    p = sub.add_parser("ask", help='let the AI rank the candidates, e.g. `refs ask IO paper on ice cream`')
    p.add_argument("query", nargs="+", help="a description, plus key:value filters if you like")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--all", action="store_true", help="no limit")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_ask)

    p = sub.add_parser("bib", help="BibTeX for matching works, e.g. `refs bib blp` or `refs bib project:thesis`")
    p.add_argument("query", nargs="*", help="words and key:value filters, as in `find`")
    p.add_argument("--limit", type=int, default=1, help="how many matches when searching by words")
    p.add_argument("--library", action="store_true",
                   help="write library.bib (every paper, with its PDF and projects) now")
    p.add_argument("--append", metavar="FILE.bib", nargs="?", const="",
                   help="add the entries to this .bib file instead of printing them "
                        "(papers already in it, under any key, are skipped)")
    p.set_defaults(run=cmd_bib)

    p = sub.add_parser("ris", help="an RIS file for EndNote, Mendeley or Zotero, e.g. `refs ris '#bets' --out bets.ris`")
    p.add_argument("query", nargs="*", help="words and key:value filters, as in `find`")
    p.add_argument("--limit", type=int, default=1, help="how many matches when searching by words")
    p.add_argument("--library", action="store_true", help="every paper")
    p.add_argument("--out", metavar="FILE.ris", help="save to this new file instead of printing")
    p.set_defaults(run=cmd_ris)

    p = sub.add_parser("cite", help="finished references (APA, MLA, Vancouver and others), e.g. `refs cite blp --style aer`")
    p.add_argument("query", nargs="+", help="words and key:value filters, as in `find`")
    p.add_argument("--style", choices=["apa", "chicago", "chicago-bibliography", "chicago-footnote", "aer", "mla", "vancouver",
                                       "ieee"], default="apa")
    p.add_argument("--limit", type=int, default=1, help="how many matches when searching by words")
    p.set_defaults(run=cmd_cite)

    # `refs collection` is the older name: it works, and is not in the help.
    for p in (sub.add_parser("project", help="projects: list, add, remove, rename, new, delete"),
              sub.add_parser("collection")):
        _project_arguments(p)

    p = sub.add_parser("marks", help="a paper's copies and whose marks each holds; --pull merges them")
    p.add_argument("query", nargs="+", help="words and key:value filters; the best match")
    p.add_argument("--pull", metavar="FROM",
                   help="bring this copy's marks into the library copy: a shared project (#bets) or a path")
    p.set_defaults(run=cmd_marks)

    p = sub.add_parser("dupes", help="the same file stored twice (copies for coauthors do not count)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_dupes)

    p = sub.add_parser("path", help="print the full path of the best match")
    p.add_argument("query", nargs="+")
    p.set_defaults(run=cmd_path)

    p = sub.add_parser("open", help="open the best match")
    p.add_argument("query", nargs="+")
    p.set_defaults(run=cmd_open)

    p = sub.add_parser("add", help="quick add: a URL, DOI, arXiv id, NBER number or PDF file")
    p.add_argument("thing")
    p.add_argument("--queue", action="store_true", help="also put it on the reading queue")
    p.add_argument("--to", action="append", metavar="PROJECT",
                   help="also put it in this project; repeatable")
    # Passed by the page when the bookmarklet has read the paper's page already.
    p.add_argument("--doi", help="the paper's DOI, as its page gives it")
    p.add_argument("--pdf-url", help="a link to the PDF, tried first")
    p.add_argument("--source-url", help="the page the paper came from (kept with the work)")
    p.add_argument("--no-page", action="store_true", help="do not fetch the page itself")
    p.add_argument("--appendix-of", metavar="PAPER",
                   help="file this PDF (or direct PDF link) as an online appendix of a paper already in refs")
    p.add_argument("--label", help='with --appendix-of: what to call it (default "Online appendix")')
    p.set_defaults(run=cmd_add)

    p = sub.add_parser("appendix", help="a paper's online appendices; --link and --unlink say which file is one")
    p.add_argument("query", nargs="+", help="words and key:value filters; the best match")
    p.add_argument("--link", metavar="FILE", help="this PDF, already in refs, is an appendix of it")
    p.add_argument("--unlink", metavar="FILE", help="this PDF is not an appendix of it")
    p.add_argument("--label", help='what to call it (with --link), e.g. "Data appendix"')
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_appendix)

    p = sub.add_parser("queue", help="the reading queue: list it, or `refs queue blp` to queue a paper")
    p.add_argument("query", nargs="*", help="words and key:value filters; the best match is queued")
    p.add_argument("--remove", action="store_true", help="take the match off the queue instead")
    p.add_argument("--note", help="short reason for queuing this paper")
    p.add_argument("--for", dest="for_collection", help="project this paper is queued for")
    p.add_argument("--next", action="store_true", help="pin to 'up next' at the top of the queue")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_queue)

    p = sub.add_parser("highlights", help="show your PDF highlights for a paper, or pull them into its note")
    p.add_argument("query", nargs="+", help="words and key:value filters; the best match")
    p.add_argument("--to-note", action="store_true", help="pull highlights into the paper's note")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_highlights)

    p = sub.add_parser("updates", help="working papers that have since been published")
    p.add_argument("--check", action="store_true", help="re-query Crossref and OpenAlex now")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_updates)

    p = sub.add_parser("notices", help="papers that were retracted or corrected")
    p.add_argument("--check", action="store_true", help="ask Crossref about every paper now (it is done weekly)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_notices)

    p = sub.add_parser("rename", help="propose canonical file names (add --apply to rename)")
    p.add_argument("query", nargs="*")
    p.add_argument("--apply", action="store_true", help="actually rename the files")
    p.add_argument("--undo", type=int, metavar="N", help="reverse the last N renames, moves or copies")
    p.set_defaults(run=cmd_rename)

    p = sub.add_parser("wanted", help="works saved without a PDF yet")
    p.set_defaults(run=cmd_wanted)

    p = sub.add_parser("process", help="read and look up the files a query selects (uses the API)")
    p.add_argument("query", nargs="*", help="words and key:value filters, as in `find`")
    p.add_argument("--all", action="store_true", help="every indexed file")
    p.add_argument("--limit", type=int, help="process at most this many files")
    p.add_argument("--redo", action="store_true", help="re-process files already done")
    p.add_argument("--relookup", action="store_true",
                   help="repeat only the registry lookup, reusing the saved reading (free)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--yes", action="store_true", help="do not ask before reading many PDFs")
    p.set_defaults(run=cmd_process)

    p = sub.add_parser("serve", help="start the web interface")
    p.add_argument("--port", type=int, default=8377)
    p.add_argument("--open", action="store_true", help="open it in the browser")
    p.add_argument("--no-watch", action="store_true",
                   help="do not follow your folders for new and changed PDFs")
    p.set_defaults(run=cmd_serve)

    p = sub.add_parser("service", help="run refs in the background, starting at login")
    p.add_argument("action", choices=["install", "uninstall", "restart", "status"])
    p.set_defaults(run=cmd_service)

    p = sub.add_parser("compare", help="try effort levels or other models on some of your papers, and score them")
    p.add_argument("--effort", nargs="+", choices=providers.EFFORTS, default=providers.EFFORTS)
    p.add_argument("--model", nargs="+", metavar="SERVICE[:MODEL]",
                   help="models to try, e.g. anthropic openai openrouter:qwen/qwen3.8-27b (default: the one in use)")
    p.add_argument("--limit", type=int, default=20, help="how many papers (default 20)")
    p.add_argument("--workers", type=int, default=4, help=argparse.SUPPRESS)
    p.add_argument("--misses", action="store_true", help="list the papers each setting read differently")
    p.add_argument("--yes", action="store_true", help="do not ask before spending")
    p.set_defaults(run=cmd_compare)

    p = sub.add_parser("setup-key", help="store the API key of an AI service in the Keychain")
    p.add_argument("--provider", choices=[p for p in providers.PROVIDERS if p != providers.LOCAL],
                   help="whose key it is; refs then uses that service (default: the one in the settings)")
    p.add_argument("--openalex", action="store_true",
                   help="store an OpenAlex key instead (optional, free: more registry searches a day)")
    p.set_defaults(run=cmd_setup_key)

    p = sub.add_parser("doctor", help="check that everything is in order (send this when asking for help)")
    p.add_argument("--offline", action="store_true", help="skip the checks that use the network")
    p.set_defaults(run=cmd_doctor)

    p = sub.add_parser("backups", help="the daily copies of tags, projects and other records: list, make, restore")
    p.add_argument("action", nargs="?", choices=["list", "now", "restore"], default="list")
    p.add_argument("name", nargs="?", help="with restore: which copy, e.g. 2026-12-20")
    p.add_argument("--yes", action="store_true", help="do not ask before restoring")
    p.set_defaults(run=cmd_backups)

    p = sub.add_parser("uninstall", help="remove refs' service, index, caches, settings and key from this Mac")
    p.add_argument("--keep-settings", action="store_true", help="keep ~/.config/refs/config.toml")
    p.add_argument("--keep-key", action="store_true", help="keep the API key in the Keychain")
    p.add_argument("--yes", action="store_true", help="do not ask before removing")
    p.set_defaults(run=cmd_uninstall)

    p = sub.add_parser("mcp", help="let a chat app use the library: `refs mcp claude` or `refs mcp chatgpt` connects it")
    p.add_argument("app", nargs="?", choices=["claude", "chatgpt", "config"],
                   help="connect Claude Desktop, or ChatGPT and Codex; config: print what another app needs. "
                        "Without one, this is the server the apps start")
    p.add_argument("--remove", action="store_true", help="disconnect chatgpt")
    p.set_defaults(run=cmd_mcp)

    p = sub.add_parser("skill", help="teach coding agents (Claude Code, Codex) to use refs")
    p.add_argument("action", choices=["install", "status"], nargs="?", default="status")
    p.set_defaults(run=cmd_skill)

    p = sub.add_parser("init", help="set refs up: the first-run questions, in the terminal")
    p.add_argument("--again", action="store_true", help="ask again although refs is set up")
    p.set_defaults(run=cmd_init)

    # "-survey" leaves a word out of a search, but argparse takes it for an option:
    # it goes on with the longer minus sign, which query.split reads the same.
    # Only rewrite search query arguments on query-taking commands, never option
    # values (like `--note -todo`) or non-search commands (like `refs add -paper.pdf`).
    _query_commands = {
        "find", "ask", "bib", "ris", "cite", "project", "collection",
        "marks", "path", "open", "appendix", "queue", "highlights", "rename", "process",
    }
    given = list(sys.argv[1:] if argv is None else argv)
    rewritten: list[str] = []
    cmd = next((w for w in given if not w.startswith("-")), None)
    if cmd in _query_commands and cmd in sub.choices:
        value_options = {
            opt
            for action in sub.choices[cmd]._actions
            if action.option_strings and action.nargs != 0
            for opt in action.option_strings
        }
        expect_value = False
        after_double_dash = False
        seen_cmd = False
        for word in given:
            if not seen_cmd:
                rewritten.append(word)
                if word == cmd:
                    seen_cmd = True
                continue
            if after_double_dash:
                rewritten.append(word)
            elif word == "--":
                after_double_dash = True
                rewritten.append(word)
            elif expect_value:
                expect_value = False
                rewritten.append(word)
            elif word in value_options:
                expect_value = True
                rewritten.append(word)
            elif word.startswith("--"):
                rewritten.append(word)
            else:
                rewritten.append(re.sub(r"^-(?=[^-]{2})", query.MINUS[1], word))
    else:
        rewritten = given
    args = parser.parse_args(rewritten)
    if args.command not in _WITHOUT_LIBRARY:
        from . import safety
        cfg = config.load()
        if not config.not_set_up(cfg) and safety.library_missing(cfg):
            print(f"The library folder is not there: {config.short_home(cfg.absolute(cfg.library))}. If it is on a disk, connect it. "
                  "If you moved or renamed it, choose where it is now (`refs init --again`, or the settings page). "
                  "Nothing was changed.", file=sys.stderr)
            return 1
        args._cfg = cfg
    try:
        return args.run(args)
    except records.Unreadable as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
