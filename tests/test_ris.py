"""RIS files: read as databases and other programs write them, and written so
that what comes back is what went out."""

import pytest
from fastapi.testclient import TestClient

from refs import batch, cli, config, index, keys, ris, works
from refs.web.app import create_app

pytestmark = pytest.mark.generic_defaults
H = {"X-Refs": "1"}

# As Crossref writes it, but for the ID and the abstract.
BLP = """TY  - JOUR
DO  - 10.2307/2171802
UR  - http://dx.doi.org/10.2307/2171802
TI  - Automobile Prices in Market Equilibrium
T2  - Econometrica
AU  - Berry, Steven
AU  - Levinsohn, James
AU  - Pakes, Ariel
PY  - 1995
DA  - 1995/07
SP  - 841
EP  - 890
IS  - 4
VL  - 63
SN  - 0012-9682
ID  - BLP95
AB  - This paper develops techniques for empirically
analyzing demand and supply.
ER  - 
"""


def one(text):
    [item] = batch.parse_input(text)
    return item


def test_a_record_is_read_whole():
    item = one("\ufeff" + BLP.replace("\n", "\r\n"))
    assert [a["family"] for a in item["authors"]] == ["Berry", "Levinsohn", "Pakes"]
    assert (item["title"], item["venue"], item["year"]) == ("Automobile Prices in Market Equilibrium", "Econometrica", 1995)
    assert (item["volume"], item["issue"], item["pages"], item["key"]) == ("63", "4", "841-890", "BLP95")
    assert item["type"] == "journal-article" and item["ids"]["doi"] == "10.2307/2171802"
    assert item["abstract"].endswith("empirically analyzing demand and supply.")


def test_older_tags_notes_with_a_doi_and_no_end():
    first, second = batch.parse_input("""TY  - JOUR
A1  - King, Martin Luther, Jr.
A1  - World Bank
A1  - S. T. Berry
T1  - Beliefs &amp; <i>Growth</i> in C\u0327ankaya
JO  - J. Dev. Econ.
Y1  - 2004/03//
SP  - 11-29
M3  - doi: 10.1016/j.jdeveco.2003.01.001
N1  - Cited By :12
ID  - 12345
TY  - CHAP
AU  - Hart, Oliver
TI  - Theories of the Firm
BT  - Handbook of Organizations
ED  - Gibbons, Robert
PB  - Princeton""")
    assert first["authors"] == [{"given": "Martin Luther, Jr.", "family": "King"},
                                {"given": "", "family": "World Bank"}, {"given": "S. T.", "family": "Berry"}]
    assert first["title"] == "Beliefs & Growth in Çankaya" and first["venue"] == "J. Dev. Econ."
    assert (first["year"], first["pages"], first["key"]) == (2004, "11-29", None)
    assert first["ids"] == {"doi": "10.1016/j.jdeveco.2003.01.001"}
    assert (second["type"], second["venue"], second["publisher"]) == (
        "book-chapter", "Handbook of Organizations", "Princeton")
    assert [a["family"] for a in second["authors"]] == ["Hart"]


@pytest.mark.parametrize("given, kept", [
    ("Smith2020", True), ("berry1995automobile", True), ("BLP95", True),
    ("SMITH2020123", False), ("ref1", False), ("10.2307/2171802", False), ("2171802", False), ("rayyan-123456", False)])
def test_only_an_id_that_reads_like_a_key_is_one(given, kept):
    assert one(f"TY  - JOUR\nTI  - A\nID  - {given}\nER  - ")["key"] == (given if kept else None)


def people(*names):
    return [{"family": family, "given": given} for family, given in names]


