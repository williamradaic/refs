"""Review actions through the web API: renames, copies, Trash, undo, and .bib appending.

Runs against a fake Dropbox (and a fake home folder, so "the Trash" is a
temporary folder too). Works are given read records directly, as in test_works.
"""

import json
import os

import pytest
from fastapi.testclient import TestClient

from refs import bib, cli, config, index, organize, rename, scan
from refs.web.app import create_app

H = {"X-Refs": "1"}
DUMP_NAME = "papers-dump/w4264.pdf"
CANONICAL = "berry-levinsohn-pakes-1995-automobile-prices-in-market-equilibrium.pdf"
READINGS = "phd/coursework/2026-fall/220a/readings/03-demand-estimation-ii"


def write_read(cfg, file_hash, rel):
    """A verified BLP read record for one file."""
    title = "Automobile Prices in Market Equilibrium"
    authors = [{"given": "S.", "family": f} for f in ("Berry", "Levinsohn", "Pakes")]
    read = {"hash": file_hash, "path": rel, "status": "verified", "issues": [],
            "reading": {"kind": "paper", "title": title, "year": 1995, "venue": "Econometrica",
                        "authors": authors, "is_working_paper": False, "description": "",
                        "fields": [], "methods": [], "topics": []},
            "registry": {"via": "doi", "record": {
                "title": title, "year": 1995, "venue": "Econometrica", "doi": "10.2307/2171802",
                "type": "journal-article", "authors": authors, "volume": "63", "issue": "4",
                "pages": "841-890", "publisher": "JSTOR", "source": "crossref"}}}
    path = cfg.absolute(cfg.state_dir) / "reads" / f"{file_hash}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(read))


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "papers-dump").mkdir(parents=True)
    (root / READINGS).mkdir(parents=True)
    (root / "phd/research/bets/overleaf").mkdir(parents=True)
    (tmp_path / "home/.Trash").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "none.toml"))
    (root / DUMP_NAME).write_bytes(b"%PDF blp")
    (root / READINGS / "blp.pdf").write_bytes(b"%PDF blp")       # an identical copy
    cfg = config.load()
    conn = index.connect(cfg)
    scan.scan(cfg, conn)
    file_hash = conn.execute("SELECT hash FROM paths WHERE path=?", (DUMP_NAME,)).fetchone()[0]
    write_read(cfg, file_hash, DUMP_NAME)
    scan.scan(cfg, conn)                 # files it under a work

    class Lib:
        pass
    lib = Lib()
    lib.root, lib.cfg, lib.hash, lib.home = root, cfg, file_hash, tmp_path / "home"
    lib.client = TestClient(create_app())
    return lib


def test_renames_are_proposed_applied_and_undone(lib):
    proposals = lib.client.get("/api/renames").json()["proposals"]
    assert {p["path"] for p in proposals} == {DUMP_NAME, f"{READINGS}/blp.pdf"}
    # Only the ticked file is renamed.
    done = lib.client.post("/api/renames/apply", json={"paths": [DUMP_NAME]}, headers=H).json()
    assert done == {"done": 1}
    assert (lib.root / "papers-dump" / CANONICAL).exists()
    assert (lib.root / READINGS / "blp.pdf").exists()
    # A path refs did not propose cannot be renamed through the page.
    assert lib.client.post("/api/renames/apply", json={"paths": ["phd/x.pdf"]}, headers=H).json() == {"done": 0}
    assert lib.client.post("/api/undo", json={"count": 1}, headers=H).json() == {"restored": 1}
    assert (lib.root / DUMP_NAME).exists()


def test_state_changes_need_the_page_header(lib):
    assert lib.client.post("/api/renames/apply", json={"paths": [DUMP_NAME]}).status_code == 403
    assert lib.client.post("/api/trash", json={"path": DUMP_NAME}).status_code == 403


