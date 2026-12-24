"""Online appendices: recognised, filed with their paper, and never taken for a version of it."""

import json
import os
import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

from refs import (annotations, appendices, cli, config, highlights, index, ingest, keep, librarybib, library,
                  llm, organize, pipeline, records, rename, resolve, works)
from refs import scan as scanner
from refs.web.app import create_app

X = {"X-Refs": "1"}
TITLE = "Automobile Prices in Market Equilibrium"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    for folder in ("phd", "papers-dump"):
        (root / folder).mkdir(parents=True)
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "app-support" / "index.db"))
    monkeypatch.setattr("refs.updates.load", lambda *a, **k: {"items": []})
    return config.load()


def pdf(path, text="text", pages=1, mark=None):
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page().insert_text((72, 90), text)
    if mark:
        page = doc[0]                      # a mark only lives as long as its page object
        page.add_highlight_annot(page.search_for(mark)[0]).update()
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def write_read(cfg, file_hash, title, *, kind="paper", family="Berry", year=1995, doi=None, path="x.pdf", **extra):
    read = {"hash": file_hash, "path": path, "status": "verified" if doi else "extracted", "issues": [],
            "reading": {"kind": kind, "title": title, "year": year, "venue": None, "pages": "1-20",
                        "authors": [{"given": "Steven", "family": family}] if family else [],
                        "is_working_paper": False, "description": "About cars.", "fields": [], "methods": [],
                        "topics": [], **extra},
            "registry": None}
    if doi:
        read["registry"] = {"via": "doi", "record": {
            "title": TITLE, "year": year, "venue": "Econometrica", "doi": doi, "type": "journal-article",
            "authors": [{"given": "Steven", "family": family}], "volume": "63", "issue": "4",
            "pages": "841-890", "publisher": None, "source": "crossref"}}
    records.write_json(records.reads_dir(cfg) / f"{file_hash}.json", read)


def scan(cfg):
    conn = index.connect(cfg)
    scanner.scan(cfg, conn)
    return conn


def hash_of(conn, rel):
    return conn.execute("SELECT hash FROM paths WHERE path=?", (rel,)).fetchone()[0]


@pytest.fixture
def paper_and_appendix(cfg):
    """The paper and its supplement in the library folder, both read."""
    pdf(cfg.dropbox_root / "papers-dump/main.pdf", "the paper", 3)
    pdf(cfg.dropbox_root / "papers-dump/supp.pdf", "extra zanzibar tables", 2, mark="zanzibar")
    conn = scan(cfg)
    main, extra = hash_of(conn, "papers-dump/main.pdf"), hash_of(conn, "papers-dump/supp.pdf")
    write_read(cfg, main, TITLE, doi="10.2307/2171802")
    write_read(cfg, extra, f"SUPPLEMENT TO “{TITLE.upper()}”")
    scanner.scan(cfg, conn)
    return conn, main, extra


@pytest.mark.parametrize("printed, paper, label", [
    ("Supplement to “Automobile Prices”", "Automobile Prices", "Supplement"),
    ("ONLINE APPENDIX FOR: AUTOMOBILE PRICES", "AUTOMOBILE PRICES", "Online appendix"),
    ("Online Appendix B to Automobile Prices", "Automobile Prices", "Online appendix B"),
    ("Internet Appendix for \"Automobile Prices\"", "Automobile Prices", "Internet appendix"),
    ("Supplementary Materials for Automobile Prices", "Automobile Prices", "Supplementary materials"),
    ("Automobile Prices: Online Appendix", "Automobile Prices", "Online appendix"),
    ("Automobile Prices (Supplemental Appendix)", "Automobile Prices", "Supplemental appendix"),
    ("Online Appendix", None, "Online appendix"),
    # Papers, not appendices.
    ("Automobile Prices in Market Equilibrium", None, None),
    ("Vitamin Supplements and Child Health", None, None),
    ("The Appendix as a Literary Form", None, None),
    ("Supplemental Security Income and Work", None, None),
    ("Appendix: Proofs", None, None),
])
def test_titles(printed, paper, label):
    assert appendices.split_title(printed) == (paper, label)


