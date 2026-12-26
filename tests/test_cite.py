"""Finished references: what each style prints, and only what the record holds."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refs import cite, cli, config, index, journals, keys, works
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


BOOK = {"title": "Structural Holes: The Social Structure", "authors": people(("Ronald S.", "Burt")), "year": 1992,
        "kind": "book", "publisher": "Harvard University Press (HUP)"}
CHAPTER = {"title": "Agglomeration Economies", "authors": people(("P.-P.", "Combes")), "year": 2015, "type": "book-chapter",
           "venue": "Handbook of Urban Economics", "pages": "247-248", "publisher": "Elsevier BV", "doi": "10.1/c"}
THESIS = {"title": "Essays on Tax", "authors": people(("Ann", "Lee")), "year": 2011, "type": "dissertation", "publisher": "MIT"}
ARXIV = {"title": "Attention Is All You Need", "authors": people(("Ashish", "Vaswani")), "year": 2017, "venue": "arXiv",
         "type": "preprint", "doi": "10.48550/arxiv.1706.03762"}
DRAFT = {"title": "Some Draft", "authors": [], "year": None, "kind": "paper"}
_COLONIAL = "“The Colonial Origins of Comparative Development: An Empirical Investigation"


# Compared with what citeproc-js prints with the official CSL files (December 2026). Differences on purpose: a footnote
# leaves out the article's page range, MLA shortens "University Press", and Vancouver keeps a subtitle in lowercase.
@pytest.mark.parametrize("style, meta, expected", [
    ("chicago-bibliography", COLONIAL, f"Acemoglu, Daron, Simon Johnson, and James A. Robinson. {_COLONIAL}.” American "
     "Economic Review 91, no. 5 (2001): 1369–401. https://doi.org/10.1257/aer.91.5.1369."),
    ("chicago-bibliography", BOOK, "Burt, Ronald S. Structural Holes: The Social Structure. Harvard University Press, 1992."),
    ("chicago-bibliography", CHAPTER, "Combes, P.-P. “Agglomeration Economies.” In Handbook of Urban Economics. Elsevier, "
     "2015. https://doi.org/10.1/c."),
    ("chicago-bibliography", THESIS, "Lee, Ann. “Essays on Tax.” PhD diss., MIT, 2011."),
    ("chicago-bibliography", NBER, "Greenwood, Robin. “Sizing Up Corporate Restructuring in the COVID Crisis.” NBER Working "
     "Paper No. 28104. National Bureau of Economic Research, 2020. https://doi.org/10.3386/w28104."),
    ("chicago-bibliography", DRAFT, "“Some Draft.” Unpublished manuscript, n.d."),
    ("chicago-footnote", COLONIAL, f"Daron Acemoglu et al., {_COLONIAL},” American Economic Review 91, no. 5 (2001), "
     "https://doi.org/10.1257/aer.91.5.1369."),
    ("chicago-footnote", BOOK, "Ronald S. Burt, Structural Holes: The Social Structure (Harvard University Press, 1992)."),
    ("chicago-footnote", CHAPTER, "P.-P. Combes, “Agglomeration Economies,” in Handbook of Urban Economics (Elsevier, 2015), "
     "https://doi.org/10.1/c."),
    ("chicago-footnote", THESIS, "Ann Lee, “Essays on Tax” (PhD diss., MIT, 2011)."),
    ("chicago-footnote", ARXIV, "Ashish Vaswani, “Attention Is All You Need,” preprint, arXiv, 2017, "
     "https://doi.org/10.48550/arxiv.1706.03762."),
    ("chicago-footnote", DRAFT, "“Some Draft” (unpublished manuscript, n.d.)."),
    ("mla", COLONIAL, f"Acemoglu, Daron, et al. {_COLONIAL}.” The American Economic Review, vol. 91, no. 5, 2001, "
     "pp. 1369–401, https://doi.org/10.1257/aer.91.5.1369."),
    ("mla", BOOK, "Burt, Ronald S. Structural Holes: The Social Structure. Harvard UP, 1992."),
    ("mla", CHAPTER, "Combes, P.-P. “Agglomeration Economies.” Handbook of Urban Economics, Elsevier, 2015, pp. 247–48, "
     "https://doi.org/10.1/c."),
    ("mla", THESIS, "Lee, Ann. Essays on Tax. 2011. MIT, PhD dissertation."),
    ("mla", NBER, "Greenwood, Robin. Sizing Up Corporate Restructuring in the COVID Crisis. NBER Working Paper no. 28104, "
     "National Bureau of Economic Research, 2020, https://doi.org/10.3386/w28104."),
    ("mla", DRAFT, "“Some Draft.” Unpublished manuscript."),
    ("vancouver", COLONIAL, "Acemoglu D, Johnson S, Robinson JA. The colonial origins of comparative development: an "
     "empirical investigation. Am Econ Rev. 2001;91(5):1369-401. doi: 10.1257/aer.91.5.1369"),
    ("vancouver", BOOK, "Burt RS. Structural holes: the social structure. Harvard University Press; 1992."),
    ("vancouver", CHAPTER, "Combes PP. Agglomeration economies. In: Handbook of urban economics. Elsevier; 2015. p. 247-8. "
     "doi: 10.1/c"),
    ("vancouver", THESIS, "Lee A. Essays on tax [dissertation]. MIT; 2011."),
    ("vancouver", NBER, "Greenwood R. Sizing up corporate restructuring in the COVID crisis. National Bureau of Economic "
     "Research; 2020. (NBER Working Paper; no. 28104). doi: 10.3386/w28104"),
    ("vancouver", ARXIV, "Vaswani A. Attention is all you need. arXiv:1706.03762 [Preprint]. 2017. "
     "doi: 10.48550/arxiv.1706.03762"),
    ("ieee", COLONIAL, "D. Acemoglu, S. Johnson, and J. A. Robinson, “The colonial origins of comparative development: An "
     "empirical investigation,” Am. Econ. Rev., vol. 91, no. 5, pp. 1369–1401, 2001, doi: 10.1257/aer.91.5.1369."),
    ("ieee", BOOK, "R. S. Burt, Structural Holes: The Social Structure. Harvard University Press, 1992."),
    ("ieee", CHAPTER, "P.-P. Combes, “Agglomeration economies,” in Handbook of Urban Economics. Elsevier, 2015, pp. 247–248, "
     "doi: 10.1/c."),
    ("ieee", THESIS, "A. Lee, “Essays on tax,” Ph.D. dissertation, MIT, 2011."),
    ("ieee", NBER, "R. Greenwood, “Sizing up corporate restructuring in the COVID crisis,” National Bureau of Economic "
     "Research, NBER Working Paper 28104, 2020, doi: 10.3386/w28104."),
    ("ieee", ARXIV, "A. Vaswani, “Attention is all you need,” 2017, arXiv:1706.03762."),
])
def test_the_styles_of_other_fields(style, meta, expected):
    assert text(meta, style) == expected


def test_a_question_ends_a_title_in_each_style():
    asked = {**COLONIAL, "title": "Do Banks Matter?", "authors": people(("Ann", "Lee")), "doi": None}
    assert "“Do Banks Matter?,” American" in text(asked, "chicago-footnote")
    assert "“Do Banks Matter?” " in text(asked, "mla") and "“Do banks matter?” Am." in text(asked, "ieee")
    assert "Do banks matter? Am Econ" in text(asked, "vancouver")
    two = {**asked, "title": "Do Banks Matter? Evidence From Kenya: A Test"}
    assert "Do banks matter? Evidence from Kenya: a test." in text(two, "vancouver")


def test_an_online_article_has_a_number_not_pages():
    online = {**COLONIAL, "pages": "e104236"}
    assert "2001, article e104236, https" in text(online, "mla") and "Art. no. e104236, 2001" in text(online, "ieee")
    assert "(5):e104236." in text(online, "vancouver") and "p. 841, 2001" in text({**online, "pages": "841"}, "ieee")


def test_a_website_ends_with_its_address():
    page = {"title": "Working Hours", "authors": people(("Ann", "Lee")), "year": 2017, "venue": "Our World in Data",
            "type": "webpage", "kind": "paper"}
    user = {"source_url": "https://example.com/hours"}
    assert text(page, "ieee", user=user).endswith("Data, 2017. [Online]. Available: https://example.com/hours")
    assert text(page, "vancouver", user=user) == (
        "Lee A. Working hours [Internet]. Our World in Data; 2017. Available from: https://example.com/hours")
    assert text(page, "mla", user=user).endswith("Our World in Data, 2017, https://example.com/hours.")


@pytest.mark.parametrize("title, dotted, plain", [
    ("The Quarterly Journal of Economics", "Q. J. Econ.", "Q J Econ"), ("The Lancet", "Lancet", "Lancet"),
    ("New England Journal of Medicine", "N. Engl. J. Med.", "N Engl J Med"), ("Past & Present", "Past Present", "Past Present"),
    ("American Economic Journal: Applied Economics", "Am. Econ. J. Appl. Econ.", "Am Econ J Appl Econ"),
    ("Science", "Science", "Science"), ("Journal of Unlisted Things", "Journal of Unlisted Things", "Journal of Unlisted Things"),
])
def test_journals_are_shortened_only_as_listed(title, dotted, plain):
    assert journals.abbreviated(title, dots=True) == dotted and journals.abbreviated(title, dots=False) == plain


def test_the_page_and_the_command_offer_the_same_styles(lib):
    js = (Path(cite.__file__).parent / "web/static/js/cite.js").read_text()
    block = re.search(r"CITE_STYLES = \{(.*?)\};", js, re.S)[1]
    offered = re.findall(r'"?([\w-]+)"?: ("[^"]+")', block)
    assert [(key, json.loads(name)) for key, name in offered] == list(cite.STYLES.items())
    for style in cite.STYLES:
        assert cli.main(["cite", "colonial", "--style", style]) == 0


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
    assert "and G6 Name6. “" in listed(6, "chicago-bibliography") and "G3 Name3, et al. “" in listed(7, "chicago-bibliography")
    assert "G1 Name1 and G2 Name2, “" in listed(2, "chicago-footnote") and "G1 Name1 et al., “" in listed(3, "chicago-footnote")
    assert "Name1, G1, and G2 Name2. “" in listed(2, "mla") and "Name1, G1, et al. “" in listed(3, "mla")
    assert "Name6 G. The" in listed(6, "vancouver") and "Name6 G, et al. The" in listed(7, "vancouver")
    assert "and G. Name6, “" in listed(6, "ieee") and "G. Name1 et al., “" in listed(7, "ieee")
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
    (tmp_path / "config.toml").write_text('library = "Papers"\n')
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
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
        assert list(shown) == list(cite.STYLES) and shown["aer"]["text"].startswith("Acemoglu, Daron")
        both = page.post("/api/citations", json={"style": "aer", "work_ids": [*ids, "gone"]}, headers=H).json()
        assert both["count"] == 2 and both["html"].count("<p>") == 2
        assert [t.split(",")[0] for t in both["text"].split("\n\n")] == ["Acemoglu", "Greenwood"]
        assert page.post("/api/citations", json={"style": "bluebook", "work_ids": ids}, headers=H).status_code == 400


def test_the_command_prints_one(lib, capsys):
    assert cli.main(["cite", "colonial", "--style", "aer"]) == 0
    assert capsys.readouterr().out.strip() == text(COLONIAL, "aer")
