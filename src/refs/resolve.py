"""Ask the registries: given an identifier, return the paper's metadata.

This is where bibliographic *facts* come from. Crossref holds DOIs for journal
articles and NBER working papers; arXiv has its own service. Responses are
cached on this machine, so each identifier is fetched once.

Two ways in:
  by_ids()      an identifier printed on the PDF (exact)
  best_match()  a title/author/year read off the PDF, searched and then CHECKED:
                a search result is only accepted if its title and authors agree
                with what is printed. The check is plain arithmetic, not a model.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import quote

import httpx
from rapidfuzz import fuzz

from . import keys, venues

CACHE_DIR = Path.home() / "Library" / "Caches" / "refs" / "http"
_cache_dir_ready = False
# A generic client name. Registries answer faster when given a contact email,
# but none is sent unless you add one yourself (a later config option).
USER_AGENT = "refs/0.1 (personal reference manager)"
MAX_ATTEMPTS = 6
# Minimum seconds between two requests to the same host. Crossref allows
# anonymous clients one request per second and says so in its response
# headers; the pause for each host is updated from those headers as we go.
_pause: dict[str, float] = {"api.crossref.org": 1.05}
_DEFAULT_PAUSE = 0.15
_next_allowed: dict[str, float] = {}
# Per-host rate-limit locks: held only to reserve the next slot, never across
# network I/O or retry sleeps, so Crossref, OpenAlex, and arXiv run concurrently.
_host_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
_host_locks_guard = threading.Lock()
_http_client_lock = threading.Lock()
_http_client: httpx.Client | None = None


def _client() -> httpx.Client:
    """Shared pooled httpx.Client for registry requests (reuses TCP+TLS)."""
    global _http_client
    if _http_client is not None:
        return _http_client
    with _http_client_lock:
        if _http_client is None:
            _http_client = httpx.Client(timeout=30, follow_redirects=True)
        return _http_client


def _close_http_client() -> None:
    global _http_client
    with _http_client_lock:
        if _http_client is not None:
            try:
                _http_client.close()
            except Exception:
                pass
            _http_client = None


atexit.register(_close_http_client)


def _host_lock(host: str) -> threading.Lock:
    with _host_locks_guard:
        return _host_locks[host]


OPENALEX = "api.openalex.org"
_NAMES = {"api.crossref.org": "Crossref", OPENALEX: "OpenAlex", "export.arxiv.org": "arXiv"}


class Unavailable(Exception):
    """A registry could not answer: its message says which one and why.

    `why`: "limit" (its usage quota is used up), "offline" (it cannot be
    reached) or "error" (it answered with an error, or with something else)."""

    def __init__(self, host: str, why: str = "limit", detail: str = "") -> None:
        self.host, self.why, self.detail = host, why, detail
        name = _NAMES.get(host, host)
        super().__init__({
            "limit": f"{name}'s usage limit is reached",
            "offline": f"could not reach {name}; check the internet connection",
        }.get(why, f"{name} is having trouble" + (f" ({detail})" if detail else "")))


# When a registry says "come back in N seconds" with a large N, that is a used-up
# quota, not a burst limit. Remember it on disk, so every later command skips
# that registry at once instead of waiting on it.
_BLOCK_FILE = CACHE_DIR.parent / "registry-blocks.json"
_QUOTA_THRESHOLD = 120          # a retry-after longer than this many seconds = quota
_block_lock = threading.Lock()
_block_cache: tuple[tuple[int, int, int] | None, dict[str, float]] = (None, {})


def _read_blocks() -> dict[str, float]:
    global _block_cache
    try:
        st = _BLOCK_FILE.stat()
        sig: tuple[int, int, int] | None = (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        with _block_lock:
            _block_cache = (None, {})
        return {}
    with _block_lock:
        if _block_cache[0] == sig:
            return dict(_block_cache[1])
    try:
        data = json.loads(_BLOCK_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    with _block_lock:
        _block_cache = (sig, data)
    return dict(data)


def blocked_for(host: str) -> float:
    """Seconds until `host` may be used again (0 if it is usable now)."""
    until = _read_blocks().get(host, 0)
    return max(0.0, until - time.time())


def unblock(host: str) -> None:
    """Forget a used-up quota (a new key has its own)."""
    if blocked_for(host):
        _block(host, 0)


def _quota_wait(response: httpx.Response) -> int | None:
    """Seconds until a used-up quota is renewed, or None if this answer is
    only "slow down". Crossref says it with a long Retry-After; OpenAlex, whose
    free allowance is a daily one, with the x-ratelimit headers."""
    if response.status_code != 429:
        return None
    asked = response.headers.get("retry-after", "")
    if asked.isdigit() and int(asked) > _QUOTA_THRESHOLD:
        return int(asked)
    reset = response.headers.get("x-ratelimit-reset", "")
    try:                                       # less than one search costs (0.001)
        spent = float(response.headers.get("x-ratelimit-remaining", "")) < 0.001
    except ValueError:
        spent = False
    if spent or b"not_enough_credits" in response.content:
        return min(int(reset), 86400) if reset.isdigit() and int(reset) > 0 else 3600
    return None


def _block(host: str, seconds: float) -> None:
    global _block_cache
    with _block_lock:
        try:
            blocks = json.loads(_BLOCK_FILE.read_text(encoding="utf-8"))
            if not isinstance(blocks, dict):
                blocks = {}
        except (OSError, ValueError):
            blocks = {}
        blocks[host] = time.time() + seconds
        _BLOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _BLOCK_FILE.with_name(f".{_BLOCK_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(blocks), encoding="utf-8")
            tmp.replace(_BLOCK_FILE)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        try:
            st = _BLOCK_FILE.stat()
            _block_cache = ((st.st_ino, st.st_size, st.st_mtime_ns), blocks)
        except OSError:
            _block_cache = (None, blocks)


# A registry that timed out or kept failing is left alone for a minute, so a
# long import does not wait on it for every paper: host -> (until, the error).
_REST = 60
_resting: dict[str, tuple[float, Unavailable]] = {}


def _rest(error: Unavailable) -> Unavailable:
    _resting[error.host] = (time.monotonic() + _REST, error)
    return error


_email_cache: tuple[tuple[str, int, int, int] | None, str] = (None, "")


def _contact_email() -> str:
    """Read the optional contact email, invalidating automatically if config.toml changes."""
    global _email_cache
    from .config import config_path, contact_email

    cfg_file = config_path()
    try:
        st = cfg_file.stat()
        sig: tuple[str, int, int, int] | None = (str(cfg_file), st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        sig = (str(cfg_file), 0, 0, 0)
    if _email_cache[0] == sig:
        return _email_cache[1]
    val = contact_email()
    _email_cache = (sig, val)
    return val


@dataclass
class Record:
    """Metadata for one work, as a registry states it."""

    title: str
    authors: list[dict] = field(default_factory=list)   # [{"given": ..., "family": ...}]
    year: int | None = None
    venue: str | None = None        # journal or series
    type: str | None = None         # journal-article, report, book-chapter, ...
    doi: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    publisher: str | None = None
    abstract: str | None = None
    source: str = ""                # "crossref" or "arxiv": where the facts came from
    online_date_only: bool = False  # registry has no print date; year may be "online first"
    authors_source: str = ""        # set when the authors came from a second registry
    title_source: str = ""          # "pdf" when the registry title was unusable (see check)

    @property
    def surnames(self) -> list[str]:
        return [a.get("family", "") for a in self.authors if a.get("family")]

    def to_dict(self) -> dict:
        return asdict(self)


# --- HTTP with an on-disk cache -------------------------------------------------

def _write_cache(cached: Path, data: bytes) -> None:
    global _cache_dir_ready
    if not _cache_dir_ready:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_dir_ready = True
    tmp = cached.with_name(f".{cached.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(cached)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _validate_body(host: str, body: bytes, expect: str | None) -> bool:
    """Validate response payload before caching. Returns False when the response
    is valid to inspect by the caller but should not be permanently cached
    (e.g., an arXiv error Atom feed). Raises Unavailable on corrupt/unsafe bodies."""
    if expect == "json":
        try:
            parsed = json.loads(body)
        except ValueError as err:
            raise Unavailable(host, "error", "unreadable JSON response") from err
        if not isinstance(parsed, dict):
            raise Unavailable(host, "error", "unexpected JSON response")
        return True
    if expect == "xml":
        lower = body.lower()
        if b"<!doctype" in lower or b"<!entity" in lower:
            raise Unavailable(host, "error", "unsafe XML response")
        try:
            root = ET.fromstring(body)
        except ET.ParseError as err:
            raise Unavailable(host, "error", "unreadable XML response") from err
        entry = root.find("a:entry", _ATOM)
        if entry is not None:
            title_text = _WS_RE.sub(" ", entry.findtext("a:title", "", _ATOM)).strip()
            entry_id = (entry.findtext("a:id", "", _ATOM) or "").strip()
            if title_text.lower() == "error" or "/api/errors" in entry_id:
                return False
        return True
    return True


def _expected_format(host: str) -> str | None:
    if host == "export.arxiv.org":
        return "xml"
    if host in {"api.crossref.org", OPENALEX}:
        return "json"
    return None


def _get(url: str, params: dict | None = None, *, refresh: bool = False,
         store: bool = True) -> httpx.Response | None:
    """GET a URL, returning None on 404. Successful bodies are cached forever
    unless `refresh=True` (used by updates.py to re-check working papers).
    `store=False` leaves the answer out of the cache."""
    key = hashlib.sha1((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
    cached = CACHE_DIR / key
    host = httpx.URL(url).host
    expect = _expected_format(host)
    if not refresh:
        try:
            body = cached.read_bytes()
        except FileNotFoundError:
            body = None
        if body is not None:
            if body == b"404":
                return None
            try:
                _validate_body(host, body, expect)
            except Unavailable:
                body = None                  # ignore poisoned/corrupt cached entry and re-fetch
            else:
                return httpx.Response(200, content=body)

    if blocked_for(host):
        raise Unavailable(host)
    if host in _resting and _resting[host][0] > time.monotonic():
        raise _resting[host][1]
    email = _contact_email()
    headers = {"User-Agent": f"{USER_AGENT[:-1]}; mailto:{email})" if email else USER_AGENT}
    if host == OPENALEX and (openalex_key := keys.get_openalex_key()):
        # In a header, so it is in no address, cache name or error message.
        headers["Authorization"] = f"Bearer {openalex_key}"
    hlock = _host_lock(host)
    http = _client()
    for attempt in range(MAX_ATTEMPTS):
        # Reserve the next allowed slot for this host under the per-host lock,
        # then sleep and perform network I/O outside the lock.
        with hlock:
            now = time.monotonic()
            slot = max(now, _next_allowed.get(host, 0.0))
            _next_allowed[host] = slot + _pause.get(host, _DEFAULT_PAUSE)
        wait = slot - now
        if wait > 0:
            time.sleep(wait)
        if blocked_for(host):
            raise Unavailable(host)
        try:
            response = http.get(url, params=params, headers=headers)
        except httpx.TransportError as error:
            # Retry transient transport errors (e.g. stale keep-alive reset) once or twice.
            if not isinstance(error, httpx.ConnectError) and attempt < min(2, MAX_ATTEMPTS - 1):
                time.sleep(min(0.5 * (attempt + 1), 2.0))
                continue
            offline = Unavailable(host, "offline")
            # (No connection at all says so at once: nothing to save by resting.)
            raise (_rest(offline) if isinstance(error, httpx.TimeoutException) else offline) from error
        # "x-rate-limit-limit: 1" with "x-rate-limit-interval: 1s" means one
        # request per second: space requests accordingly, plus a margin.
        limit = response.headers.get("x-rate-limit-limit", "")
        interval = response.headers.get("x-rate-limit-interval", "").rstrip("s")
        if limit.isdigit() and interval.replace(".", "", 1).isdigit() and int(limit) > 0:
            with hlock:
                _pause[host] = float(interval) / int(limit) * 1.05
        # Rate limit or temporary outage: wait (as long as the server asks,
        # otherwise 2, 4, 8, ... seconds) and try again.
        asked = response.headers.get("retry-after", "")
        if (wait := _quota_wait(response)) is not None:
            _block(host, wait)                     # quota used up: do not wait for it
            raise Unavailable(host)
        if response.status_code in {429, 500, 502, 503, 504} and attempt < MAX_ATTEMPTS - 1:
            time.sleep(min(float(asked) if asked.isdigit() else 2 ** (attempt + 1), 60))
            continue
        break
    if response.status_code == 404:
        if store:
            _write_cache(cached, b"404")     # remember misses too
        return None
    if not response.is_success:          # other errors are not cached
        error = Unavailable(host, "error", f"error {response.status_code}")
        raise _rest(error) if response.status_code == 429 or response.status_code >= 500 else error
    if "html" in response.headers.get("content-type", ""):
        # The sign-in page of a hotel or campus network, not the registry.
        raise Unavailable(host, "error", "a web page answered in its place")
    cacheable = _validate_body(host, response.content, expect)
    if store and cacheable:
        _write_cache(cached, response.content)
    return response


# --- Crossref ---------------------------------------------------------------------

_TAGS_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TRAIL_FOOTNOTE_RE = re.compile(r"\s*[*†‡]+$")
_CHAPTER_PREFIX_RE = re.compile(r"^Chapter\s+\d+[.:]?\s+", re.IGNORECASE)
# Publishers put "RETRACTED:" in front of a retracted paper's title. It is not part
# of the title (or of a citekey or file name made from it): notices.py says it instead.
_RETRACTED_PREFIX_RE = re.compile(r"^\W*(?:(?i:retracted(?: article| by the authors?)?)|WITHDRAWN|REMOVED)\W*:\s*")
_OPENALEX_PUNCT_RE = re.compile(r"[^\w\s]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_SUBTITLE_RE = re.compile(r"[:?]")


def _strip_tags(text: str) -> str:
    """Crossref titles and abstracts can contain markup such as <i> or <jats:p>."""
    if "<" in text:
        text = _TAGS_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def _clean_title(title: str) -> str:
    """Remove publisher debris: a footnote star at the end, "Chapter 16" or
    "RETRACTED:" at the start."""
    title = _RETRACTED_PREFIX_RE.sub("", title)
    title = _TRAIL_FOOTNOTE_RE.sub("", title)
    return _CHAPTER_PREFIX_RE.sub("", title).strip()


def _from_crossref(msg: dict) -> Record:
    # Several date fields exist; the earliest publication date is the citable year.
    year = None
    for key in ("published-print", "published", "issued", "published-online"):
        parts = (msg.get(key) or {}).get("date-parts") or [[None]]
        if parts[0] and parts[0][0]:
            year = int(parts[0][0])
            break
    title = _clean_title(_strip_tags(" ".join(msg.get("title") or [])))
    if msg.get("subtitle"):
        title += ": " + _strip_tags(" ".join(msg["subtitle"]))
    return Record(
        online_date_only=not (msg.get("published-print") or {}).get("date-parts"),
        title=title,
        authors=[
            {"given": a.get("given", ""), "family": a.get("family") or a.get("name", "")}
            for a in msg.get("author") or []
        ],
        year=year,
        venue=_strip_tags(" ".join(msg.get("container-title") or [])) or None,
        type=msg.get("type"),
        doi=(msg.get("DOI") or "").lower() or None,
        volume=msg.get("volume"),
        issue=msg.get("issue"),
        pages=msg.get("page"),
        publisher=msg.get("publisher"),
        abstract=_strip_tags(msg["abstract"]) if msg.get("abstract") else None,
        source="crossref",
    )


_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(\S+)$", re.I)


def _parse_json(response: httpx.Response, host: str) -> dict:
    try:
        data = response.json()
    except ValueError as err:
        raise Unavailable(host, "error", "unreadable JSON response") from err
    if not isinstance(data, dict):
        raise Unavailable(host, "error", "unexpected JSON response")
    return data


def _crossref_message(response: httpx.Response) -> dict:
    data = _parse_json(response, "api.crossref.org")
    msg = data.get("message")
    if not isinstance(msg, dict):
        raise Unavailable("api.crossref.org", "error", "unexpected JSON response")
    return msg


def _openalex_authors(doi: str, *, refresh: bool = False) -> list[dict]:
    """Author list for a DOI from OpenAlex, as a fallback.

    OpenAlex gives full display names ("Henrik Jacobsen Kleven"); the last word
    is taken as the surname, which is right for most but not all names.
    """
    try:
        response = _get(f"https://api.openalex.org/works/doi:{quote(doi, safe='')}", refresh=refresh)
        if response is None:
            return []
        data = _parse_json(response, OPENALEX)
    except Unavailable:
        return []
    authors = []
    for item in data.get("authorships") or []:
        if not isinstance(item, dict):
            continue
        name = ((item.get("author") or {}).get("display_name") or "").strip()
        if name:
            given, _, family = name.rpartition(" ")
            authors.append({"given": given, "family": family})
    return authors


def by_doi(doi: str, *, refresh: bool = False) -> Record | None:
    """Look a DOI up in Crossref. None if Crossref does not know it."""
    if m := _ARXIV_DOI_RE.match(doi.strip()):
        return by_arxiv(m.group(1), refresh=refresh)
    response = _get(f"https://api.crossref.org/works/{quote(doi, safe='')}", refresh=refresh)
    if response is None:
        return None
    record = _from_crossref(_crossref_message(response))
    # Crossref has no author list for some publishers (Econometrica is one).
    if not record.authors:
        record.authors = _openalex_authors(doi, refresh=refresh)
        if record.authors:
            record.authors_source = "openalex"
    return record


def by_pmid(pmid: str, *, refresh: bool = False) -> Record | None:
    """Look a PubMed number up: OpenAlex knows its DOI, and Crossref the rest."""
    response = _get(f"https://api.openalex.org/works/pmid:{quote(pmid, safe='')}", refresh=refresh)
    if response is None:
        return None
    record = _from_openalex(_parse_json(response, OPENALEX))
    return (by_doi(record.doi, refresh=refresh) if record.doi else None) or record


def by_isbn(isbn: str) -> list[Record]:
    """The books and chapters Crossref has under an ISBN, books first."""
    response = _get("https://api.crossref.org/works", {"filter": f"isbn:{isbn}", "rows": 20})
    if response is None:
        return []
    items = [i for i in _crossref_message(response).get("items") or [] if isinstance(i, dict) and i.get("title")]
    found = [_from_crossref(i) for i in items]
    return sorted(found, key=lambda r: r.type not in BOOK_TYPES)


def updates_to(dois: list[str]) -> dict[str, list[dict]]:
    """The notices (retractions, corrections, ...) Crossref has on each of these
    DOIs, in one request: DOI -> its `updated-by` list, empty for most papers.
    DOIs Crossref does not know are missing. Never answered from the cache."""
    if not dois:
        return {}
    # A comma separates filters, so a DOI that holds one is asked for by itself.
    awkward = [d for d in dois if "," in d]
    plain = [d for d in dois if "," not in d]
    found: dict[str, list[dict]] = {}
    for doi in awkward:
        response = _get(f"https://api.crossref.org/works/{quote(doi, safe='')}", refresh=True, store=False)
        if response is not None:
            found[doi] = _crossref_message(response).get("updated-by") or []
    if plain:
        try:
            response = _get("https://api.crossref.org/works",
                            {"filter": ",".join(f"doi:{d}" for d in plain),
                             "select": "DOI,updated-by", "rows": len(plain)}, refresh=True, store=False)
        except Unavailable as error:
            if error.detail != "error 400":
                raise
            # One DOI it cannot read spoils the request: find it by halves.
            if len(plain) == 1:
                return found
            half = len(plain) // 2
            return {**found, **updates_to(plain[:half]), **updates_to(plain[half:])}
        for item in _crossref_message(response).get("items") or [] if response is not None else []:
            found[(item.get("DOI") or "").lower()] = item.get("updated-by") or []
    return found


# --- arXiv ------------------------------------------------------------------------

_ATOM = {"a": "http://www.w3.org/2005/Atom"}


def by_arxiv(arxiv_id: str, *, refresh: bool = False) -> Record | None:
    response = _get("https://export.arxiv.org/api/query", {"id_list": arxiv_id}, refresh=refresh)
    if response is None:
        return None
    raw_text = response.text
    lower = raw_text.lower()
    if "<!doctype" in lower or "<!entity" in lower:
        raise Unavailable("export.arxiv.org", "error", "unsafe XML response")
    try:
        entry = ET.fromstring(raw_text).find("a:entry", _ATOM)
    except ET.ParseError as err:
        raise Unavailable("export.arxiv.org", "error", "unreadable XML response") from err
    if entry is None or entry.find("a:title", _ATOM) is None:
        return None
    title_text = _WS_RE.sub(" ", entry.findtext("a:title", "", _ATOM)).strip()
    entry_id = (entry.findtext("a:id", "", _ATOM) or "").strip()
    if not title_text or title_text.lower() == "error" or "/api/errors" in entry_id:
        return None
    authors = []
    for author in entry.findall("a:author", _ATOM):
        name = (author.findtext("a:name", "", _ATOM) or "").strip()
        given, _, family = name.rpartition(" ")
        authors.append({"given": given, "family": family})
    published = entry.findtext("a:published", "", _ATOM)
    return Record(
        title=title_text,
        authors=authors,
        year=int(published[:4]) if published[:4].isdigit() else None,
        venue="arXiv",
        type="preprint",
        doi=f"10.48550/arxiv.{arxiv_id}",
        abstract=_WS_RE.sub(" ", entry.findtext("a:summary", "", _ATOM)).strip() or None,
        source="arxiv",
    )


# --- One entry point ----------------------------------------------------------------

def by_ids(ids: dict[str, str], *, refresh: bool = False) -> tuple[Record | None, str | None]:
    """Try each identifier in order of reliability. Returns (record, which id worked).

    Raises Unavailable if none worked and some registry could not be asked."""
    trouble: Unavailable | None = None
    for kind, look_up in (
        ("doi", lambda doi: by_doi(doi, refresh=refresh)),
        # NBER registers every working paper under this DOI pattern.
        ("nber", lambda nber: by_doi(f"10.3386/w{nber}", refresh=refresh)),
        ("arxiv", lambda arxiv: by_arxiv(arxiv, refresh=refresh)),
        # Older JSTOR-hosted articles are registered as 10.2307/<stable id>.
        ("jstor", lambda jstor: by_doi(f"10.2307/{jstor}", refresh=refresh)),
        ("pmid", lambda pmid: by_pmid(pmid, refresh=refresh)),
    ):
        if value := ids.get(kind):
            try:
                if record := look_up(value):
                    return record, kind
            except Unavailable as error:
                trouble = trouble or error
    if trouble is not None:
        raise trouble
    return None, None


_last_trouble: dict[str, Unavailable] = {}       # host -> why best_match last skipped it


# --- Searching by title ---------------------------------------------------------------

_CROSSREF_SKIP_TYPES = {"component", "peer-review", "journal-issue", "journal", "dataset", "grant"}
_REPLY_RE = re.compile(r"^(comment|reply|erratum|corrigendum|correction|a comment|rejoinder)\b", re.I)
# Kinds of record that are a finished publication (preferred over a working paper).
PUBLISHED_TYPES = {"journal-article", "book", "book-chapter", "monograph", "edited-book",
                   "reference-book", "proceedings-article"}


BOOK_TYPES = {"book", "monograph", "edited-book", "reference-book"}


_PREPRINT_DOI_PREFIXES = venues.PREPRINT_DOI_PREFIXES
_PREPRINT_VENUE_RE = venues.PREPRINT_VENUE_RE


def is_published(record: Record) -> bool:
    """True for a finished publication, False for a working paper or preprint.

    Crossref lists SSRN postings as "journal-article" in the "SSRN Electronic
    Journal", so the type alone cannot be trusted.
    """
    if (record.doi or "").startswith(_PREPRINT_DOI_PREFIXES):
        return False
    if record.venue and _PREPRINT_VENUE_RE.search(record.venue):
        return False
    return record.type in PUBLISHED_TYPES


_ISBN_RE = re.compile(r"(?:isbn(?:-1[03])?:?\s*)?([\d][\d -]{8,15}[\dxX])", re.I)


def isbn_in(text: str) -> str | None:
    """The ISBN `text` is, digits only, or None. Its last digit checks the others."""
    m = _ISBN_RE.fullmatch(text.strip())
    digits = re.sub(r"[ -]", "", m[1]).upper() if m else ""
    if len(digits) == 13 and digits.isdigit() and digits.startswith(("978", "979")):
        ok = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits)) % 10 == 0
    elif len(digits) == 10 and digits[:9].isdigit():
        ok = sum((10 if d == "X" else int(d)) * (10 - i) for i, d in enumerate(digits)) % 11 == 0
    else:
        return None
    return digits if ok else None


def _from_openalex(work: dict) -> Record:
    source = ((work.get("primary_location") or {}).get("source") or {})
    kind = work.get("type")
    # Use Crossref's vocabulary throughout.
    if kind in {"article", "review", "letter"} and source.get("type") == "journal":
        kind = "journal-article"
    elif kind == "article" and source.get("type") == "conference":
        kind = "proceedings-article"
    authors = []
    for item in work.get("authorships") or []:
        name = ((item.get("author") or {}).get("display_name") or "").strip()
        if name:
            given, _, family = name.rpartition(" ")
            authors.append({"given": given, "family": family})
    biblio = work.get("biblio") or {}
    pages = "-".join(p for p in [biblio.get("first_page"), biblio.get("last_page")] if p) or None
    return Record(
        title=_RETRACTED_PREFIX_RE.sub("", _strip_tags(work.get("title") or work.get("display_name") or "")),
        authors=authors, year=work.get("publication_year"),
        venue=source.get("display_name"), type=kind,
        doi=(work.get("doi") or "").lower().removeprefix("https://doi.org/") or None,
        volume=biblio.get("volume"), issue=biblio.get("issue"), pages=pages,
        source="openalex",
    )


def search_crossref(title: str, surnames: list[str], year: int | None,
                    venue: str | None = None, *, refresh: bool = False) -> list[Record]:
    # The venue helps Crossref rank the original article above later reprints.
    query = " ".join([title, *surnames[:3], str(year or ""), venue or ""]).strip()
    response = _get("https://api.crossref.org/works", {"query.bibliographic": query, "rows": 12},
                    refresh=refresh)
    if response is None:
        return []
    items = _crossref_message(response).get("items") or []
    return [_from_crossref(i) for i in items
            if isinstance(i, dict) and i.get("type") not in _CROSSREF_SKIP_TYPES and i.get("title")]


def search_openalex(title: str, *, refresh: bool = False) -> list[Record]:
    # OpenAlex treats commas and some punctuation as query syntax; send plain words.
    plain = _OPENALEX_PUNCT_RE.sub(" ", title)
    response = _get("https://api.openalex.org/works", {"search": plain, "per-page": 8},
                    refresh=refresh)
    if response is None:
        return []
    return [_from_openalex(w) for w in _parse_json(response, OPENALEX).get("results") or []
            if isinstance(w, dict) and w.get("title")]


# --- Checking a candidate against what is printed -------------------------------------

def _plain(text: str) -> str:
    """Lowercase letters and digits only, accents removed: for comparing titles."""
    if not text.isascii():
        text = unicodedata.normalize("NFKD", text)
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _NON_ALNUM_RE.sub(" ", text.lower()).strip()


def title_similarity(a: str, b: str, *, _plain_a: str | None = None, _plain_b: str | None = None) -> float:
    """0 to 100. Also compares main titles alone, since subtitles are often dropped."""
    pa = _plain(a) if _plain_a is None else _plain_a
    pb = _plain(b) if _plain_b is None else _plain_b
    full = fuzz.ratio(pa, pb)
    if ":" in a or "?" in a or ":" in b or "?" in b:
        main_a = _plain(_SUBTITLE_RE.split(a, maxsplit=1)[0])
        main_b = _plain(_SUBTITLE_RE.split(b, maxsplit=1)[0])
        if min(len(main_a), len(main_b)) >= 20:        # short main titles are not distinctive
            full = max(full, fuzz.ratio(main_a, main_b) - 3)   # small penalty for ignoring subtitle
    return full


def surname_overlap(printed: list[str], registry: list[str]) -> float:
    """Share of printed surnames found in the registry record (fuzzy, accent-blind)."""
    printed_plain = [p for s in printed if (p := _plain(s))]
    registry_plain = [r for s in registry if (r := _plain(s))]
    if not printed_plain or not registry_plain:
        return 0.0
    hits = sum(
        1 for p in printed_plain
        # partial_ratio lets "Scott Morton" match "Morton", and tolerates OCR slips.
        if any(fuzz.ratio(p, r) >= 85 or (min(len(p), len(r)) >= 4 and fuzz.partial_ratio(p, r) >= 92)
               for r in registry_plain)
    )
    return hits / len(printed_plain)


@dataclass
class Match:
    """A registry record judged against the printed title, authors and year."""

    record: Record
    title_similarity: float
    author_overlap: float
    year_gap: int | None
    accepted: bool


def check(record: Record, title: str, surnames: list[str], year: int | None, *,
          refresh: bool = False) -> Match:
    printed, registered = _plain(title), _plain(record.title)
    sim = title_similarity(title, record.title, _plain_a=printed, _plain_b=registered)
    # Some registry titles have the first footnote glued on ("A model of investor
    # sentiment1We are grateful to..."). If the registry title begins with the
    # printed title and then runs on, it is the same paper: keep the printed title.
    if len(printed) >= 15 and registered.startswith(printed) and len(registered) > 1.3 * len(printed):
        record.title, record.title_source, sim = title, "pdf", 97.0
    # A "Reply" or "Comment" shares its title with the paper it answers.
    is_reply_mismatch = bool(_REPLY_RE.match(record.title) and not _REPLY_RE.match(title))
    # Only borrow missing Crossref authors from OpenAlex when the title actually matches,
    # avoiding live OpenAlex requests for unrelated search candidates.
    if not record.authors and record.doi and not is_reply_mismatch and sim >= 90:
        record.authors = _openalex_authors(record.doi, refresh=refresh)
        record.authors_source = "openalex" if record.authors else ""
    overlap = surname_overlap(surnames, record.surnames)
    gap = abs(record.year - year) if (record.year and year) else None
    accepted = (not is_reply_mismatch) and (
        # Normal case: title agrees and at least half the printed authors are there.
        (sim >= 90 and overlap >= 0.5)
        # No authors legible on the PDF: demand a near-exact title and the same year.
        or (not surnames and sim >= 96 and gap is not None and gap <= 1)
    )
    return Match(record, sim, overlap, gap, accepted)


def best_match(title: str, surnames: list[str], year: int | None, *,
               venue: str | None = None, is_working_paper: bool = False,
               kind: str | None = None,
               refresh: bool = False) -> tuple[Match | None, list[str]]:
    """Search the registries and return the best candidate that passes the check,
    plus the names of any registry that had to be skipped (quota used up, out
    of reach, or answering with errors): one registry's trouble never costs
    what the other found.

    Passing the check (title and authors agree) establishes that a candidate is
    the same *work*. This function then picks the right *version* of it:

      * the PDF is a published article  -> a published record from the same year
        (give or take one). A match seven years later is a reprint in a book.
      * the PDF is a working paper      -> the published version if one exists
        (it must not predate the draft), otherwise the working-paper record.

    `kind`: what the work is known to be. A "book" is never matched to an article
    or a chapter: those with its title are reviews of it, and extracts.

    OpenAlex is asked as well whenever Crossref offers no ideal candidate.
    """
    def ideal(m: Match) -> bool:
        if not is_published(m.record):
            return False
        if m.year_gap is None:
            return True
        if is_working_paper:
            if m.record.year is None or year is None:
                return True
            return m.record.year >= year - 1
        return m.year_gap <= 1

    def rank(m: Match) -> tuple:
        return (not ideal(m), not is_published(m.record) if is_working_paper else is_published(m.record),
                -m.title_similarity, m.year_gap if m.year_gap is not None else 99)

    accepted: list[Match] = []
    skipped: list[str] = []
    for name, candidates in (("crossref", lambda: search_crossref(title, surnames, year, venue, refresh=refresh)),
                             ("openalex", lambda: search_openalex(title, refresh=refresh))):
        try:
            found = candidates()
        except Unavailable as error:
            _last_trouble[error.host] = error
            skipped.append(name)
            continue
        if kind == "book":
            found = [r for r in found if r.type in BOOK_TYPES]
        accepted += [m for m in (check(r, title, surnames, year) for r in found) if m.accepted]
        if any(ideal(m) for m in accepted):
            break
    if not accepted:
        return None, skipped
    best = sorted(accepted, key=rank)[0]
    # A published record far from the printed year, for a PDF that is itself a
    # published article, is a different edition or a reprint: do not use it.
    if is_published(best.record) and not ideal(best):
        return None, skipped
    return best, skipped


def candidates(words: str, limit: int = 8) -> tuple[list[Record], list[str]]:
    """What `words` (a title, perhaps with authors or a year, or an ISBN) may mean,
    likeliest first, for you to pick from: nothing here is decided. Also why a
    registry could not be asked, if one could not. Raises Unavailable when none could."""
    if isbn := isbn_in(words):
        return by_isbn(isbn)[:limit], []
    found: list[Record] = []
    trouble: list[Unavailable] = []
    for search in (lambda: search_crossref(words, [], None), lambda: search_openalex(words)):
        try:
            found += search()
        except Unavailable as error:
            trouble.append(error)
    if len(trouble) == 2:
        raise trouble[0]
    typed = _plain(words)

    def likeness(r: Record) -> float:
        title = _plain(r.title)
        around = " ".join([title, *map(_plain, r.surnames), str(r.year or "")])
        # The title itself first; then titles that hold what was typed, beside other words.
        return max(fuzz.ratio(typed, title), title_similarity(words, r.title), 0.95 * fuzz.token_set_ratio(typed, around))

    kept: dict[str, tuple[float, Record]] = {}
    for record in found:
        score = likeness(record)
        # One paper can be in both registries, and have one record for each version.
        same = record.doi or f"{_plain(record.title)}|{record.year}|{record.venue}"
        if score >= 60 and same not in kept:
            kept[same] = (score, record)
    ranked = sorted(kept.values(), key=lambda pair: -pair[0])
    return [record for _, record in ranked[:limit]], [str(e) for e in trouble]


def trouble_with(skipped: list[str]) -> Unavailable:
    """Why the registries `best_match` skipped could not be asked."""
    hosts = [h for h, name in _NAMES.items() if name.lower() in skipped]
    errors = [_last_trouble.get(h) or Unavailable(h, "error") for h in hosts]
    if not errors:
        return Unavailable(skipped[0] if skipped else "registry", "error")
    return next((e for e in errors if e.why != "limit"), errors[0])


def find_published(title: str, surnames: list[str], year: int | None, *,
                   doi: str | None = None, refresh: bool = True) -> tuple[Match | None, str | None]:
    """Look specifically for a finished published version of a working paper.

    Tries OpenAlex's record for the working-paper DOI first (OpenAlex often links
    an NBER/arXiv DOI directly to its published journal article), then searches
    Crossref and OpenAlex by title and authors with `refresh=True`. Raises
    Unavailable when it found none and a registry could not be asked.
    """
    if doi:
        try:
            response = _get(f"https://api.openalex.org/works/doi:{quote(doi, safe='')}", refresh=refresh)
            data = _parse_json(response, OPENALEX) if response is not None else None
        except Unavailable:
            data = None
        if data is not None:
            rec = _from_openalex(data)
            if is_published(rec):
                m = check(rec, title, surnames, year)
                if m.accepted and (not year or not rec.year or rec.year >= year - 1):
                    return m, "openalex-doi"
    match, skipped = best_match(title, surnames, year, is_working_paper=True, refresh=refresh)
    if match is not None and is_published(match.record):
        return match, match.record.source or "search"
    if skipped:                                # not "there is none": nobody could say
        raise trouble_with(skipped)
    return None, None
