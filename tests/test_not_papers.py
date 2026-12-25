"""PDFs that are not papers, in a library from when refs told slides, problem
sets, syllabi and notes apart: kept as they are, and out of the lists."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from refs import cli, config, index, pipeline, scan, settings
from refs.web.app import create_app
from test_works import write_read


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    (tmp_path / "config.toml").write_text(
        'roots = ["Papers"]\ndump = "Papers"\nmaterial_dirs = ["canvas-sync"]\n')     # a setting that is gone
    cfg = config.load()

    def add(name, **about):
        path = root / "Papers" / name
        path.write_bytes(name.encode())
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        write_read(cfg, file_hash, year=2020, family="Berry", **about)
        return file_hash

    add("a.pdf", title="Demand for cars", doi="10.1/a")
    slides = add("b.pdf", title="Demand slides", status="classified", kind="slides")
    scan.scan(cfg, index.connect(cfg))
    return cfg, slides


def titles(answer):
    return [i["title"] for i in answer.json()["items"]]


def test_the_page_lists_them_only_when_asked(lib):
    page = TestClient(create_app(watch=False))
    for q in ("", "demand"):
        found = page.get("/api/search", params={"q": q})
        assert titles(found) == ["Demand for cars"] and not found.json()["unidentified"]
    for q in ("kind:other", "demand status:classified"):
        assert titles(page.get("/api/search", params={"q": q})) == ["Demand slides"]


def test_the_page_says_how_many_and_lists_them(lib):
    page = TestClient(create_app(watch=False))
    assert page.get("/api/sidebar").json()["presets"]["aside"] == 1
    assert titles(page.get("/api/search", params={"view": "aside"})) == ["Demand slides"]
    assert titles(page.get("/api/search", params={"view": "aside", "q": "cars"})) == []


def test_find_lists_them_only_when_asked(lib, capsys):
    assert cli.main(["find", "demand", "--json"]) == 0
    assert [i["title"] for i in json.loads(capsys.readouterr().out)] == ["Demand for cars"]
    assert cli.main(["find", "kind:other", "--json"]) == 0
    assert [(i["title"], i["kind"]) for i in json.loads(capsys.readouterr().out)] == [("Demand slides", "other")]


def test_nothing_saved_is_lost(lib):
    cfg, slides = lib
    assert (cfg.dropbox_root / "Papers/b.pdf").is_file()
    assert pipeline.load_read(cfg, slides)["reading"]["kind"] == "slides"
    # Looking it up again still works with a kind the model no longer gives.
    old = pipeline.load_read(cfg, slides)
    old["pdf"] = {"pages": 30, "has_text": True, "ids": {}}
    old["reading"] |= {"confidence": "high", "notes": None}
    again = pipeline.process_file(cfg, None, slides, "Papers/b.pdf", previous=old)
    assert (again["status"], again["reading"]["kind"]) == ("classified", "other")


def test_a_settings_file_with_the_old_setting_still_works(lib):
    assert settings.save({"ask": "never"}).ask == "never"
    assert "material_dirs" in config.config_path().read_text()
