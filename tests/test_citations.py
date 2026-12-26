"""A citation you can trust: .bib files read right (accents, your keys, who was
checked), BibTeX written right, and registries that fail without losing anything."""

import dataclasses

import httpx
import pytest
from fastapi.testclient import TestClient

from refs import batch, bib, capture, cli, config, index, ingest, keys, latex, notes, pipeline, records, resolve
from refs import updates, works
from refs.web.app import create_app

import pdfs

pytestmark = pytest.mark.generic_defaults
H = {"X-Refs": "1"}
CROSSREF, OPENALEX = "api.crossref.org", "api.openalex.org"


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (tmp_path / "config.toml").write_text(f'roots = ["Papers"]\ndump = "Papers"\nobsidian_vault = "{vault}"\n')
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(keys, "get_api_key", lambda *_: None)
    return config.load()


@pytest.fixture
def web(tmp_path, monkeypatch):
    """Registries played by `web.answer(request)`; `web.asked` lists the requests."""
    cache = tmp_path / "cache" / "http"
    monkeypatch.setattr(resolve, "CACHE_DIR", cache)
    monkeypatch.setattr(resolve, "_BLOCK_FILE", tmp_path / "cache" / "registry-blocks.json")
    for name, value in {"_cache_dir_ready": False, "_block_cache": (None, {}), "_pause": {}, "_resting": {},
                        "_last_trouble": {}, "_next_allowed": {}, "_DEFAULT_PAUSE": 0.0}.items():
        monkeypatch.setattr(resolve, name, value)
    monkeypatch.setattr(resolve.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(keys, "get_openalex_key", lambda: None)

    class Web:
        asked: list = []
        answer = staticmethod(lambda request: httpx.Response(404))

    fake = Web()
    fake.asked = []

    def handle(request):
        fake.asked.append(request)
        return fake.answer(request)

    monkeypatch.setattr(resolve, "_http_client", httpx.Client(transport=httpx.MockTransport(handle)))
    return fake


def crossref(**fields):
    return {"type": "journal-article", "title": ["Measuring Market Power in the Ready-to-Eat Cereal Industry"],
            "author": [{"given": "Aviv", "family": "Nevo"}], "container-title": ["Econometrica"], "DOI": "10.1/cereal",
            "published-print": {"date-parts": [[2001]]}, **fields}


def found(*items):
    return httpx.Response(200, json={"message": {"items": list(items)}})


def offline(request):
    raise httpx.ConnectError("no network")


NEVO = """@article{Nevo2001, author = {Nevo, Aviv}, year = 2001, journal = {Econometrica},
  title = {Measuring Market Power in the Ready-to-Eat Cereal Industry}}"""


# --- reading a .bib file -------------------------------------------------------------

@pytest.mark.parametrize("tex, plain", [
    (r"Garc{\'\i}a", "García"), (r"Garc\'{\i}a", "García"), (r"G{\"o}del", "Gödel"), (r"M{\"{u}}ller", "Müller"),
    (r"{\O}konomie", "Økonomie"), (r"Fran\c{c}ois", "François"), (r"Erd\H os", "Erdős"), (r"Stra{\ss}e", "Straße"),
    (r"The {E}ffect of \emph{Tax} \& Spending", "The Effect of Tax & Spending"), ("Pages~1--2", "Pages 1–2"),
    (r"On $x_{1}$ and \textit{y}", "On $x_{1}$ and y"), ("Costs of $5", "Costs of $5"), (r"broken {\'", "broken"),
])
def test_latex_becomes_plain_text(tex, plain):
    assert latex.decode(tex) == plain


def test_a_bib_entry_is_read_whole():
    [oecd, garcia] = batch.parse_bibtex(r"""
    @string{oup = "Oxford University Press"}
    @comment{not an entry}
    @book{oecd19, author = {{Organisation for Economic Co-operation and Development} and Ludwig van Beethoven and others},
      title = "{\"O}konomie" # " Today", publisher = oup, date = {2019-05-01}}
    @inproceedings{gar, author = "Garc{\'\i}a, Jos{\'e} and Kenneth {Scott Morton}", title = {Ice {Cream}},
      booktitle = {Proc. of {EC}}, pages = {1 -- 9}, doi = {https://doi.org/10.1000/A\_b}, year = 2011}
    """)
    assert oecd["authors"] == [{"given": "", "family": "Organisation for Economic Co-operation and Development"},
                               {"given": "Ludwig", "family": "van Beethoven"}]
    assert (oecd["title"], oecd["publisher"], oecd["year"]) == ("Ökonomie Today", "Oxford University Press", 2019)
    assert garcia["authors"] == [{"given": "José", "family": "García"}, {"given": "Kenneth", "family": "Scott Morton"}]
    assert garcia["ids"] == {"doi": "10.1000/a_b"} and garcia["pages"] == "1-9" and garcia["key"] == "gar"
    assert (garcia["type"], garcia["venue"]) == ("proceedings-article", "Proc. of EC")


def test_an_entry_matches_however_its_accents_are_written():
    entries = bib.read_entries(r"@article{a, title = {{\"O}konomie der Garc{\'{\i}}a}, doi={http://dx.doi.org/10.1/X}}")
    assert entries == [{"key": "a", "doi": "10.1/x", "title": bib._norm_title("Ökonomie der García")}]


# --- importing it: your keys, and what was checked --------------------------------------

def import_bib(cfg, text, **kw):
    with index.connect(cfg) as conn:
        preview = batch.preview(cfg, conn, batch.parse_input(text), **kw)
        batch.commit(cfg, conn, preview["items"])
    return preview, {w["citekey"]: w for w in works.load_all(cfg).values()}


def test_only_what_a_registry_confirmed_is_verified(lib, web):
    web.answer = lambda r: (found(crossref()) if "Cereal" in str(r.url) else found()) if r.url.host == CROSSREF \
        else httpx.Response(200, json={"results": []})
    preview, by_key = import_bib(lib, NEVO + r"@unpublished{gar, author={Garc{\'\i}a, J.}, title={Unheard Of}, year=2011}")
    assert [i["checked"] for i in preview["items"]] == [True, False] and preview["trouble"] == []
    assert by_key["Nevo2001"]["meta"]["status"] == "verified" and by_key["Nevo2001"]["meta"]["doi"] == "10.1/cereal"
    assert by_key["gar"]["meta"]["status"] == "imported" and by_key["gar"]["meta"]["authors"][0]["family"] == "García"


def test_your_keys_are_kept_unless_taken(lib):
    _, first = import_bib(lib, NEVO, resolve_online=False)
    assert set(first) == {"Nevo2001"}
    preview, after = import_bib(lib, "@article{nevo2001, author={Aviv Nevo}, title={Another Paper}, year=2001}"
                                + NEVO.replace("{Nevo2001,", "{cereal,"), resolve_online=False)
    assert set(after) == {"Nevo2001", "nevo2001another"}             # one name on a Mac's disk, so not both
    assert "taken" in preview["items"][0]["note"] and preview["items"][1]["status"] == "existing"
    assert after["Nevo2001"]["aliases"] == ["cereal"]                # its other key finds it too
    with index.connect(lib) as conn:
        assert [r["citekey"] for r in index.search(conn, ["cereal"], {}, limit=None)] == ["Nevo2001"]


def test_a_key_with_slashes_still_has_a_note(lib):
    _, by_key = import_bib(lib, NEVO.replace("Nevo2001", "DBLP:journals/ecta/Nevo01"), resolve_online=False)
    work = by_key["DBLP:journals/ecta/Nevo01"]
    assert notes.write(lib, work, "Good.", "")["exists"]
    assert notes.path_for(lib, work).parent == notes.folder(lib)
    assert notes.stem(work["citekey"]) in notes.existing_citekeys(lib) and notes.stem("berry1995automobile") == "berry1995automobile"
    with index.connect(lib) as conn:
        index.refresh_derived(lib, conn)
        assert index.search(conn, ["good"], {}, limit=None)


def test_a_doi_of_another_paper_is_not_believed(lib, web):
    other = crossref(title=["The Market for Lemons"], author=[{"family": "Akerlof"}], DOI="10.1/lemons")
    web.answer = lambda r: httpx.Response(200, json={"message": other}) if r.url.path.endswith("lemons") else (
        found() if r.url.host == CROSSREF else httpx.Response(200, json={"results": []}))
    preview, by_key = import_bib(lib, NEVO.replace("year =", "doi = {10.1/lemons}, year ="))
    assert "Lemons" in preview["items"][0]["note"]
    meta = by_key["Nevo2001"]["meta"]
    assert meta["title"].startswith("Measuring") and meta["doi"] is None and meta["status"] == "imported"


def test_offline_the_preview_says_so(lib, web):
    web.answer = offline
    preview, by_key = import_bib(lib, NEVO)
    assert preview["unasked"] == 1 and "could not reach Crossref" in preview["trouble"][0]
    assert by_key["Nevo2001"]["meta"]["status"] == "imported"


def test_entries_once_called_verified_are_corrected(lib):
    _, by_key = import_bib(lib, NEVO, resolve_online=False)
    work = by_key["Nevo2001"]
    work["meta"]["status"] = "verified"
    records.write_json(works.works_dir(lib) / f"{work['id']}.json", work)
    works.sync(lib)
    assert works.load_one(lib, work["id"])["meta"]["status"] == "imported"


# --- writing BibTeX ----------------------------------------------------------------------

def entry(**meta):
    return bib.entry({"citekey": "k", "meta": {"title": "T", "authors": [{"given": "A.", "family": "B"}], "year": 2020,
                                               "kind": "paper", **meta}})


def test_conference_papers_and_reports():
    text = entry(type="proceedings-article", venue="Proceedings of EC", pages="1-9", publisher="ACM")
    assert text.startswith("@inproceedings{") and "booktitle = {Proceedings of EC}" in text
    assert "= {1--9}" in text and "{ACM}" in text
    report = entry(type="report", venue="World Bank", issue="12")
    assert report.startswith("@techreport{") and "{World Bank}" in report and report.count("number") == 1
    assert entry(type="report", doi="10.3386/w123").count("National Bureau") == 1
    assert entry(type="article", venue="Econometrica").startswith("@article{")
    assert entry(type="posted-content").startswith("@unpublished{")


def test_an_organisation_stays_one_author():
    oecd = {"given": "", "family": "Organisation for Economic Co-operation and Development"}
    text = entry(authors=[oecd, {"given": "Fiona", "family": "Scott Morton"}, {"given": "", "family": "R&D"}])
    assert "{{Organisation for Economic Co-operation and Development} and Scott Morton, Fiona and R\\&D}" in text
    assert batch.parse_bibtex(text)[0]["authors"][0] == oecd


# --- registries in trouble ------------------------------------------------------------------

def test_an_openalex_error_keeps_the_crossref_match(web):
    draft = crossref(type="posted-content", **{"container-title": []})
    web.answer = lambda r: found(draft) if r.url.host == CROSSREF else httpx.Response(500)
    match, skipped = resolve.best_match(draft["title"][0], ["Nevo"], 2001, is_working_paper=True)
    assert match.record.doi == "10.1/cereal" and skipped == ["openalex"]
    asked = len(web.asked)
    resolve.best_match("Some Other Paper Entirely", ["Nevo"], 2001)      # it is left alone for a minute
    assert [r.url.host for r in web.asked[asked:]] == [CROSSREF]


def test_the_daily_limit_is_recognised_and_a_key_is_sent(web, monkeypatch):
    spent = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "7200"}
    web.answer = lambda r: httpx.Response(429, headers=spent)
    with pytest.raises(resolve.Unavailable, match="OpenAlex's usage limit"):
        resolve.search_openalex("cereal")
    assert len(web.asked) == 1 and 7000 < resolve.blocked_for(OPENALEX) <= 7200
    resolve.unblock(OPENALEX)
    # "Slow down" is not a used-up day: it is asked again.
    replies = iter([httpx.Response(429, headers={"retry-after": "1", "x-ratelimit-remaining": "0.05",
                                                 "x-ratelimit-reset": "7200"}),
                    httpx.Response(200, json={"results": []})])
    web.answer = lambda r: next(replies)
    monkeypatch.setattr(keys, "get_openalex_key", lambda: "oa-secret")
    assert resolve.search_openalex("cereal") == [] and not resolve.blocked_for(OPENALEX)
    assert web.asked[-1].headers["authorization"] == "Bearer oa-secret" and "secret" not in str(web.asked[-1].url)
    web.answer = lambda r: httpx.Response(404)
    resolve.by_doi("10.1/x")
    assert "authorization" not in web.asked[-1].headers                   # nobody else sees the key


