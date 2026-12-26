"""Saved searches (searches.py): what is kept, and the numbers the sidebar shows."""

import pytest
from fastapi.testclient import TestClient

from refs import collection, records, safety, searches
from refs.web.app import create_app
from test_search import lib  # noqa: F401  (a fixture)


@pytest.fixture
def web(lib):  # noqa: F811
    return TestClient(create_app(watch=False), headers={"X-Refs": "1"})


def kept(cfg):
    return [(s["name"], s["query"]) for s in searches.listing(cfg)]


def test_saved_changed_moved_and_deleted(web, lib):  # noqa: F811
    first = web.post("/api/searches/save", json={"name": " Demand ", "query": "demand  year:1995"}).json()
    second = web.post("/api/searches/save", json={"name": "Unread", "query": "read:unread"}).json()
    assert kept(lib.cfg) == [("Demand", "demand year:1995"), ("Unread", "read:unread")]
    web.post("/api/searches/save", json={"id": first["id"], "name": "Demand", "query": "demand"})
    web.post("/api/searches/arrange", json={"ids": [second["id"], first["id"]]})
    assert kept(lib.cfg) == [("Unread", "read:unread"), ("Demand", "demand")]
    assert [s["name"] for s in web.get("/api/sidebar").json()["searches"]] == ["Unread", "Demand"]
    # Deleted, and brought back by Undo to where it was.
    assert web.post("/api/searches/delete", json={"id": second["id"]}).json() == {"deleted": True}
    assert web.post("/api/searches/delete", json={"id": second["id"]}).json() == {"deleted": False}
    web.post("/api/searches/save", json=second)
    web.post("/api/searches/arrange", json={"ids": [second["id"], first["id"]]})
    assert kept(lib.cfg) == [("Unread", "read:unread"), ("Demand", "demand")]


@pytest.mark.parametrize("name, text, why", [
    ("", "demand", "name"), ("x" * 81, "demand", "too long"), ("Other", " ", "what to search"),
    ("DEMAND", "x", "already"), ("Other", "nosuch:thing", "unknown filter"), ("Other", "year:soon", "not a year")])
def test_what_cannot_be_saved(web, lib, name, text, why):  # noqa: F811
    searches.save(lib.cfg, "Demand", "demand")
    answer = web.post("/api/searches/save", json={"name": name, "query": text})
    assert answer.status_code == 400 and why in answer.json()["detail"]
    assert kept(lib.cfg) == [("Demand", "demand")]


@pytest.mark.parametrize("text", ["demand", "year:1990-2000", "read:unread", "-demand", "author:berry", "kind:other",
                                  "status:verified", "?demand", "demand year:1800"])
def test_the_number_is_the_one_over_the_results(web, lib, text):  # noqa: F811
    saved = searches.save(lib.cfg, "One", text)
    items = web.get("/api/search", params={"q": text, "inside": True}).json()["items"]
    shown = [i for i in items if i["match"] != "text"] or items
    assert web.get("/api/searches/counts").json() == {saved["id"]: len(shown)}


def test_one_that_does_not_work_leaves_the_others(web, lib):  # noqa: F811
    good, bad = searches.save(lib.cfg, "Good", "demand"), searches.save(lib.cfg, "Bad", "later:thing")
    counts = web.get("/api/searches/counts").json()
    assert counts[good["id"]] > 0 and counts[bad["id"]] is None


def test_a_renamed_project_is_followed(lib):  # noqa: F811
    searches.save(lib.cfg, "All", "demand #bets -#Bets/lit project:bets #bets2 bets")
    collection.register(lib.cfg, "bets")
    collection.rename(lib.cfg, "bets", "thesis/wagers")
    assert kept(lib.cfg) == [("All", "demand #thesis/wagers -#thesis/wagers/lit project:thesis/wagers #bets2 bets")]


def test_changes_on_two_macs_are_both_kept(lib):  # noqa: F811
    one, two = searches.save(lib.cfg, "One", "a"), searches.save(lib.cfg, "Two", "b")
    here = searches._load(lib.cfg)
    searches.delete(lib.cfg, one["id"])                        # the other Mac, meanwhile
    searches.save(lib.cfg, "Three", "c")
    here["searches"][two["id"]]["query"] = "b2"
    records.write_json(searches.path(lib.cfg), here)
    assert kept(lib.cfg) == [("Two", "b2"), ("Three", "c")]


def test_a_second_copy_and_a_damaged_file(lib):  # noqa: F811
    import os
    searches.save(lib.cfg, "One", "a")
    file = searches.path(lib.cfg)
    copy = file.with_name("searches (conflicted copy).json")
    copy.write_text(file.read_text())
    searches.save(lib.cfg, "Two", "b")
    safety.check(lib.cfg)
    assert not copy.exists() and kept(lib.cfg) == [("One", "a"), ("Two", "b")]
    safety.make_copy(lib.cfg)
    file.write_text("{")
    os.utime(file, (1, 1))
    assert kept(lib.cfg) == [("One", "a"), ("Two", "b")]
