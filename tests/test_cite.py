"""Finished references: what each style prints, and only what the record holds."""

import pytest
from fastapi.testclient import TestClient

from refs import cite, cli, config, index, keys, works
from refs.web.app import create_app

pytestmark = pytest.mark.generic_defaults
H = {"X-Refs": "1"}


def people(*names):
    return [{"given": given, "family": family} for given, family in names]


COLONIAL = {
    "title": "The Colonial Origins of Comparative Development: An Empirical Investigation",
    "authors": people(("Daron", "Acemoglu"), ("Simon", "Johnson"), ("James A", "Robinson")), "year": 2001,
    "venue": "The American Economic Review", "volume": "91", "issue": "5", "pages": "1369-1401",
    "type": "journal-article", "kind": "paper", "doi": "10.1257/aer.91.5.1369"}
NBER = {"title": "Sizing Up Corporate Restructuring in the COVID Crisis", "authors": people(("Robin", "Greenwood")),
        "year": 2020, "type": "report", "publisher": "National Bureau of Economic Research", "doi": "10.3386/w28104"}


def text(meta, style, **work):
    return cite.reference({"meta": meta, **work}, style)["text"]


def test_an_article_in_each_style():
    assert text(COLONIAL, "apa") == (
        "Acemoglu, D., Johnson, S., & Robinson, J. A. (2001). The colonial origins of comparative development: An "
        "empirical investigation. The American Economic Review, 91(5), 1369–1401. "
        "https://doi.org/10.1257/aer.91.5.1369")
    aer = ("Acemoglu, Daron, Simon Johnson, and James A. Robinson. 2001. “The Colonial Origins of Comparative "
           "Development: An Empirical Investigation.” American Economic Review 91 (5): 1369–401.")
    assert text(COLONIAL, "aer") == aer
    assert text(COLONIAL, "chicago") == aer + " https://doi.org/10.1257/aer.91.5.1369."


def test_italics_and_links_are_in_the_html_only():
    made = cite.reference({"meta": {**COLONIAL, "title": "Risk & Return <b>"}}, "apa")
    assert "<i>The American Economic Review</i>, <i>91</i>(5)" in made["html"]
    assert 'href="https://doi.org/10.1257/aer.91.5.1369">' in made["html"]
    assert "Risk &amp; return &lt;b&gt;" in made["html"] and "Risk & return <b>" in made["text"]
    made = cite.reference({"meta": COLONIAL}, "chicago")         # the period is not part of the link
    assert made["html"].endswith('1369">https://doi.org/10.1257/aer.91.5.1369</a>.')


@pytest.mark.parametrize("meta, apa, aer", [
    (NBER, "Sizing up corporate restructuring in the COVID crisis (NBER Working Paper No. 28104). National Bureau of "
           "Economic Research. https://doi.org/10.3386/w28104", "Crisis.” NBER Working Paper 28104."),
    ({"title": "Attention Is All You Need", "authors": people(("Ashish", "Vaswani")), "year": 2017, "venue": "arXiv",
      "type": "preprint", "doi": "10.48550/arxiv.1706.03762"},
     "Attention is all you need (arXiv:1706.03762). arXiv. https://doi.org/10.48550/arxiv.1706.03762",
     "Need.” Preprint, arXiv. https://doi.org/10.48550/arxiv.1706.03762."),
    ({"title": "Structural Holes", "authors": people(("Ronald S.", "Burt")), "year": 1992, "kind": "book",
      "publisher": "Harvard University Press (HUP)"},
     "Burt, R. S. (1992). Structural holes. Harvard University Press.",
     "Burt, Ronald S. 1992. Structural Holes. Harvard University Press."),
    ({"title": "Agglomeration Economies", "authors": people(("P.-P.", "Combes")), "year": 2015, "type": "book-chapter",
      "venue": "Handbook of Urban Economics", "pages": "247-348", "publisher": "Elsevier BV"},
     "Combes, P.-P. (2015). Agglomeration economies. In Handbook of urban economics (pp. 247–348). Elsevier.",
     "“Agglomeration Economies.” In Handbook of Urban Economics, 247–348. Elsevier."),
    ({"title": "Essays on Tax", "authors": people(("Ann", "Lee")), "year": 2011, "type": "dissertation",
      "publisher": "MIT"}, "Essays on tax [Doctoral dissertation, MIT].", "“Essays on Tax.” PhD diss., MIT."),
    ({"title": "Some Draft", "authors": [], "year": None, "kind": "paper"},
     "Some draft [Unpublished manuscript]. (n.d.).", "“Some Draft.” n.d. Unpublished manuscript."),
])
def test_other_kinds_of_work(meta, apa, aer):
    assert text(meta, "apa").endswith(apa)
    assert text(meta, "aer").endswith(aer)


def test_a_missing_field_is_left_out():
    bare = {**COLONIAL, "volume": None, "issue": None, "pages": None}
    assert "Economic Review. https" in text(bare, "apa")
    assert text(bare, "aer").endswith("American Economic Review. https://doi.org/10.1257/aer.91.5.1369.")
    assert "Review 91: 1369" in text({**COLONIAL, "issue": None}, "aer")


