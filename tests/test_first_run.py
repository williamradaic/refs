"""The first run without surprises: papers identified without an API key, PDFs
that are not identified shown, refused folders said, nothing written too early."""

import errno
import os
import threading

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
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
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
    (mac.tmp / "config.toml").write_text(f'roots = ["Papers"]\nauto_process = "{auto}"\n')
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
    cfg = setup(mac, auto="dump")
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
    (mac.tmp / "config.toml").write_text('roots = ["Papers"]\ndump = "Papers"\n')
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
    assert [p.name for p in mac.root.iterdir()] == ["Papers"]
    watcher.reconfigure(setup(mac))
    assert watcher.exporter.run_once(force=True) and (mac.root / ".refs/library.bib").exists()


def test_a_private_folder_is_relative_to_the_library_just_chosen(mac, monkeypatch):
    other = mac.tmp / "Other"
    (other / "referee").mkdir(parents=True)
    monkeypatch.setattr("refs.settings.choose_folder", lambda prompt, start=None: other / "referee")
    client = TestClient(create_app())
    ask = {"prompt": "x", "kind": "folders"}
    assert client.post("/api/settings/folder", headers=H, json=ask).json()["path"] is None
    assert client.post("/api/settings/folder", headers=H, json={**ask, "library": str(other)}).json() == {"path": "referee"}