def test_copies_trash_and_keep(lib):
    [item] = lib.client.get("/api/copies").json()["items"]
    assert len(item["locations"]) == 2
    # One copy goes to the Trash; the last one is refused.
    assert lib.client.post("/api/trash", json={"path": DUMP_NAME}, headers=H).status_code == 200
    assert (lib.home / ".Trash/w4264.pdf").exists() and not (lib.root / DUMP_NAME).exists()
    refused = lib.client.post("/api/trash", json={"path": f"{READINGS}/blp.pdf"}, headers=H)
    assert refused.status_code == 409 and "only copy" in refused.json()["detail"]
    assert lib.client.get("/api/copies").json()["items"] == []


def test_keep_takes_a_set_out_of_review_and_unkeep_brings_it_back(lib):
    assert lib.client.post("/api/copies/keep", json={"hash": lib.hash}, headers=H).status_code == 200
    found = lib.client.get("/api/copies").json()
    assert found["items"] == [] and [k["hash"] for k in found["kept"]] == [lib.hash]
    assert lib.client.post("/api/copies/unkeep", json={"hash": lib.hash}).status_code == 403
    assert lib.client.post("/api/copies/unkeep", json={"hash": lib.hash}, headers=H).status_code == 200
    found = lib.client.get("/api/copies").json()
    assert [i["hash"] for i in found["items"]] == [lib.hash] and found["kept"] == []


def test_a_copy_leaves_the_original_and_undo_trashes_the_copy(lib):
    copy = lambda folder, *paths: organize.copy_many(lib.cfg, index.connect(lib.cfg), list(paths), folder)   # noqa: E731
    (lib.root / READINGS / "blp.pdf").unlink()
    scan.scan(lib.cfg, index.connect(lib.cfg))
    # Each file on its own: one that refs does not know stops nothing.
    done, refused = copy(READINGS, DUMP_NAME, "papers-dump/unknown.pdf")
    assert done == [(DUMP_NAME, f"{READINGS}/w4264.pdf")]
    assert [path for path, _ in refused] == ["papers-dump/unknown.pdf"]
    assert (lib.root / READINGS / "w4264.pdf").exists() and (lib.root / DUMP_NAME).exists()
    # The deliberate copy stays out of the Review queue.
    scan.scan(lib.cfg, index.connect(lib.cfg))
    assert lib.client.get("/api/copies").json()["items"] == []
    # Same name already there, a managed folder, or outside the library: refused.
    for folder in (READINGS, "phd/research/bets/overleaf", "../elsewhere"):
        assert copy(folder, DUMP_NAME)[0] == []
    assert lib.client.post("/api/undo", json={"count": 1}, headers=H).json() == {"restored": 1}
    assert not (lib.root / READINGS / "w4264.pdf").exists()
    assert (lib.home / ".Trash/w4264.pdf").exists() and (lib.root / DUMP_NAME).exists()


def test_undo_never_trashes_a_copy_whose_original_is_gone(lib):
    (lib.root / READINGS / "blp.pdf").unlink()
    scan.scan(lib.cfg, index.connect(lib.cfg))
    organize.copy_many(lib.cfg, index.connect(lib.cfg), [DUMP_NAME], READINGS)
    (lib.root / DUMP_NAME).unlink()                  # the copy is now the only one
    answer = lib.client.post("/api/undo", json={"count": 1}, headers=H).json()
    assert answer["restored"] == 0 and "the only copy left" in answer["problem"]
    assert (lib.root / READINGS / "w4264.pdf").exists()


def test_a_move_made_before_december_2026_can_still_be_undone(lib):
    """refs could move a PDF to another folder then; its journal still says so."""
    os.rename(lib.root / DUMP_NAME, lib.root / READINGS / "w4264.pdf")
    rename.journal_path(lib.cfg).write_text(json.dumps({"at": "2026-12-01T10:00:00+00:00", "from": DUMP_NAME,
        "to": f"{READINGS}/w4264.pdf", "hash": lib.hash, "action": "move"}) + "\n")
    assert lib.client.post("/api/undo", json={"count": 1}, headers=H).json() == {"restored": 1}
    assert (lib.root / DUMP_NAME).exists() and not (lib.root / READINGS / "w4264.pdf").exists()


@pytest.mark.parametrize("folder", ["phd/research/bets/overleaf/x", "phd/../escape", "phd/.hidden",
                                    "elsewhere/new", "phd/tools/refs/x", "phd//x"])