def test_a_sign_in_page_is_not_taken_for_an_answer(web):
    web.answer = lambda r: httpx.Response(200, html="<html>Welcome to Hotel Wi-Fi")
    with pytest.raises(resolve.Unavailable, match="web page"):
        resolve.by_doi("10.1/cereal")
    web.answer = lambda r: httpx.Response(200, json={"message": crossref()})
    assert resolve.by_doi("10.1/cereal").year == 2001                     # and it was not remembered


def test_adding_a_doi_offline_says_why(lib, web, monkeypatch, capsys):
    web.answer = offline
    monkeypatch.setattr(capture, "download_first", lambda urls, folder: None)
    assert cli.main(["add", "10.1257/cereal"]) == 1
    said = capsys.readouterr().out
    assert said.startswith("Nothing was added: could not reach Crossref") and "Traceback" not in said
    client = TestClient(create_app(watch=False))
    _, by_key = import_bib(lib, NEVO, resolve_online=False)
    answer = client.post(f"/api/work/{by_key['Nevo2001']['id']}/doi", json={"doi": "10.1/cereal"}, headers=H)
    assert answer.status_code == 503 and "could not reach" in answer.json()["detail"]


def test_a_failed_check_for_published_versions_keeps_what_was_found(lib, web):
    import_bib(lib, NEVO.replace("@article", "@unpublished").replace("journal = {Econometrica},", ""), resolve_online=False)
    web.answer = lambda r: found(crossref()) if r.url.host == CROSSREF else httpx.Response(404)
    first = updates.check_all(lib)
    assert first["checked"] == 1 and len(first["items"]) == 1
    web.answer = offline
    second = updates.check_all(lib)
    assert (second["checked"], second["errors"]) == (0, 1) and "could not reach" in second["trouble"]
    assert second["items"] == first["items"]


