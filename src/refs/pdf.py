"""Reading PDFs, with PDFium (the engine in Chrome) through pypdfium2.

Everything refs reads from a PDF comes through `open`: page text, page 1 as an
image, and the marks a reader left. Writing marks is pdfmarks.py.

Two things to know before changing this file:

- **PDFium is not thread-safe**, not even across two documents, and ctypes lets
  other threads run during a call. So a document holds `_lock` from `open` to
  the end of its `with` block. Do no slow work (network, a model) inside one.
- The plain C functions are used (`pypdfium2.raw`), not pypdfium2's objects:
  those free themselves whenever Python collects them, in any thread and
  outside the lock.

Coordinates are the PDF's own: from the bottom left, before any page rotation.
"""

from __future__ import annotations

import ctypes
import os
import struct
import threading
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

_lock = threading.RLock()
_raw = None

# PDF's names for the marks a reader adds, by PDFium's number.
_KINDS = {1: "Text", 3: "FreeText", 4: "Line", 5: "Square", 6: "Circle", 7: "Polygon", 8: "PolyLine",
          9: "Highlight", 10: "Underline", 11: "Squiggly", 12: "StrikeOut", 14: "Caret", 15: "Ink"}

# The hyphen of a word broken over two lines: PDFium reports this character in
# its place, and leaves the line break out.
_BREAK = {0xFFFE, 0x02}

Rect = tuple[float, float, float, float]                # left, bottom, right, top
_MAX_PNG_SIDE = 4096


class PdfError(Exception):
    """A PDF that cannot be read; the message says why."""


def _pdfium():
    """Load PDFium when first needed, so quick commands never pay for it."""
    global _raw
    if _raw is None:
        import pypdfium2.raw as raw                     # (importing pypdfium2 starts the library)
        _raw = raw
    return _raw


@dataclass
class Mark:
    """One annotation, as written in the file."""

    page: int                       # from 0
    index: int                      # its place in the page's /Annots
    kind: str                       # "Highlight", "Text", ...
    rect: Rect
    author: str = ""
    content: str = ""
    id: str = ""
    modified: str = ""              # PDF dates ("D:2026...")
    created: str = ""
    boxes: list[Rect] = field(default_factory=list)     # the lines a text mark covers


