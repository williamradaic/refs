"""Your data stays whole: changes at the same time, damaged records, two Macs,
a library that is not there, a full disk, and undo."""

import copy
import errno
import json
import os
import shutil
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from refs import cli, collection, config, extract, notes, records, rename, safety, storage, works
from refs import scan as scanner
from refs.web import peer
from refs.web.app import create_app
from test_appendices import TITLE, X, cfg, hash_of, pdf, scan, write_read  # noqa: F401


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    (tmp_path / "home/.Trash").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return tmp_path / "home"


@pytest.fixture
def conn(cfg):  # noqa: F811
    """Two papers in the library folder."""
    pdf(cfg.dropbox_root / "papers-dump/one.pdf", "the first paper " + "about cars " * 60)
    pdf(cfg.dropbox_root / "papers-dump/two.pdf", "the second paper " + "about taxes " * 60)
    conn = scan(cfg)
    for name, title in (("one", TITLE), ("two", "Taxes and Other Troubles")):
        path = f"papers-dump/{name}.pdf"
        write_read(cfg, hash_of(conn, path), title)
        read = records.load_read(cfg, hash_of(conn, path))
        read["pdf"] = {"fingerprint": extract.read_pdf(cfg.absolute(path)).fingerprint}
        read["hash"] = hash_of(conn, path)
        records.write_json(records.reads_dir(cfg) / f"{hash_of(conn, path)}.json", read)
    scanner.scan(cfg, conn)
    return conn


def file_of(cfg, work):  # noqa: F811
    return works.works_dir(cfg) / f"{work['id']}.json"


def one(cfg, title=TITLE):  # noqa: F811
    return next(w for w in works.load_all(cfg).values() if w["meta"]["title"] == title)


def tag(cfg, name="mine", title=TITLE):  # noqa: F811
    return works.edit_tags(cfg, one(cfg, title)["id"], add_user=[name])


def age(path, seconds=60):
    os.utime(path, (time.time() - seconds,) * 2)


# --- changes at the same time ------------------------------------------------------------

def test_two_changes_to_one_paper_are_both_kept(cfg, conn):  # noqa: F811
    work = one(cfg)
    first, second = works.load_one(cfg, work["id"]), copy.deepcopy(works.load_one(cfg, work["id"]))
    first["user"]["tags"] = ["a"]
    second["user"]["reads"] = [{"at": "2026-12-01", "status": "read"}]
    records.write_json(file_of(cfg, work), first)
    records.write_json(file_of(cfg, work), second)
    now = works.load_one(cfg, work["id"])["user"]
    assert now["tags"] == ["a"] and len(now["reads"]) == 1
    assert second["user"]["tags"] == ["a"]                      # and the writer knows


