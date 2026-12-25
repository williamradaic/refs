"""The settings page's back end: checking, saving and applying config.toml (settings.py)."""

from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refs import ask, budget, config, index, keys, providers, settings
from refs.web.app import create_app

import pdfs

pytestmark = pytest.mark.generic_defaults
H = {"X-Refs": "1"}

ORIGINAL = """\
# My refs settings.

# Where my papers are.
roots = ["papers", "inbox"]   # papers, and the quick-add folder
dump = "inbox"
contact_email = "jane@example.edu"
"""


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    for folder in ["papers/io", "classes", "inbox"]:
        (root / folder).mkdir(parents=True)
    path = tmp_path / "config.toml"
    path.write_text(ORIGINAL)
    monkeypatch.setenv("REFS_CONFIG", str(path))
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    lib.root, lib.path = root.resolve(), path
    return lib


def test_saving_changes_only_those_keys_and_keeps_comments(lib):
    cfg = settings.save({"roots": ["papers", "classes", "inbox"], "auto_process": "dump"})
    text = lib.path.read_text()
    assert "# Where my papers are." in text and "# My refs settings." in text
    assert 'contact_email = "jane@example.edu"' in text
    assert cfg.roots == ["papers", "classes", "inbox"] and cfg.auto_process == "dump"
    assert (lib.path.parent / "config.toml.bak").read_text() == ORIGINAL
    assert config.load().roots == ["papers", "classes", "inbox"]


def test_the_quick_add_folder_is_always_watched(lib):
    # Left out of the watched folders, it is added back; a new one is created.
    assert settings.save({"roots": ["papers"]}).roots == ["papers", "inbox"]
    cfg = settings.save({"dump": "to-read"})
    assert cfg.roots == ["papers", "inbox", "to-read"] and (lib.root / "to-read").is_dir()
    # Inside a watched folder already: nothing to add.
    assert settings.save({"dump": "papers/new", "roots": ["papers"]}).roots == ["papers"]


def test_a_new_file_starts_with_a_header(lib):
    lib.path.unlink()
    settings.save({"roots": ["papers"]})
    assert lib.path.read_text().startswith("# refs settings.")


def test_folders_from_the_dialog_are_stored_inside_the_library(lib, tmp_path):
    cfg = settings.save({"roots": [str(lib.root / "papers"), "classes/"]})
    assert cfg.roots == ["papers", "classes", "inbox"]
    with pytest.raises(settings.SettingError, match="not inside the library folder") as error:
        settings.save({"roots": [str(tmp_path)]})
    assert error.value.key == "roots"
    with pytest.raises(settings.SettingError, match="no folder 'paper'"):
        settings.save({"roots": ["paper"]})          # a typo is caught, not saved
    assert config.load().roots == ["papers", "classes", "inbox"]


def test_protective_lists_store_only_additions(lib):
    settings.save({"ignore_dirs": [".git", "admin", "Figures"], "exclude_paths": ["papers/visa"]})
    text = lib.path.read_text()
    assert 'ignore_dirs = ["admin"]' in text           # the defaults are not copied in
    cfg = config.load()
    assert {".git", "figures", "admin"} <= cfg.ignore_dirs
    shown = {f["key"]: f for f in settings.current(cfg)["fields"]}
    assert shown["ignore_dirs"]["value"] == ["admin"] and ".git" in shown["ignore_dirs"]["builtin"]


def test_bad_values_are_refused_and_nothing_is_written(lib):
    for change, message in [
        ({"contexts": ["Classes/{semester}"]}, "unknown placeholder"),
        ({"layout": "law"}, "must be one of"),
        ({"notes_folder": str(lib.root / "no" / "such")}, "there is no folder"),
        ({"notes_folder": "paper-notes"}, "in full"),
        ({"notes_folder": str(lib.path)}, "not a folder"),
        ({"ask_monthly_cap": -1}, "0 or more"),
        ({"no_rename": ["a/b"]}, "without slashes"),
        ({"index_db": "/tmp/x"}, "cannot be changed here"),
    ]:
        with pytest.raises(settings.SettingError, match=message):
            settings.save(change)
    assert lib.path.read_text() == ORIGINAL