class Document:
    """An open PDF. Made by `open`, valid only inside its `with` block."""

    def __init__(self, handle, path: Path):
        self._doc, self._path = handle, path
        self._colours: _Colours | None = None
        self.page_count: int = _pdfium().FPDF_GetPageCount(handle)

    @property
    def created(self) -> str:
        """The file's creation date, as a PDF date; "" when it has none."""
        raw = _pdfium()
        return _string(lambda buffer, size: raw.FPDF_GetMetaText(self._doc, b"CreationDate", buffer, size))

    @contextmanager
    def _page(self, number: int):
        raw = _pdfium()
        page = raw.FPDF_LoadPage(self._doc, number)
        if not page:
            raise PdfError(f"page {number + 1} is damaged")
        try:
            yield page
        finally:
            raw.FPDF_ClosePage(page)

    @contextmanager
    def _text_page(self, number: int):
        raw = _pdfium()
        with self._page(number) as page:
            text_page = raw.FPDFText_LoadPage(page)
            if not text_page:
                raise PdfError(f"the text of page {number + 1} is damaged")
            try:
                yield text_page
            finally:
                raw.FPDFText_ClosePage(text_page)

    def size(self, number: int) -> tuple[float, float]:
        """Width and height as shown (after rotation), in points."""
        raw = _pdfium()
        with self._page(number) as page:
            return raw.FPDF_GetPageWidthF(page), raw.FPDF_GetPageHeightF(page)

    def text(self, number: int) -> str:
        """A page's text, one line per line. A word broken over two lines keeps
        its hyphen and its line break ("estima-\\ntion")."""
        raw = _pdfium()
        with self._text_page(number) as text_page:
            count = raw.FPDFText_CountChars(text_page)
            if count <= 0:
                return ""
            # Twice the characters: those outside the basic plane take two units.
            buffer = (ctypes.c_ushort * (2 * count + 1))()
            written = raw.FPDFText_GetText(text_page, 0, count, buffer)
        n_units = min(len(buffer), max(0, written - 1))
        if n_units <= 0:
            return ""
        text = ctypes.string_at(buffer, n_units * ctypes.sizeof(ctypes.c_ushort)).decode("utf-16-le", "replace")
        return text.replace("\r\n", "\n").replace("\ufffe", "-\n").replace("\x02", "-\n")

    def largest(self, number: int, letters: int = 12, within: int = 3000) -> str:
        """The words in the largest letters near the top of a page, usually its
        title: a guess, for a person to correct. "" when there is no text."""
        raw = _pdfium()
        runs: list[tuple[int, list[str]]] = []          # (height of the letters, the letters)
        with self._text_page(number) as text_page:
            box = raw.FS_RECTF()
            for i in range(min(raw.FPDFText_CountChars(text_page), within)):
                code = raw.FPDFText_GetUnicode(text_page, i)
                if code in _BREAK or code < 32 or chr(code).isspace():
                    if runs and runs[-1][1][-1] != " ":
                        runs[-1][1].append(" ")
                    continue
                if not raw.FPDFText_GetLooseCharBox(text_page, i, box):
                    continue
                height = round(max(abs(box.top - box.bottom), abs(box.right - box.left) if box.top == box.bottom else 0))
                if runs and abs(runs[-1][0] - height) <= 1:
                    runs[-1][1].append(chr(code))
                else:
                    runs.append((height, [chr(code)]))
        texts = [(height, "".join(chars).strip()) for height, chars in runs]
        texts = [(height, text) for height, text in texts if sum(c.isalpha() for c in text) >= letters]
        return max(texts, key=lambda t: t[0])[1] if texts else ""

    def png(self, number: int, dpi: int) -> bytes:
        """A page as a PNG image."""
        raw = _pdfium()
        with self._page(number) as page:
            raw_w = max(1.0, raw.FPDF_GetPageWidthF(page) * dpi / 72)
            raw_h = max(1.0, raw.FPDF_GetPageHeightF(page) * dpi / 72)
            scale = min(1.0, _MAX_PNG_SIDE / max(raw_w, raw_h))
            width = max(1, min(_MAX_PNG_SIDE, round(raw_w * scale)))
            height = max(1, min(_MAX_PNG_SIDE, round(raw_h * scale)))
            bitmap = raw.FPDFBitmap_CreateEx(width, height, raw.FPDFBitmap_BGR, None, 0)
            if not bitmap:
                raise PdfError(f"page {number + 1} is too large to draw")
            try:
                raw.FPDFBitmap_FillRect(bitmap, 0, 0, width, height, 0xFFFFFFFF)
                raw.FPDF_RenderPageBitmap(bitmap, page, 0, 0, width, height, 0,
                                          raw.FPDF_ANNOT | raw.FPDF_REVERSE_BYTE_ORDER)
                stride = raw.FPDFBitmap_GetStride(bitmap)
                pixels = ctypes.string_at(raw.FPDFBitmap_GetBuffer(bitmap), stride * height)
            finally:
                raw.FPDFBitmap_Destroy(bitmap)
        return _png(width, height, stride, pixels)

    def marks(self, number: int) -> list[Mark]:
        """The marks readers left on a page, in the file's order. Links, form
        fields and popups come with the file, so they are left out."""
        raw = _pdfium()
        found = []
        with self._page(number) as page:
            for index in range(raw.FPDFPage_GetAnnotCount(page)):
                annot = raw.FPDFPage_GetAnnot(page, index)
                if not annot:
                    continue
                try:
                    kind = _KINDS.get(raw.FPDFAnnot_GetSubtype(annot))
                    if kind is None:
                        continue

                    def value(key: bytes) -> str:
                        return _string(lambda buffer, size: raw.FPDFAnnot_GetStringValue(
                            annot, key, ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size))

                    box = raw.FS_RECTF()
                    raw.FPDFAnnot_GetRect(annot, box)
                    boxes = []
                    quad = raw.FS_QUADPOINTSF()
                    for n in range(raw.FPDFAnnot_CountAttachmentPoints(annot)):
                        if raw.FPDFAnnot_GetAttachmentPoints(annot, n, quad):
                            xs, ys = (quad.x1, quad.x2, quad.x3, quad.x4), (quad.y1, quad.y2, quad.y3, quad.y4)
                            boxes.append((min(xs), min(ys), max(xs), max(ys)))
                    found.append(Mark(
                        page=number, index=index, kind=kind,
                        rect=(min(box.left, box.right), min(box.bottom, box.top),
                              max(box.left, box.right), max(box.bottom, box.top)),
                        author=value(b"T"), content=value(b"Contents"), id=value(b"NM"),
                        modified=value(b"M"), created=value(b"CreationDate"), boxes=boxes))
                finally:
                    raw.FPDFPage_CloseAnnot(annot)
        return found

    def words_under(self, marks: list[Mark]) -> list[str]:
        """The text each of these marks covers; all must be on one page."""
        raw = _pdfium()
        if not marks:
            return []
        chars: list[tuple[int, float, float] | None] = []   # character and its middle; None = has no place
        left, right, bottom, top = (ctypes.c_double() for _ in range(4))
        with self._text_page(marks[0].page) as text_page:
            for n in range(max(0, raw.FPDFText_CountChars(text_page))):
                code = raw.FPDFText_GetUnicode(text_page, n)
                placed = raw.FPDFText_GetCharBox(text_page, n, left, right, bottom, top) \
                    and not raw.FPDFText_IsGenerated(text_page, n) == 1
                chars.append((code, (left.value + right.value) / 2, (bottom.value + top.value) / 2)
                             if placed else (code, None, None))
        return [" ".join(filter(str.strip, (_covered(chars, box) for box in mark.boxes or [mark.rect])))
                for mark in marks]

    def colour(self, mark: Mark) -> str | None:
        """A mark's colour as "#rrggbb"; None when it has none or it cannot be read."""
        if self._colours is None:
            self._colours = _Colours(self._path)
        return self._colours.of(mark)

    def _close(self) -> None:
        if self._colours is not None:
            self._colours.close()
        _pdfium().FPDF_CloseDocument(self._doc)