def test_lookups_put_off_are_settled_later(lib, web):
    (lib.dropbox_root / "Papers" / "a.pdf").write_bytes(b"%PDF-1.4")
    from refs import llm, scan
    with index.connect(lib) as conn:
        scan.scan(lib, conn)
        file_hash = conn.execute("SELECT hash FROM paths").fetchone()[0]
        item = crossref()
        reading = llm.Reading(kind="paper", title=item["title"][0], appendix_to=None, year=2001, venue="Econometrica",
                              authors=[llm.Author(given="Aviv", family="Nevo")], volume=None, issue=None, pages=None,
                              is_working_paper=False, description=None, fields=[], methods=[], topics=[],
                              confidence="high", notes=None)
        read = {"hash": file_hash, "path": "Papers/a.pdf", "reading": reading.model_dump(),
                "pdf": {"pages": 1, "has_text": True, "ids": {}}}
        web.answer = lambda r: found() if r.url.host == CROSSREF else httpx.Response(
            429, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "7200"})
        assert pipeline.process_file(lib, None, file_hash, "Papers/a.pdf", previous=read)["pending"] == ["openalex"]
        assert ingest.look_up_again(lib, conn) == 0                       # the limit still holds
        resolve.unblock(OPENALEX)
        web.answer = lambda r: found() if r.url.host == CROSSREF else httpx.Response(200, json={"results": [{
            "title": item["title"][0], "type": "article", "publication_year": 2001, "doi": "https://doi.org/10.1/cereal",
            "primary_location": {"source": {"type": "journal", "display_name": "Econometrica"}},
            "authorships": [{"author": {"display_name": "Aviv Nevo"}}]}]})
        assert ingest.look_up_again(lib, conn) == 1
        assert records.load_read(lib, file_hash)["status"] == "verified"