@pytest.mark.parametrize("ris_type, meta", [
    ("JOUR", {"title": "Salience & Taxation: 5% of {it}", "type": "journal-article", "venue": "American Economic Review",
              "volume": "99", "issue": "4", "pages": "1145-1177", "doi": "10.1257/aer.99.4.1145"}),
    ("BOOK", {"title": "Mostly Harmless Econometrics", "type": "book", "publisher": "Princeton University Press"}),
    ("CHAP", {"title": "Theories of the Firm", "type": "book-chapter", "venue": "Handbook of Organizations",
              "pages": "10-20", "publisher": "Princeton"}),
    ("CONF", {"title": "Attention Is All You Need", "type": "proceedings-article", "venue": "NeurIPS"}),
    ("THES", {"title": "Essays", "type": "dissertation", "venue": "MIT"}),
    ("RPRT", {"title": "Poverty", "type": "report", "venue": "Policy Research Working Paper", "issue": "9412",
              "publisher": "World Bank"}),
    ("RPRT", {"title": "Outlook", "type": "report", "venue": "OECD"}),
    ("UNPB", {"title": "A Draft", "type": "posted-content"}),
])
def test_what_goes_out_comes_back(ris_type, meta):
    meta = {**meta, "year": 2009, "authors": people(("Chetty", "Raj"), ("Łoś-Ñandú", "Zoë"), ("World Bank", ""))}
    text = ris.entry({"citekey": "chetty2009x", "meta": meta})
    assert text.startswith(f"TY  - {ris_type}\n") and text.endswith("\nER  - \n")
    back = one(text)
    assert back["key"] == "chetty2009x" and back["ids"].get("doi") == meta.get("doi")
    for name in ("title", "authors", "year", "venue", "volume", "issue", "pages", "publisher", "type"):
        assert back[name] == meta.get(name), name


def test_an_nber_paper_has_its_series_and_number():
    text = ris.entry({"citekey": "k", "meta": {"title": "T", "type": "report", "doi": "10.3386/w8010",
                                               "publisher": "National Bureau of Economic Research"}})
    assert "T2  - NBER Working Paper\nSN  - 8010\nPB  - National Bureau of Economic Research\n" in text


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    (tmp_path / "config.toml").write_text('library = "Papers"\n')
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(keys, "get_api_key", lambda *_: None)
    return config.load()


def test_in_through_the_page_and_out_again(lib, tmp_path, capsys):
    other = "\nTY  - JOUR\nTI  - Measuring Market Power\nAU  - Nevo, Aviv\nPY  - 2001\nID  - 77\nER  - \n"
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        seen = page.post("/api/import/preview", json={"text": BLP + other, "resolve_online": False}, headers=H).json()
        assert [i["checked"] for i in seen["items"]] == [False, False]
        page.post("/api/import/commit", json={"items": seen["items"], "collection_name": "219a/io",
                                              "download_oa": False}, headers=H)
        again = page.post("/api/import/preview", json={"text": BLP, "resolve_online": False}, headers=H).json()
        assert again["counts"]["existing"] == 1
        saved = {w["citekey"]: w for w in works.load_all(lib).values()}
        assert set(saved) == {"BLP95", "nevo2001measuring"}
        assert saved["BLP95"]["meta"]["status"] == "imported" and "demand and supply" in saved["BLP95"]["description"]

        whole = page.post("/api/ris", json={"name": "219a/io"}, headers=H).json()
        assert (whole["count"], whole["filename"]) == (2, "219a-io.ris")
        assert [i["key"] for i in batch.parse_input(whole["ris"])] == ["BLP95", "nevo2001measuring"]
        single = page.post("/api/ris", json={"work_ids": [saved["BLP95"]["id"], "gone"]}, headers=H).json()
        assert (single["count"], single["filename"]) == (1, "BLP95.ris")

    out = tmp_path / "all.ris"
    assert cli.main(["ris", "--library", "--out", str(out)]) == 0
    assert out.read_bytes().count(b"ER  - \r\n") == 2
    assert cli.main(["ris", "--library", "--out", str(out)]) == 2         # never over an existing file
    capsys.readouterr()
    assert cli.main(["ris", "#219a"]) == 0
    assert capsys.readouterr().out.count("TY  - JOUR") == 2
