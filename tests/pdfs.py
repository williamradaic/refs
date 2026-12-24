"""Real PDFs for the tests: pages of text, with marks on them."""

import io
import textwrap

from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject

from refs import pdfmarks

WIDTH, HEIGHT = 595, 842
SIZE, STEP = 10, 20                    # letters' height, and from one line to the next
LEFT, FIRST = 72, 770                  # where the first line starts


def line(n=0, width=350):
    """The box around line `n` of a page (from 0), as a highlight has it."""
    y = FIRST - STEP * n
    return (LEFT - 2, y - 4, LEFT + width, y + SIZE)


def mark(author="", *, page=0, boxes=None, n=0, kind="Highlight", **look):
    """One mark for `make` or `add`; on line `n` unless it has `boxes`."""
    return page, pdfmarks.draw(kind, boxes or [line(n)], author=author, **look)


def make(pages, marks=(), *, rotate=0, crop=None) -> bytes:
    """A PDF with these pages (their text; "" is a page with none, like a scan)."""
    out = PdfWriter()
    font = out._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"), NameObject("/Encoding"): NameObject("/WinAnsiEncoding")}))
    for text in pages:
        page = out.add_blank_page(WIDTH, HEIGHT)
        lines = [part for row in text.split("\n") for part in textwrap.wrap(row, 90)]
        step = min(STEP, (FIRST - 40) / max(1, len(lines)))
        body = DecodedStreamObject()
        body.set_data((f"BT /F {SIZE} Tf {step} TL {LEFT} {FIRST} Td "
                       + " ".join(f"<{row.encode('cp1252').hex()}> Tj T*" for row in lines) + " ET").encode())
        page[NameObject("/Contents")] = out._add_object(body)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F"): font})})
        if crop:
            page[NameObject("/CropBox")] = ArrayObject(FloatObject(v) for v in crop)
        if rotate:
            page.rotate(rotate)
    for number, new in marks:
        pdfmarks.attach(out, number, new)
    data = io.BytesIO()
    out.write(data)
    return data.getvalue()


def add(path, *marks) -> None:
    """Add marks to a PDF on disk, as a PDF reader would."""
    writer = pdfmarks.Writer(path)
    for number, new in marks:
        writer.add(number, new)
    writer.save()