def test_a_confidential_pdf_offline_does_not_stop_the_pass(lib, web):
    web.answer = offline
    (lib.dropbox_root / "Papers" / "w12345.pdf").write_bytes(pdfs.make(["A manuscript to referee"]))
    private = dataclasses.replace(lib, no_llm=["Papers"])
    read = pipeline.process_file(private, None, "h", "Papers/w12345.pdf")
    assert read["status"] == "confidential" and "could not reach Crossref" in read["issues"][0]


def test_the_openalex_key_is_stored_never_shown(lib, web, monkeypatch):
    stored = {}
    monkeypatch.setattr("keyring.set_password", lambda s, a, k: stored.update({a: k}))
    monkeypatch.setattr("keyring.delete_password", lambda s, a: stored.pop(a))
    monkeypatch.setattr(keys, "get_openalex_key", lambda: stored.get(keys.OPENALEX_ACCOUNT))
    monkeypatch.setattr(keys, "problem_with_openalex", lambda key: None if key.startswith("oa-") else "rejected")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    resolve._block(OPENALEX, 3600)
    client = TestClient(create_app(watch=False))
    assert client.get("/api/changes").json()["openalex"]["limited_until"]
    assert client.post("/api/settings/openalex-key", json={"key": "bad"}, headers=H).status_code == 400
    answer = client.post("/api/settings/openalex-key", json={"key": "oa-1234567"}, headers=H).json()["openalex"]
    assert answer["key"] == "set" and answer["limited_until"] is None     # a new key has its own allowance
    assert "oa-1234567" not in client.get("/api/settings").text
    client.post("/api/settings/openalex-key", json={"key": ""}, headers=H)
    assert stored == {} and client.get("/api/settings").json()["openalex"]["key"] == "missing"


