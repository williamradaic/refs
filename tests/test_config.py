"""The shipped defaults are generic, and refs copes with what they leave unset."""

from pathlib import Path

import pytest

from refs import config, notes
from refs.watch import Watcher

pytestmark = pytest.mark.generic_defaults


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("REFS_BASE_FOLDER", str(tmp_path / "Dropbox"))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    (tmp_path / "Dropbox").mkdir()
    return config.load()


def test_defaults_name_no_one_s_folders(cfg):
    # Nothing in the defaults may assume one person's Dropbox or vault.
    # (annotation_authors is this Mac account's own name, so it is left out.)
    text = repr({k: v for k, v in config.DEFAULTS.items() if k != "annotation_authors"}).lower()
    for personal in ["phd", "wr-vault", "william", "canvas-sync", "referee", "admission"]:
        assert personal not in text
    assert cfg.watched == [] and cfg.library == "papers-dump" and cfg.state_dir == "papers-dump/.refs"
    assert cfg.notes_folder is None and cfg.bib_files == []


def test_without_folders_refs_says_it_is_not_set_up(cfg):
    assert "refs init" in config.not_set_up(cfg)


def test_with_a_folder_it_is_set_up(tmp_path, monkeypatch, cfg):
    settings = tmp_path / "config.toml"
    settings.write_text('library = "papers-dump"\nother_folders = ["papers"]\n')
    monkeypatch.setenv("REFS_CONFIG", str(settings))
    assert config.not_set_up(config.load()) is None


def test_annotation_authors_default_to_this_mac_account(cfg, monkeypatch):
    # Preview writes the account's full name; "" counts marks with no author.
    assert cfg.annotation_authors[-1] == ""
    monkeypatch.setattr(config, "_macos_full_name", lambda: "Jane Doe")
    assert [n for n in [config._macos_full_name()] if n] + [""] == ["Jane Doe", ""]


def test_no_folder_means_notes_are_off(cfg):
    work = {"id": "w1", "citekey": "doe2020x", "meta": {}}
    assert not notes.enabled(cfg) and notes.folder(cfg) is None
    assert notes.read(cfg, work)["available"] is False
    assert notes.bodies(cfg) == {}
    with pytest.raises(FileNotFoundError, match="notes are off"):
        notes.write(cfg, work, "text", "")
    # The watcher must not treat the current folder as the notes folder.
    watcher = Watcher(cfg, notifier=None)
    assert not watcher.relevant(str(cfg.base / "a.md"), False)


@pytest.mark.parametrize("text, folder", [
    ('notes_folder = ""', None),                         # off, not the current folder
    ('notes_folder = "/n/papers"', "/n/papers"),
    # From before notes_folder: an Obsidian vault, and a folder in it.
    ('obsidian_vault = ""', None),
    ('obsidian_vault = "/v"', "/v/refs"),
    ('obsidian_vault = "/v"\nobsidian_folder = "phd/refs"', "/v/phd/refs"),
    ('obsidian_vault = "/v"\nnotes_folder = "/n"', "/n"),
    ('obsidian_vault = "/v"\nnotes_folder = ""', None),
])
def test_where_the_notes_are(cfg, text, folder):
    assert config.from_toml_text(text).notes_folder == (Path(folder) if folder else None)


def test_settings_of_older_versions_are_ignored(cfg):
    cfg = config.from_toml_text('layout = "phd"\ncontexts = ["Classes/{term}/{course}"]\ninboxes = ["Classes"]\n'
                                'library = "papers-dump"\nother_folders = ["Papers"]\n')
    assert cfg.watched == ["papers-dump", "Papers"] and not hasattr(cfg, "inboxes")


# --- the library folder and the others ----------------------------------------------------

@pytest.fixture
def home(tmp_path, monkeypatch):
    """A Mac with a Dropbox, and nothing said about where the folders are."""
    home = tmp_path / "home"
    for folder in ("Dropbox/refs-library", "Dropbox/Research", "projects/oil/papers"):
        (home / folder).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("REFS_BASE_FOLDER", raising=False)
    return home.resolve()


def test_stored_paths_and_paths_on_this_mac(home):
    cfg = config.from_toml_text('library = "~/Dropbox/refs-library"\n'
                                'other_folders = ["~/Dropbox/Research", "~/projects/oil/papers", "/Volumes/disk/pdfs"]\n'
                                'no_llm = ["~/projects/oil/papers/referee"]\n')
    assert cfg.base == home / "Dropbox" and cfg.state_dir == "refs-library/.refs"
    assert cfg.watched == ["refs-library", "Research", "~/projects/oil/papers", "/Volumes/disk/pdfs"]
    for rel in ["refs-library/a.pdf", "~/projects/oil/papers/b.pdf", "/Volumes/disk/pdfs/c.pdf"]:
        assert cfg.is_watched(rel) and cfg.relative(cfg.absolute(rel)) == rel
    assert cfg.absolute("~/projects/oil/papers") == home / "projects/oil/papers"
    assert not cfg.is_watched("~/projects/oil/x.pdf") and not cfg.is_watched("Personal/x.pdf")
    assert cfg.is_confidential("~/projects/oil/papers/referee/r.pdf")


def test_settings_from_when_the_library_was_a_whole_dropbox(home):
    """Read as they were meant: no path in the records, and no folder, changes."""
    cfg = config.from_toml_text('roots = ["Research", "refs-library"]\ndump = "refs-library"\nauto_process = "dump"\n'
                                'no_llm = ["Research/referee"]\n')
    assert (cfg.base, cfg.library, cfg.other_folders) == (home / "Dropbox", "refs-library", ["Research"])
    assert cfg.state_dir == ".refs" and cfg.auto_process == "library" and cfg.no_llm == ["Research/referee"]
    assert config.from_toml_text(f'dropbox_root = "{home}/projects"\nroots = ["oil"]\n').watched == ["papers-dump", "oil"]
    whole = config.from_toml_text('roots = ["."]\n')
    assert whole.watched == ["papers-dump", "."] and whole.is_watched("a.pdf") and not whole.is_watched("~/x.pdf")
    assert config.not_set_up(config.from_toml_text('dropbox_root = "~/Dropbox"\n'))
    with pytest.raises(SystemExit, match="in full"):
        config.from_toml_text('library = "Papers"\n')
