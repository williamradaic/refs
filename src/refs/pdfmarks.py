"""Writing marks into PDFs, with pypdf. (Reading them is pdf.py.)

New marks are added at the end of the file (an "incremental update"), so what
the file already held stays byte for byte. Before anything is written, the
result is opened with PDFium and its marks are counted.

Coordinates are the PDF's own (from the bottom left, before rotation), which is
also how Zotero stores them, so cropped and rotated pages need no care.
"""

from __future__ import annotations

import io
import itertools
import os
import re
import textwrap
import threading
from pathlib import Path

from . import pdf


_STARTXREF = re.compile(rb"startxref\s+(\d+)")


def _size(content: bytes) -> int:
    """How many object numbers a PDF uses, by its own account."""
    from pypdf import PdfReader
    return int(PdfReader(io.BytesIO(content)).trailer["/Size"])


class Locked(Exception):
    """The PDF is protected (as some publishers do), so nothing can be added to it."""


class Writer:
    """A PDF to add marks to. Nothing is written until `save`."""

    def __init__(self, path: Path):
        from pypdf import PdfReader, PdfWriter
        from pypdf.errors import DependencyError
        self._path = path
        self._original = path.read_bytes()
        try:
            # (Some files end without a line break, which what is added needs.)
            end = b"" if self._original.endswith((b"\n", b"\r")) else b"\n"
            reader = PdfReader(io.BytesIO(self._original + end))
            locked = reader.is_encrypted
        except DependencyError:                          # a cipher pypdf has no code for by itself
            locked = True
        if locked:
            raise Locked("the PDF is protected against changes")
        self._pdf = PdfWriter(reader, incremental=True)
        self._added: dict[int, int] = {}

    def add(self, page: int, mark) -> None:
        """Add one annotation (a pypdf dictionary) to a page."""
        attach(self._pdf, page, mark)
        self._added[page] = self._added.get(page, 0) + 1

    def copy(self, page: int, mark) -> None:
        """Add a copy of another PDF's annotation, with its look."""
        from pypdf.generic import DictionaryObject, NameObject
        new = DictionaryObject()
        for key in mark:
            if key in _COPIED:
                new[NameObject(key)] = mark.raw_get(key).clone(self._pdf)
        self.add(page, new)

    def save(self) -> None:
        """Write the marks into the file. On any failure it is left as it was."""
        out = io.BytesIO()
        self._pdf.write(out)
        content = self._same_index(out.getvalue())
        temporary = self._path.with_name(
            f".{self._path.name}.{os.getpid()}.{threading.get_ident()}.refs-tmp")
        try:
            temporary.write_bytes(content)
            self._check(temporary)
            if content.startswith(self._original):       # append, which keeps Finder tags and the like
                self._append(content[len(self._original):])
            else:
                temporary.replace(self._path)
        finally:
            temporary.unlink(missing_ok=True)

    def _same_index(self, content: bytes) -> bytes:
        """pypdf lists what it adds in a compressed index, as newer PDFs have.
        An older PDF has a plain table, and there Apple's PDF code (Preview)
        calls that index invalid: so it gets a table for the new part too."""
        from pypdf import PdfReader
        from pypdf.generic import DictionaryObject, NameObject, NumberObject
        starts = _STARTXREF.findall(self._original)
        if not starts or not self._original[int(starts[-1]):].lstrip().startswith(b"xref"):
            return content
        index = int(_STARTXREF.findall(content)[-1])     # pypdf writes it last
        reader = PdfReader(io.BytesIO(content))
        added = sorted((ref.idnum, ref.generation) for ref in self._pdf.list_objects_in_increment())
        if not added:
            return content
        out = [b"xref\n"]
        for _, run in itertools.groupby(enumerate(added), key=lambda item: item[1][0] - item[0]):
            entries = [entry for _, entry in run]
            out.append(b"%d %d\n" % (entries[0][0], len(entries)))
            out += [b"%010d %05d n \n" % (reader.xref[generation][number], generation)
                    for number, generation in entries]
        trailer = DictionaryObject({NameObject(key): reader.trailer.raw_get(key)
                                    for key in ("/Root", "/Info", "/ID") if key in reader.trailer})
        trailer[NameObject("/Size")] = NumberObject(max(added[-1][0] + 1, _size(self._original)))
        trailer[NameObject("/Prev")] = NumberObject(int(starts[-1]))
        text = io.BytesIO()
        trailer.write_to_stream(text)
        return (content[:index] + b"".join(out) + b"trailer\n" + text.getvalue()
                + b"\nstartxref\n%d\n%%%%EOF\n" % index)

    def _append(self, tail: bytes) -> None:
        with self._path.open("r+b") as handle:
            if handle.seek(0, os.SEEK_END) != len(self._original):
                raise OSError("the PDF changed while marks were being added")
            try:
                handle.write(tail)
                handle.flush()
            except OSError:                              # a full disk: take the half-written end off again
                handle.truncate(len(self._original))
                raise

    def _check(self, written: Path) -> None:
        with pdf.open(self._path) as before, pdf.open(written) as after:
            if after.page_count != before.page_count or any(
                    len(after.marks(n)) != len(before.marks(n)) + new for n, new in self._added.items()):
                raise pdf.PdfError("the marks could not be added")


