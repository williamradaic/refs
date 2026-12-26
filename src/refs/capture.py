"""Quick add: turn a link or identifier into a PDF in the library folder.

    refs add https://www.nber.org/papers/w32515
    refs add 2301.01234
    refs add 10.1257/aer.20220276
    refs add ~/Downloads/some-paper.pdf

The command line can fetch only PDFs it may download itself (open access, or
what this Mac's network address gives it). The "+ refs" bookmarklet does
better: it reads the page and fetches the PDF in your browser, signed in as
you, and hands both over (the /capture page). When no PDF can be had, the
paper is still saved as a work without a file, and the PDF attaches itself
when you later drop it into the library folder.
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
import html as _html
import ipaddress
import os
import re
import secrets
import socket
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterator
from urllib.parse import quote, urljoin, urlsplit

from . import extract, storage

if TYPE_CHECKING:
    import httpx

USER_AGENT = "refs/0.1 (personal reference manager)"
HEADERS = {"User-Agent": USER_AGENT}
_ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", re.I)
_ARXIV_DOI_RE = re.compile(r"\b10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?\b", re.I)
_ARXIV_BARE_RE = re.compile(r"(?:arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
_NBER_BARE_RE = re.compile(r"w(\d{4,5})", re.I)
_PUBMED_RE = re.compile(r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|ncbi\.nlm\.nih\.gov/pubmed/)(\d{4,9})\b", re.I)
_PMID_BARE_RE = re.compile(r"(?:pmid:?\s*)(\d{4,9})", re.I)
_PDF_URL_RE = re.compile(r"\.pdf($|[?#])", re.I)
_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.I)
_META_ATTR_RE = re.compile(r'([\w:.-]+)\s*=\s*(["\'])(.*?)\2', re.S)

_MAX_REDIRECTS = 5
_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024

_http_lock = threading.Lock()
_http_client: "httpx.Client | None" = None


def _client() -> "httpx.Client":
    global _http_client
    if _http_client is not None:
        return _http_client
    with _http_lock:
        if _http_client is None:
            import httpx
            _http_client = httpx.Client(headers=HEADERS, follow_redirects=False)
        return _http_client


def _close_client() -> None:
    global _http_client
    with _http_lock:
        if _http_client is not None:
            try:
                _http_client.close()
            except Exception:
                pass
            _http_client = None


atexit.register(_close_client)


def _is_public_ip(raw: str) -> bool:
    try:
        ip = ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ) and ip.is_global


def _is_safe_url(url: str) -> bool:
    """Allow only public http/https URLs; reject loopback, private, link-local,
    multicast, reserved, or unresolvable destinations."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = parsed.hostname
    if not host:
        return False
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        pass
    else:
        return _is_public_ip(host)

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    return all(_is_public_ip(info[4][0]) for info in infos)


class _UnsafeUrl(Exception):
    pass


@contextmanager
def _stream_safe(url: str, *, timeout: float) -> Iterator["httpx.Response"]:
    """Stream GET `url` while validating the initial URL and every redirect hop."""
    current = url
    client = _client()
    for _ in range(_MAX_REDIRECTS + 1):
        if not _is_safe_url(current):
            raise _UnsafeUrl(current)
        with client.stream("GET", current, timeout=timeout, follow_redirects=False) as response:
            if response.is_redirect and (location := response.headers.get("location")):
                current = urljoin(current, location)
                continue
            yield response
            return
    raise _UnsafeUrl("too many redirects")


@dataclass
class Target:
    """What a quick-add input refers to."""

    ids: dict[str, str] = field(default_factory=dict)
    pdf_url: str | None = None          # the first place to try; see `pdf_urls`
    page_url: str | None = None
    pdf_urls: list[str] = field(default_factory=list)   # every candidate, best first

    def offer(self, url: str | None) -> None:
        """Add a place a PDF may be downloaded from (each once, in order)."""
        if url and url not in self.pdf_urls:
            self.pdf_urls.append(url)
            self.pdf_url = self.pdf_urls[0]


