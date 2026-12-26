"""The web interface: a small local server and a JSON API.

Run with `refs serve`. It listens on this computer only (127.0.0.1). The page
itself is plain files in web/static/ (docs/interface.md); everything it shows comes from
the endpoints below, which reuse the same index and work files as the CLI.
"""

from __future__ import annotations

import base64
import binascii
import copy
import dataclasses
import errno
import hashlib
import inspect
from email.parser import BytesParser
from email.policy import default as email_policy
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Body, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles

from .. import (about, access, annotations, appendices, batch, bib, bibfiles, budget, capture, chatapps, cite, collection, config, downloads, extract, folderimport,
                fulltext, highlights, inbox, index, ingest, keys, library, livebib, looks, naming, notes, notices, onboarding, organize, pipeline, providers, query, reading, records, rename, resolve,
                ris, safety, searches, settings, shared, subjects, suggest, updates, venues, works, zotero)
from .. import ask as asking
from .. import keep as keeping              # an endpoint below is called `keep`
from .. import contexts as contexts_mod     # sidebar() has a local named `contexts`
from .. import scan as scanner
from ..brand import APP
from ..cli import _split_query
from . import peer
from . import undo as undoing            # an endpoint below is called `undo`

STATIC = Path(__file__).parent / "static"
MAX_PDF_UPLOAD = 150 * 1024 * 1024          # 150 MB cap for PDF uploads and capture endpoints
_CID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MAX_JOBS = 200
_JOB_TTL = 3600                             # prune completed jobs after 1 hour
_MAX_CAPTURES = 500
_SUBRESOURCE_DESTS = frozenset({"image", "script", "style", "font", "audio", "video", "object", "embed", "iframe"})


async def _read_body_limited(request: Request, max_bytes: int = MAX_PDF_UPLOAD) -> bytes:
    """Stream the request body up to `max_bytes`, raising 413 as soon as the limit is exceeded."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(413, "upload is too large")
        except ValueError:
            pass
    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > max_bytes:
            raise HTTPException(413, "upload is too large")
        buf.extend(chunk)
    return bytes(buf)


def _cli_flag(flag: str, value: str) -> list[str]:
    """Pass a CLI option value safely even when `value` begins with `-`."""
    return [f"{flag}={value}"] if value.startswith("-") else [flag, value]


def _request_port(request: Request) -> int | None:
    """The port this server is listening on, or None for Starlette's synthetic TestClient host."""
    server = request.scope.get("server")
    if server and server[0] not in {"testserver", "refs.test"}:
        return server[1]
    return None


def _refs_origin(origin: str, request_port: int | None = None) -> bool:
    """Is this Origin/Referer header one of refs' own addresses (and port, when known)?"""
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    if not (host in {"localhost", "127.0.0.1", "::1", "refs.test", "testserver"} or host.endswith(".localhost")):
        return False
    if request_port is not None and host not in {"refs.test", "testserver"}:
        origin_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if origin_port != request_port:
            return False
    return True


def _validate_bib_path(bib_file: str | None, target: Path | None) -> None:
    """Ensure a collection's .bib path ends with .bib, has no `..` traversal, and is not a directory."""
    if bib_file and ".." in Path(bib_file).parts:
        raise HTTPException(400, "a .bib file path cannot contain '..'")
    if target is not None:
        if target.suffix.lower() != ".bib":
            raise HTTPException(400, "the file must end with .bib")
        if target.is_dir():
            raise HTTPException(400, f"{target.name} is a folder, not a .bib file")


def _supports_include_appendices() -> bool:
    return "include_appendices" in inspect.signature(index.search).parameters


