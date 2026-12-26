"""The first run without surprises: papers identified without an API key, PDFs
that are not identified shown, refused folders said, nothing written too early."""

import dataclasses
import errno
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from refs import access, cli, config, index, ingest, keys, llm, onboarding, pipeline, records, resolve, scan, works
from refs.watch import Watcher
from refs.web.app import create_app

import pdfs

pytestmark = pytest.mark.generic_defaults
H = {"X-Refs": "1"}

BLP = resolve.Record(
    title="Automobile Prices in Market Equilibrium", year=1995, venue="Econometrica", type="journal-article",
    authors=[{"given": "Steven", "family": "Berry"}, {"given": "James", "family": "Levinsohn"},
             {"given": "Ariel", "family": "Pakes"}], doi="10.2307/2171802", source="crossref")
FILLER = "We develop techniques for empirically analyzing demand and supply in differentiated products markets. " * 4


def pdf(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdfs.make([text]))


@pytest.fixture
def mac(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    (root / "papers-dump").mkdir()
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "support" / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(keys, "get_api_key", lambda *_: None)
    monkeypatch.setattr("refs.updates.load", lambda *a, **k: {"items": []})
    asked = []

    def by_ids(ids, refresh=False):
        asked.append(dict(ids))
        return (BLP, "doi") if ids.get("doi") == BLP.doi else (None, None)

    monkeypatch.setattr(resolve, "by_ids", by_ids)
    monkeypatch.setattr(resolve, "best_match", lambda *a, **k: (None, []))
    mac.root, mac.asked, mac.tmp = root, asked, tmp_path
    return mac


def setup(mac, auto="all"):
    (mac.tmp / "config.toml").write_text(f'library = "papers-dump"\nother_folders = ["Papers"]\nauto_process = "{auto}"\n')
    return config.load()


PAPER = f"Econometrica, Vol. 63\nAUTOMOBILE PRICES IN MARKET EQUILIBRIUM\nBY STEVEN BERRY, JAMES LEVINSOHN, AND ARIEL PAKES\n{FILLER}\ndoi: {BLP.doi}"


def identify(mac, text, name="x.pdf", **kw):
    pdf(mac.root / "Papers" / name, text)
    return pipeline.identify(setup(mac), "h", f"Papers/{name}", **kw)


# --- identifying without a key ---------------------------------------------------------

def test_a_printed_doi_identifies_a_paper(mac):
    read, why = identify(mac, PAPER)
    assert why is None and read["status"] == "verified" and pipeline.by_identifier(read)
    assert read["reading"]["kind"] == "paper" and read["usage"] == {}
    [work] = [works.load_all(config.load())[w] for w in works.sync(config.load()).values()]
    assert work["citekey"] == "berry1995automobile" and work["meta"]["doi"] == BLP.doi


@pytest.mark.parametrize("text", [
    f"A NEW THEORY OF SOMETHING ELSE\nJane Doe\n{FILLER}\nSee Berry et al., doi: {BLP.doi}",       # cites it
    f"COMMENT ON AUTOMOBILE PRICES IN MARKET EQUILIBRIUM\nJane Doe\n{FILLER} Berry {BLP.doi}",     # answers it
    f"ECON 220 SYLLABUS\nAutomobile Prices in Market Equilibrium, Berry\n{FILLER} {BLP.doi}",       # lists it
    f"READINGS\nAutomobile Prices in Market Equilibrium, Berry {BLP.doi}\n{FILLER} 10.1257/aer.1 10.1257/aer.2 10.1257/aer.3",
    f"AUTOMOBILE PRICES IN MARKET EQUILIBRIUM\nBerry\n{FILLER}",                                    # prints no DOI
])
def test_someone_elses_identifier_is_not_believed(mac, text):
    read, why = identify(mac, text)
    assert read is None and why
    assert not (mac.root / ".refs").exists()                     # nothing saved: Claude can read it later


DML = resolve.Record(
    title="Double/Debiased Machine Learning for Treatment and Causal Parameters", year=2016, venue="arXiv",
    type="preprint", doi="10.48550/arxiv.1608.00060", source="arxiv",
    authors=[{"given": "Victor", "family": "Chernozhukov"}, {"given": "Denis", "family": "Chetverikov"},
             {"given": "Mert", "family": "Demirer"}, {"given": "Esther", "family": "Duflo"}])
PRINTED = "Double/Debiased Machine Learning for Treatment and Structural Parameters"
STAMP = "arXiv:1608.00060v6 [stat.ML] 12 Dec 2017"
RETITLED = f"{PRINTED}\nVictor Chernozhukov, Denis Chetverikov, Mert Demirer, Esther Duflo\n{FILLER}\n{STAMP}"


@pytest.fixture
def arxiv(mac, monkeypatch):
    monkeypatch.setattr(resolve, "by_ids", lambda ids, refresh=False:
                        (DML, "arxiv") if ids.get("arxiv") == "1608.00060" else (None, None))
    return mac


@pytest.mark.parametrize("text", [RETITLED, RETITLED.replace(PRINTED, "An Entirely New Name"),
                                  RETITLED.replace(FILLER, f"{FILLER} See arXiv:1501.00001.")])
def test_an_arxiv_paper_whose_title_changed_needs_review(arxiv, text):
    read, why = identify(arxiv, text)
    assert why is None and read["status"] == "needs-review" and read["registry"]["record"]["title"] == DML.title
    assert any("not the one printed" in issue for issue in read["issues"])


@pytest.mark.parametrize("title, status", [(PRINTED, "verified"), (DML.title, "needs-review")])
def test_a_published_record_with_the_printed_title_settles_it(arxiv, monkeypatch, title, status):
    article = resolve.Record(title=title, year=2018, venue="The Econometrics Journal", type="journal-article",
                             authors=DML.authors, doi="10.1111/ectj.12097", source="crossref")
    monkeypatch.setattr(resolve, "best_match", lambda *a, **k: (resolve.check(article, *a[:3]), []))
    read, _ = identify(arxiv, RETITLED)
    assert read["status"] == status and read["registry"]["record"]["doi"] == article.doi
    assert read["working_paper"]["record"]["doi"] == DML.doi


@pytest.mark.parametrize("text", [
    RETITLED.replace(STAMP, "arXiv:1608.00060"),                                      # a number, not arXiv's stamp
    RETITLED.replace(STAMP, "arXiv preprint arXiv:1608.00060v6 [stat.ML], 2017"),     # as a citation gives it
    f"A NEW THEORY\nJane Doe\n{FILLER} We build on Chernozhukov et al.\n{STAMP}",    # someone else's paper
])
def test_a_cited_arxiv_number_is_still_refused(arxiv, text):
    read, why = identify(arxiv, text)
    assert read is None and "arXiv 1608.00060 is registered as" in why and DML.title in why


def test_what_its_name_says_is_no_paper_is_left_alone(mac):
    assert identify(mac, PAPER, kind="other")[0] is None and mac.asked == []


def test_an_appendix_is_filed_with_its_paper(mac):
    read, _ = identify(mac, PAPER.replace("AUTOMOBILE", "ONLINE APPENDIX FOR\nAUTOMOBILE"))
    assert read["reading"]["kind"] == "appendix"
    [work] = works.load_all(config.load()).values() if works.sync(config.load()) else []
    assert work["files"] == [] and list(work["appendices"]) == ["h"]


def test_a_scan_named_by_its_number_needs_review(mac, monkeypatch):
    monkeypatch.setattr(resolve, "by_ids", lambda ids, refresh=False: (BLP, "nber") if "nber" in ids else (None, None))
    read, _ = identify(mac, "", name="w4264.pdf")
    assert read["status"] == "needs-review" and "no text" in read["issues"][0]


def test_claude_reads_afresh_what_an_identifier_identified(mac, monkeypatch):
    read, _ = identify(mac, PAPER)
    full = llm.Reading(**{**read["reading"], "description": "What it finds."})
    monkeypatch.setattr(llm, "read", lambda *a, **k: (full, {"input_tokens": 5}))
    again = pipeline.process_file(config.load(), object(), "h", "Papers/x.pdf", previous=read)
    assert again["reading"]["description"] == "What it finds." and not pipeline.by_identifier(again)


def test_a_pass_without_a_key_tries_each_pdf_once(mac):
    pdf(mac.root / "Papers/a.pdf", PAPER)
    for i in range(30):                                          # more than BULK: free, so not held
        pdf(mac.root / f"Papers/b{i}.pdf", f"Draft {i}\n{FILLER}")
    watcher = Watcher(setup(mac), notifier=None)
    results = watcher.run_pass()
    assert sum(r.processed_now for r in results) == 1 and sum(r.looked_up for r in results) == 30
    status = watcher.status()
    assert status["held"] is None and status["reader"] == "identifiers" and status["generation"] == 1
    assert watcher.run_pass() == []


def test_with_a_key_later_claude_gets_the_rest(mac, monkeypatch):
    pdf(mac.root / "Papers/b.pdf", f"Draft\n{FILLER}")
    watcher = Watcher(setup(mac), notifier=None)
    watcher.run_pass()
    monkeypatch.setattr(llm, "client", lambda cfg: object())
    seen = []

    def process(cfg, api, file_hash, rel, topics=None, previous=None):
        seen.append(rel)
        return {"status": "classified", "issues": [], "usage": {}}
    monkeypatch.setattr(pipeline, "process_file", process)
    watcher.run_pass()
    assert seen == ["Papers/b.pdf"]


def test_registries_out_of_reach_are_asked_again(mac, monkeypatch):
    import httpx
    pdf(mac.root / "Papers/a.pdf", PAPER)
    pdf(mac.root / "Papers/b.pdf", PAPER + " again")
    good = resolve.by_ids
    calls = []

    def down(ids, refresh=False):
        calls.append(ids)
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(resolve, "by_ids", down)
    watcher = Watcher(setup(mac), notifier=None)
    assert all("tried again" in r.skipped for r in watcher.run_pass()) and len(calls) == 2
    assert watcher._put_off                                       # so it looks again by itself
    monkeypatch.setattr(resolve, "by_ids", good)
    assert all(r.processed_now for r in watcher.run_pass())


def test_reread_without_a_key_keeps_what_claude_read(mac):
    pdf(mac.root / "Papers/a.pdf", PAPER)
    cfg = setup(mac)
    with index.connect(cfg) as conn:
        scan.scan(cfg, conn)
        file_hash = conn.execute("SELECT hash FROM files").fetchone()[0]
        targets = [(None, "Papers/a.pdf", file_hash)]
        assert ingest.reread(cfg, conn, targets)["done"] == 1
        read = records.load_read(cfg, file_hash)
        del read["identified_by"]                                # as if Claude had read it
        records.write_json(records.reads_dir(cfg) / f"{file_hash}.json", read)
        assert "setup-key" in ingest.reread(cfg, conn, targets)["failed"][0][1]


# --- PDFs not identified are in sight --------------------------------------------------

def test_the_main_list_ends_with_what_is_not_identified(mac):
    pdf(mac.root / "Papers/a.pdf", PAPER)
    pdf(mac.root / "Papers/my-draft.pdf", f"Draft\n{FILLER}")
    cfg = setup(mac, auto="library")
    watcher = Watcher(cfg, notifier=None)
    watcher.run_pass()                                           # "only new papers": nothing identified
    client = TestClient(create_app())
    answer = client.get("/api/search").json()
    left = answer["unidentified"]
    assert answer["items"] == [] and left["total"] == left["untried"] == len(left["items"]) == 2
    assert left["key"] is False and all(i["work_id"] is None for i in left["items"])
    watcher.identify_all()                                       # the button, whatever auto_process says
    watcher.run_pass()
    answer = client.get("/api/search").json()
    assert [i["citekey"] for i in answer["items"]] == ["berry1995automobile"]
    assert answer["unidentified"]["total"] == 1 and answer["unidentified"]["untried"] == 0
    assert client.get("/api/search?q=draft").json()["unidentified"]["matching"] == 1
    assert client.get("/api/search?q=automobile").json()["unidentified"]["matching"] == 0
    assert "unidentified" not in client.get("/api/search?view=unread").json()


# --- folders macOS refuses -------------------------------------------------------------

@pytest.fixture
def refuse(monkeypatch):
    """Make listing a folder fail as macOS's privacy guard does."""
    refused, real = set(), os.scandir

    def scandir(path="."):
        if os.fspath(path) in refused:
            raise PermissionError(errno.EPERM, "Operation not permitted", os.fspath(path))
        return real(path)
    monkeypatch.setattr(os, "scandir", scandir)
    return refused


def test_a_refused_folder_is_said_and_forgets_nothing(mac, refuse):
    pdf(mac.root / "Papers/a.pdf", PAPER)
    pdf(mac.root / "Papers/deep/b.pdf", PAPER + "2")
    told = []
    watcher = Watcher(setup(mac), notifier=lambda title, text: told.append(title))
    watcher.run_pass()
    refuse.add(str(mac.root / "Papers"))
    watcher.run_pass()
    watcher.run_pass()
    status = watcher.status()
    assert status["blocked"] == [{"path": "Papers", "by": "macos", "why": "Operation not permitted"}]
    assert told.count("Lampion cannot read a folder") == 1          # once, not at every pass
    with index.connect(watcher.cfg) as conn:
        assert conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == 2     # not "deleted"
    refuse.clear()
    (mac.root / "Papers/a.pdf").unlink()
    watcher.run_pass()
    assert watcher.status()["blocked"] == []
    with index.connect(watcher.cfg) as conn:
        assert conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == 1


def test_one_unreadable_file_does_not_stop_the_scan(mac, monkeypatch):
    pdf(mac.root / "Papers/a.pdf", PAPER)
    pdf(mac.root / "Papers/b.pdf", PAPER + "2")
    real = scan.storage.sha256

    def sha256(cfg, rel):
        if rel.endswith("a.pdf"):
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(cfg, rel)
    monkeypatch.setattr(scan.storage, "sha256", sha256)
    cfg = setup(mac)
    with index.connect(cfg) as conn:
        report = scan.scan(cfg, conn)
    assert report.added == ["Papers/b.pdf"] and report.blocked[0]["by"] == "permissions"


def test_the_survey_and_the_terminal_say_what_was_refused(mac, refuse, capsys):
    pdf(mac.root / "Papers/a.pdf", PAPER)
    refuse.add(str(mac.root.resolve() / "Papers"))
    assert onboarding.survey(mac.root.resolve())["blocked"][0]["path"] == "Papers"
    refuse.add(str(mac.root.resolve()))
    assert onboarding.survey(mac.root.resolve())["blocked"][0]["path"] == ""
    setup(mac)
    assert cli.main(["scan"]) == 0
    out = capsys.readouterr().out
    assert "Could not be read: 1" in out and "Full Disk Access" in out
    assert cli.main(["doctor", "--offline"]) == 1
    assert "✗ folder access" in capsys.readouterr().out


def test_a_refused_downloads_folder_leaves_the_page_working(mac, refuse, monkeypatch):
    downloads = mac.tmp / "home" / "Downloads"
    downloads.mkdir(parents=True)
    refuse.add(str(downloads))
    client = TestClient(create_app())
    assert client.get("/api/sidebar").status_code == 200
    assert client.get("/api/downloads").json()["blocked"]["by"] == "macos"


def test_a_paper_is_identified_and_named_though_the_search_model_fails(mac, capsys):
    def broken(_texts, _query):
        raise AttributeError("no such method")
    from refs import embed
    embed.set_encoder(broken)
    (mac.tmp / "config.toml").write_text('library = "Papers"\n')
    pdf(mac.root / "Papers" / "added-26245e9b.pdf", PAPER)
    assert cli.main(["add", str(mac.root / "Papers" / "added-26245e9b.pdf")]) == 0, capsys.readouterr().out
    assert not list(mac.root.rglob("added-*.pdf"))
    [work] = works.load_all(config.load()).values()
    assert work["meta"]["doi"] == BLP.doi


def test_a_downloads_folder_macos_is_asking_about_holds_nothing_up(mac, monkeypatch):
    downloads = mac.tmp / "home" / "Downloads"
    downloads.mkdir(parents=True)
    answered, opened, real = threading.Event(), [], os.scandir

    def scandir(path="."):
        if str(path) == str(downloads.resolve()):       # macOS holds the call until you answer
            opened.append(threading.current_thread())
            answered.wait(20)
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    client = TestClient(create_app())
    try:
        for _ in range(3):
            assert client.get("/api/sidebar").json()["presets"]["downloads"] == "waiting"
        assert client.get("/api/downloads").json()["blocked"]["by"] == "waiting"
        assert len(opened) == 1                          # one thread waits, not one per request
    finally:
        answered.set()
    opened[0].join(5)
    assert client.get("/api/sidebar").json()["presets"]["downloads"] == 0
    assert client.get("/api/downloads").json()["blocked"] is None


def test_a_missing_folder_is_not_a_refusal(tmp_path):
    assert access.check(tmp_path / "nope", "nope") is None


# --- nothing written before a folder is chosen -----------------------------------------

def test_nothing_is_written_before_setup(mac):
    watcher = Watcher(config.load(), notifier=None)              # no config file yet
    from refs.librarybib import Exporter
    watcher.exporter = Exporter(watcher.cfg)
    watcher.run_pass()
    assert not watcher.exporter.run_once(force=True)
    assert [p.name for p in mac.root.rglob("*") if p.is_file()] == []
    watcher.reconfigure(setup(mac))
    assert watcher.exporter.run_once(force=True) and (mac.root / "papers-dump/.refs/library.bib").exists()


def test_a_folder_is_chosen_from_anywhere(mac, monkeypatch):
    other = mac.tmp / "Other"
    (other / "referee").mkdir(parents=True)
    monkeypatch.setattr("refs.settings.choose_folder", lambda prompt, start=None: other / "referee")
    client = TestClient(create_app())
    ask = {"prompt": "x", "kind": "folders"}
    assert client.post("/api/settings/folder", headers=H, json=ask).json()["path"] == str((other / "referee").resolve())


# --- only the paper's own DOI ----------------------------------------------------------

BOOK = resolve.Record(title="Capital in the Twenty-First Century", year=2014, venue="", type="book",
                      authors=[{"given": "Thomas", "family": "Piketty"}], doi="10.4159/9780674369542", source="crossref")


def registry(monkeypatch, *known):
    monkeypatch.setattr(resolve, "by_ids", lambda ids, refresh=False:
                        next(((r, "doi") for r in known if r.doi == ids.get("doi")), (None, None)))


def test_a_doi_split_over_two_lines_is_read_whole(mac):
    text = PAPER.replace(BLP.doi, "10.2307/\n2171802\nReceived 3 May 1993")
    assert identify(mac, text)[0]["registry"]["record"]["doi"] == BLP.doi


@pytest.mark.parametrize("text, ways", [
    ("doi: 10.1257/aer.\n20220276", ["10.1257/aer.20220276", "10.1257/aer"]),
    ("10.1371/journal-\npmed.1000097", ["10.1371/journal-pmed.1000097", "10.1371/journalpmed.1000097"]),
    ("10.1086/230603\nReceived in May", ["10.1086/230603"]),
])
def test_the_ways_to_read_a_doi_at_a_line_end(text, ways):
    from refs import extract
    assert [w for w in extract.find_dois(text)[0] if w != "10.1371/journal-"] == ways


def test_the_papers_own_doi_is_found_after_one_it_cites(mac, monkeypatch):
    cited = dataclasses.replace(BLP, title="Estimating Discrete-Choice Models of Product Differentiation", doi="10.2307/2555829",
                                authors=[{"given": "Steven", "family": "Berry"}])
    registry(monkeypatch, cited, BLP)
    read, _ = identify(mac, f"{PAPER.replace('doi: ', f'We extend doi: {cited.doi} . Ours: ')}")
    assert read["registry"]["record"]["doi"] == BLP.doi


def test_two_dois_that_both_fit_are_left_to_you(mac, monkeypatch):
    registry(monkeypatch, BLP, dataclasses.replace(BLP, doi="10.1234/reprint", year=2003))
    read, why = identify(mac, PAPER + " and 10.1234/reprint")
    assert read is None and "you decide" in why and "10.1234/reprint" in why


@pytest.mark.parametrize("top", ["", "Book Review\n"])
def test_a_review_that_prints_the_books_doi_is_not_the_book(mac, monkeypatch, top):
    registry(monkeypatch, BOOK)
    read, _ = identify(mac, f"{top}CAPITAL IN THE TWENTY-FIRST CENTURY\nThomas Piketty\n{FILLER}\n{BOOK.doi}")
    assert read is None


def test_a_later_author_alone_does_not_make_it_the_paper(mac):
    read, _ = identify(mac, f"AUTOMOBILE PRICES IN MARKET EQUILIBRIUM\nAriel Pakes\n{FILLER}\n{BLP.doi}")
    assert read is None


# --- why not, and saying it yourself ---------------------------------------------------

def test_the_page_says_why_and_a_registry_out_of_reach_stops_only_its_own(mac, monkeypatch):
    pdf(mac.root / "Papers/a.pdf", f"Something\n{FILLER}\narXiv:1608.00060v6 [stat.ML] 12 Dec 2017")
    pdf(mac.root / "Papers/b.pdf", PAPER)
    good = resolve.by_ids

    def partly(ids, refresh=False):
        if "arxiv" in ids:
            raise resolve.Unavailable("export.arxiv.org", "offline")
        return good(ids)
    monkeypatch.setattr(resolve, "by_ids", partly)
    watcher = Watcher(setup(mac), notifier=None)
    assert sorted(bool(r.processed_now) for r in watcher.run_pass()) == [False, True]
    client = TestClient(create_app())
    said = client.get("/api/unidentified").json()
    assert said["put_off"] == 1 and "arXiv" in said["why"]
    assert client.get("/api/unidentified?path=Papers/a.pdf").json()["why"] == said["why"]
    assert client.get("/api/unidentified?path=Papers/b.pdf").json()["why"] is None


def wait_for(client, job):
    for _ in range(100):
        state = client.get(f"/api/job/{job}").json()
        if state["state"] != "running":
            return state
        time.sleep(0.05)
    raise AssertionError("still running")


def test_you_say_what_a_pdf_is_and_it_stays(mac, monkeypatch):
    pdf(mac.root / "Papers/draft.pdf", f"Draft\n{FILLER}")
    watcher = Watcher(setup(mac), notifier=None)
    watcher.run_pass()
    monkeypatch.setattr(resolve, "candidates", lambda words, limit=8: ([BLP], []))
    client = TestClient(create_app())
    seen = client.post("/api/find", headers=H, json={"words": "automobile prices"}).json()
    [match] = seen["matches"]
    assert match["title"] == BLP.title and match["work_id"] is None
    assert works.load_all(watcher.cfg) == {}                     # a search files nothing
    ask = {"path": "Papers/draft.pdf", "record": match["record"]}
    assert client.post("/api/identify/as", json=ask).status_code == 403
    assert client.post("/api/identify/as", headers=H, json={**ask, "record": {"title": " "}}).status_code == 400
    assert client.post("/api/identify/as", headers=H, json={**ask, "path": "Papers/gone.pdf"}).status_code == 404
    done = wait_for(client, client.post("/api/identify/as", headers=H, json=ask).json()["job"])
    assert done["state"] == "done", done
    [work] = works.load_all(watcher.cfg).values()
    assert work["meta"]["doi"] == BLP.doi and work["meta"]["status"] == "verified"
    # A later reading with a key adds a summary, and keeps your word on what it is.
    [file_hash] = work["files"]
    read = records.load_read(watcher.cfg, file_hash)
    assert pipeline.by_you(read)
    other = llm.Reading(**{**read["reading"], "title": "Another Paper", "description": "What it finds."})
    monkeypatch.setattr(llm, "read", lambda *a, **k: (other, {"input_tokens": 5}))
    again = pipeline.process_file(watcher.cfg, object(), file_hash, "Papers/draft.pdf", previous=read)
    assert again["registry"]["record"]["doi"] == BLP.doi and pipeline.by_you(again)


def test_typed_details_are_yours_not_a_registrys(mac):
    pdf(mac.root / "Papers/draft.pdf", f"Draft\n{FILLER}")
    watcher = Watcher(setup(mac), notifier=None)
    watcher.run_pass()
    client = TestClient(create_app())
    record = {"title": "Letters home", "authors": [{"given": "Ann", "family": "Lee"}], "year": "1901", "type": "archive",
              "source": "a made-up registry"}
    done = wait_for(client, client.post("/api/identify/as", headers=H, json={"path": "Papers/draft.pdf", "record": record}).json()["job"])
    assert done["state"] == "done", done
    [work] = works.load_all(watcher.cfg).values()
    assert (work["meta"]["title"], work["meta"]["year"], work["meta"]["source"]) == ("Letters home", 1901, "you")


def test_nothing_of_a_private_pdf_is_sent_to_a_registry(mac, monkeypatch):
    pdf(mac.root / "Papers/secret/report.pdf", PAPER)
    (mac.tmp / "config.toml").write_text('library = "papers-dump"\nother_folders = ["Papers"]\nno_llm = ["Papers/secret"]\nauto_process = "none"\n')
    watcher = Watcher(config.load(), notifier=None)
    watcher.run_pass()
    mac.asked.clear()
    monkeypatch.setattr(resolve, "candidates", lambda *a, **k: pytest.fail("searched"))
    answer = TestClient(create_app()).post("/api/find", headers=H, json={"path": "Papers/secret/report.pdf"}).json()
    assert answer["confidential"] and answer["matches"] == [] and mac.asked == []


# --- one folder of loose PDFs ----------------------------------------------------------

def test_loose_pdfs_in_the_library_folder_are_a_library(mac, monkeypatch):
    root = mac.root / "Papers"
    pdf(root / "a.pdf", PAPER)
    pdf(root / "io" / "b.pdf", PAPER + "2")
    pdf(root / ".hidden" / "c.pdf", PAPER + "3")
    (mac.tmp / "config.toml").write_text('library = "papers-dump"\nother_folders = ["."]\nauto_process = "none"\n')
    (root / "papers-dump").mkdir()
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    cfg = config.load()
    assert cfg.is_watched("a.pdf") and cfg.is_watched("io") and not cfg.is_watched("~/x.pdf")
    with index.connect(cfg) as conn:
        assert sorted(scan.scan(cfg, conn).added) == ["a.pdf", "io/b.pdf"]
    tree = onboarding.survey(root.resolve())["tree"]
    assert onboarding.pdfs_in(tree, ["."]) == 2


def test_a_refused_library_folder_forgets_nothing(mac, refuse):
    pdf(mac.root / "a.pdf", PAPER)
    (mac.tmp / "config.toml").write_text('library = "papers-dump"\nother_folders = ["."]\nauto_process = "none"\n')
    cfg = config.load()
    with index.connect(cfg) as conn:
        scan.scan(cfg, conn)
        refuse.add(str(cfg.base))
        assert scan.scan(cfg, conn).blocked
        assert conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == 1


def test_threads_load_the_keyring_one_at_a_time(monkeypatch):
    import builtins
    inside, most, real = [], [], builtins.__import__

    def slow(name, *a, **k):
        if name == "keyring":
            inside.append(1)
            most.append(len(inside))
            time.sleep(0.02)
            inside.pop()
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", slow)
    threads = [threading.Thread(target=keys._load_keyring) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(most) == 4 and max(most) == 1