# NBER's own address forms: the paper page, its PDF link, and the DOI NBER
# registers every working paper under (10.3386/w32515).
NBER_RE = re.compile(r"nber\.org/(?:papers|system/files/working_papers)/w(\d{3,5})"
                     r"|\b10\.3386/w(\d{3,5})\b", re.I)


def parse(thing: str) -> Target:
    """Recognise a DOI, arXiv id, NBER, PubMed or JSTOR number, or URL in what the user typed."""
    thing = thing.strip()
    target = Target()
    is_url = thing.lower().startswith(("http://", "https://"))

    if m := _ARXIV_URL_RE.search(thing) or _ARXIV_DOI_RE.search(thing) or _ARXIV_BARE_RE.fullmatch(thing):
        target.ids["arxiv"] = m.group(1)
    elif m := NBER_RE.search(thing) or _NBER_BARE_RE.fullmatch(thing):
        target.ids["nber"] = next(g for g in m.groups() if g)
    elif m := extract.DOI_RE.search(thing):
        target.ids["doi"] = extract.clean_doi(m.group(1))
    elif m := _PUBMED_RE.search(thing) or _PMID_BARE_RE.fullmatch(thing):
        target.ids["pmid"] = m.group(1)
    elif m := extract.JSTOR_RE.search(thing):
        target.ids["jstor"] = m.group(1)

    if is_url:
        if _PDF_URL_RE.search(thing):
            target.offer(thing)
        else:
            target.page_url = thing
    return target


def hinted(target: Target, *, doi: str | None = None, pdf_url: str | None = None) -> Target:
    """Add what the browser read off the page (the bookmarklet): the page's
    own DOI beats one guessed from its address, and its PDF link comes first."""
    if doi and (m := extract.DOI_RE.search(doi)):
        found = extract.clean_doi(m.group(1))
        if nber := NBER_RE.search(found):
            target.ids.setdefault("nber", next(g for g in nber.groups() if g))
        if arxiv := _ARXIV_DOI_RE.search(found):
            target.ids.setdefault("arxiv", arxiv.group(1))
        target.ids["doi"] = found
    if pdf_url and pdf_url.lower().startswith(("http://", "https://")):
        if pdf_url in target.pdf_urls:
            target.pdf_urls.remove(pdf_url)
        target.pdf_urls.insert(0, pdf_url)
        target.pdf_url = pdf_url
    return target


def page_meta(html: str) -> dict[str, list[str]]:
    """The <meta name=… content=…> tags of a page (either attribute order),
    lower-case name → every value. Publishers describe a paper in them (the
    citation_* tags Google Scholar reads)."""
    found: dict[str, list[str]] = {}
    for m in _META_TAG_RE.finditer(html):
        tag = m.group(0)
        attrs = {am.group(1).lower(): am.group(3) for am in _META_ATTR_RE.finditer(tag)}
        name, content = attrs.get("name") or attrs.get("property"), attrs.get("content")
        if name and content:
            found.setdefault(name.lower(), []).append(_html.unescape(content.strip()))
    return found


def discover(target: Target, *, fetch_page: bool = True) -> Target:
    """List where a PDF can be downloaded (`pdf_urls`, best first). An
    open-access copy elsewhere is looked up only if these fail (open_copies).

    `fetch_page=False` when the browser already read the page (the
    bookmarklet): publishers such as OUP refuse programs like this one, and
    the page would only say what the browser already passed on.
    """
    if arxiv := target.ids.get("arxiv"):
        target.offer(f"https://arxiv.org/pdf/{arxiv}")
    if nber := target.ids.get("nber"):
        target.offer(f"https://www.nber.org/system/files/working_papers/w{nber}/w{nber}.pdf")

    # A web page: stream just the <head> (up to 128 KB) to read its <meta> tags.
    if target.page_url and fetch_page and not target.pdf_urls:
        import httpx
        html = ""
        base_url = target.page_url
        try:
            with _stream_safe(target.page_url, timeout=15) as response:
                base_url = str(response.url) or target.page_url
                chunks: list[str] = []
                total = 0
                for piece in response.iter_text():
                    chunks.append(piece)
                    total += len(piece)
                    if "</head>" in piece.lower() or total >= 131_072:
                        break
                html = "".join(chunks)
        except (httpx.HTTPError, _UnsafeUrl):
            html = ""
        meta = page_meta(html)
        first = lambda name: (meta.get(name) or [None])[0]   # noqa: E731
        raw_pdf = first("citation_pdf_url")
        if raw_pdf:
            resolved_pdf = urljoin(base_url, _html.unescape(raw_pdf))
            if resolved_pdf.lower().startswith(("http://", "https://")):
                target.offer(resolved_pdf)
        if doi := first("citation_doi"):
            hinted(target, doi=doi)
        if arxiv := first("citation_arxiv_id"):
            target.ids.setdefault("arxiv", arxiv)

    return target


