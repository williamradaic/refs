"""Retractions and corrections: reading Crossref's answer, asking weekly in
batches, and showing the result everywhere a paper is found or cited."""

import argparse
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from refs import cli, config, index, notices, records, resolve, works
from refs.watch import Watcher
from refs.web.app import create_app


def _update(kind, doi, date, source="retraction-watch"):
    return {"DOI": doi, "type": kind, "label": kind.capitalize(), "source": source,
            "updated": {"date-parts": [date]}}


SIGNING = "10.1073/pnas.1209746109"          # retracted
WASTE = "10.1257/aer.99.4.1278"              # corrected, in these tests
PLAIN = "10.2307/2171802"
RETRACTION = [_update("retraction", "10.1073/pnas.2115397118", [2021, 9, 13]),
              _update("retraction", "10.1073/PNAS.2115397118", [2021, 9, 13], "publisher")]
CORRECTION = [_update("erratum", "10.1257/aer.100.1.1", [2010, 3])]


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "papers-dump").mkdir(parents=True)
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    cfg = config.load()
    ids = {}
    for title, family, doi in (("Signing at the Beginning", "Shu", SIGNING), ("Active Waste", "Bandiera", WASTE),
                               ("Automobile Prices", "Berry", PLAIN), ("A Preprint", "Doe", "10.48550/arxiv.1608.00060"),
                               ("A Draft", "Roe", None)):
        record = {"title": title, "authors": [{"given": "A.", "family": family}], "year": 2012,
                  "venue": "Econometrica", "type": "journal-article", "doi": doi, "source": "crossref"}
        ids[family] = works.create_stub(cfg, record, None)["id"]
    with index.connect(cfg) as conn:
        index.refresh_derived(cfg, conn)

    class Lib:
        asked: list = []
        answers = {SIGNING: RETRACTION, WASTE: CORRECTION, PLAIN: []}

        def updates_to(self, dois):
            self.asked.append(list(dois))
            return {d: self.answers[d] for d in dois if d in self.answers}

    lib = Lib()
    lib.asked, lib.cfg, lib.ids = [], cfg, ids
    monkeypatch.setattr(resolve, "updates_to", lib.updates_to)
    return lib


def test_parse_lists_each_notice_once_and_the_worst_first():
    found = notices.parse([*CORRECTION, *RETRACTION, _update("new_version", "10.1/x", [2022]),
                           _update("expression-of-concern", "10.1/eoc", [2020, 1, 2])])
    assert [(n["kind"], n["date"]) for n in found] == [
        ("retracted", "2021-09-13"), ("concern", "2020-01-02"), ("corrected", "2010-03")]
    assert notices.parse([]) == [] and notices.parse(None) == []


def test_only_what_is_due_is_asked(lib):
    first = notices.check(lib.cfg)
    assert lib.asked == [sorted([SIGNING, WASTE, PLAIN])]      # one request; no arXiv DOI in it
    assert first["checked"] == 3 and {n["kind"] for _, n in first["new"]} == {"retracted", "corrected"}
    assert notices.check(lib.cfg)["checked"] == 0 and len(lib.asked) == 1

    # Eight days later every paper is asked about again, and only news is new.
    data = records.read_json(notices.path(lib.cfg))
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds")
    for paper in data["papers"].values():
        paper["checked"] = old
    records.write_json(notices.path(lib.cfg), data)
    lib.answers = {**lib.answers, PLAIN: RETRACTION}
    again = notices.check(lib.cfg)
    assert again["checked"] == 3 and [w["id"] for w, _ in again["new"]] == [lib.ids["Berry"]]


def test_trouble_keeps_what_was_learned(lib, monkeypatch):
    monkeypatch.setattr(notices, "BATCH", 1)
    answer = lib.updates_to

    def failing(dois):
        if len(lib.asked) == 2:
            raise resolve.Unavailable("api.crossref.org", "offline")
        return answer(dois)

    monkeypatch.setattr(resolve, "updates_to", failing)
    result = notices.check(lib.cfg)
    assert (result["checked"], result["left"]) == (2, 1) and "could not reach Crossref" in result["trouble"]
    monkeypatch.setattr(resolve, "updates_to", answer)
    assert notices.check(lib.cfg)["checked"] == 1              # only the one left

    # A paper missing from a later answer keeps the notice it had.
    lib.answers = {}
    notices.check(lib.cfg, everything=True)
    assert notices.load(lib.cfg)[SIGNING]["notices"][0]["kind"] == "retracted"