def test_notes_folder_and_dump(lib, tmp_path):
    folder = tmp_path / "Paper notes"
    cfg = settings.save({"notes_folder": str(folder), "dump": "to-read"})
    assert cfg.notes_folder == folder.resolve()
    assert folder.is_dir() and (lib.root / "to-read").is_dir()               # created for you
    assert settings.save({"notes_folder": ""}).notes_folder is None
    # Inside a vault, the folders on the way are made too.
    (tmp_path / "Vault" / ".obsidian").mkdir(parents=True)
    assert settings.save({"notes_folder": str(tmp_path / "Vault" / "phd" / "refs")}).notes_folder.is_dir()
    # The vault itself, picked in the dialog, means a folder in it.
    assert settings.notes_folder_in(tmp_path / "Vault") == tmp_path / "Vault" / "refs"
    assert settings.notes_folder_in(folder) == folder


def test_older_vault_settings_are_kept_until_the_folder_is_changed(lib, tmp_path):
    lib.path.write_text(ORIGINAL + f'obsidian_vault = "{tmp_path}/v"\nobsidian_folder = "phd"\n')
    assert settings.save({"dump": "inbox"}).notes_folder == tmp_path / "v" / "phd"
    assert "obsidian_vault" in lib.path.read_text()
    assert settings.save({"notes_folder": str(tmp_path / "n")}).notes_folder == (tmp_path / "n").resolve()
    assert "obsidian" not in lib.path.read_text()


def test_rules_are_checked_against_the_whole_file(lib):
    cfg = settings.save({"contexts": ["classes/{term}/{course}"], "layout": "phd"})
    assert cfg.contexts == ["classes/{term}/{course}"] and cfg.layout == "phd"


def test_annotation_authors_found_in_pdfs(lib, tmp_path):
    pdf = lib.root / "papers" / "a.pdf"
    pdf.write_bytes(pdfs.make(["Some text to highlight"],
                              [pdfs.mark(author) for author in ["Jane Doe", "Jane Doe", "Instructor"]]))
    cfg = config.load()
    conn = index.connect(cfg)
    conn.execute("INSERT INTO paths (path, hash) VALUES (?, ?)", ("papers/a.pdf", "h1"))
    found = {a["name"]: a for a in settings.annotation_authors(cfg, conn)}
    assert found["Jane Doe"]["marks"] == 2 and found["Jane Doe"]["files"] == 1
    assert found["Instructor"]["marks"] == 1


def test_the_look_has_defaults_and_is_checked(lib):
    cfg = config.load()
    assert (cfg.theme, cfg.mode, cfg.helper, cfg.cite_style) == ("paper-orange", "auto", True, "apa")
    cfg = settings.save({"theme": "bondi", "mode": "dark", "helper": False, "cite_style": "aer"})
    assert (cfg.theme, cfg.mode, cfg.helper, cfg.cite_style) == ("bondi", "dark", False, "aer")
    assert "helper = false" in lib.path.read_text()
    for change in [{"theme": "dark"}, {"mode": "night"}, {"helper": "no"}, {"cite_style": "mla"}]:
        with pytest.raises(settings.SettingError) as error:
            settings.save(change)
        assert error.value.key in change
    lib.path.write_text(ORIGINAL + 'helper = "no"\n')
    with pytest.raises(SystemExit, match="helper must be true or false"):
        config.load()


def test_a_change_of_looks_keeps_the_last_real_backup(lib):
    settings.save({"auto_process": "dump"})
    settings.save({"theme": "harbor"})
    assert (lib.path.parent / "config.toml.bak").read_text() == ORIGINAL
    settings.save({"theme": "bondi", "auto_process": "all"})
    assert 'theme = "harbor"' in (lib.path.parent / "config.toml.bak").read_text()


def test_only_unset_never_replaces_a_choice(lib):
    assert settings.save({"mode": "dark"}, only_unset=True).mode == "dark"
    cfg = settings.save({"mode": "light", "cite_style": "chicago"}, only_unset=True)
    assert cfg.mode == "dark" and cfg.cite_style == "chicago"


def test_every_setting_belongs_to_a_section(lib):
    sections = [s.id for s in settings.SECTIONS]
    assert {f.section for f in settings.FIELDS} <= set(sections)
    assert len(settings.BY_KEY) == len(settings.FIELDS)
    # In the order the window lists them.
    order = [sections.index(f.section) for f in settings.FIELDS]
    assert order == sorted(order)
    for f in settings.FIELDS:
        assert f.key in config.DEFAULTS or f.key == "dropbox_root"
        assert set(f.labels) == set(f.choices) or not f.labels


