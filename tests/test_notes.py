"""Reading notes, in an Obsidian vault and in a plain folder (notes.py)."""

import dataclasses
from pathlib import Path

import pytest

from refs import notes
from refs.config import Config

WORK = {
    "id": "wabc123", "citekey": "odonoghue2006optimal",
    "meta": {"title": "Optimal Sin Taxes", "year": 2006, "doi": "10.1/x",
             "authors": [{"given": "Ted", "family": "O'Donoghue"},
                         {"given": "Matthew", "family": "Rabin"}]},
}


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    base = Config(dropbox_root=tmp_path, index_db=tmp_path / "index.db")
    return dataclasses.replace(base, notes_folder=vault / "phd" / "refs")


def test_missing_note_reads_empty_and_is_not_created_empty(cfg):
    note = notes.read(cfg, WORK)
    assert note == note | {"body": "", "version": "", "exists": False, "available": True}
    notes.write(cfg, WORK, "  \n", "")
    assert not notes.path_for(cfg, WORK).exists()


def test_first_save_writes_properties_then_keeps_them(cfg):
    first = notes.write(cfg, WORK, "Key idea: sin taxes correct self-control.", "")
    text = notes.path_for(cfg, WORK).read_text()
    assert text.startswith("---\ntitle: \"Optimal Sin Taxes\"\nauthors:\n  - \"Ted O'Donoghue\"")
    assert "citekey: odonoghue2006optimal\nrefs: wabc123\n" in text
    assert "\"O'Donoghue and Rabin (2006)\"" in text
    assert first["body"] == "Key idea: sin taxes correct self-control.\n"

    # A property added in Obsidian survives the next save from the page.
    path = notes.path_for(cfg, WORK)
    path.write_text(text.replace("refs: wabc123\n", "refs: wabc123\nstatus: done\n"))
    version = notes.read(cfg, WORK)["version"]
    notes.write(cfg, WORK, "Rewritten.", version)
    text = path.read_text()
    assert "status: done\n" in text and text.endswith("---\n\nRewritten.\n")


def test_save_refused_if_file_changed_since_it_was_read(cfg):
    version = notes.write(cfg, WORK, "From the page.", "")["version"]
    path = notes.path_for(cfg, WORK)
    path.write_text(path.read_text() + "Added in Obsidian.\n")
    with pytest.raises(notes.Conflict):
        notes.write(cfg, WORK, "From the page, again.", version)
    assert "Added in Obsidian." in path.read_text()


def test_missing_folder_means_no_write(cfg, tmp_path):
    cfg = dataclasses.replace(cfg, notes_folder=tmp_path / "nowhere")
    assert notes.read(cfg, WORK)["available"] is False
    with pytest.raises(FileNotFoundError):
        notes.write(cfg, WORK, "text", "")


# --- a plain folder, no Obsidian ------------------------------------------------------

@pytest.fixture
def plain(tmp_path: Path) -> Config:
    folder = tmp_path / "paper notes"
    folder.mkdir()
    return Config(dropbox_root=tmp_path, index_db=tmp_path / "index.db", notes_folder=folder)


def test_a_note_in_a_vault_links_to_obsidian(cfg):
    note = notes.read(cfg, WORK)
    assert note["uri"] == "obsidian://open?vault=vault&file=phd/refs/odonoghue2006optimal"
    assert note["file"] == "phd/refs/odonoghue2006optimal.md" and note["open"] == ""


def test_a_plain_folder_works_like_a_vault(plain):
    note = notes.write(plain, WORK, "Sin taxes.", "")
    assert note["available"] and note["uri"] == "" and note["open"] == "odonoghue2006optimal.md"
    assert (plain.notes_folder / "odonoghue2006optimal.md").read_text().endswith("\nSin taxes.\n")
    assert notes.bodies(plain) == {"odonoghue2006optimal": "Sin taxes."}
    assert notes.open_path(plain, note["open"]) == plain.notes_folder.resolve() / note["open"]


def test_only_notes_in_the_folder_can_be_opened(plain, tmp_path):
    (tmp_path / "secret.md").write_text("x")
    (plain.notes_folder / "run.sh").write_text("x")
    (plain.notes_folder / "link.md").symlink_to(tmp_path / "secret.md")
    for name in ["../secret.md", str(tmp_path / "secret.md"), "run.sh", "link.md", "missing.md", ""]:
        assert notes.open_path(plain, name) is None


def test_backlinks_in_a_plain_folder(plain):
    notes.write(plain, WORK, "See [[odonoghue2006optimal]] itself.", "")
    (plain.notes_folder / "projects").mkdir()
    for name, text in {
        "a.md": "As in [[odonoghue2006optimal|OR06]].",
        "projects/b.md": "See [their paper](../odonoghue2006optimal.md#model).",
        "c.md": "See [it](<odonoghue2006optimal.md>) and [x](y.md).",
        "d.md": "Not [this](https://example.com/odonoghue2006optimal.md) nor odonoghue2006optimal.",
    }.items():
        (plain.notes_folder / name).write_text(text)
    links = notes.backlinks(plain, "odonoghue2006optimal")
    assert [link["open"] for link in links] == ["a.md", "c.md", "projects/b.md"]
    assert all(link["uri"] == "" for link in links)


def test_a_folder_that_went_missing_is_not_made_again(plain):
    plain.notes_folder.rmdir()
    note = notes.read(plain, WORK)
    assert not note["available"] and "was not found" in note["problem"]
    with pytest.raises(FileNotFoundError, match="was not found"):
        notes.write(plain, WORK, "text", "")
    assert not plain.notes_folder.exists()


def test_pdfs_beside_the_notes_are_still_watched(tmp_path):
    from refs.watch import Watcher
    cfg = Config(dropbox_root=tmp_path, index_db=tmp_path / "i.db", roots=["papers"],
                 notes_folder=tmp_path / "papers")
    watcher = Watcher(cfg, notifier=None)
    assert watcher.relevant(str(tmp_path / "papers" / "a.pdf"), False)
    assert watcher.relevant(str(tmp_path / "papers" / "a.md"), False)
    elsewhere = Watcher(dataclasses.replace(cfg, notes_folder=tmp_path / "notes"), notifier=None)
    assert elsewhere.relevant(str(tmp_path / "notes" / "a.md"), False)
    assert not elsewhere.relevant(str(tmp_path / "notes" / "a.pdf"), False)


def test_the_page_opens_a_note_file(plain, monkeypatch):
    from fastapi.testclient import TestClient

    from refs.web import app
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(plain.dropbox_root))
    monkeypatch.setenv("REFS_INDEX_DB", str(plain.index_db))
    monkeypatch.setitem(app.config.DEFAULTS, "notes_folder", str(plain.notes_folder))
    ran = []
    # The Mac has no program for .md files: the text editor opens it.
    monkeypatch.setattr(app.subprocess, "run", lambda command, **_: (
        ran.append(command), type("Done", (), {"returncode": "-t" not in command}))[1])
    path = plain.notes_folder / "a.md"
    path.write_text("x")
    client = TestClient(app.create_app())
    assert client.post("/api/notes/open", json={"file": "a.md"}).status_code == 403
    assert client.post("/api/notes/open", json={"file": "../a.md"}, headers={"X-Refs": "1"}).status_code == 404
    assert client.post("/api/notes/open", json={"file": "a.md"}, headers={"X-Refs": "1"}).status_code == 200
    assert ran == [["open", str(path.resolve())], ["open", "-t", str(path.resolve())]]