def test_a_registry_title_loses_its_stray_colon():
    assert "“Prices.” American" in text({**COLONIAL, "title": "Prices:"}, "aer")


def test_how_many_authors_are_listed():
    def listed(n, style):
        return text({**COLONIAL, "authors": people(*((f"G{i}", f"Name{i}") for i in range(1, n + 1)))}, style)
    assert "Name19, G., . . . Name21, G. (" in listed(21, "apa") and "Name20" not in listed(21, "apa")
    assert "Name19, G., & Name20, G. (" in listed(20, "apa")
    assert "and G6 Name6. 2001" in listed(6, "chicago") and "G3 Name3, et al. 2001" in listed(7, "chicago")
    assert "and G10 Name10. 2001" in listed(10, "aer") and "G7 Name7, et al. 2001" in listed(11, "aer")


@pytest.mark.parametrize("given, family, apa, chicago", [
    ("Jean-Paul", "Sartre", "Sartre, J.-P.", "Sartre, Jean-Paul"), ("J.-P.", "Sartre", "Sartre, J.-P.", "Sartre, J.-P."),
    ("J.B.", "Say", "Say, J. B.", "Say, J.B."), ("Roland G., Jr.", "Fryer", "Fryer, R. G., Jr.", "Fryer, Roland G., Jr."),
    ("Ludwig van", "Beethoven", "Beethoven, L. van", "Beethoven, Ludwig van"), ("", "World Bank", "World Bank", "World Bank"),
    ("Élodie", "Dupont", "Dupont, É.", "Dupont, Élodie"),
])
def test_names(given, family, apa, chicago):
    authors = people((given, family))
    assert cite._authors_apa(authors) == apa and cite._authors_chicago(authors, 6, 3) == chicago


@pytest.mark.parametrize("raw, full, short", [
    ("1369-1401", "1369–1401", "1369–401"), ("1369–95", "1369–1395", "1369–95"), ("71-72", "71–72", "71–72"),
    ("100-104", "100–104", "100–104"), ("101-108", "101–108", "101–8"), ("321-328", "321–328", "321–28"),
    ("1002-1046", "1002–1046", "1002–46"), ("498-532", "498–532", "498–532"), ("S11-S45", "S11–S45", "S11–S45"),
    ("841", "841", "841"), ("104236", "104236", "104236"), (None, "", ""),
])
def test_page_ranges(raw, full, short):
    assert cite._pages(raw, short=False) == full and cite._pages(raw, short=True) == short


@pytest.mark.parametrize("title, sentence, headline", [
    ("Evidence From New York and the United States: The Case of Medicare Part A",
     "Evidence from New York and the United States: The case of Medicare Part A", None),
    ("Do Banks Matter? Evidence From Kenya", "Do banks matter? Evidence from Kenya", None),
    ("The Ready-to-Eat Cereal Industry and COVID-19", "The ready-to-eat cereal industry and COVID-19", None),
    ("Incomplete contracts and control in Norway", None, "Incomplete Contracts and Control in Norway"),
    ("THE MARKET FOR LEMONS IN US CITIES", "The market for lemons in US cities", "The Market for Lemons in US Cities"),
    ("Der Einfluss der Steuern und Abgaben", None, None),          # German keeps its own capitals
])
def test_titles_take_the_case_of_the_style(title, sentence, headline):
    assert cite._recase(title, True, {}) == (sentence or title)
    assert cite._recase(title, False, {}) == (headline or title)


def test_a_name_the_description_capitalises_stays_a_name():
    meta = {**COLONIAL, "title": "The Demand for Vioxx and Other Painkillers"}
    assert "demand for Vioxx and other painkillers" in text(meta, "apa", description="Studies how Vioxx sold.")


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    (tmp_path / "config.toml").write_text('roots = ["Papers"]\ndump = "Papers"\n')
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(keys, "get_api_key", lambda *_: None)
    cfg = config.load()
    ids = [works.create_stub(cfg, record, None)["id"] for record in (NBER, COLONIAL)]
    with index.connect(cfg) as conn:
        index.refresh_derived(cfg, conn)
        conn.commit()
    return cfg, ids


def test_the_page_gets_each_style_and_a_sorted_list(lib):
    cfg, ids = lib
    with TestClient(create_app(watch=False), base_url="http://localhost") as page:
        shown = page.get(f"/api/work/{ids[1]}").json()["citations"]
        assert set(shown) == {"apa", "chicago", "aer"} and shown["aer"]["text"].startswith("Acemoglu, Daron")
        both = page.post("/api/citations", json={"style": "aer", "work_ids": [*ids, "gone"]}, headers=H).json()
        assert both["count"] == 2 and both["html"].count("<p>") == 2
        assert [t.split(",")[0] for t in both["text"].split("\n\n")] == ["Acemoglu", "Greenwood"]
        assert page.post("/api/citations", json={"style": "mla", "work_ids": ids}, headers=H).status_code == 400


def test_the_command_prints_one(lib, capsys):
    assert cli.main(["cite", "colonial", "--style", "aer"]) == 0
    assert capsys.readouterr().out.strip() == text(COLONIAL, "aer")
