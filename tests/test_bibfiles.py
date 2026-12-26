"""Keeping the PDFs a .bib or RIS file names: the ways programs write them,
finding the files, and what is copied, linked or left alone."""

import base64
import plistlib
import time

import pytest
from fastapi.testclient import TestClient

import pdfs
from refs import batch, bibfiles, config, folderimport, index, keys, ris, scan, works
from refs.web.app import create_app

H = {"X-Refs": "1"}


def named(field, name="file"):
    [item] = batch.parse_bibtex("@article{k, title={T}, %s = {%s}, year = 2001}" % (name, field))
    return item["files"]


@pytest.mark.parametrize("field, found", [
    (":sub/x.pdf:PDF", ["sub/x.pdf"]),                                                    # JabRef
    ("Main:a.pdf:PDF;Appendix:b.pdf:PDF;:notes.txt:Text", ["a.pdf", "b.pdf"]),
    (r":a\:b\;c.pdf:PDF", ["a:b;c.pdf"]),
    ("x.pdf:files/12/x.pdf:application/pdf", ["files/12/x.pdf"]),                         # Zotero
    ("Snapshot:files/3/page.html:text/html", []),
    (r":Users/ana/Mendeley Desktop/Card{\_}1990.pdf:pdf", ["Users/ana/Mendeley Desktop/Card_1990.pdf"]),
    (r':D$\backslash$:/Lit/Biostr{\"{o}}mung(5).pdf:pdf', ["D:/Lit/Biostr\u00f6mung(5).pdf"]),
    (r"C\:\\Users\\ana\\x.pdf", ["C:/Users/ana/x.pdf"]),
    ("/Users/ana/x.pdf;/Users/ana/y.PDF", ["/Users/ana/x.pdf", "/Users/ana/y.PDF"]),      # Better BibTeX
    ("All Papers/B/Berry et al. 1995 - Automobile Prices.pdf", ["All Papers/B/Berry et al. 1995 - Automobile Prices.pdf"]),
    ("https://example.org/", []), ("", []),
])
def test_each_program_names_files_its_own_way(field, found):
    assert named(field) == found


@pytest.mark.parametrize("held", [
    {"relativePath": "Papers/x.pdf", "bookmark": b"book"},
    {"$archiver": "NSKeyedArchiver", "$objects": ["$null", {"a": 1}, "relativePath", b"alias", "Papers/x.pdf"]},
])
def test_bibdesk(held):
    field = base64.b64encode(plistlib.dumps(held, fmt=plistlib.FMT_BINARY)).decode()
    assert named(field, "bdsk-file-1") == ["Papers/x.pdf"]
    assert named("bm90IGEgcGxpc3Q=", "bdsk-file-1") == []
    assert named("file://localhost/Users/ana/a%20b.pdf", "local-url") == ["/Users/ana/a b.pdf"]


def test_ris():
    text = ("TY  - JOUR\nTI  - T\nL1  - file:///Users/ana/a%20b.pdf\nL1  - internal-pdf://0123/x.pdf\n"
            "L1  - https://example.org/y.pdf\nL1  - files/1/z.pdf\nER  - \n")
    assert ris.parse(text)[0]["files"] == ["/Users/ana/a b.pdf", "0123/x.pdf", "files/1/z.pdf"]


# --- With a library ---------------------------------------------------------------------

@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    (tmp_path / "config.toml").write_text('roots = ["Papers", "Old"]\ndump = "Papers"\nno_llm = ["Private"]\n')
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(keys, "get_api_key", lambda *_: None)
    return config.load()


def pdf(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdfs.make([text + " words" * 60]))
    return path


def entry(key, title, author, file=None):
    return "@article{%s, title={%s}, author={%s}, year={2001}%s}\n" % (key, title, author, f", file={{{file}}}" if file else "")


def imported(page, text, folder=None, into=None):
    """Both steps, as the page does them. Returns (what was found, the job's message)."""
    seen = page.post("/api/import/preview", json={"text": text, "resolve_online": False}, headers=H).json()
    where = seen["pdfs"]
    if folder:
        where = page.post("/api/import/locate", json={"items": seen["items"], "folder": str(folder)}, headers=H).json()
    found = where["found"]
    items = [{**i, "found": found[str(i["idx"])]} if str(i["idx"]) in found else i for i in seen["items"]]
    done = page.post("/api/import/commit", json={"items": items, "download_oa": False, "collection_name": into}, headers=H).json()
    message = ""
    while done["job"]:
        job = page.get(f"/api/job/{done['job']}").json()
        if job["state"] != "running":
            message = job["message"]
            break
        time.sleep(0.02)
    return where, message


def files_of(cfg, key):
    [work] = [w for w in works.load_all(cfg).values() if w["citekey"] == key]
    with index.connect(cfg) as conn:
        return sorted(r["path"] for h in work["files"] for r in conn.execute("SELECT path FROM paths WHERE hash=?", (h,)))