def test_many_tags_at_once(cfg, conn):  # noqa: F811
    threads = [threading.Thread(target=tag, args=(cfg, f"t{i}")) for i in range(24)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(one(cfg)["user"]["tags"]) == sorted(f"t{i}" for i in range(24))


def test_an_import_does_not_undo_what_you_do_meanwhile(cfg, conn):  # noqa: F811
    importer = works.Importer(cfg)
    tag(cfg)
    importer.save()
    assert one(cfg)["user"]["tags"] == ["mine"]


@pytest.mark.parametrize("base, ours, theirs, both", [
    ({"tags": ["a", "b"]}, {"tags": ["b"]}, {"tags": ["a", "b", "c"]}, {"tags": ["b", "c"]}),      # a removal holds
    ({"x": 1}, {"x": 2}, {"x": 3}, {"x": 2}),                                                      # the later change
    ({"x": 1, "y": 1}, {"y": 1}, {"x": 1, "y": 2}, {"y": 2}),                                      # deleted by one
    ({"authors": ["A"]}, {"authors": ["B"]}, {"authors": ["C"]}, {"authors": ["B"]}),              # order means something
])
def test_merge(base, ours, theirs, both):
    assert records.merge(base, ours, theirs) == both


# --- damaged records ---------------------------------------------------------------------

def test_a_damaged_work_is_put_back_from_the_daily_copy(cfg, conn):  # noqa: F811
    work = tag(cfg)
    safety.make_copy(cfg)
    file_of(cfg, work).write_text("")
    age(file_of(cfg, work))
    scanner.scan(cfg, conn)
    assert len(works.load_all(cfg)) == 2 and one(cfg)["user"]["tags"] == ["mine"]
    assert list((cfg.absolute(cfg.state_dir) / "damaged").iterdir())
    client = TestClient(create_app(watch=False))
    [said] = client.get("/api/changes").json()["safety"]
    assert TITLE in said["text"] and "put back" in said["text"]
    client.post("/api/safety/seen", headers=X)
    assert client.get("/api/changes").json()["safety"] == []


def test_a_work_still_arriving_is_waited_for(cfg, conn):  # noqa: F811
    work = tag(cfg)
    whole = file_of(cfg, work).read_text()
    file_of(cfg, work).write_text(whole[:50])                    # changed just now
    scanner.scan(cfg, conn)
    assert len(list(works.works_dir(cfg).glob("*.json"))) == 2   # no second record for its PDF
    file_of(cfg, work).write_text(whole)
    scanner.scan(cfg, conn)
    assert one(cfg)["user"]["tags"] == ["mine"]


def test_a_damaged_project_list_keeps_its_projects(cfg, conn):  # noqa: F811
    collection.register(cfg, "bets", color="blue")
    safety.make_copy(cfg)
    path = collection.registry_path(cfg)
    path.write_text(path.read_text()[:40])
    with pytest.raises(records.Unreadable):                    # it may still be arriving
        collection.register(cfg, "new")
    age(path)
    collection.change(cfg, [one(cfg)["id"]], "new")
    assert {"bets", "new"} <= set(collection.load(cfg))


def test_without_a_copy_the_damaged_file_is_kept(cfg):  # noqa: F811
    path = collection.registry_path(cfg)
    path.parent.mkdir(parents=True)
    path.write_text("{broken")
    age(path)
    collection.register(cfg, "new")
    [kept] = (cfg.absolute(cfg.state_dir) / "damaged").iterdir()
    assert kept.read_text() == "{broken" and "new" in collection.load(cfg)


def test_a_work_without_all_its_parts_does_not_stop_the_library(cfg, conn):  # noqa: F811
    work = one(cfg)
    data = json.loads(file_of(cfg, work).read_text())
    del data["user"], data["files"]
    file_of(cfg, work).write_text(json.dumps(data))
    scanner.scan(cfg, conn)
    assert TestClient(create_app(watch=False)).get("/api/sidebar").status_code == 200


def test_going_back_to_a_daily_copy(cfg, conn, capsys):  # noqa: F811
    tag(cfg, "good")
    safety.make_copy(cfg, "2026-01-01")
    works.edit_tags(cfg, one(cfg)["id"], remove_user=["good"], add_user=["bad"])
    assert cli.main(["backups", "restore", "2026-01-01", "--yes"]) == 0
    assert one(cfg)["user"]["tags"] == ["good"]
    assert cli.main(["backups"]) == 0 and "before-restore" in capsys.readouterr().out


def test_a_copy_a_day_and_old_ones_go(cfg, conn):  # noqa: F811
    from datetime import date, timedelta
    assert [p.stem for p in safety.copies(cfg)] == []            # nothing to copy on the first scan
    for days in range(1, 100):
        safety.make_copy(cfg, (date.today() - timedelta(days=days)).isoformat())
    scanner.scan(cfg, conn)
    kept = safety.copies(cfg)
    assert kept[0].stem == date.today().isoformat() and 12 <= len(kept) <= safety.DAILY + safety.WEEKLY + 2


# --- two Macs ----------------------------------------------------------------------------

def test_two_macs_filing_one_pdf_make_the_same_record(cfg, conn):  # noqa: F811
    ids = set(works.load_all(cfg))
    shutil.rmtree(works.works_dir(cfg))
    works.sync(cfg)
    assert set(works.load_all(cfg)) == ids


def test_two_records_of_one_pdf_become_one(cfg, conn):  # noqa: F811
    work = one(cfg)
    twin = json.loads(json.dumps(work))
    twin.update(id="wffffffffff", citekey="otherkey", created="2020-01-01T00:00:00+00:00")
    twin["user"].update(tags=["theirs"], overrides={"year": 1999})
    tag(cfg, "ours")
    records.write_json(works.works_dir(cfg) / "wffffffffff.json", twin)
    scanner.scan(cfg, conn)
    left = works.load_all(cfg)
    assert len(left) == 2
    kept = left["wffffffffff"]                                  # the older one
    assert set(kept["user"]["tags"]) == {"ours", "theirs"} and kept["meta"]["year"] == 1999
    assert work["citekey"] in kept["aliases"]


@pytest.mark.parametrize("name", ["{} (William's conflicted copy 2026-12-26)", "{} 2", "{}-MacBook"])
def test_a_second_copy_is_combined_not_listed(cfg, conn, name):  # noqa: F811
    tag(cfg, "before")
    safety.make_copy(cfg)
    work = one(cfg)
    second = json.loads(file_of(cfg, work).read_text())
    second["user"]["tags"] = ["theirs"]                         # took "before" off, and added one
    path = works.works_dir(cfg) / f"{name.format(work['id'])}.json"
    path.write_text(json.dumps(second))
    tag(cfg, "ours")
    assert one(cfg)["user"]["tags"] == ["before", "ours"]       # never read as the record itself
    scanner.scan(cfg, conn)
    assert set(one(cfg)["user"]["tags"]) == {"ours", "theirs"}
    assert not path.exists() and list((cfg.absolute(cfg.state_dir) / "conflicts").iterdir())


# --- a new index -------------------------------------------------------------------------

@pytest.mark.parametrize("noted", [True, False])
def test_an_annotated_pdf_keeps_its_paper_in_a_new_index(cfg, conn, noted):  # noqa: F811
    work = one(cfg)
    path = cfg.dropbox_root / "papers-dump/one.pdf"
    old = hash_of(conn, "papers-dump/one.pdf")
    pdf(path, "the first paper " + "about cars " * 60, mark=True)
    scanner.scan(cfg, conn)
    new = hash_of(conn, "papers-dump/one.pdf")
    assert new != old and works.load_one(cfg, work["id"])["versions"] == {new: old}
    if not noted:                                               # annotated before refs noted this
        data = works.load_one(cfg, work["id"])
        del data["versions"]
        records.write_json(file_of(cfg, work), data)
    conn.close()
    cfg.index_db.unlink()
    again = scan(cfg)
    row = again.execute("SELECT f.work_id FROM paths p JOIN files f ON f.hash=p.hash WHERE p.path=?",
                        ("papers-dump/one.pdf",)).fetchone()
    assert row["work_id"] == work["id"]


# --- the library is not there ------------------------------------------------------------

def test_a_missing_library_is_not_an_empty_one(cfg, conn, tmp_path, capsys):  # noqa: F811
    before = conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0]
    os.rename(cfg.dropbox_root, tmp_path / "elsewhere")
    report = scanner.scan(cfg, conn)
    assert report.blocked[0]["by"] == "missing" and not report.removed
    assert conn.execute("SELECT COUNT(*) FROM paths").fetchone()[0] == before
    client = TestClient(create_app(watch=False))
    assert client.get("/api/changes").json()["blocked"][0]["by"] == "missing"
    said = client.post("/api/collections/new", json={"name": "x"}, headers=X)
    assert said.status_code == 409 and "not there" in said.json()["detail"]
    assert cli.main(["scan"]) == 1 and "not there" in capsys.readouterr().err
    assert not cfg.dropbox_root.exists()                        # and none is made in its place


