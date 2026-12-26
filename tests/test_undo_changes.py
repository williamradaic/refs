"""Undo for what you change about a paper (web/undo.py), and tags for many papers at once."""

import pytest
from fastapi.testclient import TestClient

from refs import index, records, works
from refs.web.app import create_app
from refs.web.undo import Changes
from test_search import lib  # noqa: F401  (a fixture)

HEADERS = {"X-Refs": "1"}


@pytest.fixture
def web(lib):  # noqa: F811
    client = TestClient(create_app(watch=False), headers=HEADERS)
    ids = {w["meta"]["authors"][0]["family"]: i for i, w in works.load_all(lib.cfg).items()}

    def send(path, **body):
        answer = client.post(path, json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()
    return lib, client, ids, send


def disk(lib, work_id):  # noqa: F811
    return records.read_json(works.works_dir(lib.cfg) / f"{work_id}.json")


@pytest.mark.parametrize("path, body", [
    ("read", {"status": "read"}), ("reads", {"status": "read", "note": "for class"}),
    ("queue", {"on": False}), ("queue", {"on": None, "priority": "next"}),
    ("tags", {"add_user": ["classic"]}), ("tags", {"hide_auto": ["demand estimation"]}), ("tags", {"remove_user": ["old"]}),
    ("edit", {"fields": {"title": "Another", "year": "1999", "doi": "10.1/x"}}), ("confirm", {}),
])
def test_each_change_goes_back(web, path, body):
    lib, client, ids, send = web  # noqa: F811
    berry = ids["Berry"]
    send(f"/api/work/{berry}/queue", on=True, note="check IV")
    send(f"/api/work/{berry}/tags", add_user=["old"])
    before, row = disk(lib, berry), index.search(lib.conn, [], {"author": "berry"})
    done = send(f"/api/work/{berry}/{path}", **body)
    assert disk(lib, berry) != before
    back = send("/api/undo-changes", tokens=[done["undo"]])
    assert back["forgotten"] == back["changed"] == 0
    assert back["undone"][berry]["tags"] == row[0]["tags"] and back["undone"][berry]["queue_note"] == "check IV"
    assert disk(lib, berry) == before
    assert index.search(lib.conn, [], {"author": "berry"}) == row
    # A token is good for one time.
    assert send("/api/undo-changes", tokens=[done["undo"]])["forgotten"] == 1


def test_details_of_a_paper_without_a_pdf_go_back(web):
    lib, client, ids, send = web  # noqa: F811
    work = works.load_one(lib.cfg, ids["Berry"])
    work["files"] = []                               # nothing to derive its details from again
    records.write_json(works.works_dir(lib.cfg) / f"{work['id']}.json", work)
    done = send(f"/api/work/{work['id']}/edit", fields={"title": "Another"})
    assert disk(lib, work["id"])["meta"]["title"] == "Another"
    send("/api/undo-changes", tokens=[done["undo"]])
    assert disk(lib, work["id"])["meta"]["title"] == "Automobile Prices in Market Equilibrium"


def test_a_later_change_is_kept(web):
    lib, client, ids, send = web  # noqa: F811
    berry = ids["Berry"]
    first = send(f"/api/work/{berry}/read", status="reading")["undo"]
    tagged = send(f"/api/work/{berry}/tags", add_user=["classic"])["undo"]
    send(f"/api/work/{berry}/read", status="read")
    assert send("/api/undo-changes", tokens=[first]) == {"undone": {}, "forgotten": 0, "changed": 1}
    assert send("/api/undo-changes", tokens=[tagged])["undone"].keys() == {berry}
    user = disk(lib, berry)["user"]
    assert user["read_status"] == "read" and not user.get("tags")


def test_many_changes_go_back_the_last_first(web):
    lib, client, ids, send = web  # noqa: F811
    berry = ids["Berry"]
    tokens = [send(f"/api/work/{berry}/read", status=s)["undo"] for s in ("reading", "skimmed", "read")]
    assert send("/api/undo-changes", tokens=tokens)["undone"].keys() == {berry}
    assert disk(lib, berry)["user"]["read_status"] == "unread"


def test_nothing_changed_is_nothing_to_undo(web):
    lib, client, ids, send = web  # noqa: F811
    send(f"/api/work/{ids['Berry']}/tags", add_user=["old"])
    assert send(f"/api/work/{ids['Berry']}/tags", add_user=["old"])["undo"] is None
    assert Changes().take("gone") is None


def test_undo_wants_the_page_itself(web):
    assert web[1].post("/api/undo-changes", json={"tokens": []}, headers={"X-Refs": ""}).status_code == 403
    assert web[1].post("/api/tags/change", json={"work_ids": [], "tag": "a"}, headers={"X-Refs": ""}).status_code == 403


def test_tags_for_many(web):
    lib, client, ids, send = web  # noqa: F811
    every = list(ids.values())
    done = send("/api/tags/change", work_ids=[*every, "gone"], tag="  Job  market ")
    assert done["tag"] == "Job market" and set(done["changed"]) == set(every)
    assert all("Job market" in w["user_tags"] for w in done["works"].values())
    assert len(index.search(lib.conn, [], {"tag": "job-market"}, limit=None)) == len(every)
    # Written another way it is the same tag; and the model's own tags count as there.
    again = send("/api/tags/change", work_ids=every, tag="job-MARKET")
    assert again["tag"] == "Job market" and again["changed"] == [] and again["undo"] == []
    field = send("/api/tags/change", work_ids=[ids["Berry"], ids["Chetty"]], tag="Industrial-Organization")
    assert field["tag"] == "industrial organization" and field["changed"] == [ids["Chetty"]]
    # Off again, from those that have it, and back.
    off = send("/api/tags/change", work_ids=every, tag="job market", add=False)
    assert set(off["changed"]) == set(every)
    assert send("/api/undo-changes", tokens=off["undo"])["undone"]
    assert all("Job market" in disk(lib, i)["user"]["tags"] for i in every)
    assert client.post("/api/tags/change", json={"work_ids": every, "tag": " - "}).status_code == 400


def test_the_tags_there_are(web):
    lib, client, ids, send = web  # noqa: F811
    send("/api/tags/change", work_ids=[ids["Berry"]], tag="classic")
    tags = {t["name"]: t for t in client.get("/api/tags").json()["tags"]}
    assert tags["classic"] == {"name": "classic", "works": 1, "yours": True}
    assert tags["industrial organization"]["works"] >= 2 and not tags["industrial organization"]["yours"]


def test_a_mistyped_search_from_the_page(web):
    lib, client, ids, send = web  # noqa: F811
    look = lambda **q: client.get("/api/search", params=q).json()  # noqa: E731
    assert look(q="autombile")["better"] == {"query": "automobile", "words": ["automobile"]}
    assert look(q="autombile", within="tag:public-economics")["better"] is None      # none there
    assert look(q="automobile")["better"] is None
    assert look(q='"open quote', within="tag:public-economics")["items"] == []
    assert "year:2010-2015" in look(q="year:recent")["error"]
