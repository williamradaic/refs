"""Removing a paper: it stays removed, and comes back whole if its PDF does."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refs import collection, records, rename, works
from refs import scan as scanner
from refs.web.app import create_app
from test_appendices import TITLE, X, cfg, hash_of, paper_and_appendix, pdf, scan, write_read  # noqa: F401


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    (tmp_path / "home/.Trash").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return tmp_path / "home"


@pytest.fixture
def paper(cfg):  # noqa: F811
    pdf(cfg.dropbox_root / "papers-dump/main.pdf", "the paper")
    conn = scan(cfg)
    file_hash = hash_of(conn, "papers-dump/main.pdf")
    write_read(cfg, file_hash, TITLE, doi="10.2307/2171802")
    scanner.scan(cfg, conn)
    [work] = works.load_all(cfg).values()
    work["user"]["notes"] = "my notes"
    records.write_json(works.works_dir(cfg) / f"{work['id']}.json", work)
    return conn, file_hash, work


def drag_back(cfg, home, name):  # noqa: F811
    os.rename(home / ".Trash" / name, cfg.dropbox_root / "papers-dump" / name)


def test_removed_paper_and_appendix_stay_removed(cfg, paper_and_appendix, home):  # noqa: F811
    conn, _, _ = paper_and_appendix
    [wid] = works.load_all(cfg)
    client = TestClient(create_app(watch=False))
    done = client.post(f"/api/work/{wid}/remove", json={"trash_files": True}, headers=X)
    assert done.status_code == 200 and len(done.json()["trashed"]) == 2
    assert works.load_all(cfg) == {}
    scanner.scan(cfg, conn)
    assert works.load_all(cfg) == {} and records.load_all_reads(cfg) == {}


def test_entry_whose_pdf_is_already_gone_stays_removed(cfg, paper):  # noqa: F811
    conn, _, work = paper
    (cfg.dropbox_root / "papers-dump/main.pdf").unlink()
    scanner.scan(cfg, conn)
    assert list(works.load_all(cfg)) == [work["id"]]          # losing a PDF is not removing the paper
    works.remove(cfg, conn, work["id"], trash_files=False)
    scanner.scan(cfg, conn)
    assert works.load_all(cfg) == {}


def test_dragging_the_pdf_back_restores_everything(cfg, paper, home):  # noqa: F811
    conn, file_hash, work = paper
    works.remove(cfg, conn, work["id"])
    scanner.scan(cfg, conn)
    drag_back(cfg, home, "main.pdf")
    scanner.scan(cfg, conn)
    [back] = works.load_all(cfg).values()
    assert (back["id"], back["citekey"], back["user"]["notes"]) == (work["id"], work["citekey"], "my notes")
    assert records.load_read(cfg, file_hash) is not None      # not paid for twice
    works.remove(cfg, conn, work["id"])                       # and it can go again
    scanner.scan(cfg, conn)
    assert works.load_all(cfg) == {}


def test_annotated_pdf_is_removed_and_restored(cfg, paper, home):  # noqa: F811
    """Marking a PDF changes its hash; its read record is under the first one."""
    conn, _, work = paper
    pdf(cfg.dropbox_root / "papers-dump/main.pdf", "the paper", mark="paper")
    scanner.scan(cfg, conn)
    works.remove(cfg, conn, work["id"])
    scanner.scan(cfg, conn)
    assert works.load_all(cfg) == {}
    drag_back(cfg, home, "main.pdf")
    scanner.scan(cfg, conn)
    assert list(works.load_all(cfg)) == [work["id"]]


def test_pdf_back_after_the_paper_was_added_again_joins_it(cfg, paper, home):  # noqa: F811
    conn, file_hash, work = paper
    works.remove(cfg, conn, work["id"])
    scanner.scan(cfg, conn)
    write_read(cfg, "other", TITLE, doi="10.2307/2171802")
    new = works.sync(cfg)["other"]
    drag_back(cfg, home, "main.pdf")
    scanner.scan(cfg, conn)
    [only] = works.load_all(cfg).values()
    assert only["id"] == new and set(only["files"]) == {"other", file_hash}


def test_copy_in_a_managed_folder_keeps_its_record(cfg, paper, monkeypatch):  # noqa: F811
    conn, file_hash, work = paper
    pdf(cfg.dropbox_root / "phd/managed/main.pdf", "x")
    (cfg.dropbox_root / "phd/managed/main.pdf").write_bytes(
        (cfg.dropbox_root / "papers-dump/main.pdf").read_bytes())
    scanner.scan(cfg, conn)
    monkeypatch.setattr(rename, "blocked_reason",
                        lambda cfg, rel: "managed" if "managed" in rel else None)
    done = works.remove(cfg, conn, work["id"])
    assert [s["path"] for s in done["skipped"]] == ["phd/managed/main.pdf"]
    assert records.load_read(cfg, file_hash) is not None


def test_restored_paper_gives_way_if_its_citekey_was_taken(cfg, paper, home):  # noqa: F811
    conn, _, work = paper
    works.remove(cfg, conn, work["id"])
    write_read(cfg, "other", "Automobile Safety and Something Else")
    other = works.load_one(cfg, works.sync(cfg)["other"])
    assert other["citekey"] == work["citekey"]
    scanner.scan(cfg, conn)
    drag_back(cfg, home, "main.pdf")
    scanner.scan(cfg, conn)
    assert works.load_one(cfg, work["id"])["citekey"] == work["citekey"] + "b"


def test_removed_paper_no_longer_counts_in_its_collection(cfg, paper):  # noqa: F811
    conn, _, work = paper
    collection.change(cfg, [work["id"]], "bets")
    scanner.scan(cfg, conn)
    assert [(c["name"], c["works"]) for c in collection.listing(cfg, conn)] == [("bets", 1)]
    works.remove(cfg, conn, work["id"])
    scanner.scan(cfg, conn)
    assert [(c["name"], c["works"]) for c in collection.listing(cfg, conn)] == [("bets", 0)]