def attach(writer, page: int, mark) -> None:
    """Add an annotation to a page of a pypdf writer."""
    from pypdf.generic import NameObject, StreamObject
    looks = mark.get("/AP") or {}
    for state in looks:                                  # a drawing must be an object of its own in the file
        if isinstance(drawing := looks.raw_get(state), StreamObject):
            looks[NameObject(state)] = writer._add_object(drawing)
    writer.add_annotation(page, mark)


# What is copied of a mark: what it says and how it looks. The rest ties it to
# its own file (its page, the mark it answers, layers) or could run something;
# Preview's own entries even lead back to the page, and so to the whole file.
_COPIED = {f"/{key}" for key in (
    "Type Subtype Rect Contents RC NM M CreationDate F T Subj C IC CA ca BM AP AS Border BS BE RD "
    "QuadPoints InkList L LE LL LLE LLO Cap CP CO Vertices CL DA DS Q IT Name Sy Open Lang").split()}


def page_marks(reader, page: int) -> list:
    """A page's annotations in a pypdf reader, in the order `pdf.Mark.index` counts."""
    return [ref.get_object() for ref in reader.pages[page].get("/Annots") or ()]


# --- Drawing a new mark -----------------------------------------------------------------------

_HEX_COLOUR_RE = re.compile(r"#[0-9a-fA-F]{6}")