def test_a_watched_folder_that_is_gone_keeps_its_papers(cfg, conn, tmp_path):  # noqa: F811
    os.rename(cfg.dropbox_root / "papers-dump", tmp_path / "elsewhere")
    report = scanner.scan(cfg, conn)
    assert not report.removed and report.blocked == [{"path": "papers-dump", "by": "missing", "why": "not found", "pdfs": 2}]
    os.rename(tmp_path / "elsewhere", cfg.dropbox_root / "papers-dump")
    assert not scanner.scan(cfg, conn).blocked


# --- undo and the journal ----------------------------------------------------------------

def test_undo_stops_at_a_step_it_cannot_reverse(cfg, conn):  # noqa: F811
    rename.apply(cfg, "papers-dump/one.pdf", "older.pdf")
    rename.apply(cfg, "papers-dump/two.pdf", "newer.pdf")
    os.rename(cfg.absolute("papers-dump/newer.pdf"), cfg.absolute("papers-dump/by-hand.pdf"))
    with pytest.raises(rename.CannotUndo, match="renamed, moved or removed since"):
        rename.undo(cfg)
    assert cfg.absolute("papers-dump/older.pdf").exists()       # the older step was not touched
    assert rename.undo(cfg) == [("papers-dump/one.pdf", "papers-dump/older.pdf", "rename")]


def test_a_journal_line_cut_short(cfg, conn):  # noqa: F811
    rename.apply(cfg, "papers-dump/one.pdf", "a.pdf")
    with rename.journal_path(cfg).open("a") as handle:
        handle.write('{"at": "2026')
    rename.apply(cfg, "papers-dump/two.pdf", "b.pdf")
    assert len(rename.undo(cfg, 2)) == 2


def test_a_rename_that_fails_leaves_no_step(cfg, conn, monkeypatch):  # noqa: F811
    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(storage, "move_file", full)
    with pytest.raises(OSError):
        rename.apply(cfg, "papers-dump/one.pdf", "a.pdf")
    assert rename.undo(cfg) == []