@contextmanager
def open(path: Path) -> Iterator[Document]:             # noqa: A001 (read as pdf.open)
    """Open a PDF for reading. PdfError when it is damaged or needs a password."""
    # macOS may ask you about a folder, or a syncing app may have to download the
    # file. Both happen here, before the lock, so other PDFs do not wait.
    with Path(path).open("rb") as handle:
        handle.read(1)
    with _lock:
        raw = _pdfium()
        handle = raw.FPDF_LoadDocument(os.fsencode(path), None)
        if not handle:
            raise PdfError("it needs a password" if raw.FPDF_GetLastError() == raw.FPDF_ERR_PASSWORD
                           else "it is damaged, or not a PDF")
        doc: Document | None = None
        try:
            doc = Document(handle, Path(path))
            yield doc
        finally:
            if doc is not None:
                doc._close()
            else:
                raw.FPDF_CloseDocument(handle)


# --- Details ---------------------------------------------------------------------------------

def _string(get) -> str:
    """A string PDFium hands over in UTF-16: ask for its size, then for it."""
    size = get(None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    get(buffer, size)
    return buffer.raw[:size].decode("utf-16-le", "replace").rstrip("\0")


def _covered(chars: list, box: Rect) -> str:
    """The characters whose middle is in `box`, as text."""
    x0, y0, x1, y1 = box
    out: list[str] = []
    last = None
    for n, (code, x, y) in enumerate(chars):
        if x is None or not (x0 <= x <= x1 and y0 <= y <= y1):
            continue
        if last is not None and n > last + 1:           # spaces and line ends PDFium worked out itself
            between = chars[last + 1:n]
            out.append("".join(chr(c[0]) for c in between) if all(c[1] is None for c in between) else " ")
        out.append("-\n" if code in _BREAK else chr(code))
        last = n
    return "".join(out).encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _png(width: int, height: int, stride: int, pixels: bytes) -> bytes:
    """RGB rows as a PNG file."""
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    rows = b"".join(b"\0" + pixels[n * stride:n * stride + 3 * width] for n in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


class _Colours:
    """Marks' colours, read with pypdf: PDFium does not tell the colour of a
    mark that carries its own drawing, as most do. Opened only for a PDF with
    marks of yours. A file pypdf cannot read gives no colours, nothing worse."""

    def __init__(self, path: Path):
        self._file = self._reader = None
        try:
            from pypdf import PdfReader
            self._file = path.open("rb")
            self._reader = PdfReader(self._file)
        except Exception:                               # noqa: BLE001 (damaged in a way PDFium forgives)
            pass

    def of(self, mark: Mark) -> str | None:
        if self._reader is None:
            return None
        try:
            annot = self._reader.pages[mark.page]["/Annots"][mark.index].get_object()
            for key in ("/C", "/IC"):
                if values := [float(v) for v in annot.get(key) or ()]:
                    return _hex(values)
        except Exception:                               # noqa: BLE001
            pass
        return None

    def close(self) -> None:
        if self._file is not None:
            self._file.close()


def _hex(values: list[float]) -> str | None:
    """A PDF colour (grey, RGB or CMYK, by how many numbers it has)."""
    if len(values) == 1:
        values = values * 3
    elif len(values) == 4:
        values = [(1 - c) * (1 - values[3]) for c in values[:3]]
    if len(values) != 3:
        return None
    return "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in values)
