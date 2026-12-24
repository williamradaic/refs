"""Reading PDFs (pdf.py) and writing marks into them (pdfmarks.py)."""

import threading
from contextlib import closing

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import IndirectObject

from refs import config, highlights, index, pdf, pdfmarks, reading, scan

import pdfs

LINES = "Prices respond to costs.\nDemand is estimated here, with esti-\nmation error in every market."


@pytest.fixture
def path(tmp_path):
    def write(*args, **kwargs):
        file = tmp_path / "paper.pdf"
        file.write_bytes(pdfs.make(*args, **kwargs))
        return file
    return write


def test_a_quote_is_the_marked_words_not_the_page(path):
    file = path([LINES], [pdfs.mark("Me", n=0, colour="#ff8000"), pdfs.mark("Me", boxes=[pdfs.line(1), pdfs.line(2)]),
                          pdfs.mark("Me", boxes=[(70, 765, 104, 782)], kind="Underline")])
    found = highlights.extract(file, {"me"})
    assert [h["quote"] for h in found] == [                    # from the top down
        "Prices", "Prices respond to costs.", "Demand is estimated here, with estimation error in every market."]
    assert found[1]["color"] == "#ff8000"


def test_quotes_kept_by_an_older_refs_are_read_again(path, tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "papers-dump").mkdir(parents=True)
    path([LINES], [pdfs.mark("Me")]).rename(root / "papers-dump" / "a.pdf")
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setitem(config.DEFAULTS, "annotation_authors", ["Me"])
    cfg = config.load()

    def quote(conn):
        return conn.execute("SELECT quote FROM highlights").fetchone()[0]

    with closing(index.connect(cfg)) as conn:
        scan.scan(cfg, conn)
        conn.execute("UPDATE highlights SET quote = 'the whole page'")
        conn.execute("DELETE FROM meta WHERE key = 'highlights_version'")
        conn.execute("CREATE TABLE another (x)")               # (so that this process looks at the index again)
        conn.commit()
    with closing(index.connect(cfg)) as conn:
        assert quote(conn) == "the whole page"
        scan.scan(cfg, conn)
        assert quote(conn) == "Prices respond to costs."


def test_adding_marks_keeps_the_file_as_it_was(path):
    file = path(["one", "two"], [pdfs.mark("Me")])
    before = file.read_bytes()
    pdfs.add(file, pdfs.mark("Jane", page=1, id="j1", date="D:20261118090000Z", content="Olá “quote” 需求"))
    assert file.read_bytes().startswith(before)
    with pdf.open(file) as doc:
        assert [m.author for m in doc.marks(0)] == ["Me"]
        [new] = doc.marks(1)
    assert (new.author, new.id, new.content) == ("Jane", "j1", "Olá “quote” 需求")
    assert reading.marked_at(new) == "2026-11-18T09:00:00"


@pytest.mark.parametrize("ending", [b"\n", b""])
def test_the_added_index_is_of_the_files_own_kind(path, ending):
    # Preview's PDF code calls a compressed index after a plain table invalid.
    file = path(["one", "two"])
    file.write_bytes(file.read_bytes().rstrip() + ending)
    for n in range(2):                                   # the second time, after refs' own addition
        before = len(file.read_bytes())
        pdfs.add(file, pdfs.mark("Me", page=1, n=n))
        added = file.read_bytes()[before:]
        assert b"\nxref\n" in added and b"/XRef" not in added
        assert added.startswith(b"\n" if ending == b"" and n == 0 else b"")
    reader = PdfReader(file, strict=True)                # strict: an entry pointing at a wrong place is an error
    assert len(pdfmarks.page_marks(reader, 1)) == 2 and len(reader.pages) == 2


def test_a_copied_mark_keeps_its_look(path, tmp_path):
    source = path(["one"], [pdfs.mark("Jane", kind="Ink", paths=[[100, 100, 150, 120]], width=3, colour="#00aa00")])
    target = tmp_path / "target.pdf"
    target.write_bytes(pdfs.make(["one"]))
    writer = pdfmarks.Writer(target)
    [mark] = pdfmarks.page_marks(PdfReader(source), 0)
    writer.copy(0, mark)
    writer.save()
    [copy] = pdfmarks.page_marks(PdfReader(target), 0)
    assert isinstance(copy["/AP"].raw_get("/N"), IndirectObject)      # else other programs refuse the page's marks
    assert copy["/AP"]["/N"].get_data() == mark["/AP"]["/N"].get_data()
    assert copy["/InkList"] == mark["/InkList"] and copy["/P"]["/Annots"][0].get_object() is copy


def test_a_protected_pdf_is_read_but_not_written_to(path):
    file = path([LINES], [pdfs.mark("Me")])
    writer = PdfWriter(clone_from=file)
    writer.encrypt("", "the publisher's", algorithm="RC4-128")
    writer.write(file)
    before = file.read_bytes()
    assert reading.survey(file, {"me"}, extract_highlights=True)["highlights"][0]["quote"] == "Prices respond to costs."
    with pytest.raises(pdfmarks.Locked):
        pdfmarks.Writer(file)
    assert file.read_bytes() == before


def test_damaged_files_say_so(tmp_path):
    file = tmp_path / "x.pdf"
    file.write_bytes(b"%PDF-1.7\nnot really\n%%EOF")
    with pytest.raises(pdf.PdfError, match="damaged"), pdf.open(file):
        pass
    assert reading.count_marks(file, {""}) == (0, 0, 0)


def test_a_scan_is_drawn_as_a_png(path):
    with pdf.open(path([""], rotate=90)) as doc:
        assert doc.size(0) == (pdfs.HEIGHT, pdfs.WIDTH)
        image = doc.png(0, 72)
    assert image.startswith(b"\x89PNG") and image[16:24] == (pdfs.HEIGHT).to_bytes(4) + (pdfs.WIDTH).to_bytes(4)


def test_many_threads_can_read_at_once(path):
    # PDFium itself cannot do this: without pdf.py's lock Python crashes here.
    file = path([LINES] * 5, [pdfs.mark("Me", page=n) for n in range(5)])
    results = []

    def read():
        for _ in range(20):
            results.append(reading.count_marks(file, {"me"}))

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert set(results) == {(5, 5, 5)} and len(results) == 160