def create_app(watch: bool = False) -> FastAPI:
    """The server. `watch=True` also follows the folders for changes (watch.py)
    for as long as the server runs, which is how `refs serve` starts it."""
    cfg = config.load()
    cfg_lock = threading.Lock()
    watcher = None
    if watch:
        from ..watch import Watcher
        watcher = Watcher(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if watcher is not None:
            watcher.start()
        yield
        if watcher is not None:
            watcher.stop()

    edits = undoing.Changes()                # what you changed about papers, to undo
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    # A file written by a newer refs is never overwritten (records.py): say so.
    @app.exception_handler(records.NewerData)
    async def newer_data(_request, error: records.NewerData):
        return JSONResponse({"error": str(error), "detail": str(error)}, status_code=409)

    @app.exception_handler(records.Unreadable)
    async def unreadable(_request, error: records.Unreadable):
        return JSONResponse({"error": str(error), "detail": str(error)}, status_code=409)

    # The disk said no: which file and why, rather than a bare 500.
    @app.exception_handler(OSError)
    async def disk_trouble(_request, error: OSError):
        full = error.errno in {errno.ENOSPC, errno.EDQUOT}
        said = ("The disk is full, so nothing was saved. Free some space and try again." if full else
                f"The disk did not allow that: {error.strerror or error}"
                + (f" ({Path(os.fsdecode(error.filename)).name})" if error.filename else ""))
        return JSONResponse({"error": said, "detail": said}, status_code=507 if full else 500)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # --- who may talk to this server -----------------------------------------------
    # Starlette runs middleware in LIFO order (last registered runs first on incoming
    # requests): TrustedHostMiddleware -> local_only -> revalidate -> same_site_only -> library_there.

    # While the library folder is not there (a disk not connected, a folder
    # moved), nothing in it can be changed; settings can.
    _WITHOUT_LIBRARY = ("/api/settings", "/api/access", "/api/onboarding", "/api/preferences", "/api/safety",
                        "/api/capture-prefs", "/api/scan")

    @app.middleware("http")
    async def library_there(request, call_next):
        cur = cfg
        if request.method == "POST" and not request.url.path.startswith(_WITHOUT_LIBRARY) \
                and not config.not_set_up(cur) and await run_in_threadpool(safety.library_missing, cur):
            said = f"The library folder is not there: {config.short_home(cur.absolute(cur.library))}. Nothing was changed."
            return JSONResponse({"error": said, "detail": said}, status_code=409)
        return await call_next(request)

    # 3. Only from refs' own page. A browser names the site a request comes from
    #    (Origin / Sec-Fetch-Site); anything that reads or changes /api/* must come
    #    from a refs address on this port. The bookmarklet's token-authenticated
    #    capture endpoints (/api/capture-upload, /capture-form, /api/capture-status/*)
    #    verify the per-Mac secret instead so they still work across origins.
    _TOKEN_CAPTURE_PATHS = {"/api/capture-upload", "/capture-form"}

    @app.middleware("http")
    async def same_site_only(request, call_next):
        path = request.url.path
        port = _request_port(request)
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
        sec_fetch_dest = (request.headers.get("sec-fetch-dest") or "").lower()
        origin = request.headers.get("origin")
        referer = request.headers.get("referer")
        capture_cors = path in _TOKEN_CAPTURE_PATHS or path.startswith("/api/capture-status/")

        if path.startswith("/api/") and not capture_cors:
            if sec_fetch_site in {"cross-site", "same-site"}:
                return PlainTextResponse(f"{APP} only answers its own page.", status_code=403)
            if origin is not None and not _refs_origin(origin, port):
                return PlainTextResponse(f"{APP} only answers its own page.", status_code=403)
            if sec_fetch_dest in _SUBRESOURCE_DESTS:
                return PlainTextResponse(f"{APP} only answers its own page.", status_code=403)
            if referer is not None and not _refs_origin(referer, port):
                return PlainTextResponse(f"{APP} only answers its own page.", status_code=403)

        if request.method not in {"GET", "HEAD", "OPTIONS"} \
                and path not in _TOKEN_CAPTURE_PATHS:
            if (origin is not None and not _refs_origin(origin, port)) or sec_fetch_site in {"cross-site", "same-site"}:
                return PlainTextResponse(f"{APP} only takes changes from its own page.", status_code=403)
        return await call_next(request)

    def _cors_headers(request: Request) -> dict[str, str]:
        origin = request.headers.get("origin") or "*"
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-Refs-Token",
            "Access-Control-Allow-Private-Network": "true",
            "Vary": "Origin",
        }

    # The page's own files change with every update of refs: tell the browser
    # to check for a newer version each time (an unchanged file costs a 304).
    @app.middleware("http")
    async def revalidate(request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/") \
                or request.url.path in {"/bookmarklet", "/capture"}:
            response.headers["Cache-Control"] = "no-cache"
        return response

    # 1. Only this computer. The server already listens on 127.0.0.1 only; this
    #    check is a second lock in case it is ever started some other way.
    #    Registered after library_there/same_site_only/revalidate so it runs FIRST.
    @app.middleware("http")
    async def local_only(request, call_next):
        client = request.client.host if request.client else ""
        if client not in {"127.0.0.1", "::1", "testclient"}:
            return PlainTextResponse(f"{APP} only answers this computer.", status_code=403)
        # ... and only you: other accounts on this Mac reach 127.0.0.1 too (peer.py).
        # Asked once for each connection, which can take 50 ms on a Mac.
        server = request.scope.get("server")
        connection = request.scope.get("state", {}).get("connection", {})
        if client != "testclient" and server and not connection.get("mine"):
            if not await run_in_threadpool(peer.mine, request.client.port, server[1]):
                return PlainTextResponse(f"This {APP} belongs to another account on this computer.", status_code=403)
            connection["mine"] = True
        response = await call_next(request)
        # Another website may not show refs inside its own page, where it could
        # trick you into pressing refs' buttons.
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # 2. Only under its own names. This stops a web page elsewhere from pointing
    #    a domain it controls at 127.0.0.1 and talking to refs through the browser.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[
        "localhost", "127.0.0.1", "*.localhost", "refs.test", "testserver"])

    # --- background jobs ------------------------------------------------------------
    # Adding a paper means downloading, reading and looking it up, which can
    # take from seconds to minutes. The request returns at once with a job id,
    # and the page asks how the job is doing until it finishes.
    jobs: dict[str, dict] = {}
    jobs_lock = threading.Lock()

    def _prune_jobs_locked() -> None:
        now = time.time()
        expired = [jid for jid, info in jobs.items()
                   if info.get("state") != "running" and now - info.get("finished", info.get("started", 0)) > _JOB_TTL]
        for jid in expired:
            jobs.pop(jid, None)
        if len(jobs) > _MAX_JOBS:
            finished = sorted(
                ((info.get("finished", info.get("started", 0)), jid)
                 for jid, info in jobs.items() if info.get("state") != "running"),
            )
            for _, jid in finished[: max(0, len(jobs) - _MAX_JOBS)]:
                jobs.pop(jid, None)

    def _new_job(label: str, message: str = "") -> str:
        job_id = secrets.token_hex(4)
        with jobs_lock:
            _prune_jobs_locked()
            jobs[job_id] = {"state": "running", "label": label, "message": message, "started": time.time()}
        return job_id

    def _update_job(job_id: str, **fields) -> None:
        with jobs_lock:
            entry = jobs.get(job_id)
            if entry is None:
                return
            entry.update(fields)
            if fields.get("state") in {"done", "failed"}:
                entry["finished"] = time.time()

    def _get_job(job_id: str) -> dict | None:
        with jobs_lock:
            _prune_jobs_locked()
            found = jobs.get(job_id)
            if found is None:
                return None
            return {**found, "seconds": int(time.time() - found["started"])}

    def start_add(thing: str | list[str], label: str, queue: bool = False, hints: dict | None = None,
                  collections: list[str] | None = None, appendix_of: str | None = None) -> dict:
        """`hints`: what the browser read off the paper's page (doi, pdf_url,
        source_url), passed on as `refs add` options; with them, refs does
        not fetch the page again. A list of `thing`s (PDFs taken in from
        Downloads) is one job: `refs add` for each in turn, with "2 of 5" as
        the message while it runs."""
        job_id = _new_job(label)
        options = ["--queue"] if queue else []
        for key, flag in (("doi", "--doi"), ("pdf_url", "--pdf-url"), ("source_url", "--source-url")):
            if (hints or {}).get(key):
                options += _cli_flag(flag, str(hints[key]))
        if hints and (hints.get("doi") or hints.get("pdf_url")):
            options.append("--no-page")
        for name in collections or []:                # projects to put it in
            options += _cli_flag("--to", str(name))
        if appendix_of:                               # a work id: file it as that paper's appendix
            options = _cli_flag("--appendix-of", str(appendix_of))
        things = [thing] if isinstance(thing, str) else list(thing)

        def run() -> None:
            failed, last = [], ""
            for n, one in enumerate(things, 1):
                if len(things) > 1:
                    _update_job(job_id, message=f"{n} of {len(things)}: {Path(one).name}")
                try:
                    cmd = ([sys.executable, "-m", "refs.cli", "add", *options, "--", one]
                           if one.startswith("-")
                           else [sys.executable, "-m", "refs.cli", "add", one, *options])
                    done = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
                    last = (done.stdout or done.stderr).strip()
                    if last.startswith("Traceback "):       # a bug: its last line says what went wrong
                        last = f"{APP} hit an error: {last.splitlines()[-1]}"
                    if done.returncode != 0:
                        failed.append(f"{Path(one).name}: {last.splitlines()[0] if last else 'failed'}")
                except Exception as error:                 # timeout, or could not start
                    last = f"{type(error).__name__}: {error}"
                    failed.append(f"{Path(one).name}: {last}")
            if len(things) == 1:
                _update_job(job_id, state="failed" if failed else "done", message=last,
                            work=None if failed or appendix_of else added_work(last))
            else:
                summary = f"read {len(things) - len(failed)} of {len(things)} PDFs"
                _update_job(job_id, state="failed" if len(failed) == len(things) else "done",
                            message="\n".join([summary + (f"; {len(failed)} failed" if failed else ""),
                                               *failed]))

        threading.Thread(target=run, daemon=True).start()
        return {"job": job_id}

    def added_work(output: str) -> dict | None:
        """The paper `refs add` says it added (its second line names the
        citekey), so the page can call it by its name and show it."""
        cur = cfg
        found = re.match(r"[^\n]*\n  (?:.*   )?@(\S+)", output)
        work = found and next((w for w in works.load_all_readonly(cur).values()
                               if w.get("citekey") == found[1]), None)
        if not work or "meta" not in work:
            return None
        meta = work["meta"]
        surnames = [a["family"] for a in meta.get("authors") or [] if a.get("family")]
        who = surnames[0] + (" et al." if len(surnames) > 2 else f" and {surnames[1]}" if len(surnames) == 2 else "") \
            if surnames else (meta.get("title") or work["citekey"])
        return {"id": work["id"], "label": f"{who} ({meta['year']})" if meta.get("year") else who,
                "has_pdf": bool(work.get("files")), "review": meta.get("status") == "needs-review"}

    def db(cur: config.Config | None = None):
        return closing(index.connect(cur or cfg))

    def collect_known(paths: list[str], names: list[str]) -> list[str]:
        """PDFs refs already has, added again with collections: put their
        papers in those collections. Returns the names used."""
        if not names or not paths:
            return []
        cur = cfg
        with db(cur) as conn:
            ids = [row["work_id"] for path in paths
                   if (row := conn.execute("SELECT f.work_id FROM paths p JOIN files f ON f.hash = p.hash "
                                           "WHERE p.path=?", (path,)).fetchone()) and row["work_id"]]
            used = shared.collect(cur, conn, ids, names) if ids else []
        if used:
            library_changed()
        return used

    @app.get("/api/changes")
    def changes() -> dict:
        """What the folder watcher last did. The page polls this and reloads the
        list when `generation` moves, so a PDF saved in Finder shows up by itself."""
        cur = cfg
        said = safety.messages(cur)
        if watcher is None:
            return {"safety": said, "blocked": gone(cur), "program": access.program(), "library": library_name(cur),
                    "watching": False, "generation": 0, "last_pass": None, "message": "",
                    "progress": None, "pending": False, "recent": [], "openalex": settings.openalex(),
                    "ai": providers.of(cur).about()}
        status = watcher.status()
        return {**status, "safety": said, "blocked": gone(cur) or [b for b in status["blocked"] if b["path"]],
                "library": library_name(cur), "openalex": settings.openalex(), "ai": providers.of(cur).about()}

    def library_name(cur: config.Config | None = None) -> str:
        c = cur or cfg
        return config.short_home(c.absolute(c.library))

    def gone(cur: config.Config | None = None) -> list[dict]:
        """The library folder itself, when it is not there: asked each time, as
        a folder that is gone tells nobody."""
        c = cur or cfg
        if config.not_set_up(c) or not safety.library_missing(c):
            return []
        return [{"path": "", "by": "missing", "why": "not found"}]

    @app.post("/api/safety/seen")
    def safety_seen(x_refs: str | None = Header(default=None)) -> dict:
        """You read what refs said about damaged or conflicting records."""
        guard(x_refs)
        safety.dismiss(cfg)
        return {"ok": True}

    @app.get("/api/job/{job_id}")
    def job(job_id: str) -> dict:
        found = _get_job(job_id)
        if found is None:
            raise HTTPException(404)
        return found

    # --- helpers ---------------------------------------------------------------

    def guard(marker: str | None) -> None:
        """Refuse state-changing requests that do not come from our own page.

        A browser only lets another website send this custom header after asking
        permission, which this server never grants. That stops a random web
        page from making the app open files or add papers.
        """
        if marker != "1":
            raise HTTPException(403, "missing X-Refs header")

    # Dates: each is worked out as a moment (seconds since 1970) so the list
    # can sort by time of day as well, and shown as this Mac's YYYY-MM-DD.
    def moment(stamp: str | None) -> float | None:
        """An ISO time stamp as seconds. refs, Zotero ("2023-04-05 12:34:56")
        and the index all store UTC, so a stamp without a zone is UTC."""
        if not stamp:
            return None
        try:
            when = datetime.fromisoformat(stamp)
        except ValueError:
            return None
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()

    _day_cache: dict[int, str] = {}

    def local_day(t: float | None) -> str | None:
        if t is None:
            return None
        # Local timezone offsets change at most on hour/half-hour boundaries, so
        # bucketing by 1800s (30 min) is exact across DST transitions and avoids
        # repeated strftime calls across hundreds of rows.
        bucket = int(t) // 1800
        day = _day_cache.get(bucket)
        if day is None:
            day = datetime.fromtimestamp(t).strftime("%Y-%m-%d")
            if len(_day_cache) > 4096:
                _day_cache.clear()
            _day_cache[bucket] = day
        return day

    def dates(locations: list[dict], work: dict | None, cur: config.Config | None = None) -> tuple[float | None, float | None]:
        """(added, modified) as moments.

        Added: when the earliest PDF of the work appeared on disk, or when it
        was added to Zotero if that is earlier; a work with no PDF uses the
        moment it entered the library. Modified: the newest change to any of its PDFs.
        """
        min_created: float | None = None
        max_changed: float | None = None
        c = cur or cfg
        start = str(c.base) + "/"
        for loc in locations:
            bt = loc.get("birthtime")
            mt = loc.get("mtime")
            if bt is None or mt is None:
                try:
                    info = os.stat(c.absolute(rel) if (rel := loc["path"]).startswith(config.OUTSIDE) else start + rel)
                except OSError:
                    continue
                if bt is None:
                    bt = getattr(info, "st_birthtime", info.st_mtime)
                if mt is None:
                    mt = info.st_mtime
            if min_created is None or bt < min_created:
                min_created = bt
            if max_changed is None or mt > max_changed:
                max_changed = mt
        added = min_created
        user = (work or {}).get("user", {})
        if (zotero_added := moment((user.get("zotero") or {}).get("added"))) is not None:
            if added is None or zotero_added < added:
                added = zotero_added
        if added is None and work and (made := moment(work.get("created"))) is not None:
            added = made
        return added, max_changed

    def in_refs(item: dict | None, work: dict | None) -> float | None:
        """When the paper entered refs: when its work was made (for a Zotero
        import, when it was added to Zotero), else when refs first indexed
        the PDF. Unlike "added", this ignores the file's own dates."""
        if work and work.get("created"):
            return moment(work["created"])
        return moment((item or {}).get("first_seen"))

    def date_fields(added: float | None, modified: float | None, entered: float | None) -> dict:
        """The three dates as days to show, and as moments (`*_at`) to sort by."""
        return {"added": local_day(added), "modified": local_day(modified), "in_refs": local_day(entered),
                "added_at": added, "modified_at": modified, "in_refs_at": entered}

    def shape(item: dict, all_works: dict, note_keys: set[str] = frozenset(),
              *, extra: dict | None = None, cur: config.Config | None = None) -> dict:
        """One search result as the page needs it."""
        work = all_works.get(item["work_id"] or "")
        meta = (work or {}).get("meta") or {}
        added, modified = dates(item["locations"], work, cur=cur)
        entered = in_refs(item, work)
        user = (work or {}).get("user") or {}
        user_tags = user.get("tags") or []
        citekey = item["citekey"]
        if work:
            r_status, r_source = reading.effective(work)
            r_queued = user.get("queued")
            r_qnote = user.get("queue_note")
            r_qfor = user.get("queue_for")
            r_qprio = user.get("queue_priority")
            r_at = reading.last_read_at(work)
            r_reads = user.get("reads") or []
        else:
            r_status = r_source = r_queued = r_qnote = r_qfor = r_qprio = r_at = None
            r_reads = []
        row = {
            "added": local_day(added), "modified": local_day(modified), "in_refs": local_day(entered),
            "added_at": added, "modified_at": modified, "in_refs_at": entered,
            # Venue column: the journal for articles, otherwise what the item is.
            "venue_label": venues.label(meta) if meta else item["kind"] if item["kind"] != "unknown" else "",
            "abbr": venues.abbreviation(meta.get("venue")) if meta else None,
            "id": item["work_id"] or item["hash"],
            "work_id": item["work_id"], "citekey": citekey,
            "title": item["title"], "authors": item["authors"], "year": item["year"],
            "venue": item["venue"], "kind": item["kind"], "status": item["status"],
            "tags": item["tags"], "user_tags": user_tags,
            "description": item["description"],
            "locations": item["locations"],
            "has_appendix": bool(item.get("appendices")),
            "notices": item.get("notices") or [],
            "has_note": bool(citekey and notes.stem(citekey) in note_keys),
            "marks": item.get("marks") or 0,
            "marked_pages": item.get("marked_pages") or 0,
            "bib_keys": (work or {}).get("bib_keys") or {},
            # Collections: all of them (yours and the folders'), and yours alone.
            "collections": item.get("collections") or [],
            "own_collections": collection.explicit(work) if work else [],
            "read_status": r_status, "read_source": r_source,
            "queued": r_queued, "queue_note": r_qnote,
            "queue_for": r_qfor, "queue_priority": r_qprio,
            "read_at": r_at, "reads": r_reads,
        }
        if extra is not None:
            row.update(extra)
        return row

    def read_fields(work: dict | None) -> dict:
        """Read status (yours, else detected from your markup), reading log and queue details."""
        if not work:
            return {"read_status": None, "read_source": None, "queued": None,
                    "queue_note": None, "queue_for": None, "queue_priority": None,
                    "read_at": None, "reads": []}
        status, source = reading.effective(work)
        user = work["user"]
        return {
            "read_status": status, "read_source": source,
            "queued": user.get("queued"),
            "queue_note": user.get("queue_note"),
            "queue_for": user.get("queue_for"),
            "queue_priority": user.get("queue_priority"),
            "read_at": reading.last_read_at(work),
            "reads": user.get("reads") or [],
        }

    def stub_item(work: dict, note_keys: set[str] = frozenset(),
                  known_notices: dict | None = None, cur: config.Config | None = None) -> dict:
        """A work saved without a PDF, shaped like a search result."""
        c = cur or cfg
        meta = work["meta"]
        user_tags = work["user"].get("tags") or []
        tags = works.shown_tags(work)
        citekey = work["citekey"]
        return {
            **date_fields(dates([], work, cur=c)[0], None, in_refs(None, work)),
            "venue_label": venues.label(meta), "abbr": venues.abbreviation(meta.get("venue")),
            "id": work["id"], "work_id": work["id"], "citekey": citekey,
            "title": meta.get("title"), "year": meta.get("year"), "venue": meta.get("venue"),
            "authors": [a["family"] for a in meta.get("authors") or [] if a.get("family")],
            "kind": meta.get("kind"), "status": "no-file", "tags": tags, "user_tags": user_tags,
            "description": work.get("description"), "locations": [],
            "has_appendix": bool(work.get("appendices")),
            "notices": notices.of(work, known_notices if known_notices is not None else notices.load(c)),
            "has_note": bool(citekey and notes.stem(citekey) in note_keys),
            "marks": 0, "marked_pages": 0,
            "bib_keys": work.get("bib_keys") or {},
            "collections": collection.explicit(work), "own_collections": collection.explicit(work),
            **read_fields(work),
        }

    # --- pages -------------------------------------------------------------------

    def page(name: str) -> HTMLResponse:
        """One of refs' pages, with the look chosen in settings written on its
        <html> tag, so it is drawn right from the start (prefs.js changes it)."""
        cur = cfg
        look = (f'data-theme="{cur.theme}" data-mode="{cur.mode}" '
                f'data-helper="{"on" if cur.helper else "off"}" data-cite-style="{cur.cite_style}"')
        text = (STATIC / name).read_text(encoding="utf-8")
        return HTMLResponse(re.sub(r'<html lang="en"[^>]*>', f'<html lang="en" {look}>', text, count=1))

    @app.get("/")
    def home() -> HTMLResponse:
        return page("index.html")

    @app.get("/bookmarklet")
    def bookmarklet() -> HTMLResponse:
        """A page with the "+ refs" bookmarklet to drag to the bookmarks bar."""
        return page("bookmarklet.html")

    @app.get("/capture")
    def capture_page() -> HTMLResponse:
        """The small window the bookmarklet opens: it receives the paper from
        the page and follows the add."""
        return page("capture.html")

    @app.get("/api/about")
    def about_refs() -> dict:
        """The About window: the version, the papers, and how far you have read."""
        cur = cfg
        with db(cur) as conn:
            return about.numbers(cur, conn)

    @app.get("/api/bookmarklet")
    def bookmarklet_token() -> dict:
        """The key built into the bookmarklet (capture.token). Another website
        cannot read this answer: the browser keeps it from them (no CORS), and
        TrustedHostMiddleware stops one that points its own name at 127.0.0.1."""
        cur = cfg
        return {"token": capture.token(cur), "proxy": cur.library_proxy}

    # --- reading the library --------------------------------------------------------

    @app.get("/api/search")
    def search(request: Request, q: str = "", within: str = "", view: str = "all",
               ask: str = "off", inside: bool = False,
               x_refs: str | None = Header(default=None)) -> dict:
        """`q` uses the same syntax as `refs find`; `within` has the filters of
        what is open in the sidebar (a project, a folder, a tag). `view` is a sidebar preset;
        only papers are listed, unless the query has a `kind:` or `status:` filter:
        `kind:other` finds the PDFs refs has set aside as not papers.
        `ask`: "off" while typing (local only); "auto" when Enter is pressed,
        which asks the model if the query reads like a description and the local
        results look unsure, or if it starts with "?" (ask.py).
        `inside`: also the papers that have the words only inside their PDF, last,
        each with its `passage` (fulltext.py); the answer's `inside` counts them all.
        `better`: what a search that finds nothing probably meant (suggest.py)."""
        if ask != "off":
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
            if x_refs != "1" and sec_fetch_site != "same-origin":
                raise HTTPException(403, "missing X-Refs header")
        cur = cfg
        all_works = works.load_all_readonly(cur)
        note_keys = notes.existing_citekeys(cur)
        if view == "wanted":
            known_notices = notices.load(cur)
            items = [stub_item(w, note_keys, known_notices, cur=cur) for w in all_works.values() if not w["files"]]
            return {"items": items}
        user = lambda i: (all_works.get(i["work_id"] or "") or {}).get("user", {})  # noqa: E731
        words, forced = asking.strip_force(q.split())
        terms, filters = _split_query(words)
        place = _split_query(within.split())[1]
        filters = query.narrowed(filters, place)
        papers_only = not {"kind", "status"} & set(filters) and view not in {"unprocessed", "aside"}
        if view == "review":
            filters["status"] = "needs-review"
        if view == "unprocessed":                  # PDFs on disk that were never read
            filters["status"] = "unprocessed"
        if view == "aside":                        # read, and not a paper
            filters["kind"] = "other"
        mode = "off" if ask == "off" else ("force" if forced else "auto")
        # The model ranks only what the view shows.
        if view in reading.RANK:                   # unread, reading, read
            keep = lambda i: bool(i["work_id"]) and i["work_id"] in all_works and (  # noqa: E731
                reading.effective(all_works[i["work_id"]])[0] == view)
        elif view == "notices":                    # retracted or doubted, not marked as seen
            known = notices.load(cur)
            keep = lambda i: i["work_id"] in all_works and bool(  # noqa: E731
                notices.unseen(all_works[i["work_id"]], known))
        elif view == "aside":
            keep = lambda i: bool(i["status"]) and not i["work_id"]  # noqa: E731
        elif view == "queue":
            keep = lambda i: bool(user(i).get("queued"))  # noqa: E731
        else:
            keep = lambda i: not papers_only or bool(i["work_id"])  # noqa: E731
        with db(cur) as conn:
            try:
                outcome = asking.search(cur, conn, terms, filters, mode=mode, keep=keep, inside=inside)
            except ValueError as error:
                return {"items": [], "error": str(error)}
            found, in_text = fulltext.show(conn, terms, outcome.results, economics=conn.economics)
            better = suggest.better(conn, words, outcome.results, keep, place) if q.strip() else None
            unid = unidentified(conn, terms, all_works, note_keys, inside, cur=cur) if view == "all" and not filters else None
        if view == "queue" and not terms:          # up-next first, then oldest queued first
            found = sorted(found, key=lambda i: (user(i).get("queue_priority") != "next",
                                                 user(i).get("queued") or ""))
        items = [shape(item, all_works, note_keys, cur=cur,
                       extra={"why": item.get("why"), "match": item.get("match"), "passage": item.get("passage")})
                 for item in found]
        answer = {"items": items, "asked": outcome.asked, "message": outcome.message, "inside": in_text}
        if q.strip():                              # nothing with these words: a slip of the keyboard?
            answer["better"] = better
        if view == "all" and not filters:
            answer["unidentified"] = unid
        return answer

    # --- saved searches (searches.py) --------------------------------------------

    def papers_found(conn, text: str, search_cache: dict | None = None) -> int:
        """How many papers a search finds: the number the page gives over its
        results. Never asks the AI."""
        terms, filters = _split_query(query.strip_force(text.split())[0])
        papers_only = not {"kind", "status"} & set(filters)
        needs_appendices = (filters.get("has") == "appendix"
                            or any(k == "has" and v == "appendix" for k, v in filters.get("-", ())))
        extra = {"include_appendices": needs_appendices} if _supports_include_appendices() else {}
        found = [i for i in index.search(conn, terms, filters, limit=None, semantic=True,
                                         _cache=search_cache, **extra)
                 if not papers_only or bool(i["work_id"])]
        if not found and terms:                    # only inside the PDFs
            found = [i for i in index.search(conn, terms, filters, limit=None, semantic=True, inside=True,
                                             _cache=search_cache, **extra)
                     if not papers_only or bool(i["work_id"])]
        return len(found)

    @app.get("/api/searches/counts")
    def searches_counts() -> dict:
        """By id, how many papers each saved search finds now; None for one that
        does not work (a filter written by a newer version)."""
        cur = cfg
        counts: dict[str, int | None] = {}
        search_cache: dict = {}
        with db(cur) as conn:
            for saved in searches.listing(cur):
                try:
                    counts[saved["id"]] = papers_found(conn, saved["query"], search_cache)
                except ValueError:
                    counts[saved["id"]] = None
        return counts

    @app.post("/api/searches/save")
    def searches_save(name: str = Body(embed=True), text: str = Body(embed=True, alias="query"),
                      id: str | None = Body(default=None, embed=True),
                      x_refs: str | None = Header(default=None)) -> dict:
        """Keep a search in the sidebar, or change the one with this `id`."""
        guard(x_refs)
        cur = cfg
        try:
            with db(cur) as conn:
                papers_found(conn, text)           # refuses a filter that does not exist
            return searches.save(cur, name, text, id)
        except ValueError as error:
            raise HTTPException(400, str(error))

    @app.post("/api/searches/delete")
    def searches_delete(id: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        guard(x_refs)
        return {"deleted": searches.delete(cfg, id)}

    @app.post("/api/searches/arrange")
    def searches_arrange(ids: list[str] = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        guard(x_refs)
        searches.arrange(cfg, ids)
        return {"ok": True}

    @app.get("/api/passages")
    def passages(id: str, q: str) -> dict:
        """Where the words of a search are inside one paper's PDF: `passages`,
        each a page and its sentence, and on how many `pages` they are."""
        terms, _ = _split_query(asking.strip_force(q.split())[0])
        with db() as conn:
            return fulltext.of_paper(conn, terms, id, economics=conn.economics)

    def unidentified(conn, terms: list[str], all_works: dict, note_keys: set[str],
                     inside: bool = False, cur: config.Config | None = None) -> dict | None:
        """The PDFs refs has not identified (yet), for the end of the main list,
        and what can be done about them. Matched by words only: nothing about
        them is known but their names, which are never sent to the model."""
        c = cur or cfg
        left = [row[0] for row in conn.execute(
            "SELECT hash FROM files WHERE status IS NULL AND hash IN (SELECT hash FROM paths)")]
        if not left:
            return None
        tried = ingest.looked_up(conn)
        found = index.search(conn, terms, {"status": "unprocessed"}, limit=None, inside=inside)
        found, _ = fulltext.show(conn, terms, found, economics=conn.economics)
        return {"items": [shape(item, all_works, note_keys, cur=c,
                                extra={"match": item.get("match"), "passage": item.get("passage")})
                          for item in found[:300]],
                "matching": len(found), "total": len(left),
                # Not looked up by their printed identifiers yet (only that is done without a key).
                "untried": sum(h not in tried for h in left),
                "key": settings.api_key_status(c) != "missing",
                "dollars": budget.estimate(c, len(left)), "local": c.ai_provider == providers.LOCAL, "watching": watcher is not None}

    def inbox_waiting(conn) -> int | None:
        return inbox.waiting(cfg, conn) if shared.folders(cfg) else None

    def downloads_waiting(conn) -> int | str | None:
        where = downloads.folder(cfg)
        if where is None:
            return None
        if not access.answers(where):             # macOS is asking: the other counts do not wait for it
            return "waiting"
        count, unseen = downloads.waiting(cfg, conn)
        if unseen:
            warm_downloads()
        return count

    @app.get("/api/sidebar")
    def sidebar() -> dict:
        """Counts for the left pane: presets, then works per project."""
        with db() as conn:
            all_works = works.load_all_readonly(cfg)
            everything = index.search(conn, [], {}, limit=None)   # read once: renames and copies reuse it
            library_items = [i for i in everything if i["work_id"]]
            contexts: dict[str, set] = {}
            fields: dict[str, int] = {}
            slug_of: dict[str, str | None] = {}                   # context key -> its folder's name
            known_notices = notices.load(cfg)
            read_counts = {status: 0 for status in reading.RANK}
            review_count = 0
            for item in library_items:
                wid = item["work_id"]
                for loc in item["locations"]:
                    contexts.setdefault(loc["context"], set()).add(wid)
                    slug_of.setdefault(loc["context"], loc["slug"])
                for tag in item["tags"][:2]:           # the first tags are the broad fields
                    fields[tag] = fields.get(tag, 0) + 1
                if item["status"] == "needs-review":
                    review_count += 1
                if (work_rec := all_works.get(wid)) is not None:
                    status_val = reading.effective(work_rec)[0]
                    if status_val in read_counts:
                        read_counts[status_val] += 1
            # Each context's area, so the page groups without parsing keys.
            areas = dict(conn.execute("SELECT context, MIN(area) FROM paths GROUP BY context").fetchall())

            def stands_for(key: str) -> str | None:
                return collection.implicit(contexts_mod.Context(key, areas.get(key) or "", slug_of.get(key)))

            return {
                "presets": {
                    "all": len(library_items),
                    # Works by read status (yours, else detected): unread, reading, read.
                    **read_counts,
                    # Queued works, with or without a PDF.
                    "queue": sum(bool(w["user"].get("queued")) for w in all_works.values()
                                 if "meta" in w),
                    "review": review_count,
                    "wanted": sum(not w["files"] for w in all_works.values()),
                    "renames": len(rename.plan(cfg, conn, everything, all_works)[0]),
                    "copies": len(organize.copies(cfg, conn, items=everything)),
                    # PDFs in Downloads that look like papers and are not in refs
                    # (None = no Downloads folder: the entry is hidden;
                    # "waiting" = macOS has not let refs open it yet, nor refused).
                    "downloads": downloads_waiting(conn),
                    # Papers coauthors added to shared folders, which the library
                    # lacks (None: nothing is shared, so the entry is hidden).
                    "inbox": inbox_waiting(conn),
                    "notices": sum(bool(notices.unseen(w, known_notices)) for w in all_works.values()),
                    "updates": len(updates.load(cfg, all_works=all_works)["items"]),
                    # PDFs that were read and are no paper (view "aside").
                    "aside": conn.execute(
                        "SELECT COUNT(*) FROM files WHERE kind = 'other' AND status IS NOT NULL AND work_id IS NULL "
                        "AND appendix IS NULL AND hash IN (SELECT hash FROM paths)").fetchone()[0],
                    "unprocessed": conn.execute(
                        "SELECT COUNT(*) FROM files WHERE status IS NULL "
                        "AND hash IN (SELECT hash FROM paths)").fetchone()[0],
                },
                # Folders; `collection` names the collection a folder stands for
                # (listed under projects instead).
                "contexts": [{"key": key, "count": len(ids), "area": areas.get(key), "collection": stands_for(key)}
                             for key, ids in sorted(contexts.items())],
                "collections": listed(conn, all_works),
                "fields": sorted(fields.items(), key=lambda kv: -kv[1])[:12],
                # Saved searches; how many papers each finds comes later (/api/searches/counts).
                "searches": searches.listing(cfg),
                # The library folder, for the page's hints ("save it into …").
                "library": cfg.library,
                # The library proxy, for a "through the library" link on papers without a PDF.
                "proxy": cfg.library_proxy,
            }

    @app.get("/api/work/{work_id}")
    def work(work_id: str) -> dict:
        found = works.load_one(cfg, work_id)
        if found is None or "meta" not in found:
            raise HTTPException(404)
        with db() as conn:
            work_copies = annotations.copies(cfg, conn, work_id)
            work_highlights = highlights.for_work(cfg, conn, work_id)
            work_appendices = appendices.of_work(conn, work_id)
        known_notices = notices.load(cfg)
        return {"appendices": work_appendices,
                # A paper that looks like the appendix of another one here.
                "appendix_of": appendices.suggestion(cfg, found, works.load_all_readonly(cfg)),
                # Retractions and corrections, and whether none waits in Triage.
                "notices": notices.of(found, known_notices),
                "notices_seen": not notices.unseen(found, known_notices),
                "work": found, "bibtex": bib.entry(found),
                "citations": {style: cite.reference(found, style) for style in cite.STYLES}, "note": notes.read(cfg, found),
                # Each copy's marks and whether to flag it (annotations.py).
                "copies": work_copies,
                "highlights": work_highlights,
                "backlinks": notes.backlinks(cfg, found.get("citekey") or "")}

    @app.post("/api/work/{work_id}/highlights/pull")
    def pull_highlights_to_note(work_id: str, version: str = Body(default="", embed=True),
                                x_refs: str | None = Header(default=None)) -> dict:
        """Pull extracted PDF highlights and comments into the paper's note."""
        guard(x_refs)
        found = works.load_one(cfg, work_id)
        if found is None:
            raise HTTPException(404)
        with db() as conn:
            items = highlights.for_work(cfg, conn, work_id)
            cols = index.update_collections(conn, found)
        if not items:
            raise HTTPException(404, "no highlights or comments found in this paper's PDF")
        try:
            note = notes.pull_highlights(cfg, found, items, version, collections=cols)
        except notes.Conflict:
            raise HTTPException(409, "the note was changed in another program since this page loaded it")
        except FileNotFoundError as error:
            raise HTTPException(404, str(error))
        return {"note": note, "count": len(items)}

    @app.post("/api/work/{work_id}/note/sync")
    def sync_note_properties(work_id: str, x_refs: str | None = Header(default=None)) -> dict:
        """Refresh refs-managed YAML properties on the paper's note."""
        guard(x_refs)
        found = works.load_one(cfg, work_id)
        if found is None:
            raise HTTPException(404)
        with db() as conn:
            cols = index.update_collections(conn, found)
        try:
            note = notes.sync_front_matter(cfg, found, collections=cols)
        except FileNotFoundError as error:
            raise HTTPException(404, str(error))
        return {"note": note}

    @app.post("/api/work/{work_id}/pull")
    def pull_marks(work_id: str, path: str = Body(embed=True), into: str | None = Body(default=None, embed=True),
                   x_refs: str | None = Header(default=None)) -> dict:
        """Bring the marks of another copy (`path`) into the library copy, or
        into `into` (annotations.pull): a copy of that file is kept first."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            try:
                result = annotations.pull(cfg, conn, work_id, path, into=into)
            except annotations.Refused as error:
                raise HTTPException(409, str(error))
            if result["added"]:
                scanner.scan(cfg, conn)          # the library copy is a new version now
        return result

    @app.get("/file")
    def file(path: str) -> FileResponse:
        """Serve one PDF, but only a path the index knows (no arbitrary files)."""
        cur = cfg
        with db(cur) as conn:
            if conn.execute("SELECT 1 FROM paths WHERE path=?", (path,)).fetchone() is None:
                raise HTTPException(404)
        target = cur.absolute(path)
        if not target.is_file():
            raise HTTPException(404)
        return FileResponse(target, media_type="application/pdf",
                            content_disposition_type="inline")

    # --- changing things ---------------------------------------------------------------

    @app.post("/api/work/{work_id}/read")
    def set_read(work_id: str, status: str = Body(embed=True),
                 context: str | None = Body(default=None, embed=True),
                 note: str | None = Body(default=None, embed=True),
                 x_refs: str | None = Header(default=None)) -> dict:
        guard(x_refs)
        if status not in reading.RANK:
            raise HTTPException(400)
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(400)
            before = copy.deepcopy(found)
            reading.set_status(found, status, context=context, note=note)
            return save_reading(found, before, cur=cur)

    @app.post("/api/work/{work_id}/reads")
    def add_read_log(work_id: str, status: str = Body(default="read", embed=True),
                     context: str | None = Body(default=None, embed=True),
                     note: str | None = Body(default=None, embed=True),
                     at: str | None = Body(default=None, embed=True),
                     x_refs: str | None = Header(default=None)) -> dict:
        """Log a reading or re-reading event on a work."""
        guard(x_refs)
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404)
            before = copy.deepcopy(found)
            try:
                reading.log_read(found, status, context=context, note=note, at=at)
            except ValueError as error:
                raise HTTPException(400, str(error))
            # Raise current status if this reading log exceeds it.
            cur_status, _ = reading.effective(found)
            if reading.RANK.get(status, 0) > reading.RANK.get(cur_status, 0):
                found["user"]["read_status"] = status
                found["user"]["read_set"] = reading.now()
                if status == "read":
                    for k in ("queued", "queue_note", "queue_for", "queue_priority"):
                        found["user"].pop(k, None)
            return save_reading(found, before, cur=cur)

    @app.post("/api/work/{work_id}/queue")
    def set_queue(work_id: str, on: bool | None = Body(default=None, embed=True),
                  note: str | None = Body(default=None, embed=True),
                  for_collection: str | None = Body(default=None, embed=True),
                  priority: str | None = Body(default=None, embed=True),
                  x_refs: str | None = Header(default=None)) -> dict:
        """Put a work on the reading queue, take it off, or update its queue note/priority."""
        guard(x_refs)
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404)
            before = copy.deepcopy(found)
            if on is None:
                reading.update_queue(found, note=note, for_collection=for_collection, priority=priority)
            else:
                reading.set_queued(found, on, note=note, for_collection=for_collection, priority=priority)
            return save_reading(found, before, cur=cur)

    def queue_known(path: str) -> None:
        """A PDF refs already has, added again for the queue."""
        cur = cfg
        with db(cur) as conn:
            row = conn.execute("SELECT f.work_id FROM paths p JOIN files f ON f.hash = p.hash WHERE p.path=?",
                               (path,)).fetchone()
        if not row or not row["work_id"]:
            return
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, row["work_id"])
            if found is not None and not found["user"].get("queued"):
                reading.set_queued(found, True)
                save_reading(found, cur=cur)

    def save_reading(found: dict, before: dict | None = None, cur: config.Config | None = None) -> dict:
        """Write a work's read status or queue change, and copy it into the
        index so `read:` and `queued:` searches see it (no rescan needed).
        `before`: the work as it was, so that the change can be undone."""
        c = cur or cfg
        token = edits.remember(before, found) if before else None
        records.write_json(works.works_dir(c) / f"{found['id']}.json", found)
        with db(c) as conn:
            conn.execute("UPDATE files SET read_status=?, queued=? WHERE work_id=?",
                         (reading.effective(found)[0], found["user"].get("queued"), found["id"]))
            conn.commit()
        return {**read_fields(found), "undo": token}

    @app.post("/api/work/{work_id}/note")
    def save_note(work_id: str, body: str = Body(embed=True), version: str = Body(embed=True),
                  x_refs: str | None = Header(default=None)) -> dict:
        """Save your reading note (a Markdown file, notes.py).
        409 if the file changed since the page loaded it (edited in Obsidian, say)."""
        guard(x_refs)
        cur = cfg
        found = works.load_one(cur, work_id)
        if found is None:
            raise HTTPException(404)
        try:
            return {"note": notes.write(cur, found, body, version)}
        except notes.Conflict:
            raise HTTPException(409, "the note was changed in another program since this page loaded it")
        except FileNotFoundError as error:
            raise HTTPException(404, str(error))

    def save_work(found: dict, before: dict | None = None, cur: config.Config | None = None) -> dict:
        """Write a work, re-derive its metadata, and refresh its index rows.
        `before`: the work as it was, so that the change can be undone."""
        c = cur or cfg
        token = edits.remember(before, found) if before else None
        with db(c) as conn:
            updated = index.refresh_work(c, conn, found)
        library_changed()
        return {"work": updated, "undo": token}

    @app.post("/api/undo-changes")
    def undo_changes(tokens: list[str] = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Take back changes to papers (undo.py), the last one first. Answers with the
        papers put back, as their rows show them, and how many changes could not be
        taken back: `forgotten` since a restart, or `changed` again since."""
        guard(x_refs)
        cur = cfg
        undone, forgotten, changed = {}, 0, 0
        with records.turn(works.works_dir(cur)):
            for token in reversed(tokens):
                change = edits.take(token)
                found = change and works.load_one(cur, change["work"])
                if not found:
                    forgotten += 1
                elif undoing.put_back(found, change):
                    work = save_work(found, cur=cur)["work"]
                    undone[work["id"]] = {**read_fields(work), "tags": works.shown_tags(work),
                                          "user_tags": work["user"].get("tags") or []}
                else:
                    changed += 1
        return {"undone": undone, "forgotten": forgotten, "changed": changed}

    def library_changed() -> None:
        """Works or collections changed: library.bib follows in a few seconds."""
        if watcher is not None and watcher.exporter is not None:
            watcher.exporter.poke()
        if watcher is not None and watcher.checker is not None:
            watcher.checker.poke()             # a new or corrected DOI

    # --- collections (collection.py) ------------------------------------------------------

    @app.get("/api/collections")
    def collections_list() -> dict:
        """Every collection, for the picker and the sidebar."""
        cur = cfg
        with db(cur) as conn:
            return {"collections": listed(conn, cur=cur)}

    def listed(conn, all_works: dict | None = None, cur: config.Config | None = None) -> list[dict]:
        """collection.listing, and why a project's .bib file is not up to date (`bib_problem`)."""
        c = cur or cfg
        wrong = livebib.problems(c)
        return [row | {"bib_problem": wrong.get(row["name"])} for row in collection.listing(c, conn, all_works)]

    @app.post("/api/collections/change")
    def collections_change(work_ids: list[str] = Body(embed=True), name: str = Body(embed=True),
                           add: bool = Body(default=True, embed=True),
                           x_refs: str | None = Header(default=None)) -> dict:
        """Put works into a collection (a new name makes a new collection), or
        take them out. Returns each work's collections afterwards.

        A shared collection (shared.py) also gets a copy of each paper in its
        folder (`copied`); taking papers out lists their copies there
        (`shared_copies`) for the page to offer to trash. Nothing is deleted here.
        """
        guard(x_refs)
        cur = cfg
        try:
            name = collection.clean_name(name)
            changed = collection.change(cur, work_ids, name, add=add)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        with db(cur) as conn:
            copied, not_copied, shared_copies = [], [], []
            if add and name in shared.folders(cur):
                with ingest.exclusive(cur):
                    result = shared.copy_in(cur, conn, work_ids, name)
                    if result["copied"]:
                        scanner.scan(cur, conn)
                copied, not_copied = result["copied"], result["refused"]
            elif not add:
                shared_copies = shared.copies_of(cur, conn, changed, name)
            unique_ids = list(dict.fromkeys(work_ids))
            all_works = works.load_all_readonly(cur) if len(unique_ids) > 20 else None
            after = {}
            for work_id in unique_ids:
                work_rec = all_works.get(work_id) if all_works is not None else works.load_one(cur, work_id)
                if work_rec is not None:
                    after[work_id] = {"collections": index.update_collections(conn, work_rec),
                                      "own_collections": collection.explicit(work_rec)}
        if changed:
            library_changed()
        return {"name": name, "changed": changed, "works": after,
                "copied": [{"work_id": w, "path": p} for w, p in copied],
                "not_copied": [{"work_id": w, "why": why} for w, why in not_copied],
                "shared_copies": shared_copies}

    def collections_moved() -> None:
        """The registry changed: if that changed which folders are shared (and
        so watched), use the new settings at once."""
        fresh = config.load()
        if fresh.shared_folders != cfg.shared_folders:
            apply_settings(fresh)

    def existing(name: str, cur: config.Config | None = None, conn=None) -> str:
        """A collection's name as refs stores it, refusing one that does not
        exist (so a delete or rename never reports success for nothing)."""
        c = cur or cfg
        name = collection.clean_name(name)
        if conn is not None:
            known = {col["name"] for col in collection.listing(c, conn)}
        else:
            with db(c) as own_conn:
                known = {col["name"] for col in collection.listing(c, own_conn)}
        if name not in known:
            raise collection.Invalid(f"there is no project #{name}")
        return name

    @app.post("/api/collections/delete")
    def collections_delete(name: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Forget a collection: its registry entry and your memberships (the
        page offers this for an empty one)."""
        guard(x_refs)
        cur = cfg
        try:
            with db(cur) as conn:
                name = existing(name, cur, conn)
                count = collection.delete(cur, name, conn)
                index.refresh_derived(cur, conn)
                conn.commit()
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        library_changed()
        collections_moved()
        return {"name": collection.clean_name(name), "papers": count}

    @app.post("/api/collections/new")
    def collections_new(name: str = Body(embed=True),
                        folder: str | None = Body(default=None, embed=True),
                        shared: bool = Body(default=False, embed=True),
                        bib_file: str | None = Body(default=None, embed=True),
                        bib_live: bool | None = Body(default=None, embed=True),
                        make_folder: bool = Body(default=False, embed=True),
                        icon: str | None = Body(default=None, embed=True),
                        color: str | None = Body(default=None, embed=True),
                        x_refs: str | None = Header(default=None)) -> dict:
        """A new collection (or new details for one): `refs project new` on the page."""
        guard(x_refs)
        cur = cfg
        # None leaves the folder as it is; "" (the edit form, emptied) clears it.
        folder = folder.strip() if folder is not None else None
        if shared and not folder:
            raise HTTPException(400, "a shared project needs its shared folder")
        if make_folder and not folder:
            raise HTTPException(400, "say which folder to make")
        try:
            name = collection.clean_name(name)
            old = collection.load(cur).get(name) or {}
            bib_file = (bib_file or "").strip()
            if bib_file:
                _validate_bib_path(bib_file, collection.bib_path(cur, {"bib_file": bib_file}))
            if bib_live and not (old.get("bib_live") and old.get("bib_file") == bib_file):
                livebib.check(cur, collection.bib_path(cur, {"bib_file": bib_file}))
            if make_folder:
                # Only inside the
                # watched folders, a place refs may write. Made before the
                # collection is saved, so a refused folder saves nothing.
                folder = organize.make_folder(cur, folder, anywhere=shared)
            with db(cur) as conn:                 # the others keep their colors
                collection.settle_looks(cur, conn)
            entry = collection.register(cur, name, folder=folder, shared=shared,
                                        bib_file=bib_file, bib_live=bib_live,
                                        icon=icon, color=color)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        except livebib.CannotWrite as error:
            raise HTTPException(400, str(error))
        except organize.Refused as error:
            raise refused(error)
        kept = keep_bib(name) if entry.get("bib_live") else None
        library_changed()
        collections_moved()                    # a shared folder is watched from now on
        watched = bool(entry["folder"]) and cfg.is_watched(entry["folder"])
        return {"name": name, "entry": entry, "watched": watched, "bib": kept}

    def keep_bib(name: str) -> dict:
        """Bring a project's .bib file up to date now: what was done, or `problem`."""
        try:
            with db() as conn:
                return livebib.update(cfg, conn, name)
        except (livebib.CannotWrite, OSError) as error:
            return {"added": [], "updated": [], "clashes": [], "problem": str(error)}

    @app.post("/api/collections/live-bib")
    def collections_live_bib(name: str = Body(embed=True), on: bool = Body(embed=True),
                             x_refs: str | None = Header(default=None)) -> dict:
        """Keep a project's .bib file up to date (livebib.py), or stop. Its
        entries stay either way."""
        guard(x_refs)
        try:
            name = existing(name)
            if on:
                livebib.check(cfg, collection.bib_path(cfg, collection.load(cfg).get(name) or {}))
            collection.register(cfg, name, bib_live=on)
        except (collection.Invalid, livebib.CannotWrite) as error:
            raise HTTPException(400, str(error))
        return {"name": name, "on": on, "bib": keep_bib(name) if on else None}

    @app.get("/api/collections/default-look")
    def collections_default_look(name: str = "") -> dict:
        """The icon and color a new project would get, for the window
        that makes one."""
        with db() as conn:
            rows = [c | {"icon": c["icon_chosen"] and c["icon"], "color": c["color_chosen"] and c["color"]}
                    for c in collection.listing(cfg, conn)]
        # A part looks like what it is in, if that is there; else like the
        # project its name would make.
        within, slash, _ = name.rpartition("/")
        try:
            within = collection.clean_name(within) if slash else None
        except collection.Invalid:                                 # half typed
            within = None
        now = looks.deal(rows)
        while within:
            if within in now:
                icon, color = now[within]
                return {"icon": icon, "color": color}
            within = collection.parent(within)
        new = {"name": name.split("/")[0] or "new", "created_at": None}
        icon, color = looks.deal([c for c in rows if c["name"] != new["name"]] + [new])[new["name"]]
        return {"icon": icon, "color": color}

    @app.post("/api/collections/look")
    def collections_look(name: str = Body(embed=True), icon: str | None = Body(default=None, embed=True),
                         color: str | None = Body(default=None, embed=True),
                         x_refs: str | None = Header(default=None)) -> dict:
        """Give a project an icon, a color, or both (looks.py).
        "" goes back to the default; one left out stays as it is."""
        guard(x_refs)
        try:
            name = existing(name)
            with db() as conn:
                icon, color = collection.set_look(cfg, name, conn, icon=icon, color=color)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        return {"name": name, "icon": icon, "color": color}

    @app.post("/api/collections/arrange")
    def collections_arrange(names: list[str] = Body(embed=True), reset: bool = Body(default=False, embed=True),
                            field: str = Body(default="order", embed=True),
                            x_refs: str | None = Header(default=None)) -> dict:
        """The sidebar's order of projects (or with field="pinned", of the
        pinned collections): `names` in the order wanted, or with `reset`,
        back to A–Z for those names."""
        guard(x_refs)
        try:
            if reset:
                collection.unarrange(cfg, names)
            else:
                with db() as conn:
                    names = collection.arrange(cfg, names, conn, field)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        return {"names": names}

    @app.post("/api/collections/hide")
    def collections_hide(names: list[str] = Body(embed=True), hidden: bool = Body(default=True, embed=True),
                         x_refs: str | None = Header(default=None)) -> dict:
        """Leave collections out of the sidebar, or bring them back. Nothing
        else changes: their papers, memberships and #name searches stay."""
        guard(x_refs)
        try:
            with db() as conn:
                names = collection.set_hidden(cfg, names, hidden, conn)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        return {"names": names, "hidden": hidden}

    @app.post("/api/collections/pin")
    def collections_pin(names: list[str] = Body(embed=True), pinned: bool = Body(default=True, embed=True),
                        x_refs: str | None = Header(default=None)) -> dict:
        """Pin collections at the top of the sidebar, or unpin them."""
        guard(x_refs)
        try:
            with db() as conn:
                names = collection.pin(cfg, names, pinned, conn)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        return {"names": names, "pinned": pinned}

    @app.post("/api/collections/rename")
    def collections_rename(old: str = Body(embed=True), new: str = Body(embed=True),
                           order: int | None = Body(default=None, embed=True),
                           x_refs: str | None = Header(default=None)) -> dict:
        """`refs project rename` on the page: the collection, its parts and
        every paper's membership. Papers in it by their folder stay as they are.
        A name in another project moves it there, to the place `order` if given."""
        guard(x_refs)
        cur = cfg
        try:
            with db(cur) as conn:
                old, new = existing(old, cur, conn), collection.clean_name(new)
                if old == new:
                    raise collection.Invalid("that is its name already")
                if any(collection.matches(c["name"], new) for c in collection.listing(cur, conn)):
                    raise collection.Invalid(f"#{new} exists already")
                count = collection.rename(cur, old, new, conn, order)
                index.refresh_derived(cur, conn)
                conn.commit()
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        library_changed()
        collections_moved()
        return {"old": old, "name": new, "papers": count}

    @app.post("/api/collections/append-bib")
    def collections_append_bib(name: str = Body(embed=True),
                               work_ids: list[str] = Body(default=[], embed=True),
                               x_refs: str | None = Header(default=None)) -> dict:
        """Append works (or all works in the collection) to the collection's `.bib` file."""
        guard(x_refs)
        cur = cfg
        try:
            name = collection.clean_name(name)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        entry = collection.load(cur).get(name)
        target = collection.bib_path(cur, entry) if entry else None
        if target is None:
            raise HTTPException(404, f"#{name} has no .bib file set (edit its details to add one)")
        _validate_bib_path(entry.get("bib_file") if entry else None, target)
        all_works = works.load_all_readonly(cur)
        if work_ids:
            chosen = [all_works[wid] for wid in dict.fromkeys(work_ids)
                      if wid in all_works and "meta" in all_works[wid]]
        else:
            terms, filters = _split_query([f"#{name}"])
            with db(cur) as conn:
                ids = dict.fromkeys(i["work_id"] for i in index.search(conn, terms, filters, limit=None)
                                    if i["work_id"] in all_works and "meta" in all_works[i["work_id"]])
            chosen = sorted((all_works[i] for i in ids), key=lambda w: w["citekey"] or "")
        if not chosen:
            return {"added": [], "present": [], "bib_file": str(target)}
        target.parent.mkdir(parents=True, exist_ok=True)
        added, present = bib.append(target, chosen)
        if added:
            from .. import bibkeys
            added_ids = {a["id"] for a in added}
            with records.turn(works.works_dir(cur)):
                mutable = works.load_all(cur)
                bibkeys.learn(cur, mutable)
                for wid in added_ids:
                    if wid in mutable:
                        records.write_json(works.works_dir(cur) / f"{wid}.json", mutable[wid])
        return {
            "added": [w["citekey"] for w in added],
            "present": [{"citekey": w["citekey"], "key": k} for w, k in present],
            "bib_file": entry.get("bib_file") or str(target),
        }

    @app.get("/api/collections/bibtex")
    def collections_bibtex(name: str) -> dict:
        """The BibTeX of every paper in a collection (its parts included)."""
        cur = cfg
        try:
            name = collection.clean_name(name)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        terms, filters = _split_query([f"#{name}"])
        all_works = works.load_all_readonly(cur)
        with db(cur) as conn:
            ids = dict.fromkeys(i["work_id"] for i in index.search(conn, terms, filters, limit=None)
                                if i["work_id"] in all_works and "meta" in all_works[i["work_id"]])
        found = sorted((all_works[i] for i in ids), key=lambda w: w["citekey"] or "")
        return {"name": name, "count": len(found), "bibtex": "\n".join(bib.entry(w) for w in found)}

    def chosen_works(work_ids: list[str], name: str, cur: config.Config | None = None) -> tuple[list[dict], str]:
        """The papers with these ids, or those of the collection `name` (its
        parts included), and its cleaned name."""
        c = cur or cfg
        all_works = works.load_all_readonly(c)
        ids = list(work_ids)
        if name:
            try:
                name = collection.clean_name(name)
            except collection.Invalid as error:
                raise HTTPException(400, str(error))
            terms, filters = _split_query([f"#{name}"])
            with db(c) as conn:
                ids = [i["work_id"] for i in index.search(conn, terms, filters, limit=None)]
        return [all_works[i] for i in dict.fromkeys(ids) if i in all_works and "meta" in all_works[i]], name

    @app.post("/api/citations")
    def citations(style: str = Body(embed=True), work_ids: list[str] = Body(default=[], embed=True),
                  name: str = Body(default="", embed=True),
                  x_refs: str | None = Header(default=None)) -> dict:
        """Finished references for some papers, or for a whole collection, as a
        reference list. Changes nothing (a POST because the ids can be many)."""
        guard(x_refs)
        if style not in cite.STYLES:
            raise HTTPException(400, f"no such citation style: {style}")
        return cite.references(chosen_works(work_ids, name)[0], style)

    @app.post("/api/ris")
    def ris_file(work_ids: list[str] = Body(default=[], embed=True),
                 name: str = Body(default="", embed=True),
                 x_refs: str | None = Header(default=None)) -> dict:
        """The text of an RIS file for some papers, or for a whole collection,
        and a name for it. Changes nothing (a POST because the ids can be many)."""
        guard(x_refs)
        found, name = chosen_works(work_ids, name)
        found = sorted(found, key=lambda w: w["citekey"] or "")
        stem = name or (found[0]["citekey"] if len(found) == 1 else f"refs-{len(found)}-papers")
        return {"count": len(found), "ris": ris.dump(found), "filename": re.sub(r"[^\w.-]+", "-", stem) + ".ris"}

    @app.post("/api/collections/open")
    def collections_open(name: str = Body(embed=True), what: str = Body(default="folder", embed=True),
                         x_refs: str | None = Header(default=None)) -> dict:
        """Show a collection's folder (or its .bib file) in Finder. Only the
        places its registry entry names, never a path sent by the page."""
        guard(x_refs)
        cur = cfg
        try:
            entry = collection.load(cur).get(collection.clean_name(name))
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        if entry is None:
            raise HTTPException(404, "that project has no details saved")
        place = (cur.absolute(entry["folder"]) if what == "folder" and entry.get("folder")
                 else collection.bib_path(cur, entry) if what == "bib" else None)
        if place is None or not place.exists():
            raise HTTPException(404, f"no {'folder' if what == 'folder' else '.bib file'} for #{name} on this Mac")
        subprocess.run(["open", "-R", str(place)], capture_output=True, timeout=15)
        return {"ok": True}

    @app.post("/api/work/{work_id}/edit")
    def edit(work_id: str, fields: dict = Body(embed=True),
             x_refs: str | None = Header(default=None)) -> dict:
        """Save your corrections. They override the pipeline and are never overwritten.
        An empty `fields` removes all corrections (back to the pipeline's record)."""
        guard(x_refs)
        clean = {k: v for k, v in fields.items() if k in works.EDITABLE and v not in ("", None)}
        if "year" in clean:
            try:
                clean["year"] = int(clean["year"])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{clean['year']!r} is not a year") from None
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404)
            before = copy.deepcopy(found)
            found["user"]["overrides"] = clean
            found["user"]["override_source"] = "you"
            found["user"]["confirmed"] = bool(clean)
            works.sync_keys(found)
            return save_work(found, before, cur=cur)

    @app.post("/api/work/{work_id}/confirm")
    def confirm(work_id: str, x_refs: str | None = Header(default=None)) -> dict:
        """Accept the record as it is: it leaves the review queue."""
        guard(x_refs)
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404)
            before = copy.deepcopy(found)
            found["user"]["confirmed"] = True
            return save_work(found, before, cur=cur)

    @app.post("/api/work/{work_id}/notices/seen")
    def notices_seen(work_id: str, x_refs: str | None = Header(default=None)) -> dict:
        """You know this paper was retracted: it leaves Triage, and stays flagged."""
        guard(x_refs)
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404)
            before = copy.deepcopy(found)
            notices.mark_seen(found, notices.load(cur))
            token = edits.remember(before, found)
            records.write_json(works.works_dir(cur) / f"{work_id}.json", found)
        return {"ok": True, "undo": token}

    @app.post("/api/work/{work_id}/doi")
    def set_doi(work_id: str, doi: str = Body(embed=True),
                x_refs: str | None = Header(default=None)) -> dict:
        """Replace the record with the registry's record for a DOI you supply."""
        guard(x_refs)
        cur = cfg
        found = works.load_one(cur, work_id)
        doi = doi.strip().lower().removeprefix("https://doi.org/")
        try:
            record = resolve.by_doi(doi) if found and doi else None
        except resolve.Unavailable as error:
            raise HTTPException(503, str(error)) from None
        if record is None:
            raise HTTPException(404, "no registry record for that DOI")
        fields = {k: v for k, v in record.to_dict().items() if k in works.EDITABLE and v}
        fields["venue"] = venues.clean(fields.get("venue"))
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404)
            before = copy.deepcopy(found)
            found["user"]["overrides"] = {**fields, "kind": found["meta"].get("kind")}
            found["user"]["override_source"] = f"{record.source}, DOI given by you"
            found["user"]["confirmed"] = True
            works.sync_keys(found)
            return save_work(found, before, cur=cur)

    @app.post("/api/work/{work_id}/tags")
    def edit_work_tags(work_id: str, add_user: list[str] = Body(default=[], embed=True),
                       remove_user: list[str] = Body(default=[], embed=True),
                       hide_auto: list[str] = Body(default=[], embed=True),
                       restore_auto: bool = Body(default=False, embed=True),
                       x_refs: str | None = Header(default=None)) -> dict:
        """Add/remove personal tags (`user.tags`) or hide/restore model tags."""
        guard(x_refs)
        cur = cfg
        with records.turn(works.works_dir(cur)):
            found = works.load_one(cur, work_id)
            if found is None:
                raise HTTPException(404, f"no work {work_id}")
            before = copy.deepcopy(found)
            works.change_tags(cur, found, add_user=add_user, remove_user=remove_user,
                              hide_auto=hide_auto, restore_auto=restore_auto)
            with db(cur) as conn:
                return {"work": found, **save_tags(conn, found, before, cur=cur)}

    def save_tags(conn, found: dict, before: dict, cur: config.Config | None = None) -> dict:
        c = cur or cfg
        token = edits.remember(before, found)
        records.write_json(works.works_dir(c) / f"{found['id']}.json", found)
        return {"tags": index.update_tags(conn, found), "user_tags": found["user"].get("tags") or [], "undo": token}

    def known_tags(cur: config.Config | None = None) -> list[dict]:
        """Every tag in use: how many papers have it, and whether you gave it to any."""
        c = cur or cfg
        found: dict[str, dict] = {}
        for work in works.load_all_readonly(c).values():
            mine = {works.same_tag(t) for t in work["user"].get("tags") or []}
            for key, name in {works.same_tag(t): t for t in works.shown_tags(work)}.items():
                tag = found.setdefault(key, {"name": name, "works": 0, "yours": False})
                tag["works"] += 1
                tag["yours"] |= key in mine
        return sorted(found.values(), key=lambda t: (-t["works"], t["name"].lower()))

    @app.get("/api/tags")
    def all_tags() -> dict:
        return {"tags": known_tags()}

    @app.post("/api/tags/change")
    def change_tags(work_ids: list[str] = Body(embed=True), tag: str = Body(embed=True),
                    add: bool = Body(default=True, embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Give papers a tag of yours, or take it off. One the library has is
        written as it is there, and a paper that shows it already is left alone."""
        guard(x_refs)
        cur = cfg
        same = works.same_tag(tag)
        if not same:
            raise HTTPException(400, "a tag needs a name")
        name = next((t["name"] for t in known_tags(cur) if works.same_tag(t["name"]) == same), " ".join(tag.split()))
        after: dict[str, dict] = {}
        with records.turn(works.works_dir(cur)), db(cur) as conn:
            for work_id in dict.fromkeys(work_ids):
                found = works.load_one(cur, work_id)
                mine = [t for t in (found["user"].get("tags") or []) if works.same_tag(t) == same] if found else []
                if found is None or (any(works.same_tag(t) == same for t in works.shown_tags(found)) if add else not mine):
                    continue
                before = copy.deepcopy(found)
                works.change_tags(cur, found, add_user=[name] if add else [], remove_user=[] if add else mine)
                after[work_id] = save_tags(conn, found, before, cur=cur)
        return {"tag": name, "changed": list(after), "undo": [done.pop("undo") for done in after.values()], "works": after}

    @app.post("/api/work/{work_id}/merge")
    def merge_works(work_id: str, other_id: str = Body(embed=True),
                    x_refs: str | None = Header(default=None)) -> dict:
        """Merge `other_id` into `work_id`, keeping `work_id`'s citekey and combining files/notes/collections."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            try:
                result = works.merge(cfg, work_id, other_id)
            except ValueError as error:
                raise HTTPException(400, str(error))
            scanner.scan(cfg, conn)
        library_changed()
        return result

    def hash_at(conn, path: str) -> str:
        row = conn.execute("SELECT hash FROM paths WHERE path=?", (path,)).fetchone()
        if row is None:
            raise HTTPException(404, f"{APP} does not know that file")
        return row["hash"]

    @app.post("/api/work/{work_id}/appendix")
    def attach_appendix(work_id: str, path: str | None = Body(default=None, embed=True),
                        other_id: str | None = Body(default=None, embed=True),
                        label: str | None = Body(default=None, embed=True),
                        x_refs: str | None = Header(default=None)) -> dict:
        """Say that a PDF refs has (`path`), or a whole paper that is really an
        appendix (`other_id`), is an appendix of this one."""
        guard(x_refs)
        if (path is None) == (other_id is None):
            raise HTTPException(400, "name a file or a paper")
        with ingest.exclusive(cfg), db() as conn:
            try:
                if other_id is not None:
                    result = appendices.link_work(cfg, conn, work_id, other_id, label=label)
                else:
                    result = appendices.link(cfg, conn, work_id, hash_at(conn, path), label=label)
            except appendices.Refused as error:
                raise HTTPException(400, str(error))
            scanner.scan(cfg, conn)
            found = appendices.of_work(conn, work_id)
        library_changed()
        return {"id": work_id, "citekey": result["work"]["citekey"], "absorbed": result["absorbed"],
                "appendices": found}

    @app.post("/api/work/{work_id}/appendix/remove")
    def detach_appendix(work_id: str, path: str = Body(embed=True),
                        x_refs: str | None = Header(default=None)) -> dict:
        """Say that a PDF is not an appendix of this paper; it is filed as any other."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            try:
                result = appendices.unlink(cfg, conn, work_id, hash_at(conn, path))
            except appendices.Refused as error:
                raise HTTPException(400, str(error))
            scanner.scan(cfg, conn)
            row = conn.execute("SELECT f.work_id, f.citekey FROM paths p JOIN files f ON f.hash = p.hash "
                               "WHERE p.path=?", (path,)).fetchone()
        library_changed()
        return {"id": work_id, "restored": result["restored"],
                "now": {"id": row["work_id"], "citekey": row["citekey"]} if row and row["work_id"] else None}

    @app.post("/api/work/{work_id}/appendix/label")
    def label_appendix(work_id: str, path: str = Body(embed=True), label: str = Body(embed=True),
                       x_refs: str | None = Header(default=None)) -> dict:
        """Call an appendix something else ("Data appendix")."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            try:
                appendices.relabel(cfg, conn, work_id, hash_at(conn, path), label)
            except appendices.Refused as error:
                raise HTTPException(400, str(error))
            return {"id": work_id, "appendices": appendices.of_work(conn, work_id)}

    @app.post("/api/work/{work_id}/remove")
    def remove_work(work_id: str, trash_files: bool = Body(default=True, embed=True),
                    x_refs: str | None = Header(default=None)) -> dict:
        """Remove a work from the library (trash its PDFs if requested; archive its work JSON)."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            try:
                result = works.remove(cfg, conn, work_id, trash_files=trash_files)
            except ValueError as error:
                raise HTTPException(404, str(error))
            except organize.Refused as error:
                raise refused(error)
            scanner.scan(cfg, conn)
        library_changed()
        return result

    # --- review: renames, identical copies, filing -------------------------------------

    def rename_plan(all_works: dict | None = None) -> tuple[list, list, list]:
        with db() as conn:
            loaded = works.load_all_readonly(cfg) if all_works is None else all_works
            return rename.plan(cfg, conn, index.search(conn, [], {}, limit=None), loaded)

    def refused(error: organize.Refused) -> HTTPException:
        return HTTPException(409, str(error))

    @app.get("/api/renames")
    def renames() -> dict:
        """Every file whose name differs from the house convention, outside
        protected folders. Nothing is renamed until you approve it."""
        all_works = works.load_all_readonly(cfg)
        proposals, copies, protected = rename_plan(all_works)

        def shape_proposal(proposal) -> dict:
            meta = (all_works.get(proposal.work_id) or {}).get("meta") or {}
            return {"path": proposal.path, "new_name": proposal.new_name,
                    "folder": str(Path(proposal.path).parent), "work_id": proposal.work_id,
                    "title": meta.get("title"), "year": meta.get("year"),
                    "authors": [a["family"] for a in meta.get("authors") or [] if a.get("family")]}
        return {"proposals": [shape_proposal(p) for p in proposals],
                "protected": len(protected), "copies": copies}

    @app.post("/api/renames/apply")
    def apply_renames(paths: list[str] = Body(embed=True),
                      x_refs: str | None = Header(default=None)) -> dict:
        """Rename the chosen files. The plan is recomputed here, so the page
        can only approve names refs itself proposes."""
        guard(x_refs)
        wanted = set(paths)
        with ingest.exclusive(cfg), db() as conn:
            proposals = [p for p in rename.plan(cfg, conn, index.search(conn, [], {}, limit=None),
                                                works.load_all_readonly(cfg))[0] if p.path in wanted]
            done = rename.apply_many(cfg, proposals)
            scanner.scan(cfg, conn)
        return {"done": len(done)}

    @app.post("/api/undo")
    def undo(count: int = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Reverse the last `count` renames or moves (the journal is shared with the CLI)."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            problem = None
            try:
                restored = rename.undo(cfg, max(0, min(count, 500)))
            except rename.CannotUndo as error:
                restored, problem = error.restored, str(error)
            scanner.scan(cfg, conn)
        return {"restored": len(restored), **({"problem": problem} if problem else {})}

    @app.get("/api/copies")
    def copies() -> dict:
        """Papers stored more than once, each with which copy to keep and what
        to do with the others (keep.py); and the sets kept on purpose."""
        with db() as conn:
            all_works = works.load_all_readonly(cfg)
            everything = index.search(conn, [], {}, limit=None)
            pending_copies, kept_copies = organize.copies_split(cfg, conn, items=everything)
            supersedes = dict(conn.execute("SELECT hash, supersedes FROM files").fetchall())
            all_reads = records.load_all_reads_readonly(cfg) if pending_copies else {}
            blocked_cache: dict[str, str | None] = {}
            git_cache: dict[Path, bool] = {}

            # Preload all path rows for pending copy sets in one batched query.
            all_paths = list({loc["path"] for item in pending_copies for loc in item["locations"]})
            path_rows: dict[str, dict] = {}
            for i in range(0, len(all_paths), 500):
                chunk = all_paths[i:i + 500]
                placeholders = ",".join("?" * len(chunk))
                for r in conn.execute(
                    "SELECT p.path, f.hash, f.pages, f.marked_pages, f.marks, f.marks_by, "
                    "f.marks_latest, p.size, p.mtime "
                    f"FROM paths p JOIN files f ON f.hash = p.hash WHERE p.path IN ({placeholders})",
                    chunk,
                ):
                    path_rows[r["path"]] = r

            def rows(found, advise: bool):
                out = []
                for item in found:
                    row = shape(item, all_works, extra={"hash": item["hash"]})
                    if advise:
                        row["advice"] = keeping.recommend(
                            cfg, conn, all_works.get(item["work_id"] or ""),
                            [loc["path"] for loc in item["locations"]],
                            supersedes=supersedes,
                            path_rows=path_rows,
                            all_reads=all_reads,
                            blocked_cache=blocked_cache,
                            git_cache=git_cache,
                        )
                    out.append(row)
                return out

            return {"items": rows(pending_copies, True),
                    "kept": rows(kept_copies, False)}

    @app.post("/api/copies/apply")
    def copies_apply(work_ids: list[str] = Body(embed=True), optional: bool = Body(default=False, embed=True),
                     x_refs: str | None = Header(default=None)) -> dict:
        """Do what the recommendation says for these papers: trash the copies
        it marks "trash" (and "trash?" when `optional`), then give the kept
        copy its tidy name. Recomputed here, never taken from the page."""
        guard(x_refs)
        unique_ids = list(dict.fromkeys(work_ids))
        all_works = works.load_all(cfg) if len(unique_ids) > 20 else None
        trashed, renamed, refused = [], [], []
        with ingest.exclusive(cfg), db() as conn:
            supersedes = dict(conn.execute("SELECT hash, supersedes FROM files").fetchall())
            all_reads = records.load_all_reads_readonly(cfg) if len(unique_ids) > 1 else None
            blocked_cache: dict[str, str | None] = {}
            git_cache: dict[Path, bool] = {}
            for work_id in unique_ids:
                work = all_works.get(work_id) if all_works is not None else works.load_one(cfg, work_id)
                if work is None:
                    continue
                result = keeping.apply(
                    cfg, conn, work, library.paths_of(conn, work_id), optional=optional,
                    supersedes=supersedes, all_reads=all_reads,
                    blocked_cache=blocked_cache, git_cache=git_cache,
                )
                trashed += result["trashed"]
                renamed += [result["renamed"]] if result["renamed"] else []
                refused += [{"path": p, "why": why} for p, why in result["refused"]]
            if trashed or renamed:
                scanner.scan(cfg, conn)
        if trashed or renamed:
            library_changed()
        return {"trashed": trashed, "renamed": renamed, "refused": refused}

    @app.post("/api/copies/keep")
    def keep(file_hash: str = Body(embed=True, alias="hash"),
             x_refs: str | None = Header(default=None)) -> dict:
        """These copies are on purpose: take them out of the Review queue."""
        guard(x_refs)
        organize.keep_copies(cfg, file_hash)
        return {"ok": True}

    @app.post("/api/copies/unkeep")
    def unkeep(file_hash: str = Body(embed=True, alias="hash"),
               x_refs: str | None = Header(default=None)) -> dict:
        """Undo "keep all": the copies come back to the Review queue."""
        guard(x_refs)
        organize.unkeep_copies(cfg, file_hash)
        return {"ok": True}

    @app.post("/api/trash")
    def trash(path: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Move one copy to the macOS Trash (never the last copy)."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:
            try:
                organize.trash(cfg, conn, path)
            except organize.Refused as error:
                raise refused(error)
            scanner.scan(cfg, conn)
        return {"ok": True}

    # --- PDFs in Downloads, outside the library (downloads.py) ---------------------------

    warming = threading.Lock()

    def warm_downloads() -> None:
        """Look at new PDFs in Downloads in the background (one pass at a time),
        so the sidebar count and the view are ready without making either wait."""
        if not warming.acquire(blocking=False):
            return

        def run() -> None:
            try:
                downloads.warm(cfg)
            finally:
                warming.release()
        threading.Thread(target=run, daemon=True).start()

    @app.get("/api/downloads")
    def downloads_list() -> dict:
        """The PDFs directly in the Downloads folder, newest first, each with
        whether it looks like a paper and whether refs has it already."""
        with db() as conn:
            found = downloads.listing(cfg, conn)
        return found | {"setting": str(cfg.downloads_folder or ""), "library": cfg.library,
                        "program": access.program(),                 # what macOS must allow
                        "where": settings._home(found["folder"]) if found["folder"] else ""}

    @app.post("/api/downloads/take")
    def downloads_take(names: list[str] = Body(embed=True), mode: str = Body(default="move", embed=True),
                       queue: bool = Body(default=False, embed=True),
                       collections: list[str] = Body(default=[], embed=True),
                       x_refs: str | None = Header(default=None)) -> dict:
        """Move (or copy) PDFs from Downloads into the library folder, then
        read them, as one job. PDFs refs has already are left in Downloads
        and reported in `known`. Names only: nothing outside Downloads, and
        nothing in its subfolders, can be named."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:              # the watcher must not read them half-moved
            try:
                result = downloads.take(cfg, conn, names, mode)
            except organize.Refused as error:     # downloads.Refused is one too
                raise refused(error)
        taken = result["taken"]
        job = None
        if taken:
            label = taken[0][1].split("/")[-1] if len(taken) == 1 else f"{len(taken)} PDFs from Downloads"
            job = start_add([str(cfg.absolute(rel)) for _, rel in taken], label, queue,
                            collections=collections)["job"]
        # Already in refs: put those papers in the collections too.
        collect_known([path for _, path in result["known"] if "/" in path], collections)
        return {"folder": result["folder"], "job": job, "mode": mode,
                "taken": [{"name": n, "to": rel} for n, rel in taken],
                "known": [{"name": n, "path": p} for n, p in result["known"]],
                "refused": [{"name": n, "why": why} for n, why in result["refused"]]}

    @app.post("/api/downloads/trash")
    def downloads_trash(names: list[str] = Body(embed=True),
                        x_refs: str | None = Header(default=None)) -> dict:
        """Move to the Trash the named PDFs in Downloads that refs already has,
        byte for byte. Anything refs does not have is refused and stays."""
        guard(x_refs)
        try:
            with db() as conn:
                result = downloads.trash_known(cfg, conn, names)
        except organize.Refused as error:
            raise refused(error)
        return {"trashed": [{"name": n, "path": p} for n, p in result["trashed"]],
                "refused": [{"name": n, "why": why} for n, why in result["refused"]]}

    @app.post("/api/open")
    def open_file(path: str = Body(embed=True), reveal: bool = Body(default=False, embed=True),
                  x_refs: str | None = Header(default=None)) -> dict:
        """Open a PDF in the default viewer, or show it in Finder."""
        guard(x_refs)
        cur = cfg
        with db(cur) as conn:
            if conn.execute("SELECT 1 FROM paths WHERE path=?", (path,)).fetchone() is None:
                raise HTTPException(404)
        subprocess.run(["open", *(["-R"] if reveal else []), str(cur.absolute(path))],
                       capture_output=True, timeout=15)
        return {"ok": True}

    @app.post("/api/notes/open")
    def open_note(file: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Open a note of a plain folder in the Mac's editor for .md files, or
        in its text editor when there is none. (In a vault the page links to
        Obsidian instead.)"""
        guard(x_refs)
        path = notes.open_path(cfg, file)
        if path is None:
            raise HTTPException(404, "that note is not there any more")
        if subprocess.run(["open", str(path)], capture_output=True, timeout=15).returncode:
            subprocess.run(["open", "-t", str(path)], capture_output=True, timeout=15)
        return {"ok": True}

    # --- settings (settings.py) ---------------------------------------------------------

    def apply_settings(new_cfg: config.Config) -> None:
        """Use new settings from now on, without a restart. Every endpoint reads
        `cfg` when it runs, so replacing it here is enough for them. The watcher
        is told too; its next pass rescans (and reads new PDFs as auto_process
        says). Without a watcher (--no-watch) a plain scan runs, which reads
        nothing new."""
        nonlocal cfg
        with cfg_lock:
            cfg = new_cfg
        if watcher is not None:
            watcher.reconfigure(new_cfg)
        else:
            def _scan_bg() -> None:
                with ingest.exclusive(new_cfg), closing(index.connect(new_cfg)) as bg_conn:
                    scanner.scan(new_cfg, bg_conn)
                    if zotero.waiting(new_cfg):
                        zotero.run_requested(new_cfg, bg_conn)
                        scanner.scan(new_cfg, bg_conn)
            threading.Thread(target=_scan_bg, daemon=True).start()

    def use_look(new_cfg: config.Config) -> None:
        """Use new settings that only the page has a use for. Nothing else in
        the file is taken up, because the folders are not scanned again."""
        nonlocal cfg
        with cfg_lock:
            cfg = replace(cfg, **settings.page_only(new_cfg))

    @app.post("/api/preferences")
    def save_preferences(changes: dict = Body(embed=True), only_unset: bool = Body(default=False, embed=True),
                         x_refs: str | None = Header(default=None)):
        """Save how the page looks and copies (config.PAGE_ONLY), as soon as it
        is changed. `only_unset`: what the browser remembered before these were
        settings, which never replaces a choice already in config.toml."""
        guard(x_refs)
        if other := set(changes) - set(config.PAGE_ONLY):
            return JSONResponse({"error": f"{min(other)} is saved with the other settings"}, status_code=400)
        try:
            use_look(settings.save(changes, only_unset=only_unset))
        except settings.SettingError as error:
            return JSONResponse({"error": str(error), "key": error.key}, status_code=400)
        return settings.page_only(cfg)

    @app.post("/api/settings/file")
    def open_settings_file(reveal: bool = Body(default=False, embed=True),
                           x_refs: str | None = Header(default=None)) -> dict:
        """Open config.toml in the Mac's text editor, or show it in Finder."""
        guard(x_refs)
        subprocess.run(["open", "-R" if reveal else "-t", str(settings.ensure_file())],
                       capture_output=True, timeout=15)
        return {"ok": True}

    @app.get("/api/settings")
    def get_settings():
        """The settings page: config.toml as refs reads it now, field by field."""
        try:
            return settings.current()
        except SystemExit as error:                   # the file has a mistake in it
            return JSONResponse({"error": str(error)}, status_code=400)

    def unknown_model(changes: dict, cur: config.Config | None = None) -> str | None:
        """Why a newly named model cannot be used, if its service says so. A
        service that cannot be asked (no key yet, offline) is no reason not to save."""
        c = cur or cfg
        model = str(changes.get("ai_model") or "").strip()
        provider = providers.PROVIDERS.get(changes.get("ai_provider", c.ai_provider))
        if model and provider and provider.local:
            try:
                address = settings.normalize("ai_address", changes.get("ai_address", c.ai_address), c)
            except settings.SettingError:
                return None                           # saving says so
            problem = providers.problem_with(providers.of(
                dataclasses.replace(c, ai_provider=provider.id, ai_model=model, ai_address=address)), "")
            return problem if problem and ("no model called" in problem or "not on this Mac" in problem) else None
        key = keys.get_api_key(provider.id) if model and provider else None
        if not key or any(c.isspace() for c in model):
            return None
        problem = providers.problem_with(providers.Choice(provider, model), key)
        return problem if problem and "no model called" in problem else None

    @app.post("/api/settings")
    def save_settings(changes: dict = Body(embed=True), approve_reads: bool = Body(default=False, embed=True),
                      zotero_import: dict | None = Body(default=None, embed=True),
                      x_refs: str | None = Header(default=None)):
        """Check and save changed settings, then use them at once. `approve_reads`:
        the first run's "read everything", whose cost the page showed, counts as
        your OK for the batch it starts (budget.py). `zotero_import`: the Zotero
        library to bring in ({"folder", "copy_pdfs"}), on the first run only."""
        guard(x_refs)
        cur = cfg
        first_run = config.not_set_up(cur) is not None
        zotero_folder: str | None = None
        if zotero_import is not None:
            raw_folder = zotero_import.get("folder") if isinstance(zotero_import, dict) else None
            if not isinstance(raw_folder, str) or not raw_folder.strip():
                return JSONResponse({"error": "zotero_import needs a folder"}, status_code=400)
            zotero_folder = raw_folder.strip()
        if problem := unknown_model(changes, cur):
            return JSONResponse({"error": problem, "key": "ai_model"}, status_code=400)
        try:
            new_cfg = settings.save(changes)
        except settings.SettingError as error:
            return JSONResponse({"error": str(error), "key": error.key}, status_code=400)
        if zotero_folder and first_run and config.not_set_up(new_cfg) is None:
            zotero.request(new_cfg, Path(zotero_folder).expanduser(),
                           copy_pdfs=bool(zotero_import.get("copy_pdfs", True)))
        if set(changes) <= set(config.PAGE_ONLY):
            use_look(new_cfg)
        else:
            apply_settings(new_cfg)
        if approve_reads and watcher is not None:
            watcher.approve()
        return settings.current(new_cfg)

    @app.post("/api/read/approve")
    def approve_reads(x_refs: str | None = Header(default=None)) -> dict:
        """Yes to the batch of unread PDFs the page showed: read them now."""
        guard(x_refs)
        if watcher is not None:
            watcher.approve()
        return {"ok": watcher is not None}

    @app.post("/api/identify/all")
    def identify_all(x_refs: str | None = Header(default=None)) -> dict:
        """Identify every PDF that is not identified yet, in the background. The
        page showed how many, and what reading them costs."""
        guard(x_refs)
        if watcher is not None:
            watcher.identify_all()
        return {"ok": watcher is not None}

    @app.post("/api/access")
    def folder_access(what: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Help with folders macOS will not let refs read (access.py): open the
        System Settings page, show the program to allow, or look again."""
        guard(x_refs)
        if what == "settings":
            access.open_settings()
        elif what == "program":
            access.show_program()
        elif what == "retry" and watcher is not None:
            watcher.poke()
        return {"program": access.program()}

    @app.post("/api/settings/folder")
    def choose_folder(prompt: str = Body(embed=True), kind: str = Body(default="folders", embed=True),
                      x_refs: str | None = Header(default=None)) -> dict:
        """Open the macOS folder dialog (it appears on this Mac, in front)."""
        guard(x_refs)
        cur = cfg
        if kind == "bib":                          # a file, wherever it is on this Mac
            chosen = settings.choose_bib(prompt, cur.base)
        else:
            start = cur.notes_folder.parent if kind == "notes" and cur.notes_folder \
                else cur.base if kind == "folders" else Path.home()
            chosen = settings.choose_folder(prompt, start)
        if chosen is None:
            return {"path": None}
        path = settings.notes_folder_in(chosen) if kind == "notes" else chosen.resolve()
        return {"path": str(path), "short": config.short_home(path)}

    # --- first run (onboarding.py); the answers are saved through /api/settings ------------

    @app.get("/api/onboarding")
    def onboarding_state() -> dict:
        """Whether refs still needs setting up, and what the first-run page offers."""
        from .. import service
        cur = cfg
        # A base folder refs was given (REFS_BASE_FOLDER) comes first.
        places = onboarding.places()
        if cur.base != Path.home().resolve() and all(p["path"] != str(cur.base) for p in places):
            places.insert(0, {"label": cur.base.name, "path": str(cur.base)})
        return {
            "needed": config.not_set_up(cur) is not None,
            "places": places,                         # where the library folder could be
            "home": str(Path.home().resolve()),
            "library_name": config.LIBRARY_NAME,
            "program": access.program(),              # what macOS must allow (access.py)
            "notes": config.short_home(cur.notes_folder),        # set already, or ""
            "notes_in_vaults": [f"{v}/{settings.NOTES_IN_VAULT}" for v in settings.obsidian_vaults()],
            "notes_name": onboarding.NOTES_FOLDER,
            "zotero": str(zotero.find() or "") or None,    # its data folder, if it is here
            "ai": cur.ai_provider,
            "ai_services": settings.ai_services(cur),
            "subjects": subjects.listing(),
            "subject": subjects.matching(cur.fields, cur.methods),   # None: lists of your own
            "watching": watcher is not None,
            "service": "running" if service.is_loaded() else "installed" if service.PLIST.exists() else "none",
            "read_cap": cur.read_monthly_cap,
        }

    @app.get("/api/onboarding/survey")
    def onboarding_survey(root: str):
        """The folders in one, with PDF counts (only looks)."""
        if config.not_set_up(cfg) is None:
            raise HTTPException(403, f"{APP} is already set up")
        folder = Path(root).expanduser()
        if not folder.parent.is_dir():                    # (the folder itself may be new)
            return JSONResponse({"error": f"there is no folder {root}"}, status_code=400)
        return onboarding.survey(folder.resolve())

    @app.get("/api/onboarding/zotero")
    def onboarding_zotero(folder: str):
        """What a Zotero library holds (only looks)."""
        if config.not_set_up(cfg) is None:
            raise HTTPException(403, f"{APP} is already set up")
        try:
            return zotero.survey(Path(folder).expanduser())
        except zotero.Unreadable as error:
            return JSONResponse({"error": f"{error}."}, status_code=400)

    @app.post("/api/onboarding/zotero")
    def onboarding_zotero_failed(what: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """The import setup asked for failed: "retry" it, or "skip" it."""
        guard(x_refs)
        if (zotero.status(cfg) or {}).get("state") == "failed":
            zotero.retry(cfg) if what == "retry" else zotero.cancel(cfg)
            if what == "retry" and watcher is not None:
                watcher.poke()
        return {"zotero": zotero.status(cfg)}

    @app.get("/api/settings/authors")
    def found_authors() -> dict:
        """Annotation author names in the library's PDFs."""
        with db() as conn:
            return {"authors": settings.annotation_authors(cfg, conn)}

    @app.post("/api/settings/key")
    def save_key(key: str = Body(embed=True), provider: str = Body(default=providers.DEFAULT, embed=True),
                 x_refs: str | None = Header(default=None)):
        """Store an AI service's API key in the Keychain. It is never sent back."""
        guard(x_refs)
        key = key.strip()
        if provider not in providers.PROVIDERS or provider == providers.LOCAL:
            return JSONResponse({"error": f"{APP} does not know the service {provider!r}"}, status_code=400)
        spec = providers.PROVIDERS[provider]
        choice = providers.of(cfg) if provider == cfg.ai_provider else providers.Choice(spec, spec.model)
        if problem := providers.problem_with(choice, key):     # checked with the service first
            return JSONResponse({"error": problem}, status_code=400)
        keys.set_api_key(key, provider)
        if watcher is not None:
            watcher.poke()                            # what waited for a key can be read now
        return {"key": keys.api_key_status(provider)}

    @app.post("/api/settings/local")
    def local_models(address: str = Body(default="", embed=True), x_refs: str | None = Header(default=None)):
        """The models on this Mac: which server answers, and what it has."""
        guard(x_refs)
        from .. import local
        try:
            return local.offered(local.clean_address(address))
        except ValueError as error:
            return JSONResponse({"error": str(error), "key": "ai_address"}, status_code=400)

    @app.post("/api/settings/openalex-key")
    def save_openalex_key(key: str = Body(embed=True), x_refs: str | None = Header(default=None)):
        """Store the optional OpenAlex key in the Keychain; an empty one removes it."""
        guard(x_refs)
        key = key.strip()
        if key and (problem := keys.problem_with_openalex(key)):
            return JSONResponse({"error": problem}, status_code=400)
        keys.set_openalex_key(key)
        if key and watcher is not None:
            watcher.look_up_soon()                    # what waited for OpenAlex can be looked up now
        return {"openalex": settings.openalex()}

    @app.post("/api/settings/chat")
    def connect_chat_app(name: str = Body(embed=True), on: bool = Body(default=True, embed=True),
                         x_refs: str | None = Header(default=None)):
        """Connect a chat app to the library, or disconnect it (chatapps.py)."""
        guard(x_refs)
        try:
            if name == "claude" and on:
                chatapps.open_in_claude(cfg)
            elif name == "chatgpt":
                chatapps.connect_chatgpt(on)
            else:
                raise HTTPException(400, "unknown app")
        except (chatapps.Refused, OSError) as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        return {"chat": chatapps.about()}

    @app.post("/api/scan")
    def rescan(x_refs: str | None = Header(default=None)) -> dict:
        guard(x_refs)
        with db() as conn:
            report = scanner.scan(cfg, conn)
        return {"seen": report.seen, "changes": report.changes}

    @app.post("/api/add")
    def add(thing: str = Body(embed=True), queue: bool = Body(default=False, embed=True),
            doi: str | None = Body(default=None, embed=True), pdf_url: str | None = Body(default=None, embed=True),
            collections: list[str] = Body(default=[], embed=True),
            appendix_of: str | None = Body(default=None, embed=True),
            x_refs: str | None = Header(default=None)) -> dict:
        """Quick add. Runs the same code as `refs add`, as a separate process,
        because it can take a while (download, model, registry). `queue` also
        puts the paper on the reading queue; `doi` and `pdf_url` are what a
        page said about itself (the bookmarklet's window, without its key).
        `appendix_of`: a work id; the link is a PDF of that paper's appendix."""
        guard(x_refs)
        hints = {"doi": doi, "pdf_url": pdf_url,
                 "source_url": thing if thing.lower().startswith("http") else None}
        return start_add(thing, thing, queue, hints if doi or pdf_url else None, collections,
                         appendix_of=appendix_of)

    def _is_pdf_bytes(body: bytes) -> bool:
        """True if `body` is a PDF (allows leading BOM/whitespace per PDF spec §7.5.2)."""
        return body.startswith(b"%PDF") or b"%PDF-" in body[:1024]

    def _verify_bookmarklet_token(token: str | None) -> None:
        if not token or not secrets.compare_digest(token.encode(), capture.token(cfg).encode()):
            raise HTTPException(403, "this bookmarklet is out of date: drag it to the bookmarks bar "
                                     f"again from the {APP} bookmarklet page")

    # Rendezvous store for bookmarklet captures keyed by `cid` (pruned after 10 min)
    # and saved defaults (queue + collections) synced from /capture.
    captures: dict[str, dict] = {}
    captures_lock = threading.Lock()

    def _prefs_path() -> Path:
        return cfg.index_db.parent / "capture-prefs.json"

    def _load_capture_prefs() -> dict:
        try:
            data = json.loads(_prefs_path().read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {"queue": bool(data.get("queue")),
                        "collections": [str(c).strip().lstrip("#") for c in (data.get("collections") or []) if str(c).strip()]}
        except (OSError, ValueError):
            pass
        return {"queue": False, "collections": []}

    def _save_capture_prefs(queue: bool, collections: list[str]) -> dict:
        prefs = {"queue": bool(queue),
                 "collections": [str(c).strip().lstrip("#") for c in collections if str(c).strip()]}
        try:
            _prefs_path().parent.mkdir(parents=True, exist_ok=True)
            _prefs_path().write_text(json.dumps(prefs), encoding="utf-8")
        except OSError:
            pass
        return prefs

    def _prune_captures() -> None:
        cutoff = time.time() - 600
        for k in [cid for cid, v in captures.items() if v.get("at", 0) < cutoff]:
            captures.pop(k, None)
        if len(captures) > _MAX_CAPTURES:
            oldest = sorted((v.get("at", 0), cid) for cid, v in captures.items())
            for _, cid in oldest[: len(captures) - _MAX_CAPTURES]:
                captures.pop(cid, None)

    def _ingest_captured_pdf(body: bytes, url: str, meta: dict, queue: bool,
                             collections: list[str], cid: str | None = None) -> dict:
        """Save and add a PDF handed over by the bookmarklet, deduplicating on `cid` and SHA-256."""
        cur = cfg
        if cid:
            with captures_lock:
                _prune_captures()
                if cid in captures:
                    return captures[cid]["result"]
        if not _is_pdf_bytes(body):
            raise HTTPException(400, "what the page gave is not a PDF")
        hints = {"doi": meta.get("doi") or None, "pdf_url": None,
                 "source_url": url if url.lower().startswith(("http://", "https://")) else None}
        label = str(meta.get("title") or url or "paper.pdf")[:160]
        with db(cur) as conn:
            known = conn.execute(
                "SELECT p.path, f.status FROM paths p JOIN files f USING(hash) WHERE p.hash=?",
                (hashlib.sha256(body).hexdigest(),)).fetchone()
        if known is not None and known["status"] is not None:
            used = collect_known([known["path"]], collections)
            result = {"ok": True, "bytes": len(body), "title": label,
                      "message": f"Already in the library: {known['path']}"
                                 + (f"; now in {', '.join('#' + n for n in used)}" if used else "")}
        elif known is not None:
            result = start_add(str(cur.absolute(known["path"])), label, queue, hints, collections) | {
                "ok": True, "bytes": len(body), "title": label}
        else:
            folder = cur.absolute(cur.library)
            folder.mkdir(parents=True, exist_ok=True)
            path = capture.save(body, folder)
            result = start_add(str(path), label, queue, hints, collections) | {
                "ok": True, "bytes": len(body), "title": label}
        if cid:
            with captures_lock:
                _prune_captures()
                captures[cid] = {"at": time.time(), "result": result}
        return result

    def _parse_multipart(content_type: str, body: bytes) -> dict[str, bytes]:
        header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", "ignore")
        msg = BytesParser(policy=email_policy).parsebytes(header + body)
        parts: dict[str, bytes] = {}
        if msg.is_multipart():
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if name:
                    parts[name] = part.get_payload(decode=True) or b""
        return parts

    @app.post("/api/capture-prefs")
    def set_capture_prefs(queue: bool = Body(default=False, embed=True),
                          collections: list[str] = Body(default=[], embed=True),
                          x_refs: str | None = Header(default=None)) -> dict:
        """Remember the capture window's queue & collection defaults for direct bookmarklet uploads."""
        guard(x_refs)
        return _save_capture_prefs(queue, collections)

    @app.options("/api/capture-upload")
    def capture_upload_preflight(request: Request) -> Response:
        return Response(status_code=204, headers=_cors_headers(request))

    @app.post("/api/capture-upload")
    async def capture_upload_direct(request: Request, cid: str = "", url: str = "",
                                    doi: str = "", title: str = "",
                                    x_refs_token: str | None = Header(default=None)) -> JSONResponse:
        """Direct token-authenticated raw PDF upload from the bookmarklet.

        Bypasses Cross-Origin-Opener-Policy (COOP) and popup blockers, and streams
        raw PDF bytes with zero base64 overhead. Authenticated by the Mac's secret key.
        """
        headers = _cors_headers(request)
        try:
            await run_in_threadpool(_verify_bookmarklet_token, x_refs_token)
            body = await _read_body_limited(request, MAX_PDF_UPLOAD)

            def _finish() -> dict:
                prefs = _load_capture_prefs()
                meta = {"doi": doi or None, "title": title or None}
                return _ingest_captured_pdf(body, url, meta, prefs["queue"], prefs["collections"], cid=cid or None)

            result = await run_in_threadpool(_finish)
            return JSONResponse(result, headers=headers)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)

    @app.post("/api/capture-raw")
    async def capture_raw(request: Request, cid: str = "", url: str = "", doi: str = "",
                          title: str = "", queue: bool = False, to: str = "",
                          x_refs: str | None = Header(default=None),
                          x_refs_token: str | None = Header(default=None)) -> dict:
        """Same-origin raw binary PDF upload from /capture (zero base64 overhead)."""
        guard(x_refs)
        await run_in_threadpool(_verify_bookmarklet_token, x_refs_token)
        body = await _read_body_limited(request, MAX_PDF_UPLOAD)
        cols = [n.strip().lstrip("#") for n in to.split(",") if n.strip()]
        meta = {"doi": doi or None, "title": title or None}
        return await run_in_threadpool(_ingest_captured_pdf, body, url, meta, queue, cols, cid or None)

    @app.post("/capture-form")
    async def capture_form(request: Request) -> RedirectResponse:
        """Multipart <form> fallback when a site has BOTH strict COOP and strict connect-src CSP."""
        content_type = request.headers.get("content-type", "")
        if "multipart/form-data" not in content_type.lower():
            raise HTTPException(400, "expected multipart/form-data")
        body = await _read_body_limited(request, MAX_PDF_UPLOAD)

        def _finish_form() -> str:
            parts = _parse_multipart(content_type, body)
            token = parts.get("token", b"").decode("utf-8", "ignore").strip()
            _verify_bookmarklet_token(token)
            raw_cid = parts.get("cid", b"").decode("utf-8", "ignore").strip()
            if raw_cid:
                if not _CID_RE.fullmatch(raw_cid):
                    raise HTTPException(400, "invalid cid")
                cid = raw_cid
            else:
                cid = secrets.token_hex(6)
            url = parts.get("url", b"").decode("utf-8", "ignore").strip()
            doi = parts.get("doi", b"").decode("utf-8", "ignore").strip()
            title = parts.get("title", b"").decode("utf-8", "ignore").strip()
            pdf_bytes = parts.get("pdf", b"")
            prefs = _load_capture_prefs()
            _ingest_captured_pdf(pdf_bytes, url, {"doi": doi or None, "title": title or None},
                                 prefs["queue"], prefs["collections"], cid=cid)
            return cid

        cid = await run_in_threadpool(_finish_form)
        return RedirectResponse(f"/capture?cid={quote(cid, safe='')}", status_code=303)

    @app.options("/api/capture-status/{cid}")
    def capture_status_preflight(cid: str, request: Request) -> Response:
        return Response(status_code=204, headers=_cors_headers(request))

    @app.get("/api/capture-status/{cid}")
    def capture_status(cid: str, request: Request, token: str = "",
                       x_refs_token: str | None = Header(default=None)) -> JSONResponse:
        """Rendezvous status for /capture?cid=... (same-origin) or bookmarklet toast (token)."""
        origin = request.headers.get("origin")
        headers = _cors_headers(request) if origin else {}
        if origin and not _refs_origin(origin, _request_port(request)):
            try:
                _verify_bookmarklet_token(x_refs_token or token)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)
        with captures_lock:
            _prune_captures()
            entry = captures.get(cid)
        if entry is None:
            return JSONResponse({"found": False}, headers=headers)
        res = dict(entry["result"])
        job_info = _get_job(job_id) if (job_id := res.get("job")) else None
        return JSONResponse({"found": True, **res, "job_info": job_info}, headers=headers)

    @app.post("/api/capture")
    def capture_add(token: str = Body(embed=True), url: str = Body(embed=True),
                    meta: dict = Body(default={}, embed=True), pdf: str | None = Body(default=None, embed=True),
                    queue: bool = Body(default=False, embed=True),
                    collections: list[str] = Body(default=[], embed=True),
                    cid: str | None = Body(default=None, embed=True),
                    x_refs: str | None = Header(default=None)) -> dict:
        """What the bookmarklet read in your browser: the page address, its
        citation tags (`meta`: doi, title, pdf_url) and, when the browser could
        fetch it signed in as you, the PDF itself (`pdf`, base64).

        Starts at once, without Enter, but only with the bookmarklet's key:
        any website can open the refs window, none can know the key."""
        guard(x_refs)
        _verify_bookmarklet_token(token)
        clean_url = url.strip()
        if clean_url and not clean_url.lower().startswith(("http://", "https://")):
            raise HTTPException(400, "url must start with http:// or https://")
        hints = {"doi": meta.get("doi") or None, "pdf_url": meta.get("pdf_url") or None,
                 "source_url": clean_url or None}
        label = str(meta.get("title") or clean_url)[:160]
        if not pdf:
            if not clean_url:
                raise HTTPException(400, "url is required when no PDF is provided")
            # No PDF from the browser (paywalled, or another site serves it):
            # refs tries the page's PDF link, then an open copy, else saves
            # the paper without a file. It never re-fetches the page.
            if not (hints["doi"] or hints["pdf_url"] or capture.parse(clean_url).ids):
                hints = {"source_url": hints["source_url"]}       # nothing read: let refs read the page
            return start_add(clean_url, label, queue, hints, collections)
        try:
            body = base64.b64decode(pdf, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "the PDF did not arrive intact")
        return _ingest_captured_pdf(body, clean_url, meta, queue, collections, cid=cid)

    @app.get("/api/inbox")
    def inbox_list() -> dict:
        """Papers coauthors added to shared folders, each with its project (inbox.py)."""
        with db() as conn:
            return inbox.listing(cfg, conn)

    @app.post("/api/inbox/take")
    def inbox_take(paths: list[str] = Body(embed=True), extra: list[str] = Body(default=[], embed=True),
                   x_refs: str | None = Header(default=None)) -> dict:
        """Copy coauthors' PDFs into the library, under their canonical names
        (journaled; undo with u). A known paper goes straight into its project
        and the `extra` ones; a PDF never read is read as a new one, then filed."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:              # the watcher must not read them half-copied
            result = inbox.take(cfg, conn, paths)
            if result["taken"]:
                scanner.scan(cfg, conn)
        jobs_started, unread = [], {}
        with db() as conn:
            for _, new_rel, work_id, name in result["taken"]:
                names = list(dict.fromkeys([name, *extra]))
                if work_id:
                    shared.collect(cfg, conn, [work_id], names)
                else:                                # read it first; `refs add --to` files it
                    unread.setdefault(tuple(names), []).append(str(cfg.absolute(new_rel)))
        for names, new in unread.items():
            label = Path(new[0]).name if len(new) == 1 else f"{len(new)} PDFs from coauthors"
            jobs_started.append(start_add(new, label, collections=list(names))["job"])
        if result["taken"]:
            library_changed()
        return {"taken": [{"from": a, "to": b, "work_id": w, "collection": n} for a, b, w, n in result["taken"]],
                "refused": [{"path": p, "why": why} for p, why in result["refused"]],
                "jobs": jobs_started}

    @app.post("/api/folder-import")
    def folder_import(folder: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """The PDFs in any folder on this Mac, and which look like papers
        (folderimport.py). While `unseen` is not 0, ask again for the rest."""
        guard(x_refs)
        try:
            with db() as conn:
                found = folderimport.listing(cfg, conn, folder)
        except organize.Refused as error:
            raise refused(error)
        return found | {"where": config.short_home(found["folder"]), "library": cfg.library}

    @app.post("/api/folder-import/take")
    def folder_import_take(folder: str = Body(embed=True), paths: list[str] = Body(embed=True),
                           queue: bool = Body(default=False, embed=True),
                           collections: list[str] = Body(default=[], embed=True),
                           x_refs: str | None = Header(default=None)) -> dict:
        """Copy the ticked PDFs into the library folder and read them, as one job.
        The folder they are in is not changed."""
        guard(x_refs)
        with ingest.exclusive(cfg), db() as conn:              # the watcher must not read them half-copied
            try:
                result = folderimport.take(cfg, conn, folder, paths)
            except organize.Refused as error:
                raise refused(error)
        taken, job = result["taken"], None
        if taken:
            label = Path(taken[0]).name if len(taken) == 1 else f"{len(taken)} PDFs from {Path(folder).name}"
            job = start_add([str(cfg.absolute(rel)) for rel in taken], label, queue, collections=collections)["job"]
        collect_known([rel for _, rel in result["known"] if rel], collections)
        return {"taken": taken, "known": len(result["known"]), "job": job,
                "refused": [{"name": Path(path).name, "why": why} for path, why in result["refused"]]}

    @app.post("/api/identify")
    def identify(path: str = Body(embed=True), x_refs: str | None = Header(default=None)) -> dict:
        """Run the pipeline on a PDF that is indexed but was never identified."""
        guard(x_refs)
        with db() as conn:
            if conn.execute("SELECT 1 FROM paths WHERE path=?", (path,)).fetchone() is None:
                raise HTTPException(404)
        return start_add(str(cfg.absolute(path)), Path(path).name)

    # --- saying by hand what something is: a PDF nothing identified, a title typed in "add" ----

    def shown_match(record: resolve.Record, known: tuple[dict, dict, dict]) -> dict:
        """A registry's record, as the page lists it. `known`: the library's papers by
        DOI and title (batch.py), to say which ones are in it already."""
        fields = record.to_dict()
        fields["venue"] = venues.clean(record.venue)
        return {"title": record.title, "year": record.year, "doi": record.doi,
                "authors": [" ".join(p for p in (a.get("given"), a.get("family")) if p) for a in record.authors],
                "where": venues.label({**fields, "kind": pipeline._reading_from(record, "paper").kind}),
                "registry": record.source, "record": fields,
                "work_id": batch._match_existing(fields, *known)}

    @app.post("/api/find")
    def find(words: str = Body(default="", embed=True), path: str | None = Body(default=None, embed=True),
             x_refs: str | None = Header(default=None)) -> dict:
        """The registries' records that `words` may mean (an identifier, a title, an
        ISBN), to pick from. For a PDF (`path`) and no words yet: what its printed
        DOIs lead to, then what a search for its title finds. Nothing is saved."""
        guard(x_refs)
        words = words.strip()
        ids = capture.parse(words).ids if words else {}
        trouble: list[str] = []
        found: list[resolve.Record] = []

        def look_up(ids: dict[str, str]) -> None:
            try:
                record, _ = resolve.by_ids(ids)
            except resolve.Unavailable as error:
                trouble.append(str(error))
            else:
                found.extend([record] if record is not None and record.title else [])

        if path and not words:
            with db() as conn:
                if conn.execute("SELECT 1 FROM paths WHERE path=?", (path,)).fetchone() is None:
                    raise HTTPException(404)
            if cfg.is_confidential(path):         # nothing of it is sent anywhere unless you type it
                return {"matches": [], "words": "", "trouble": [], "confidential": True}
            info = extract.read_pdf(cfg.absolute(path))
            for key, value in pipeline._identifiers(info, naming.parse_filename(Path(path).name).ids)[:6]:
                look_up({key: value})
            words = extract.title_guess(cfg.absolute(path))
        if ids:
            look_up(ids)
        elif words:
            try:
                records_found, partly = resolve.candidates(words)
                found += records_found
                trouble += partly
            except resolve.Unavailable as error:
                trouble.append(str(error))
        known = batch._existing_lookup(works.load_all_readonly(cfg))
        once = {r.doi or f"{r.title}|{r.year}": r for r in reversed(found)}
        ordered = [r for r in found if once.get(r.doi or f"{r.title}|{r.year}") is r]
        return {"matches": [shown_match(r, known) for r in ordered[:8]], "words": words,
                "trouble": list(dict.fromkeys(trouble)), "confidential": False}

    @app.get("/api/unidentified")
    def why_unidentified(path: str | None = None) -> dict:
        """Why a PDF is not identified, or, with no `path`, why the most of them are not."""
        with db() as conn:
            if path is not None:
                row = conn.execute("SELECT hash FROM paths WHERE path=?", (path,)).fetchone()
                return {"why": ingest.why_not(conn, row["hash"]) if row else None}
            waiting = [row[0] for row in conn.execute(
                "SELECT why FROM put_off JOIN files USING(hash) WHERE status IS NULL AND hash IN (SELECT hash FROM paths)")]
        most = max(set(waiting), key=waiting.count) if waiting else None
        return {"put_off": len(waiting), "why": most}

    @app.post("/api/identify/as")
    def identify_as(path: str = Body(embed=True), record: dict = Body(embed=True),
                    x_refs: str | None = Header(default=None)) -> dict:
        """File a PDF under the record you picked, or under what you typed about it."""
        guard(x_refs)
        fields = {k: record.get(k) or None for k in ("venue", "type", "doi", "volume", "issue", "pages", "publisher", "abstract")}
        title = str(record.get("title") or "").strip()
        authors = [{"given": str(a.get("given") or "").strip(), "family": str(a["family"]).strip()}
                   for a in record.get("authors") or [] if isinstance(a, dict) and str(a.get("family") or "").strip()]
        if not title:
            raise HTTPException(400, "a paper needs a title")
        try:
            year = int(record["year"]) if record.get("year") else None
        except (TypeError, ValueError):
            raise HTTPException(400, f"{record['year']!r} is not a year") from None
        source = record.get("source") if record.get("source") in works.REGISTRIES else "you"
        with db() as conn:
            row = conn.execute("SELECT hash FROM paths WHERE path=?", (path,)).fetchone()
        if row is None:
            raise HTTPException(404, "that PDF is not in the library any more")
        job_id = _new_job(Path(path).name)
        cur = cfg

        def run() -> None:
            try:
                with ingest.exclusive(cur), db(cur) as conn:
                    item = ingest.identify_as(cur, conn, path, row["hash"],
                                              {**fields, "title": title, "authors": authors, "year": year, "source": source})
                _update_job(job_id, state="done", message=ingest.headline(item),
                            work=added_work(f"\n  @{item.work['citekey']}") if item.work else None)
                library_changed()
            except Exception as error:                  # noqa: BLE001 (said on the page)
                _update_job(job_id, state="failed", message=f"it could not be filed ({type(error).__name__}: {error})")
        threading.Thread(target=run, daemon=True).start()
        return {"job": job_id}

    @app.post("/api/reread")
    def reread_pdfs(work_ids: list[str] = Body(default=[], embed=True),
                    paths: list[str] = Body(default=[], embed=True),
                    clear_overrides: bool = Body(default=False, embed=True),
                    x_refs: str | None = Header(default=None)) -> dict:
        """Re-read one or many PDFs through the model and fresh registry lookups to
        repopulate their metadata. Preserves citekeys, collections, reading log and notes."""
        guard(x_refs)
        cur = cfg
        targets: list[tuple[str | None, str, str]] = []
        seen_hashes: set[str] = set()
        skipped_no_pdf = 0
        lib_prefix = library.folder(cur) + "/"
        with db(cur) as conn:
            for wid in dict.fromkeys(work_ids):
                rows = conn.execute(
                    "SELECT p.path, f.hash FROM paths p JOIN files f ON f.hash = p.hash "
                    "WHERE f.work_id = ? AND f.appendix IS NULL ORDER BY p.path", (wid,),
                ).fetchall()
                if not rows:
                    skipped_no_pdf += 1
                    continue
                chosen = next((r for r in rows if r["path"].startswith(lib_prefix)), rows[0])
                if chosen["hash"] not in seen_hashes:
                    seen_hashes.add(chosen["hash"])
                    targets.append((wid, chosen["path"], chosen["hash"]))
            for rel in dict.fromkeys(paths):
                row = conn.execute(
                    "SELECT p.path, f.hash, f.work_id FROM paths p JOIN files f ON f.hash = p.hash "
                    "WHERE p.path = ?", (rel,),
                ).fetchone()
                if row is not None and row["hash"] not in seen_hashes:
                    seen_hashes.add(row["hash"])
                    targets.append((row["work_id"], row["path"], row["hash"]))
        if not targets:
            raise HTTPException(400, "none of the selected papers has a PDF on disk to re-read")

        label = Path(targets[0][1]).name if len(targets) == 1 else f"{len(targets)} PDFs"
        job_id = _new_job(f"re-reading {label}")

        def run() -> None:
            try:
                def step(n: int, total: int, name: str) -> None:
                    _update_job(job_id, message=f"{n} of {total}: {name}" if total > 1 else f"reading {name}")
                with ingest.exclusive(cur), db(cur) as conn:
                    res = ingest.reread(cur, conn, targets, clear_overrides=clear_overrides, progress=step)
                if res["done"]:
                    library_changed()
                if len(targets) == 1 and res["done"]:
                    rel, status, issues = res["results"][0]
                    msg = f"re-read {Path(rel).name}: {status}" + (f" ({issues[0]})" if issues else "")
                    if skipped_no_pdf:
                        msg += f" ({skipped_no_pdf} had no PDF)"
                    _update_job(job_id, state="done", message=msg)
                elif res["done"]:
                    n_fail = len(res["failed"])
                    msg = f"re-read {res['done']} of {len(targets)} PDFs" + (
                        f" ({skipped_no_pdf} had no PDF)" if skipped_no_pdf else ""
                    ) + (
                        f"; {n_fail} failed ({res['failed'][0][1]})" if n_fail else ""
                    )
                    _update_job(job_id, state="done", message=msg)
                else:
                    why = res["failed"][0][1] if res["failed"] else "failed"
                    _update_job(job_id, state="failed", message=why)
            except Exception as error:  # noqa: BLE001
                _update_job(job_id, state="failed", message=f"{type(error).__name__}: {error}")

        threading.Thread(target=run, daemon=True).start()
        return {"job": job_id, "count": len(targets), "skipped_no_pdf": skipped_no_pdf}

    def _write_exclusive(folder: Path, safe: str, body: bytes) -> Path:
        """Atomically save `body` under a free filename in `folder` without TOCTOU races."""
        folder.mkdir(parents=True, exist_ok=True)
        stem = Path(safe).stem
        tmp = folder / f".{stem}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
        try:
            tmp.write_bytes(body)
            target = folder / safe
            number = 2
            while True:
                try:
                    os.link(tmp, target)
                    return target
                except FileExistsError:
                    target = folder / f"{stem}-{number}.pdf"
                    number += 1
                except OSError:
                    # Filesystem does not support hard links: fall back to O_CREAT | O_EXCL.
                    while True:
                        try:
                            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                            try:
                                with os.fdopen(fd, "wb") as handle:
                                    fd = -1
                                    handle.write(body)
                            finally:
                                if fd >= 0:
                                    os.close(fd)
                            return target
                        except FileExistsError:
                            target = folder / f"{stem}-{number}.pdf"
                            number += 1
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/upload")
    async def upload(request: Request, name: str = "upload.pdf", to: str = "", appendix_of: str = "",
                     queue: bool = False, x_refs: str | None = Header(default=None)) -> dict:
        """A PDF dropped on the page: save it into the library folder, then add it like any
        other. `to`: collections to put it in, comma-separated (the one the
        page shows, when you drop it there). `queue`: put it on the reading
        queue too. `appendix_of`: a work id, when it is dropped on that
        paper's appendices."""
        guard(x_refs)
        body = await _read_body_limited(request, MAX_PDF_UPLOAD)

        def _finish_upload() -> dict:
            cur = cfg
            if appendix_of and works.load_one(cur, appendix_of) is None:
                raise HTTPException(404, f"that paper is no longer in {APP}")
            names = [n for n in to.split(",") if n.strip()]
            if not _is_pdf_bytes(body):
                raise HTTPException(400, "that file is not a PDF")
            # The same PDF may already be in the library: do not store a second copy.
            with db(cur) as conn:
                known = conn.execute(
                    "SELECT p.path, f.status FROM paths p JOIN files f USING(hash) WHERE p.hash=?",
                    (hashlib.sha256(body).hexdigest(),)).fetchone()
            if known is not None and appendix_of:        # refs has the file: only say what it is
                return start_add(str(cur.absolute(known["path"])), Path(known["path"]).name, appendix_of=appendix_of)
            if known is not None and known["status"] is None:
                # On disk, but never identified (an earlier attempt was interrupted).
                return start_add(str(cur.absolute(known["path"])), Path(known["path"]).name, queue, collections=names)
            if known is not None:
                used = collect_known([known["path"]], names)
                if queue:
                    queue_known(known["path"])
                return {"ok": True, "message": f"Already in the library: {known['path']}"
                                              + (f"; now in {', '.join('#' + n for n in used)}" if used else "")}
            # Keep the dropped file's name, minus anything unsafe, leading dots, or excessive length.
            raw = re.sub(r"[^\w .()+,&'-]", "_", Path(name).name).strip().lstrip(".")
            stem = (Path(raw).stem if raw.lower().endswith(".pdf") else raw).strip().lstrip(".")[:180]
            safe = f"{stem or 'upload'}.pdf"
            target = _write_exclusive(cur.absolute(cur.library), safe, body)
            return start_add(str(target), target.name, queue, collections=names, appendix_of=appendix_of or None)

        return await run_in_threadpool(_finish_upload)

    # --- published updates (updates.py) & batch import (batch.py) ----------------------

    @app.get("/api/updates")
    def updates_list() -> dict:
        """Working papers that have a verified published version waiting for review."""
        return updates.load(cfg)

    @app.post("/api/updates/check")
    def updates_check(x_refs: str | None = Header(default=None)) -> dict:
        """Re-check every working paper against Crossref and OpenAlex in the background."""
        guard(x_refs)
        cur = cfg
        job_id = _new_job("checking for published versions", "starting …")

        def run() -> None:
            try:
                def step(done: int, total: int, label: str) -> None:
                    _update_job(job_id, message=f"{done} of {total}: {label}")
                result = updates.check_all(cur, refresh=True, progress=step)
                n = len(result["items"])
                msg = (f"checked {result['checked']} working papers: "
                       f"{n} published {'update' if n == 1 else 'updates'} found")
                if result["errors"]:
                    msg += f"; {result['errors']} could not be checked: {result['trouble']}"
                _update_job(job_id, state="done", message=msg)
            except Exception as error:  # noqa: BLE001
                _update_job(job_id, state="failed", message=f"{type(error).__name__}: {error}")

        threading.Thread(target=run, daemon=True).start()
        return {"job": job_id}

    @app.post("/api/updates/apply")
    def updates_apply(work_id: str = Body(embed=True), proposed: dict | None = Body(default=None, embed=True),
                      x_refs: str | None = Header(default=None)) -> dict:
        """Upgrade a working paper's metadata to its published record."""
        guard(x_refs)
        cur = cfg
        try:
            updated = updates.apply(cur, work_id, proposed)
        except ValueError as error:
            raise HTTPException(404, str(error))
        with db(cur) as conn:
            updated = index.refresh_work(cur, conn, updated)
        library_changed()
        return {"work": updated}

    @app.post("/api/updates/ignore")
    def updates_ignore(work_id: str = Body(embed=True), key: str = Body(embed=True),
                       x_refs: str | None = Header(default=None)) -> dict:
        """Dismiss a published-version proposal for a work."""
        guard(x_refs)
        try:
            updates.ignore(cfg, work_id, key)
        except ValueError as error:
            raise HTTPException(404, str(error))
        return {"ok": True}

    @app.post("/api/import/preview")
    def import_preview(text: str = Body(embed=True), use_llm: bool = Body(default=False, embed=True),
                       resolve_online: bool = Body(default=True, embed=True),
                       x_refs: str | None = Header(default=None)) -> dict:
        """Parse a .bib or RIS file, DOI/URL list, or syllabus and reconcile against the library (read-only)."""
        guard(x_refs)
        cur = cfg
        entries = batch.parse_input(text, use_llm=cur if use_llm else None)
        if not entries:
            return {"items": [], "counts": {"existing": 0, "new_oa": 0, "new_stub": 0, "unresolved": 0},
                    "trouble": [], "unasked": 0}
        with db(cur) as conn:
            seen = batch.preview(cur, conn, entries, resolve_online=resolve_online)
            seen["pdfs"] = bibfiles.locate(cur, conn, seen["items"])
            return seen

    @app.post("/api/import/locate")
    def import_locate(items: list[dict] = Body(embed=True), folder: str | None = Body(default=None, embed=True),
                      x_refs: str | None = Header(default=None)) -> dict:
        """Where the PDFs that previewed items name are, looking in `folder` too (read-only)."""
        guard(x_refs)
        cur = cfg
        try:
            with db(cur) as conn:
                return bibfiles.locate(cur, conn, items, folder)
        except organize.Refused as error:
            raise refused(error)

    @app.post("/api/import/commit")
    def import_commit(items: list[dict] = Body(embed=True),
                      collection_name: str | None = Body(default=None, embed=True),
                      queue: bool = Body(default=False, embed=True),
                      download_oa: bool = Body(default=True, embed=True),
                      x_refs: str | None = Header(default=None)) -> dict:
        """Commit previewed import items: tag existing papers and create stubs. A
        background job then copies the PDFs in each item's `found` (bibfiles.py)
        and, if asked, downloads open-access ones."""
        guard(x_refs)
        cur = cfg
        try:
            with db(cur) as conn:
                result = batch.commit(cur, conn, items, collection_name=collection_name, queue=queue)
        except collection.Invalid as error:
            raise HTTPException(400, str(error))
        library_changed()

        job_id = None
        targets = result["download_targets"] if download_oa else []
        mine = result["pdf_targets"]
        if targets or mine:
            job_id = _new_job(f"{len(mine) + len(targets)} PDFs")

            def bring_mine() -> str:
                def progress(done: int, total: int) -> None:
                    _update_job(job_id, message=f"{done + 1} of {total} from this Mac")
                try:
                    with ingest.exclusive(cur), db(cur) as conn:
                        brought = bibfiles.bring(cur, conn, mine, progress)
                except Exception as error:  # noqa: BLE001 (the papers are in; say what failed)
                    return f"your PDFs could not be copied ({type(error).__name__}: {error})"
                library_changed()
                said = [f"copied {brought['copied']} of your PDFs into the library"] if brought["copied"] else []
                if brought["linked"]:
                    said.append(f"{brought['linked']} {'was' if brought['linked'] == 1 else 'were'} in your folders already")
                if left := brought["refused"]:
                    said.append(f"{len(left)} left out ({Path(left[0][0]).name}: {left[0][1]})")
                return "; ".join(said) or "no PDFs to copy"

            def run_downloads() -> None:
                said = [bring_mine()] if mine else []
                got = 0
                folder = cur.absolute(cur.library)
                folder.mkdir(parents=True, exist_ok=True)
                for n, target in enumerate(targets, 1):
                    _update_job(job_id, message=f"{n} of {len(targets)}: {target['citekey']}")
                    try:
                        saved = capture.download_first(target["pdf_urls"], folder)
                        if saved is None:
                            continue
                        opts = []
                        if target.get("doi"):
                            opts += [*_cli_flag("--doi", str(target["doi"])), "--no-page"]
                        for col in target.get("collections") or []:
                            opts += _cli_flag("--to", str(col))
                        done = subprocess.run([sys.executable, "-m", "refs.cli", "add", *opts, "--", str(saved)],
                                              capture_output=True, text=True, timeout=300)
                        if done.returncode == 0:
                            got += 1
                    except Exception:  # noqa: BLE001 (leave the stub cleanly behind)
                        continue
                if targets:
                    said.append(f"downloaded {got} of {len(targets)} open-access PDFs (the rest stay as stubs)")
                _update_job(job_id, state="done", message="; ".join(said))

            threading.Thread(target=run_downloads, daemon=True).start()

        return {"tagged": result["tagged"], "created": result["created"],
                "stubs": result["stubs"], "oa_queued": len(targets), "copying": len(mine), "job": job_id}

    return app