def test_file_names():
    for name in ("ecta200103-sup-0001-OnlineAppendix.pdf", "smith_online_appendix.pdf", "aer-appendix.pdf",
                 "supplementary-material.pdf"):
        assert appendices.named_like_one(name), name
    for name in ("berry-1995-automobile-prices.pdf", "paper-with-appendix.pdf", "paper_and_online_appendix.pdf",
                 "supply-and-demand.pdf", "superstars.pdf"):
        assert not appendices.named_like_one(name), name


def test_appendix_is_filed_with_its_paper(cfg, paper_and_appendix):
    conn, main, extra = paper_and_appendix
    [work] = works.load_all(cfg).values()
    assert work["files"] == [main] and list(work["appendices"]) == [extra]
    assert work["appendices"][extra]["label"] == "Supplement"
    assert work["meta"]["pages"] == "841-890"

    [item] = index.search(conn, [], {}, limit=None)
    assert [loc["path"] for loc in item["locations"]] == ["papers-dump/main.pdf"]
    assert [a["path"] for a in item["appendices"]] == ["papers-dump/supp.pdf"]
    # Not a second copy to review, open or trash; no scan changes that.
    assert organize.copies(cfg, conn) == [] and library.paths_of(conn, work["id"]) == ["papers-dump/main.pdf"]
    assert len(annotations.copies(cfg, conn, work["id"])) == 1
    before = works.load_all(cfg)
    scanner.scan(cfg, conn)
    assert works.load_all(cfg) == before
    assert len(index.search(conn, [], {"has": "appendix"})) == 1


def test_marks_in_the_appendix_are_found_but_do_not_count_as_reading(cfg, paper_and_appendix):
    conn, _, extra = paper_and_appendix
    [work] = works.load_all(cfg).values()
    assert "read_auto" not in work                        # half the appendix is marked, not the paper
    [found] = index.search(conn, ["zanzibar"])            # highlighted only in the appendix
    assert found["work_id"] == work["id"] and found["locations"][0]["path"] == "papers-dump/main.pdf"
    [mark] = highlights.for_work(cfg, conn, work["id"])
    assert mark["appendix"] == "Supplement" and "### Supplement" in highlights.format_markdown([mark])
    index.refresh_work(cfg, conn, works.load_one(cfg, work["id"]))
    assert len(index.search(conn, ["zanzibar"])) == 1


def test_annotating_the_appendix_keeps_it_one(cfg, paper_and_appendix):
    conn, _, extra = paper_and_appendix
    path = cfg.dropbox_root / "papers-dump/supp.pdf"
    doc = pymupdf.open(path)
    page = doc[1]
    page.add_text_annot((100, 100), "check this").update()
    doc.saveIncr()
    doc.close()
    os.utime(path, (1, 1))
    scanner.scan(cfg, conn)
    assert hash_of(conn, "papers-dump/supp.pdf") != extra
    [item] = index.search(conn, [], {}, limit=None)
    assert len(item["locations"]) == 1 and len(item["appendices"]) == 1
    assert ingest.unread_files(cfg, conn) == []           # nothing to pay for


def test_appendix_before_its_paper(cfg):
    write_read(cfg, "sup", "Online Appendix", kind="appendix", appendix_to=TITLE)
    [work] = [works.load_all(cfg)[w] for w in works.sync(cfg).values()]
    assert work["files"] == [] and work["citekey"] == "berry1995automobile"
    assert work["meta"]["title"] == TITLE and work["meta"]["pages"] is None and not work["description"]
    write_read(cfg, "main", TITLE, doi="10.2307/2171802")
    assert len(set(works.sync(cfg).values())) == 1
    [work] = works.load_all(cfg).values()
    assert work["files"] == ["main"] and "sup" in work["appendices"] and work["meta"]["venue"] == "Econometrica"


def test_paper_without_a_pdf_still_lists_its_appendix(cfg):
    pdf(cfg.dropbox_root / "papers-dump/supp.pdf")
    conn = scan(cfg)
    write_read(cfg, hash_of(conn, "papers-dump/supp.pdf"), f"Supplement to {TITLE}")
    scanner.scan(cfg, conn)
    [item] = index.search(conn, [], {}, limit=None)
    assert item["status"] == "no-file" and item["locations"] == [] and len(item["appendices"]) == 1


def test_what_refs_cannot_place_is_left_alone(cfg):
    write_read(cfg, "bare", "Online Appendix", kind="appendix", family=None)
    write_read(cfg, "form", "Data Appendix to the Annual Budget", kind="report")
    assert works.sync(cfg) == {} and works.load_all(cfg) == {}


