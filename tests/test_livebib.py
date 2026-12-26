"""Project .bib files kept up to date (livebib.py)."""

import os

import pytest
from fastapi.testclient import TestClient

from refs import cli, collection, librarybib, livebib, records, scan, works
from refs.watch import Watcher
from refs.web.app import create_app

from test_research_upgrades import _write_read, env  # noqa: F401

H = {"X-Refs": "1"}


@pytest.fixture
def bets(env, tmp_path):  # noqa: F811
    """A project with one paper, and a .bib in a repository outside the library."""
    cfg, conn, _, _ = env
    repo = tmp_path / "paper"
    repo.mkdir()
    _write_read(cfg, "h1", title="Demand for Ice Cream", family="Nevo", year=2001, doi="10.1/ice", venue="Econometrica")
    _write_read(cfg, "h2", title="Prices of Milk", family="Berry", year=1995, doi="10.1/milk", venue="Econometrica")
    ids = works.sync(cfg)
    scan.scan(cfg, conn)
    target = repo / "refs.bib"
    collection.register(cfg, "bets", bib_file=str(target), bib_live=True)
    collection.change(cfg, [ids["h1"]], "bets")
    return cfg, conn, target, ids["h1"], ids["h2"]


def edit(cfg, work_id, **meta):
    work = works.load_one(cfg, work_id)
    work["meta"].update(meta)
    records.write_json(works.works_dir(cfg) / f"{work_id}.json", work)


def test_adds_what_is_missing_and_then_stays_quiet(bets):
    cfg, conn, target, ice, milk = bets
    target.write_text("% mine\n@string{ecma = {Econometrica}}\n@article{old1990, title={Something Else}}")
    assert livebib.update(cfg, conn, "bets")["added"] == ["nevo2001demand"]
    text = target.read_text()
    assert text.startswith("% mine\n@string{ecma = {Econometrica}}\n@article{old1990, title={Something Else}}\n\n@article{nevo")
    before = target.stat().st_mtime_ns, target.stat().st_ino
    assert livebib.update(cfg, conn, "bets") == {"added": [], "updated": [], "clashes": []}
    assert (target.stat().st_mtime_ns, target.stat().st_ino) == before
    collection.change(cfg, [milk], "bets/lit")                        # a part's papers too
    assert livebib.update(cfg, conn, "bets")["added"] == ["berry1995prices"]
    assert target.read_text().startswith(text)


def test_its_own_entry_follows_the_record_under_the_same_key(bets):
    cfg, conn, target, ice, _ = bets
    livebib.update(cfg, conn, "bets")
    target.write_text("% top\n" + target.read_text() + "\n% bottom\n")
    work = works.load_one(cfg, ice)
    work["citekey"] = "nevo2002ice"
    work["meta"].update(year=2002, title="Ice Cream, Revisited", doi="10.1/published")
    records.write_json(works.works_dir(cfg) / f"{ice}.json", work)
    assert livebib.update(cfg, conn, "bets")["updated"] == ["nevo2001demand"]
    text = target.read_text()
    assert text.count("@article") == 1 and "@article{nevo2001demand," in text and "nevo2002ice" not in text
    assert "10.1/published" in text and text.startswith("% top\n") and text.endswith("\n% bottom\n")


def test_edited_and_foreign_entries_are_left_alone(bets):
    cfg, conn, target, ice, milk = bets
    livebib.update(cfg, conn, "bets")
    mine = target.read_text().replace("Demand for", "Demand {For}") + "\n@article{milk, doi = {https://doi.org/10.1/MILK}}\n"
    target.write_text(mine)
    collection.change(cfg, [milk], "bets")
    edit(cfg, ice, year=2009)
    edit(cfg, milk, year=2009)
    assert livebib.update(cfg, conn, "bets") == {"added": [], "updated": [], "clashes": []}
    assert target.read_text() == mine


def test_removing_a_paper_keeps_its_entry(bets):
    cfg, conn, target, ice, _ = bets
    livebib.update(cfg, conn, "bets")
    text = target.read_text()
    collection.change(cfg, [ice], "bets", add=False)
    scan.scan(cfg, conn)
    livebib.update(cfg, conn, "bets")
    assert target.read_text() == text


def test_an_older_version_from_git_is_still_refs_own(bets):
    cfg, conn, target, ice, _ = bets
    livebib.update(cfg, conn, "bets")
    old = target.read_text()
    edit(cfg, ice, year=2002)
    livebib.update(cfg, conn, "bets")
    target.write_text(old)                                            # another branch
    assert livebib.update(cfg, conn, "bets")["updated"] == ["nevo2001demand"]


def test_without_its_memory_only_an_entry_it_would_write_is_its_own(bets):
    """Another Mac, or a new index: what reads as refs writes it is refs'."""
    cfg, conn, target, ice, _ = bets
    livebib.update(cfg, conn, "bets")
    livebib.state_path(cfg).unlink()
    livebib.update(cfg, conn, "bets")
    edit(cfg, ice, year=2002)
    assert livebib.update(cfg, conn, "bets")["updated"] == ["nevo2001demand"]
    livebib.state_path(cfg).unlink()
    edit(cfg, ice, year=2003)
    assert livebib.update(cfg, conn, "bets")["updated"] == []


def test_line_endings_links_and_permissions_stay(bets):
    cfg, conn, target, ice, _ = bets
    real = target.with_name("real.bib")
    real.write_bytes(b"% mine\r\n")
    real.chmod(0o640)
    target.symlink_to(real)
    livebib.update(cfg, conn, "bets")
    edit(cfg, ice, year=2002)
    assert livebib.update(cfg, conn, "bets")["updated"]
    assert target.is_symlink() and real.stat().st_mode & 0o777 == 0o640
    data = real.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n") and b"2002" in data
    assert sorted(os.listdir(target.parent)) == ["real.bib", "refs.bib"]