def open_copies(doi: str) -> list[str]:
    """Open-access copies of a DOI that OpenAlex knows (an author's site, a
    repository): the fallback when the publisher's own link is paywalled."""
    from . import resolve
    try:
        response = resolve._get(f"https://api.openalex.org/works/doi:{quote(doi, safe='')}")
    except resolve.Unavailable:
        return []
    if response is None:
        return []
    try:
        work = response.json()
    except ValueError:
        return []
    if not isinstance(work, dict):
        return []
    urls = [(work.get("best_oa_location") or {}).get("pdf_url"),
            (work.get("open_access") or {}).get("oa_url")]
    return [u for u in dict.fromkeys(urls) if u]


def download(url: str, folder: Path) -> Path | None:
    """Download a PDF into `folder`. None unless the response really is a PDF."""
    import httpx
    try:
        with _stream_safe(url, timeout=60) as response:
            if response.status_code != 200:
                return None
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > _MAX_DOWNLOAD_BYTES:
                        return None
                except ValueError:
                    pass
            it = response.iter_bytes(chunk_size=65536)
            first = next(it, b"")
            # Paywalls and login pages answer with HTML: every real PDF starts with "%PDF".
            if not first.startswith(b"%PDF") or len(first) > _MAX_DOWNLOAD_BYTES:
                return None
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"added-{secrets.token_hex(4)}.pdf"
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            written = len(first)
            try:
                with tmp.open("wb") as handle:
                    handle.write(first)
                    for chunk in it:
                        written += len(chunk)
                        if written > _MAX_DOWNLOAD_BYTES:
                            tmp.unlink(missing_ok=True)
                            return None
                        handle.write(chunk)
                if not storage.whole_pdf(tmp):
                    tmp.unlink(missing_ok=True)
                    return None
                tmp.replace(path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            return path
    except (httpx.HTTPError, _UnsafeUrl):
        return None


def download_first(urls: list[str], folder: Path) -> Path | None:
    """The first of `urls` that gives a real PDF (the next one is tried when
    a link turns out to be a paywall or login page)."""
    for url in urls:
        if path := download(url, folder):
            return path
    return None


def save(content: bytes, folder: Path) -> Path:
    """Write a PDF atomically into `folder` under a temporary name; the file is
    renamed properly once it has been identified (ingest.py renames "added-" files)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"added-{secrets.token_hex(4)}.pdf"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(content)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


# --- the bookmarklet's key --------------------------------------------------------------------

def token(cfg) -> str:
    """The secret built into this Mac's "+ refs" bookmarklet. Only a page that
    knows it can make refs add a paper without you pressing Enter (another
    website could open the refs window, but cannot read your bookmarks).
    Kept next to the index, outside the synced library: one per Mac."""
    from . import records

    path = cfg.index_db.parent / "bookmarklet-token"
    try:
        value = path.read_text().strip()
    except OSError:
        value = ""
    if len(value) >= 20:
        return value
    path.parent.mkdir(parents=True, exist_ok=True)
    with records.turn(path.parent):
        try:
            existing = path.read_text().strip()
        except OSError:
            existing = ""
        if len(existing) >= 20:
            return existing
        candidate = secrets.token_urlsafe(24)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(candidate + "\n")
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return candidate