def draw(kind: str, boxes: list[pdf.Rect] = (), *, paths: list[list[float]] = (), colour: str | None = None,
         width: float = 1, size: float = 11, content: str = "", author: str = "", date: str | None = None,
         id: str = ""):                                 # noqa: A002
    """A new annotation, for `Writer.add`. `boxes` are the lines of text it
    covers or its one place, `paths` an Ink mark's strokes (x, y, x, y, ...),
    `colour` "#rrggbb", `date` a PDF date. It carries its own drawing, because
    not every reader draws a mark that has none."""
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject,
                               NumberObject, TextStringObject)

    def numbers(values) -> ArrayObject:
        return ArrayObject(FloatObject(round(v, 3)) for v in values)

    def dictionary(**entries) -> DictionaryObject:
        return DictionaryObject({NameObject(f"/{k}"): v for k, v in entries.items()})

    chosen_colour = colour if colour is not None else _USUAL.get(kind, "#000000")
    if not isinstance(chosen_colour, str) or not _HEX_COLOUR_RE.fullmatch(chosen_colour):
        raise ValueError(f"invalid colour {colour!r}")
    red, green, blue = (int(chosen_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    paint = f"{red:.3f} {green:.3f} {blue:.3f}"
    boxes = [(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)) for x0, y0, x1, y1 in boxes]
    mark = dictionary(Type=NameObject("/Annot"), Subtype=NameObject(f"/{kind}"), F=NumberObject(4),   # 4: printed
                      Contents=TextStringObject(content), T=TextStringObject(author))
    if id:
        mark[NameObject("/NM")] = TextStringObject(id)
    if date:
        mark[NameObject("/M")] = mark[NameObject("/CreationDate")] = TextStringObject(date)
    resources = DictionaryObject()
    look: str | None

    if kind in {"Highlight", "Underline"}:
        if not boxes:
            raise ValueError(f"{kind} mark needs at least one box")
        mark[NameObject("/QuadPoints")] = numbers(
            v for x0, y0, x1, y1 in boxes for v in (x0, y1, x1, y1, x0, y0, x1, y0))
        rect = _around(boxes)
        if kind == "Highlight":                          # multiplied, so the words stay black
            resources = dictionary(ExtGState=dictionary(G=dictionary(BM=NameObject("/Multiply"))))
            look = f"/G gs {paint} rg " + " ".join(
                f"{x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re" for x0, y0, x1, y1 in boxes) + " f"
        else:
            look = f"{paint} RG " + " ".join(
                f"{(y1 - y0) / 16:.2f} w {x0:.2f} {y0 + (y1 - y0) / 16:.2f} m {x1:.2f} {y0 + (y1 - y0) / 16:.2f} l S"
                for x0, y0, x1, y1 in boxes)
    elif kind == "Ink":
        strokes = [[(p[i], p[i + 1]) for i in range(0, len(p) - 1, 2)] for p in paths]
        strokes = [s for s in strokes if s]
        if not strokes:
            raise ValueError("Ink mark needs at least one stroke")
        mark[NameObject("/InkList")] = ArrayObject(numbers(v for point in s for v in point) for s in strokes)
        mark[NameObject("/BS")] = dictionary(W=FloatObject(width))
        x0, y0, x1, y1 = _around([(x, y, x, y) for s in strokes for x, y in s])
        rect = (x0 - width, y0 - width, x1 + width, y1 + width)
        look = f"{paint} RG {width:.2f} w 1 J 1 j " + " ".join(
            f"{s[0][0]:.2f} {s[0][1]:.2f} m " + " ".join(f"{x:.2f} {y:.2f} l" for x, y in s[1:] or s) + " S"
            for s in strokes)
    elif kind == "Square":
        if not boxes:
            raise ValueError("Square mark needs a box")
        x0, y0, x1, y1 = rect = boxes[0]
        mark[NameObject("/BS")] = dictionary(W=FloatObject(width))
        look = (f"{paint} RG {width:.2f} w {x0 + width / 2:.2f} {y0 + width / 2:.2f} "
                f"{x1 - x0 - width:.2f} {y1 - y0 - width:.2f} re S")
    elif kind == "Text":                                 # a small sheet of paper with lines on it
        if not boxes:
            raise ValueError("Text mark needs a box")
        x, y = boxes[0][0], boxes[0][3] - 20
        rect = (x, y, x + 20, y + 20)
        mark[NameObject("/Name")] = NameObject("/Note")
        mark[NameObject("/F")] = NumberObject(28)        # printed, and neither zoomed nor turned with the page
        look = f"{paint} rg 0 G 1 w {x + 2:.2f} {y + 2:.2f} 16 16 re B " + " ".join(
            f"{x + 5:.2f} {y + up:.2f} m {x + 15:.2f} {y + up:.2f} l S" for up in (6, 10, 14))
    elif kind == "FreeText":
        if not boxes:
            raise ValueError("FreeText mark needs a box")
        if size <= 0:
            raise ValueError("FreeText font size must be positive")
        x0, y0, x1, y1 = rect = boxes[0]
        font = dictionary(Type=NameObject("/Font"), Subtype=NameObject("/Type1"), BaseFont=NameObject("/Helvetica"),
                          Encoding=NameObject("/WinAnsiEncoding"))
        resources = dictionary(Font=dictionary(Helv=font))
        mark[NameObject("/DA")] = TextStringObject(f"/Helv {size:g} Tf {paint} rg")
        mark[NameObject("/BS")] = dictionary(W=NumberObject(0))
        try:
            lines = [line.encode("cp1252").hex() for line in _wrap(content, x1 - x0 - 4, size)]
            look = (f"{x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f} re W n BT /Helv {size:g} Tf {paint} rg "
                    f"{size * 1.2:.2f} TL {x0 + 2:.2f} {y1 - size:.2f} Td "
                    + " ".join(f"<{line}> Tj T*" for line in lines) + " ET")
        except UnicodeEncodeError:                       # beyond Helvetica: the reader app picks a font
            look = None
    else:
        raise ValueError(f"refs does not draw {kind} marks")

    mark[NameObject("/Rect")] = numbers(rect)
    if kind != "FreeText":                               # there it would be the background
        mark[NameObject("/C")] = numbers((red, green, blue))
    if look is not None:
        drawing = DecodedStreamObject()
        drawing.set_data(look.encode("ascii"))
        drawing.update(dictionary(Type=NameObject("/XObject"), Subtype=NameObject("/Form"), BBox=numbers(rect),
                                  Resources=resources))
        mark[NameObject("/AP")] = dictionary(N=drawing)
    return mark


_USUAL = {"Highlight": "#ffd400", "Text": "#ffd400", "Underline": "#ff6666", "Ink": "#ff6666", "Square": "#ff6666"}


def _around(boxes: list[pdf.Rect]) -> pdf.Rect:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _wrap(text: str, width: float, size: float) -> list[str]:
    """Lines that fit `width`, taking Helvetica's average letter as half its size."""
    if size <= 0:
        size = 11
    fits = max(1, int(width / (size * 0.5)))
    return [part for line in text.splitlines() for part in textwrap.wrap(line, fits) or [""]]