def test_supplement_filed_as_a_version_moves_out(cfg):
    """Before refs knew appendices, one could end up as a version of its paper."""
    write_read(cfg, "main", TITLE, doi="10.2307/2171802")
    wid = works.sync(cfg)["main"]
    work = works.load_one(cfg, wid)
    work["files"].append("sup")
    records.write_json(works.works_dir(cfg) / f"{wid}.json", work)
    write_read(cfg, "sup", f"Supplement to {TITLE}", doi="10.2307/2171802")
    works.sync(cfg)
    work = works.load_one(cfg, wid)
    assert work["files"] == ["main"] and list(work["appendices"]) == ["sup"]


def test_attach_a_paper_that_is_an_appendix_and_take_it_back(cfg):
    pdf(cfg.dropbox_root / "papers-dump/main.pdf", "main")
    pdf(cfg.dropbox_root / "papers-dump/other.pdf", "other")
    conn = scan(cfg)
    main, other = hash_of(conn, "papers-dump/main.pdf"), hash_of(conn, "papers-dump/other.pdf")
    write_read(cfg, main, TITLE, doi="10.2307/2171802")
    write_read(cfg, other, "Extra Tables on Cars")
    ids = works.sync(cfg)
    old = works.load_one(cfg, ids[other])
    old["user"].update(collections=["cars"], notes="mine")
    records.write_json(works.works_dir(cfg) / f"{old['id']}.json", old)
    scanner.scan(cfg, conn)

    client = TestClient(create_app())
    done = client.post(f"/api/work/{ids[main]}/appendix", json={"other_id": old["id"]}, headers=X).json()
    assert done["absorbed"] == old["citekey"] and [a["path"] for a in done["appendices"]] == ["papers-dump/other.pdf"]
    [work] = works.load_all(cfg).values()
    assert work["files"] == [main] and work["user"]["collections"] == ["cars"]
    assert index.search(conn, [old["citekey"]])[0]["work_id"] == work["id"]

    page = client.get(f"/api/work/{work['id']}").json()
    assert page["appendices"][0]["label"] == "Online appendix" and page["appendix_of"] is None
    renamed = client.post(f"/api/work/{work['id']}/appendix/label", headers=X,
                          json={"path": "papers-dump/other.pdf", "label": "Data appendix"}).json()
    assert renamed["appendices"][0]["label"] == "Data appendix"

    back = client.post(f"/api/work/{work['id']}/appendix/remove", json={"path": "papers-dump/other.pdf"},
                       headers=X).json()
    assert back["restored"] == old["citekey"]
    again = works.load_one(cfg, old["id"])
    assert again["files"] == [other] and again["user"]["notes"] == "mine"
    assert old["citekey"] not in works.load_one(cfg, work["id"]).get("aliases", [])


def test_your_no_is_final(cfg, paper_and_appendix):
    conn, main, extra = paper_and_appendix
    [work] = works.load_all(cfg).values()
    appendices.unlink(cfg, conn, work["id"], extra)
    for _ in range(2):
        scanner.scan(cfg, conn)
        assert not any(w.get("appendices") for w in works.load_all(cfg).values())
    assert extra in works.sync(cfg)                       # filed as an ordinary PDF


def test_a_separate_supplement_is_offered_not_moved(cfg):
    write_read(cfg, "sup", "Something Read Badly")
    wid = works.sync(cfg)["sup"]                          # an older refs made it a paper
    write_read(cfg, "sup", f"Supplement to {TITLE}")
    write_read(cfg, "main", TITLE, doi="10.2307/2171802")
    mapping = works.sync(cfg)
    assert mapping["sup"] == wid != mapping["main"]
    every = works.load_all(cfg)
    assert appendices.suggestion(cfg, every[wid], every)["id"] == mapping["main"]
    assert appendices.suggestion(cfg, every[mapping["main"]], every) is None


def test_names_and_library_bib(cfg, paper_and_appendix):
    conn, *_ = paper_and_appendix
    all_works = works.load_all(cfg)
    names = {p.path: p.new_name for p in
             rename.plan(cfg, conn, index.search(conn, [], {}, limit=None), all_works)[0]}
    tidy = "berry-1995-automobile-prices-in-market-equilibrium"
    assert names == {"papers-dump/main.pdf": f"{tidy}.pdf", "papers-dump/supp.pdf": f"{tidy}-appendix.pdf"}
    text = librarybib.render(cfg, conn)
    assert "papers-dump/main.pdf:PDF;Supplement:" in text and text.count("@article") == 1