def test_new_folders_only_where_they_are_allowed(lib, folder):
    with pytest.raises(organize.Refused):
        organize.make_folder(lib.cfg, folder)
    assert organize.make_folder(lib.cfg, "phd/research/bets/lit") == "phd/research/bets/lit"
    assert (lib.root / "phd/research/bets/lit").is_dir()


def test_dupes_in_the_terminal_are_the_copies_on_the_page(lib, capsys):
    assert cli.main(["dupes", "--json"]) == 0
    assert [i["hash"] for i in json.loads(capsys.readouterr().out)] == [lib.hash]
    lib.client.post("/api/copies/keep", json={"hash": lib.hash}, headers=H)
    assert cli.main(["dupes"]) == 0
    assert "0 files stored in more than one place. 1 more kept on purpose." in capsys.readouterr().out


def test_bookmarklet_page_is_served(lib):
    page = lib.client.get("/bookmarklet")
    assert page.status_code == 200 and "/api/capture-upload" in page.text and "/capture-form" in page.text


def test_bib_append_skips_papers_already_there_under_another_key(tmp_path):
    work = {"citekey": "berry1995automobile", "meta": {
        "kind": "paper", "type": "journal-article", "title": "Automobile Prices in Market Equilibrium",
        "year": 1995, "venue": "Econometrica", "doi": "10.2307/2171802",
        "authors": [{"given": "Steven", "family": "Berry"}]}}
    other = {"citekey": "nevo2001measuring", "meta": {
        "kind": "paper", "type": "journal-article", "title": "Measuring Market Power",
        "year": 2001, "venue": "Econometrica", "doi": None, "authors": [{"family": "Nevo"}]}}
    target = tmp_path / "references.bib"
    target.write_text("@string{ecta = {Econometrica}}\n"
                      "@article{BLP95,\n  title = {{Automobile} prices in market equilibrium},\n}")
    added, present = bib.append(target, [work, other])
    assert [w["citekey"] for w in added] == ["nevo2001measuring"]
    assert present == [(work, "BLP95")]
    text = target.read_text()
    assert text.count("@article{nevo2001measuring,") == 1 and "}\n\n@article{nevo" in text
    # Running it again adds nothing.
    assert bib.append(target, [work, other])[0] == []


def test_search_results_say_when_a_paper_entered_refs(lib):
    [item] = [i for i in lib.client.get("/api/search").json()["items"] if i["work_id"]]
    assert len(item["in_refs"]) == 10 and item["in_refs"][:2] == "20"


def test_dates_carry_the_time_of_day_for_sorting(lib):
    """The list shows days, but sorts by moments: two papers from the same day
    keep the order in which they came. Stamps without a zone (Zotero's) are UTC."""
    import os
    from datetime import datetime, timezone

    from refs import records, works
    [work_id] = works.load_all(lib.cfg)
    path = works.works_dir(lib.cfg) / f"{work_id}.json"
    work = records.read_json(path)
    work["created"] = "2026-11-15T10:30:00+00:00"
    work["user"]["zotero"] = {"added": "2001-02-03 04:05:06"}
    records.write_json(path, work)
    for rel in (DUMP_NAME, f"{READINGS}/blp.pdf"):
        os.utime(lib.root / rel, (1_700_000_000, 1_700_000_000 + (rel == DUMP_NAME) * 3600))
    conn = index.connect(lib.cfg)
    try:
        scan.scan(lib.cfg, conn)
    finally:
        conn.close()

    [item] = [i for i in lib.client.get("/api/search").json()["items"] if i["work_id"]]
    utc = lambda *a: datetime(*a, tzinfo=timezone.utc).timestamp()    # noqa: E731
    assert item["in_refs_at"] == utc(2026, 11, 15, 10, 30)
    assert item["added_at"] == utc(2001, 2, 3, 4, 5, 6)              # Zotero is earlier than the files
    assert item["modified_at"] == 1_700_003_600                      # the newer of the two copies
    local = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d")  # noqa: E731
    assert (item["in_refs"], item["added"], item["modified"]) == (
        local(item["in_refs_at"]), local(item["added_at"]), local(item["modified_at"]))