# --- your version of a book stays --------------------------------------------------------

THOMPSON = """@book{thompson63, author = {Thompson, E. P.}, year = 1963, publisher = {Gollancz},
  title = {The Making of the English Working Class}}"""


@pytest.mark.parametrize("theirs", [
    {"type": "journal-article", "author": [{"given": "A.", "family": "Reviewer"}], "container-title": ["Past & Present"]},
    {"type": "journal-article", "author": [{"given": "E. P.", "family": "Thompson"}]},
])
def test_a_book_is_not_swapped_for_its_review(lib, web, theirs):
    record = crossref(**{"title": ["The Making of the English Working Class"], "DOI": "10.1/review",
                         "published-print": {"date-parts": [[1963]]}, **theirs})
    web.answer = lambda r: found(record) if r.url.host == CROSSREF else httpx.Response(200, json={"results": []})
    _, by_key = import_bib(lib, THOMPSON)
    meta = by_key["thompson63"]["meta"]
    assert (meta["type"], meta["doi"], meta["publisher"], meta["year"]) == ("book", None, "Gollancz", 1963)
    assert meta["authors"][0]["family"] == "Thompson"


def test_a_reprint_is_said_and_your_year_is_kept(lib, web):
    record = crossref(type="book", title=["The Making of the English Working Class"], DOI="10.1/reprint",
                      author=[{"given": "E. P.", "family": "Thompson"}], **{"published-print": {"date-parts": [[2002]]}})
    web.answer = lambda r: httpx.Response(200, json={"message": record}) if "/works/10.1" in str(r.url) else (
        found(record) if r.url.host == CROSSREF else httpx.Response(200, json={"results": []}))
    preview, by_key = import_bib(lib, THOMPSON.replace("year =", "doi = {10.1/reprint}, year ="))
    assert "from 2002" in preview["items"][0]["note"] and by_key["thompson63"]["meta"]["year"] == 1963