# --- the disk ----------------------------------------------------------------------------

def test_a_full_disk_leaves_no_piece_of_a_pdf(cfg, conn, monkeypatch):  # noqa: F811
    real = Path.write_bytes

    def full(self, data):
        real(self, data[:100])
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(Path, "write_bytes", full)
    before = sorted(cfg.absolute("papers-dump").iterdir())
    body = (cfg.dropbox_root / "papers-dump/one.pdf").read_bytes() + b"\n%%EOF\n"
    client = TestClient(create_app(watch=False), raise_server_exceptions=False)
    said = client.post("/api/upload?name=new.pdf", content=body, headers=X)
    assert said.status_code == 507 and "disk is full" in said.json()["detail"]
    assert sorted(cfg.absolute("papers-dump").iterdir()) == before


def test_the_trash_can_be_on_another_disk(cfg, conn, home, monkeypatch):  # noqa: F811
    def other_disk(*_):
        raise OSError(errno.EXDEV, "Cross-device link")
    monkeypatch.setattr(os, "rename", other_disk)
    source = cfg.absolute("papers-dump/one.pdf")
    content = source.read_bytes()
    rename.to_trash(source)
    assert not source.exists() and (home / ".Trash/one.pdf").read_bytes() == content


# --- notes and PDFs from elsewhere ----------------------------------------------------------

def test_notes_from_windows_and_old_editors(cfg, conn, tmp_path):  # noqa: F811
    work = one(cfg)
    path = notes.path_for(cfg, work)
    path.parent.mkdir(parents=True)
    path.write_bytes("---\r\nrating: 5\r\n---\r\nEstimaci\u00f3n\r\n".encode("cp1252"))
    note = notes.read(cfg, work)
    assert note["body"].strip() == "Estimación"
    notes.sync_front_matter(cfg, work)
    raw = path.read_bytes()
    assert raw.count(b"---\r\n") == 2 and b"rating: 5" in raw and "Estimación".encode() in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")


@pytest.mark.parametrize("content, whole", [
    (b"%PDF-1.7\n" + b"x" * 900 + b"startxref\n400\n%%EOF\n" + b"\0" * 6000, True),   # data after the end marker
    (b"%PDF-1.7\nstartxref\n0\n%%EOF\n" + b"x" * 20000, False),                       # cut short; made for the web
    (b"%PDF-1.7\n" + b"x" * 9000, False),
])
def test_what_counts_as_a_whole_pdf(tmp_path, content, whole):
    (tmp_path / "x.pdf").write_bytes(content)
    assert storage.whole_pdf(tmp_path / "x.pdf") is whole


# --- lists, and who may ask -------------------------------------------------------------------

def test_every_paper_is_listed(cfg):  # noqa: F811
    for i in range(850):
        name = f"n{i}.pdf"
        (cfg.dropbox_root / "papers-dump" / name).write_bytes(b"%%PDF-1.4 %d\n%%%%EOF" % i)
    conn = scan(cfg)
    for path, file_hash in conn.execute("SELECT path, hash FROM paths").fetchall():
        write_read(cfg, file_hash, f"Paper {path}")
    scanner.scan(cfg, conn)
    assert len(works.load_all(cfg)) == 850
    assert len(TestClient(create_app(watch=False)).get("/api/search").json()["items"]) == 850


def test_only_your_account_and_no_frames(cfg, monkeypatch):  # noqa: F811
    client = TestClient(create_app(watch=False), client=("127.0.0.1", 50000))
    monkeypatch.setattr(peer, "mine", lambda *_: False)
    assert client.get("/api/bookmarklet").status_code == 403
    monkeypatch.setattr(peer, "mine", lambda *_: True)
    answer = client.get("/")
    assert answer.status_code == 200 and answer.headers["X-Frame-Options"] == "SAMEORIGIN"


def test_each_connection_is_asked_about_once(cfg, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(peer, "mine", lambda port, _: asked.append(port) or True)
    server = uvicorn.Server(uvicorn.Config(create_app(watch=False), host="127.0.0.1", port=0,
                                           http=peer.Protocol, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/api/bookmarklet"
        for _ in range(2):                                 # two connections, three requests each
            with httpx.Client(trust_env=False) as client:
                assert [client.get(url).status_code for _ in range(3)] == [200] * 3
    finally:
        server.should_exit = True
        thread.join()
    assert len(asked) == 2


def test_a_settings_file_with_a_mistake(tmp_path):
    (tmp_path / "config.toml").write_text('roots = ["a"\ndump = 1')
    with pytest.raises(SystemExit, match="cannot be read"):
        config.load(tmp_path / "config.toml")