def test_the_paper_is_not_trashed_because_it_has_an_appendix(cfg, paper_and_appendix):
    conn, *_ = paper_and_appendix
    with pytest.raises(organize.Refused):
        organize.trash(cfg, conn, "papers-dump/main.pdf", other_version_ok=True)
    assert keep.recommend(cfg, conn, None, ["papers-dump/main.pdf"])["copies"] == []


def test_upload_and_cli_file_an_appendix_without_reading_it(cfg, monkeypatch, tmp_path, capsys):
    pdf(cfg.dropbox_root / "papers-dump/main.pdf", "main")
    conn = scan(cfg)
    write_read(cfg, hash_of(conn, "papers-dump/main.pdf"), TITLE, doi="10.2307/2171802")
    scanner.scan(cfg, conn)
    monkeypatch.setattr(pipeline, "process_file", lambda *a, **k: pytest.fail("must not read it"))
    pdf(tmp_path / "download (3).pdf", "tables")
    assert cli.main(["add", str(tmp_path / "download (3).pdf"), "--appendix-of", "berry1995automobile"]) == 0
    tidy = "papers-dump/berry-1995-automobile-prices-in-market-equilibrium-appendix.pdf"
    assert tidy in capsys.readouterr().out
    assert cli.main(["appendix", "berry1995automobile", "--json"]) == 0
    assert [a["path"] for a in json.loads(capsys.readouterr().out)["appendices"]] == [tidy]
    assert ingest.unread_files(cfg, conn) == []

    commands = []
    monkeypatch.setattr("refs.web.app.subprocess.run", lambda cmd, **k: commands.append(cmd) or type(
        "Done", (), {"stdout": "ok", "stderr": "", "returncode": 0})())
    [wid] = works.load_all(cfg)
    pdf(tmp_path / "b.pdf", "more")
    client = TestClient(create_app())
    assert "job" in client.post(f"/api/upload?name=b.pdf&appendix_of={wid}", headers=X,
                                content=(tmp_path / "b.pdf").read_bytes()).json()
    for _ in range(50):
        if commands:
            break
        time.sleep(0.02)
    assert commands[0][-2:] == ["--appendix-of", wid]


def test_pipeline_looks_up_the_paper_not_the_supplement(cfg, monkeypatch):
    pdf(cfg.dropbox_root / "papers-dump/s.pdf", "Supplement " * 30)
    Author = llm.Author
    reading = llm.Reading(kind="appendix", title=f"Supplement to {TITLE}", appendix_to=TITLE,
                          authors=[Author(given="Steven", family="Berry")], year=1995, venue="Econometrica",
                          volume=None, issue=None, pages="1-20", is_working_paper=False, description=None,
                          fields=[], methods=[], topics=[], confidence="high", notes=None)
    monkeypatch.setattr(llm, "read", lambda *a, **k: (reading, {}))
    asked = []
    record = resolve.Record(title=TITLE, authors=[{"given": "Steven", "family": "Berry"}], year=1995,
                            venue="Econometrica", type="journal-article", doi="10.2307/2171802", source="crossref")
    monkeypatch.setattr(resolve, "by_ids", lambda *a, **k: (None, None))
    monkeypatch.setattr(resolve, "best_match", lambda title, *a, **k: (
        asked.append(title) or resolve.check(record, title, ["Berry"], 1995), []))
    read = pipeline.process_file(cfg, None, "h", "papers-dump/s.pdf")
    assert asked == [TITLE] and read["status"] == "verified" and read["reading"]["kind"] == "appendix"
    [work] = [works.load_all(cfg)[w] for w in works.sync(cfg).values()]
    assert work["files"] == [] and work["meta"]["doi"] == "10.2307/2171802"


def test_an_index_from_before_appendices_is_upgraded_in_place(cfg, paper_and_appendix):
    conn, *_ = paper_and_appendix
    conn.execute("ALTER TABLE files DROP COLUMN appendix")
    conn.commit()
    conn.close()
    conn = index.connect(cfg)
    assert conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == 2      # not rebuilt
    scanner.scan(cfg, conn)
    assert len(index.search(conn, [], {"has": "appendix"})) == 1