def test_the_end_of_a_page_range_is_kept(lib, web):
    web.answer = lambda r: found(crossref(page="307")) if r.url.host == CROSSREF else httpx.Response(200, json={"results": []})
    _, by_key = import_bib(lib, NEVO.replace("year =", "pages = {307--342}, year ="))
    assert by_key["Nevo2001"]["meta"]["pages"] == "307-342" and by_key["Nevo2001"]["meta"]["doi"] == "10.1/cereal"


MISC = r"""
@misc{pre, author={Lee, Ann}, title={A Preprint}, year=2020, eprint={2001.00001}, archivePrefix={arXiv}}
@online{web, author={{Destatis}}, title={Population}, year=2021, url={https://example.org/pop}}
@misc{box, author={Lee, Ann}, title={Letters}, year=1925, howpublished={Bundesarchiv, R 43/1234}}
@techreport{wp, author={Lee, Ann}, title={A Working Paper}, year=2019, institution={NBER Working Paper Series}}
"""


def test_preprints_websites_and_archives_go_by_their_names(lib, web):
    from refs import ris, venues
    _, by_key = import_bib(lib, MISC, resolve_online=False)
    natures = {key: venues.nature(work["meta"]) for key, work in by_key.items()}
    assert natures == {"pre": "preprint", "web": "website", "box": "archive document", "wp": "working paper"}
    assert bib.entry(by_key["box"]).startswith("@misc{box,") and "Bundesarchiv" in bib.entry(by_key["box"])
    assert bib.entry(by_key["wp"]).startswith("@techreport{")
    assert ris.entry(by_key["web"]).startswith("TY  - ELEC") and ris.entry(by_key["box"]).startswith("TY  - MANSCPT")


# --- finding a paper by what you typed -----------------------------------------------------

@pytest.mark.parametrize("text, isbn", [
    ("978-0-521-29499-7", "9780521294997"), ("ISBN 0 521 29499 1", "0521294991"), ("080442957X", "080442957X"),
    ("978-0-521-29499-8", None), ("0521294992", None), ("States and Social Revolutions 1979", None),
])
def test_an_isbn_is_known_by_its_last_digit(text, isbn):
    assert resolve.isbn_in(text) == isbn


def test_an_isbn_lists_the_book_before_its_chapters(web):
    web.answer = lambda r: found(crossref(type="book-chapter", title=["Preface"]), crossref(type="book", title=["The Book"]))
    assert [r.title for r in resolve.candidates("9780521294997")[0]] == ["The Book", "Preface"]
    assert "isbn" in str(web.asked[0].url)


def test_a_title_search_goes_on_when_one_registry_fails(web):
    web.answer = lambda r: found(crossref(), crossref(title=["Something Else Entirely"], DOI="10.1/other")) \
        if r.url.host == CROSSREF else httpx.Response(503)
    records_found, trouble = resolve.candidates("market power cereal nevo")
    assert [r.doi for r in records_found] == ["10.1/cereal"] and len(trouble) == 1
    web.answer = offline
    with pytest.raises(resolve.Unavailable):
        resolve.candidates("another title altogether")


def test_a_pubmed_number_leads_to_crossrefs_record(web):
    web.answer = lambda r: httpx.Response(200, json={"message": crossref()}) if r.url.host == CROSSREF else httpx.Response(
        200, json={"title": "x", "doi": "https://doi.org/10.1/cereal", "type": "article", "authorships": []})
    record, via = resolve.by_ids({"pmid": "19621072"})
    assert record.doi == "10.1/cereal" and record.source == "crossref" and via == "pmid"