def test_spending_this_month(lib):
    cfg = config.load()
    assert settings.spending(cfg) == {"read": 0.0, "ask": 0.0}
    assert not cfg.index_db.exists()                 # asking makes no index
    with closing(index.connect(cfg)) as conn:
        budget.record(conn, 0.25)
        budget.record(conn, 0.5)
        ask._record(conn, "key", "ice cream", [], 0.125)
        conn.execute("INSERT INTO spending VALUES ('2020-01-31T00:00:00+00:00', 'read', 9)")
        conn.execute("INSERT INTO asks VALUES ('old', '2020-01-31T00:00:00+00:00', 'q', '[]', 9)")
        conn.commit()
    assert settings.spending(cfg) == {"read": 0.75, "ask": 0.125}
    assert settings.current(cfg)["spending"] == {"read": 0.75, "ask": 0.125}


# --- the web API --------------------------------------------------------------------

def test_api_saves_and_uses_new_settings_at_once(lib):
    client = TestClient(create_app())
    shown = client.get("/api/settings").json()
    assert {f["key"] for f in shown["fields"]} >= {"roots", "dump", "notes_folder"}
    # Changing anything needs the page's own header.
    assert client.post("/api/settings", json={"changes": {"dump": "inbox"}}).status_code == 403
    answer = client.post("/api/settings", json={"changes": {"dump": "inbox"}}, headers=H)
    assert answer.status_code == 200
    assert client.get("/api/sidebar").json()["dump"] == "inbox"   # no restart needed
    bad = client.post("/api/settings", json={"changes": {"roots": ["nope"]}}, headers=H)
    assert bad.status_code == 400 and bad.json()["key"] == "roots"


def test_api_key_is_stored_never_shown(lib, monkeypatch):
    stored = []
    monkeypatch.setattr(keys, "set_api_key", lambda key, provider: stored.append(key))
    # Checked with Anthropic in real use; here, any well-formed key passes.
    monkeypatch.setattr(providers, "problem_with",
                        lambda choice, key: None if key.startswith("sk-ant-") else "not a key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = TestClient(create_app())
    assert client.post("/api/settings/key", json={"key": "hello"}, headers=H).status_code == 400
    good = "sk-ant-" + "x" * 40
    assert client.post("/api/settings/key", json={"key": good}, headers=H).status_code == 200
    assert stored == [good]
    assert good not in client.get("/api/settings").text


def test_api_look_is_saved_at_once_and_drawn_by_the_server(lib, monkeypatch):
    from refs import scan
    client = TestClient(create_app())
    assert '<html lang="en" data-theme="paper-orange" data-mode="auto" data-helper="on" data-cite-style="apa">' \
        in client.get("/").text
    monkeypatch.setattr(scan, "scan", lambda *a, **k: pytest.fail("a change of looks scans nothing"))
    changes = {"theme": "bondi", "mode": "light", "helper": False}
    assert client.post("/api/preferences", json={"changes": changes}).status_code == 403
    saved = client.post("/api/preferences", json={"changes": changes}, headers=H)
    assert saved.json() == {**changes, "cite_style": "apa"}
    for page in ["/", "/capture", "/bookmarklet"]:
        assert 'data-theme="bondi" data-mode="light" data-helper="off"' in client.get(page).text
    bad = client.post("/api/preferences", json={"changes": {"theme": "aqua"}}, headers=H)
    assert bad.status_code == 400 and bad.json()["key"] == "theme"
    assert client.post("/api/preferences", json={"changes": {"dump": "x"}}, headers=H).status_code == 400
    # What the browser remembered from before does not undo a choice.
    old = client.post("/api/preferences", json={"changes": {"mode": "dark", "cite_style": "aer"}, "only_unset": True},
                      headers=H)
    assert old.json()["mode"] == "light" and old.json()["cite_style"] == "aer"


def test_api_opens_the_settings_file(lib, monkeypatch):
    from refs.web import app as web
    ran = []
    monkeypatch.setattr(web.subprocess, "run", lambda args, **k: ran.append(args))
    lib.path.unlink()
    client = TestClient(create_app())
    client.post("/api/settings/file", json={}, headers=H)
    client.post("/api/settings/file", json={"reveal": True}, headers=H)
    assert ran == [["open", "-t", str(lib.path)], ["open", "-R", str(lib.path)]]
    assert lib.path.read_text() == settings.HEADER


def test_api_folder_dialog_for_a_folder_anywhere_on_the_mac(lib, monkeypatch, tmp_path):
    """The Downloads folder may lie outside the library; it is shown with a "~"."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    asked = []
    monkeypatch.setattr(settings, "choose_folder", lambda prompt, start=None: asked.append(start) or tmp_path / "Down")
    answer = TestClient(create_app()).post("/api/settings/folder", headers=H, json={"prompt": "x", "kind": "local"}).json()
    assert asked == [tmp_path]
    assert answer == {"path": str(tmp_path / "Down"), "short": "~/Down"}