def test_pdfs_are_copied_with_their_papers(lib, tmp_path):
    one = pdf(tmp_path / "Mendeley/x1.pdf", "One")
    extra = pdf(tmp_path / "Mendeley/x1 supplement.pdf", "Supplement")
    before = one.read_bytes()
    text = (entry("nevo", "Measuring Market Power", "Nevo, Aviv", f":{str(one)[1:]}:pdf;:{str(extra)[1:]}:pdf")
            + entry("gone", "A Lost Paper", "Doe, Jane", "/nowhere/gone.pdf") + entry("bare", "No File", "Roe, Ann"))
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        where, said = imported(page, text)
        assert list(where["found"]) == ["0"] and where["missing"] == 1
        assert said == "copied 2 of your PDFs into the library"
        assert files_of(lib, "nevo") == ["Papers/nevo-2001-measuring-market-power-2.pdf", "Papers/nevo-2001-measuring-market-power.pdf"]
        assert files_of(lib, "gone") == files_of(lib, "bare") == []
        assert one.read_bytes() == before and extra.exists()
        assert not list(lib.absolute("Papers").glob(".*tmp"))
        # Again: the paper has its PDF, so nothing more is offered.
        assert imported(page, text)[0]["found"] == {}


def test_a_paper_without_a_pdf_gets_it_later(lib, tmp_path):
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        imported(page, entry("nevo", "Measuring Market Power", "Nevo, Aviv"))
        assert files_of(lib, "nevo") == []
        one = pdf(tmp_path / "x.pdf", "One")
        imported(page, entry("nevo", "Measuring Market Power", "Nevo, Aviv", str(one)))
        assert files_of(lib, "nevo") == ["Papers/nevo-2001-measuring-market-power.pdf"]
        assert len(works.load_all(lib)) == 1


def test_a_pdf_in_a_watched_folder_is_used_where_it_is(lib):
    here = pdf(lib.absolute("Old") / "x.pdf", "One")
    scan.scan(lib, index.connect(lib))
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        _, said = imported(page, entry("nevo", "Measuring Market Power", "Nevo, Aviv", str(here)))
        assert said == "1 was in your folders already"
    assert files_of(lib, "nevo") == ["Old/x.pdf"] and not list(lib.absolute("Papers").glob("*.pdf"))


def test_the_pdf_of_another_paper_stays_with_it(lib, tmp_path):
    one = pdf(tmp_path / "x.pdf", "One")
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        imported(page, entry("nevo", "Measuring Market Power", "Nevo, Aviv", str(one)))
        _, said = imported(page, entry("doe", "Something Else", "Doe, Jane", str(one)))
        assert "another paper" in said
    assert files_of(lib, "doe") == [] and len(files_of(lib, "nevo")) == 1


def test_a_folder_you_choose(lib, tmp_path):
    top = tmp_path / "Backup"
    pdf(top / "files/1/paper.pdf", "One")
    pdf(top / "files/2/paper.pdf", "Two")
    pdf(top / "deep/down/Café.pdf", "Three")
    find = bibfiles.Finder(lib, str(top)).find
    assert find("files/2/paper.pdf") == top / "files/2/paper.pdf"
    assert find("/Users/old/export/files/1/paper.pdf") == top / "files/1/paper.pdf"
    assert find("C:/Lit/cafe\u0301.pdf") == top / "deep/down/Café.pdf"                     # its accent written apart
    assert find("paper.pdf") is None                                                       # one of two: not guessed
    assert find("other.pdf") is None
    with pytest.raises(folderimport.Refused, match="no folder"):
        bibfiles.Finder(lib, str(tmp_path / "nowhere"))


def test_only_whole_pdfs_outside_private_folders(lib, tmp_path):
    secret = pdf(lib.absolute("Private") / "report.pdf", "Secret")
    (tmp_path / "link.pdf").symlink_to(secret)
    (tmp_path / "half.pdf").write_bytes(b"%PDF-1.4 cut")
    find = bibfiles.Finder(lib).find
    assert find(str(secret)) is None and find(str(tmp_path / "link.pdf")) is None
    assert bibfiles.Finder(lib, str(lib.dropbox_root)).find("report.pdf") is None
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        imported(page, entry("nevo", "Measuring Market Power", "Nevo, Aviv"))
    [work] = works.load_all(lib)
    result = bibfiles.bring(lib, index.connect(lib), [
        {"work_id": work, "paths": [str(secret), str(tmp_path / "half.pdf"), "/etc/hosts"]}])
    assert result["copied"] == result["linked"] == 0 and len(result["refused"]) == 3
    assert not list(lib.absolute("Papers").glob("*"))


def test_library_bib_brings_its_own_pdfs_back(lib, tmp_path):
    """refs' own export, with paths relative to it, read on a new Mac."""
    pdf(tmp_path / "backup/Papers/nevo.pdf", "One")
    where, said = {}, ""
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        text = entry("nevo", "Measuring Market Power", "Nevo, Aviv", ":../Papers/nevo.pdf:PDF")
        where, said = imported(page, text, folder=tmp_path / "backup")
    assert list(where["found"]) == ["0"] and said.startswith("copied 1")