@pytest.mark.parametrize("content, why", [
    (b"<<<<<<< HEAD\n@article{a, title={A}}\n=======\n>>>>>>> main\n", "git conflict"),
    ("@article{a, title={Café}}".encode("latin-1"), "UTF-8"),
])
def test_a_file_it_cannot_trust_is_not_touched(bets, content, why):
    cfg, conn, target, _, _ = bets
    target.write_bytes(content)
    with pytest.raises(livebib.CannotWrite, match=why):
        livebib.update(cfg, conn, "bets")
    assert target.read_bytes() == content
    assert why in livebib.problems(cfg)["bets"]
    target.write_text("")
    livebib.update(cfg, conn, "bets")
    assert not livebib.problems(cfg)


def test_the_page_hears_why_a_file_is_not_up_to_date(bets):
    cfg, _, target, _, _ = bets
    client = TestClient(create_app(watch=False))
    watcher = Watcher(cfg)
    exporter = librarybib.Exporter(cfg, on_change=watcher._bib_changed)

    def shown():                                                      # what the menus and windows read
        return next(c for c in client.get("/api/sidebar").json()["collections"] if c["name"] == "bets")["bib_problem"]

    exporter.run_once()
    assert shown() is None and watcher.generation == 0
    target.write_text("<<<<<<< HEAD\n")
    exporter.run_once()
    assert "git conflict" in shown() and watcher.generation == 1 and "bets" in watcher.last_message
    exporter.run_once(force=True)
    assert watcher.generation == 1                                    # said once
    target.write_text("")
    exporter.run_once()
    assert shown() is None and watcher.generation == 2


def test_an_entry_whose_braces_do_not_close_is_not_replaced(bets):
    cfg, conn, target, ice, milk = bets
    livebib.update(cfg, conn, "bets")
    broken = "@article{nevo2001demand,\n  title = {Demand for Ice Cream,\n\n@article{x, title={Other}}\n"
    target.write_text(broken)
    edit(cfg, ice, year=2002)
    livebib.update(cfg, conn, "bets")
    assert target.read_text() == broken


def test_a_key_used_for_another_paper_is_reported(bets):
    cfg, conn, target, _, _ = bets
    target.write_text("@article{nevo2001demand, title = {Mergers with Differentiated Products}}\n")
    assert livebib.update(cfg, conn, "bets")["clashes"] == ["nevo2001demand"]
    assert "nevo2001demand" in livebib.problems(cfg)["bets"]
    target.write_text("@article{nevo2001demand, title = {Demand for Ice Cream: A Study}}\n")
    assert livebib.update(cfg, conn, "bets")["clashes"] == []


def test_a_missing_repository_is_not_made(bets):
    cfg, conn, target, _, _ = bets
    target.parent.rmdir()
    with pytest.raises(livebib.CannotWrite, match="not on this Mac"):
        livebib.update(cfg, conn, "bets")
    assert not target.parent.exists()


def test_the_background_thread_keeps_it_and_one_failure_does_not_stop_the_rest(bets):
    cfg, _, target, ice, milk = bets
    collection.register(cfg, "a-broken-one", bib_file="/nowhere/x.bib", bib_live=True)
    exporter = librarybib.Exporter(cfg)
    assert exporter.run_once()
    good = target.read_text()
    assert "nevo2001demand" in good
    target.write_text("")                                             # a pull, with no change in refs
    exporter.run_once()
    assert target.read_text().strip() == good.strip()
    collection.change(cfg, [milk], "bets")
    exporter.run_once()
    assert "berry1995prices" in target.read_text()


def test_the_switch_on_the_page(bets):
    cfg, _, target, _, _ = bets
    collection.register(cfg, "bets", bib_live=False)
    assert "bib_live" not in collection.load(cfg)["bets"]
    client = TestClient(create_app(watch=False))

    def row():
        return next(c for c in client.get("/api/collections").json()["collections"] if c["name"] == "bets")

    assert not row()["bib_live"]
    answer = client.post("/api/collections/live-bib", json={"name": "bets", "on": True}, headers=H).json()
    assert answer["bib"]["added"] == ["nevo2001demand"] and row()["bib_live"] and target.exists()
    client.post("/api/collections/live-bib", json={"name": "bets", "on": False}, headers=H)
    assert not row()["bib_live"] and "nevo2001demand" in target.read_text()

    new = lambda **k: client.post("/api/collections/new", json={"name": "bets", **k}, headers=H)  # noqa: E731
    assert new(bib_file=str(target), bib_live=True).json()["bib"]["added"] == []
    for bad in ("/nowhere/x.bib", str(target.with_suffix(".tex")), str(librarybib.path(cfg)), ""):
        assert new(bib_file=bad, bib_live=True).status_code == 400
    assert row()["bib_file"] == str(target)                           # a refused one saves nothing
    assert new(bib_file="", bib_live=False).status_code == 200 and not row()["bib_live"]


def test_the_command_line(bets, capsys):
    cfg, _, target, _, _ = bets
    collection.register(cfg, "bets", bib_live=False)
    assert cli.main(["project", "new", "bets", "--update-bib"]) == 0
    assert "1 added" in capsys.readouterr().out and target.exists()
    assert cli.main(["project", "new", "bets", "--no-update-bib"]) == 0
    assert not livebib.live(cfg)
    assert cli.main(["project", "new", "x", "--bib", "/nowhere/x.bib", "--update-bib"]) == 2
    assert "x" not in collection.load(cfg)
