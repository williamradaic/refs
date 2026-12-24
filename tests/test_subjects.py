"""The fields and methods papers are tagged with (subjects.py): choosing them, and using them."""

import json

import pytest
from fastapi.testclient import TestClient

from refs import config, llm, records, settings, subjects, works
from refs.web.app import create_app

from test_providers import READING, choice, read, reply, service

H = {"X-Refs": "1"}
ECONOMICS = subjects.BY_NAME["Economics"]


@pytest.fixture
def path(tmp_path, monkeypatch):
    (tmp_path / "Dropbox" / "papers").mkdir(parents=True)
    path = tmp_path / "config.toml"
    path.write_text('roots = ["papers"]\ndump = "papers"\n')
    monkeypatch.setenv("REFS_CONFIG", str(path))
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(tmp_path / "Dropbox"))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    return path


def test_economics_is_the_default(path):
    cfg = config.load()
    assert (cfg.fields, cfg.methods) == (ECONOMICS.fields, ECONOMICS.methods)
    assert subjects.matching(cfg.fields, cfg.methods) == subjects.DEFAULT
    assert "industrial organization" in cfg.fields and "structural estimation" in cfg.methods


def test_ready_made_lists_are_clean():
    for s in subjects.SUBJECTS:
        for names in (s.fields, s.methods):
            assert names and names == subjects.clean(names) and not any("," in n for n in names)


def test_lists_are_tidied_when_saved(path):
    cfg = settings.save({"fields": ["Ethics,  philosophy of   mind", "ethics", ""], "methods": []})
    assert cfg.fields == ["Ethics", "philosophy of mind"] and cfg.methods == []
    assert config.load().fields == cfg.fields
    with pytest.raises(settings.SettingError, match="at least one field"):
        settings.save({"fields": [" "]})
    assert config.load().fields == cfg.fields


@pytest.mark.parametrize("line", ["fields = []", 'fields = "ethics"', "methods = [1]"])
def test_a_mistake_in_the_file_is_named(path, line):
    path.write_text(line + "\n")
    with pytest.raises(SystemExit, match=line.split()[0]):
        config.load()


def test_the_model_gets_the_lists_and_only_their_names_are_kept():
    answer = {**READING, "fields": ["ETHICS", "finance"], "methods": ["Case Study", "theory"]}
    api, got = service("openai", reply(json.dumps(answer)))
    reading, _ = read(api, choice("openai"), fields=["Ethics", "logic"], methods=["case study"])
    told = got[0][1]["messages"][0]["content"]
    assert "from this list: Ethics, logic." in told and "from this list: case study." in told
    assert "industrial organization" not in told and "%" not in llm.instructions(["a"], ["b"])
    assert reading.fields == ["Ethics"] and reading.methods == ["case study"]


def test_no_methods_is_allowed():
    api, got = service("openai", reply(json.dumps({**READING, "methods": ["theory"]})))
    reading, _ = read(api, choice("openai"), methods=[])
    assert "- methods: always an empty list." in got[0][1]["messages"][0]["content"]
    assert reading.methods == []


def test_papers_already_read_keep_their_tags(path):
    cfg = config.load()
    printed = {**READING, "fields": ["industrial organization"], "methods": ["structural estimation"], "topics": ["cars"]}
    records.write_json(records.reads_dir(cfg) / "h1.json", {
        "hash": "h1", "path": "papers/a.pdf", "status": "extracted", "reading": printed, "registry": None,
        "issues": [], "pending": [], "pdf": {"pages": 1, "has_text": True, "ids": {}, "fingerprint": None}})
    works.sync(cfg)
    before = [w["tags"] for w in works.load_all_readonly(cfg).values()]
    assert before == [["industrial organization", "structural estimation", "cars"]]
    history = subjects.BY_NAME["History"]
    after = settings.save({"fields": history.fields, "methods": history.methods})
    works.sync(after)
    assert [w["tags"] for w in works.load_all_readonly(after).values()] == before


def test_the_page_offers_the_subjects(path):
    client = TestClient(create_app(watch=False))
    shown = client.get("/api/settings").json()
    assert shown["subjects"][0] == {"name": "Economics", "fields": ECONOMICS.fields, "methods": ECONOMICS.methods}
    assert client.get("/api/onboarding").json()["subject"] == "Economics"
    assert client.post("/api/settings", json={"changes": {"methods": ["theory"]}}, headers=H).status_code == 200
    assert client.get("/api/onboarding").json()["subject"] is None      # your own lists now