def test_background_check_flags_and_notifies(lib):
    told = []
    watcher = Watcher(lib.cfg, notifier=lambda title, message: told.append((title, message)))
    checker = notices.Checker(lib.cfg, on_change=watcher._noticed)
    checker.run_once()
    assert told == [("Lampion: retracted paper", "Signing at the Beginning")]     # not the correction
    assert watcher.generation == 1
    with index.connect(lib.cfg) as conn:
        def ids(**filters):
            return [r["work_id"] for r in index.search(conn, [], filters)]
        assert ids(has="retraction") == [lib.ids["Shu"]]
        assert ids(has="correction") == [lib.ids["Bandiera"]]
        index.refresh_derived(lib.cfg, conn)                    # a scan keeps them
        assert ids(has="retraction") == [lib.ids["Shu"]]
        with pytest.raises(ValueError):
            ids(has="nonsense")
    checker.run_once()
    assert len(told) == 1


def test_page_triage_and_seen(lib):
    notices.Checker(lib.cfg).run_once()
    client = TestClient(create_app(), base_url="http://127.0.0.1:8377")
    shu = lib.ids["Shu"]
    assert client.get("/api/sidebar").json()["presets"]["notices"] == 1
    listed = client.get("/api/search?view=notices").json()["items"]
    assert {i["work_id"] for i in listed} == {shu}          # a correction does not wait in Triage
    shown = client.get(f"/api/work/{shu}").json()
    assert shown["notices"][0]["kind"] == "retracted" and shown["notices_seen"] is False

    assert client.post(f"/api/work/{shu}/notices/seen").status_code == 403
    assert client.post(f"/api/work/{shu}/notices/seen", headers={"X-Refs": "1"}).status_code == 200
    assert client.get("/api/sidebar").json()["presets"]["notices"] == 0
    shown = client.get(f"/api/work/{shu}").json()
    assert shown["notices"] and shown["notices_seen"] is True
    everything = client.get("/api/search").json()["items"]
    assert next(i for i in everything if i["work_id"] == shu)["notices"]        # still flagged

    # Another notice about the same paper brings it back.
    lib.answers = {**lib.answers, SIGNING: [*RETRACTION, _update("retraction", "10.1/second", [2022])]}
    notices.check(lib.cfg, everything=True)
    assert client.get("/api/sidebar").json()["presets"]["notices"] == 1

    # Another DOI for the record: the notices of the old one go.
    client.post(f"/api/work/{shu}/edit", json={"fields": {"doi": PLAIN}}, headers={"X-Refs": "1"})
    everything = client.get("/api/search").json()["items"]
    assert next(i for i in everything if i["work_id"] == shu)["notices"] == []


def test_command_line(lib, capsys):
    options = argparse.Namespace(check=True, json=False)
    assert cli.cmd_notices(options) == 0
    out = capsys.readouterr().out
    assert "retracted 2021-09-13" in out and "2 of 3 checked papers" in out and "2 papers not checked" in out
    options = argparse.Namespace(check=False, json=True)
    cli.cmd_notices(options)
    assert [i["work_id"] for i in json.loads(capsys.readouterr().out)["items"]] == [lib.ids["Shu"], lib.ids["Bandiera"]]
    cli.cmd_cite(argparse.Namespace(query=["shu"], style="apa", limit=1))
    said = capsys.readouterr()
    assert "Signing" in said.out and "warning" not in said.out and "retracted 2021-09-13" in said.err


def test_request_splits_around_a_doi_crossref_refuses(monkeypatch, tmp_path):
    asked = []

    def answer(url, params=None, *, refresh=False, store=True):
        assert refresh and not store
        asked.append((url, params))
        if params is None:
            return httpx.Response(200, json={"message": {"DOI": "10.1/a,b", "updated-by": CORRECTION}})
        if "10.1/bad" in params["filter"]:
            raise resolve.Unavailable("api.crossref.org", "error", "error 400")
        return httpx.Response(200, json={"message": {"items": [
            {"DOI": d.removeprefix("doi:").upper()} for d in params["filter"].split(",")]}})

    monkeypatch.setattr(resolve, "_get", answer)
    found = resolve.updates_to(["10.1/one", "10.1/bad", "10.1/two", "10.1/a,b"])
    assert found == {"10.1/one": [], "10.1/two": [], "10.1/a,b": CORRECTION}
    assert asked[0][0].endswith("/works/10.1%2Fa%2Cb")


def test_retracted_is_not_part_of_the_title():
    def title(text):
        return resolve._from_crossref({"title": [text]}).title
    assert title("RETRACTED: Signing at the beginning") == "Signing at the beginning"
    assert title("Retracted Article: Signing") == "Signing"
    assert title("RETRACTED BY THE AUTHORS: Dividend Taxes") == "Dividend Taxes"
    assert resolve._from_openalex({"title": "RETRACTED: Signing"}).title == "Signing"
    assert title("Retraction: Signing") == "Retraction: Signing"              # the notice itself
    assert title("Withdrawn: Labor Supply after 60") == "Withdrawn: Labor Supply after 60"
