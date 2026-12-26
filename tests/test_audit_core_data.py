"""Regression tests for verified core-data, storage, concurrency, and SQLite audit fixes."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pdfs
import pytest

from refs import (
    annotations,
    appendices,
    budget,
    collection,
    config,
    index,
    keep,
    library,
    librarybib,
    livebib,
    notes,
    notices,
    organize,
    reading,
    records,
    rename,
    safety,
    scan,
    searches,
    shared,
    storage,
    watch,
    works,
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "papers-dump").mkdir(parents=True)
    (root / "phd/research/bets").mkdir(parents=True)
    home = tmp_path / "home"
    (home / ".Trash").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        f'library = "{root / "papers-dump"}"\n'
        f'other_folders = ["{root / "phd/research"}"]\n'
    )
    monkeypatch.setenv("REFS_CONFIG", str(cfg_file))
    cfg = config.load()
    conn = index.connect(cfg)
    yield cfg, conn, root, home
    conn.close()


def _write_read(cfg, file_hash, title="Automobile Prices", family="Berry", year=1995, *,
                kind="paper", is_wp=False, doi=None, path="papers-dump/x.pdf"):
    authors = [{"given": "S.", "family": family}] if family else []
    read = {
        "hash": file_hash,
        "path": path,
        "status": "verified" if doi else "extracted",
        "issues": [],
        "reading": {
            "kind": kind,
            "title": title,
            "year": year,
            "venue": "Econometrica" if doi else None,
            "authors": authors,
            "is_working_paper": is_wp,
            "description": "",
            "fields": [],
            "methods": [],
            "topics": [],
        },
        "registry": (
            {
                "via": "doi",
                "record": {
                    "title": title,
                    "year": year,
                    "venue": "Econometrica",
                    "doi": doi,
                    "type": "journal-article",
                    "authors": authors,
                    "volume": "63",
                    "issue": "4",
                    "pages": "841-890",
                    "publisher": None,
                    "source": "crossref",
                },
            }
            if doi
            else None
        ),
    }
    records.write_json(records.reads_dir(cfg) / f"{file_hash}.json", read)


# --- 1. organize.py & keep.py (CRITICAL data loss) ----------------------------------------


def test_organize_trash_refuses_when_other_copy_vanished_from_disk(env):
    cfg, conn, root, _ = env
    a = root / "papers-dump/a.pdf"
    b = root / "phd/research/bets/b.pdf"
    a.write_bytes(b"%PDF-1.4 same")
    b.write_bytes(b"%PDF-1.4 same")
    scan.scan(cfg, conn)

    # Copy A vanishes externally without a rescan; B is now the sole surviving copy.
    a.unlink()
    with pytest.raises(organize.Refused, match="only copy"):
        organize.trash(cfg, conn, "phd/research/bets/b.pdf")
    assert b.exists()


def test_keep_apply_cannot_trash_last_surviving_copy_when_kept_vanished(env):
    cfg, conn, root, _ = env
    p1 = root / "papers-dump/a.pdf"
    p2 = root / "phd/research/bets/b.pdf"
    p3 = root / "phd/research/bets/c.pdf"
    content = pdfs.make(["Page 1", "Page 2"])
    for p in (p1, p2, p3):
        p.write_bytes(content)
    scan.scan(cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/a.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Paper One", family="Smith", year=2020, doi="10.1/one")
    scan.scan(cfg, conn)
    [work] = works.load_all(cfg).values()

    # The kept library copy vanishes externally before keep.apply runs on the remaining two.
    p1.unlink()
    res = keep.apply(cfg, conn, work, ["papers-dump/a.pdf", "phd/research/bets/b.pdf", "phd/research/bets/c.pdf"])
    surviving = [p for p in (p2, p3) if p.exists()]
    assert len(surviving) == 1
    assert len(res["trashed"]) == 1
    assert len(res["refused"]) == 1


def test_review_json_missing_key_handled_cleanly(env):
    cfg, conn, _, _ = env
    rpath = organize._review_path(cfg)
    rpath.parent.mkdir(parents=True, exist_ok=True)
    rpath.write_text("{}")
    assert organize.copies_split(cfg, conn) == ([], [])
    organize.keep_copies_many(cfg, ["h1", "h2"])
    assert json.loads(rpath.read_text())["kept_copies"] == ["h1", "h2"]
    organize.unkeep_copies(cfg, "h1")
    assert json.loads(rpath.read_text())["kept_copies"] == ["h2"]


# --- 2. records.py (CRITICAL integrity) ---------------------------------------------------


def test_write_json_never_quarantines_ok_file(env, monkeypatch):
    cfg, _, _, _ = env
    target = cfg.absolute(cfg.state_dir) / "works/w1.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    records.write_json(target, {"id": "w1", "user": {"tags": ["a"]}}, new=True)
    loaded = records.read_json(target)
    assert loaded is not None

    real_read = records.read_json
    calls = {"n": 0}

    def flaky_read(path, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return real_read(path, *a, **kw)

    monkeypatch.setattr(records, "read_json", flaky_read)
    monkeypatch.setattr(records, "state", lambda p: "ok")
    loaded["user"]["tags"].append("b")
    records.write_json(target, loaded)

    assert not (cfg.absolute(cfg.state_dir) / "damaged").exists()
    assert real_read(target)["user"]["tags"] == ["a", "b"]


def test_write_json_does_not_update_source_when_replace_fails(env, monkeypatch):
    cfg, _, _, _ = env
    target = cfg.absolute(cfg.state_dir) / "works/w2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    records.write_json(target, {"id": "w2", "val": 1}, new=True)
    loaded = records.read_json(target)
    orig_source = loaded.source

    def fail_replace(self, dst):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", fail_replace)
    loaded["val"] = 2
    with pytest.raises(OSError, match="disk full"):
        records.write_json(target, loaded)
    assert loaded.source == orig_source


def test_records_turn_reentrant_through_symlink(tmp_path):
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "link"
    link_dir.symlink_to(real_dir)
    entered = False
    with records.turn(real_dir), records.turn(link_dir):
        entered = True
    assert entered


# --- 3. Stale deleted files rows (collection, livebib, librarybib) ------------------------


def test_stale_deleted_files_do_not_pollute_collections_livebib_or_librarybib(env):
    cfg, conn, root, _ = env
    old_path = root / "phd/research/bets/paper.pdf"
    old_path.write_bytes(b"%PDF-1.4 v1")
    scan.scan(cfg, conn)
    h1 = conn.execute("SELECT hash FROM paths WHERE path='phd/research/bets/paper.pdf'").fetchone()[0]
    _write_read(cfg, h1, title="Demand Paper", family="Nevo", year=2001, doi="10.1/nevo")
    scan.scan(cfg, conn)
    assert len(works.load_all(cfg)) == 1

    # Replace file with annotated content (new hash) in papers-dump/ and delete the bets/ copy.
    old_path.unlink()
    new_path = root / "papers-dump/paper.pdf"
    new_path.write_bytes(b"%PDF-1.4 v2 annotated")
    scan.scan(cfg, conn)
    h2 = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/paper.pdf'").fetchone()[0]
    _write_read(cfg, h2, title="Demand Paper", family="Nevo", year=2001, doi="10.1/nevo")
    scan.scan(cfg, conn)

    # Confirm stale H1 row still has collections='["bets"]' in files, not in paths.
    stale_cols = conn.execute("SELECT collections FROM files WHERE hash=?", (h1,)).fetchone()[0]
    assert "bets" in stale_cols
    assert conn.execute("SELECT 1 FROM paths WHERE hash=?", (h1,)).fetchone() is None

    # None of listing, livebib.members, or librarybib.render should see #bets anymore.
    listed = {r["name"]: r for r in collection.listing(cfg, conn)}
    assert "bets" not in listed or listed["bets"]["works"] == 0
    assert livebib.members(conn, "bets", works.load_all_readonly(cfg)) == []
    assert "keywords =" not in librarybib.render(cfg, conn)


# --- 4. collection.py & shared.py ---------------------------------------------------------


def test_collection_bib_file_validation_and_rename_preserve_metadata(env, tmp_path):
    cfg, _, _, _ = env
    folder_named_bib = tmp_path / "dir.bib"
    folder_named_bib.mkdir()
    for bad in ("notes.tex", "../escape.bib", "a/../b.bib", "some/dir/", str(folder_named_bib)):
        with pytest.raises(collection.Invalid):
            collection.register(cfg, "proj", bib_file=bad, bib_live=False)

    good = tmp_path / "refs.bib"
    collection.register(cfg, "dest", folder="phd/research/bets", shared=True, bib_file=str(good))
    collection.register(cfg, "src", label="Source Label")
    collection.rename(cfg, "src", "dest")
    dest = collection.load(cfg)["dest"]
    assert dest["folder"] == "phd/research/bets"
    assert dest["shared"] is True
    assert dest["bib_file"] == str(good)
    assert dest["label"] == "Source Label"


def test_collection_save_preserves_loaded_provenance_for_merge(env):
    cfg, _, _, _ = env
    collection.register(cfg, "base")
    reg_a = collection.load(cfg)
    reg_b = collection.load(cfg)
    collection.register(cfg, "alpha", registry=reg_a)
    collection.register(cfg, "beta", registry=reg_b)
    collection.save(cfg, reg_a)
    collection.save(cfg, reg_b)
    final = collection.load(cfg)
    assert {"base", "alpha", "beta"} <= set(final)


def test_shared_collect_handles_absolute_shared_folder_outside_base(env, tmp_path):
    cfg, conn, root, _ = env
    outside_shared = tmp_path / "external_shared"
    outside_shared.mkdir()
    (root / "papers-dump/p.pdf").write_bytes(b"%PDF-1.4 shared test")
    scan.scan(cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/p.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Shared Test", family="Doe", year=2024)
    scan.scan(cfg, conn)
    [wid] = works.load_all(cfg)

    collection.register(cfg, "collab", folder=str(outside_shared), shared=True)
    cfg = config.load()
    shared.collect(cfg, conn, [wid], ["collab"])
    assert (outside_shared / "p.pdf").exists()
    # Must NOT have created a bogus relative path under cfg.base!
    assert not (root / str(outside_shared).lstrip("/")).exists()


# --- 5. rename.py (case-only renames & Trash dir) -----------------------------------------


def test_rename_case_only_on_case_insensitive_fs(env, monkeypatch):
    cfg, _, root, _ = env
    old = root / "papers-dump/Smith-2020-Title.pdf"
    old.write_bytes(b"%PDF-1.4 case")
    new_name = "smith-2020-title.pdf"
    new_path = old.with_name(new_name)

    orig_exists = Path.exists
    orig_samefile = os.path.samefile

    def fake_exists(self):
        if self == new_path:
            return True
        return orig_exists(self)

    def fake_samefile(a, b):
        if {Path(a), Path(b)} == {old, new_path}:
            return True
        return orig_samefile(a, b)

    monkeypatch.setattr(Path, "exists", fake_exists)
    monkeypatch.setattr(os.path, "samefile", fake_samefile)

    assert rename.disambiguate_dir(new_name, old.parent, False, free=old.name) == new_name
    assert rename._why_not({"from": "papers-dump/Smith-2020-Title.pdf",
                            "to": "papers-dump/smith-2020-title.pdf", "action": "rename"},
                           old, new_path) is None
    assert rename.apply(cfg, "papers-dump/Smith-2020-Title.pdf", new_name) == "papers-dump/smith-2020-title.pdf"


def test_to_trash_creates_missing_trash_dir(tmp_path, monkeypatch):
    home = tmp_path / "fresh_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    src = tmp_path / "x.pdf"
    src.write_bytes(b"pdf")
    dst = rename.to_trash(src)
    assert dst.exists() and dst.parent == home / ".Trash"


# --- 6. config.py & library.py ------------------------------------------------------------


def test_config_is_confidential_and_library_holds_handle_whole(tmp_path):
    cfg = config.Config(
        base=tmp_path,
        index_db=tmp_path / "index.db",
        library=config.WHOLE,
        set_up=True,
        no_llm=[config.WHOLE],
    )
    assert cfg.is_confidential("papers-dump/secret.pdf")
    assert cfg.is_confidential("papers-dump/")
    assert not cfg.is_confidential("~/outside.pdf")
    assert not cfg.is_confidential("/abs/outside.pdf")
    assert library.holds(cfg, "a.pdf")
    assert library.holds(cfg, "sub/a.pdf")
    assert not library.holds(cfg, "~/outside.pdf")


# --- 7. notices.py ------------------------------------------------------------------------


def test_notices_check_preserves_concurrently_added_paper(env, monkeypatch):
    cfg, conn, root, _ = env
    (root / "papers-dump/a.pdf").write_bytes(b"%PDF-1.4 a")
    scan.scan(cfg, conn)
    h1 = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/a.pdf'").fetchone()[0]
    _write_read(cfg, h1, title="Paper A", family="Alpha", year=2020, doi="10.1000/aaa")
    scan.scan(cfg, conn)

    def fake_updates_to(dois):
        # Simulate another paper B being added and having a notice saved mid-request.
        _write_read(cfg, "hb_new", title="Paper B", family="Beta", year=2021, doi="10.1000/bbb")
        works.sync(cfg)
        records.write_json(notices.path(cfg), {
            "papers": {"10.1000/bbb": {"checked": "2026-12-26T00:00:00+00:00", "notices": []}}
        }, new=True)
        return {"10.1000/aaa": []}

    from refs import resolve
    monkeypatch.setattr(resolve, "updates_to", fake_updates_to)
    notices.check(cfg)
    saved = notices.load(cfg)
    assert "10.1000/aaa" in saved
    assert "10.1000/bbb" in saved


# --- 8. watch.py --------------------------------------------------------------------------


def test_watch_relevant_ignores_ancestor_ignore_dir(tmp_path, monkeypatch):
    # Put the watched root under a parent folder named "figures" (which is in ignore_dirs!).
    root = tmp_path / "figures" / "Dropbox"
    (root / "papers-dump").mkdir(parents=True)
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(f'library = "{root / "papers-dump"}"\n')
    monkeypatch.setenv("REFS_CONFIG", str(cfg_file))
    cfg = config.load()

    watcher = watch.Watcher(cfg)
    assert watcher.relevant(str(root / "papers-dump/paper.pdf"), False) is True
    assert watcher.relevant(str(root / "papers-dump/figures/plot.pdf"), False) is False


# --- 9. index.py (cache, FTS5, per-work filters, refresh_work, incremental & indexes) -----


def test_surnames_cache_invalidates_on_other_connection_commit(env):
    cfg, conn1, root, _ = env
    assert index.surnames(conn1) == set()
    (root / "papers-dump/s.pdf").write_bytes(b"%PDF-1.4 s")
    scan.scan(cfg, conn1)
    h = conn1.execute("SELECT hash FROM paths WHERE path='papers-dump/s.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Taxation", family="Chetty", year=2009)
    scan.scan(cfg, conn1)

    conn2 = index.connect(cfg)
    try:
        assert "chetty" in index.surnames(conn2)
    finally:
        conn2.close()


def test_update_collections_keeps_fts5_context_in_sync(env):
    cfg, conn, root, _ = env
    (root / "papers-dump/c.pdf").write_bytes(b"%PDF-1.4 c")
    scan.scan(cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/c.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Discrete Choice", family="Berry", year=1994)
    scan.scan(cfg, conn)
    [wid] = works.load_all(cfg)

    collection.change(cfg, [wid], "quantum-trade")
    index.update_collections(conn, works.load_one(cfg, wid))
    assert len(index.search(conn, ["quantum-trade"])) == 1

    collection.change(cfg, [wid], "quantum-trade", add=False)
    index.update_collections(conn, works.load_one(cfg, wid))
    assert index.search(conn, ["quantum-trade"]) == []


def test_search_evaluates_path_and_negated_path_filters_per_work(env):
    cfg, conn, root, _ = env
    (root / "papers-dump/pub.pdf").write_bytes(b"%PDF-1.4 pub")
    (root / "phd/research/bets/wp.pdf").write_bytes(b"%PDF-1.4 wp")
    scan.scan(cfg, conn)
    h_pub = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/pub.pdf'").fetchone()[0]
    h_wp = conn.execute("SELECT hash FROM paths WHERE path='phd/research/bets/wp.pdf'").fetchone()[0]
    _write_read(cfg, h_pub, title="Split Paper", family="Smith", year=2022, doi="10.1/split")
    _write_read(cfg, h_wp, title="Split Paper", family="Smith", year=2022, is_wp=True)
    scan.scan(cfg, conn)

    # -area:library must exclude the work completely (even though h_wp is in area=phd).
    assert index.search(conn, [], {"-": [("area", "library")]}) == []
    # Combining area:library and context:bets must find the work across its two hashes.
    found = index.search(conn, [], {"area": "library", "context": "bets"})
    assert len(found) == 1
    assert len(found[0]["locations"]) == 2


def test_refresh_work_respects_not_appendices(env):
    cfg, conn, root, _ = env
    (root / "papers-dump/p.pdf").write_bytes(b"%PDF-1.4 not app")
    scan.scan(cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/p.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Actually A Paper", family="Jones", year=2023, kind="appendix")
    w = {
        "id": "w_notapp",
        "citekey": "jones2023actually",
        "created": "2026-01-01T00:00:00+00:00",
        "keys": [],
        "files": [h],
        "meta": {"title": "Old", "authors": [{"family": "Jones"}], "year": 2023, "kind": "paper", "status": "extracted"},
        "user": {"read_status": "unread", "tags": [], "notes": "", "not_appendices": [h]},
    }
    records.write_json(works.works_dir(cfg) / "w_notapp.json", w, new=True)
    scan.scan(cfg, conn)

    refreshed = index.refresh_work(cfg, conn, works.load_one(cfg, "w_notapp"))
    assert refreshed["meta"]["title"] == "Actually A Paper"
    assert refreshed["meta"]["kind"] == "paper"


def test_index_has_new_indexes_and_incremental_refresh_derived(env):
    cfg, conn, root, _ = env
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"files_appendix", "files_read_status", "files_g_year", "files_queued"} <= indexes

    (root / "papers-dump/p.pdf").write_bytes(b"%PDF-1.4 inc")
    scan.scan(cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/p.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Incremental Test", family="Lee", year=2021)
    scan.scan(cfg, conn)

    # Warm refresh_derived with nothing changed must perform zero SQLite writes.
    before = conn.total_changes
    index.refresh_derived(cfg, conn)
    assert conn.total_changes == before

    # EXPLAIN QUERY PLAN uses files_g_year for year range without CAST().
    plan = " ".join(r["detail"] for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM files WHERE g_year BETWEEN 2020 AND 2025"
    ))
    assert "files_g_year" in plan

    # include_appendices=False skips loading appendices cleanly.
    res = index.search(conn, [], {}, include_appendices=False)
    assert len(res) == 1 and res[0]["appendices"] == []


# --- 10. works.py -------------------------------------------------------------------------


def test_make_citekey_beyond_26_collisions_valid_bibtex():
    taken: set[str] = set()
    keys = []
    for _ in range(32):
        ck = works.make_citekey(["OECD"], 2024, "Economic Outlook", taken)
        assert works._CITABLE_RE.fullmatch(ck), f"illegal citekey: {ck!r}"
        assert ck.lower() not in taken
        taken |= {ck, ck.lower()}
        keys.append(ck)
    assert keys[0] == "oecd2024economic"
    assert keys[1] == "oecd2024economicb"
    assert keys[25] == "oecd2024economicz"
    assert keys[26] == "oecd2024economicaa"
    assert keys[27] == "oecd2024economicab"


def test_importer_save_skips_untouched_works(env, monkeypatch):
    cfg, conn, root, _ = env
    (root / "papers-dump/existing.pdf").write_bytes(b"%PDF-1.4 ex")
    scan.scan(cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/existing.pdf'").fetchone()[0]
    _write_read(cfg, h, title="Existing Paper", family="Alpha", year=2020)
    scan.scan(cfg, conn)
    [existing_id] = works.load_all(cfg)

    written_paths = []
    real_write = records.write_json

    def spy_write(path, *a, **kw):
        written_paths.append(Path(path).name)
        return real_write(path, *a, **kw)

    monkeypatch.setattr(records, "write_json", spy_write)
    imp = works.Importer(cfg)
    imp.add({"title": "New Paper", "year": 2024, "authors": [{"family": "Beta"}]},
            file_hashes=[], external={}, tags=[], collections=[], notes=[])
    imp.save()
    assert f"{existing_id}.json" not in written_paths
    assert len(written_paths) == 1


# --- 11. livebib.py & librarybib.py -------------------------------------------------------


def test_livebib_does_not_persist_entries_on_failed_write_and_handles_duplicate_spans(env, tmp_path, monkeypatch):
    cfg, conn, _, _ = env
    target = tmp_path / "refs.bib"
    target.write_text("")
    _write_read(cfg, "h1", title="First Paper", family="Nevo", year=2001, doi="10.1/first")
    ids = works.sync(cfg)
    collection.register(cfg, "bets", bib_file=str(target), bib_live=True)
    collection.change(cfg, [ids["h1"]], "bets")
    scan.scan(cfg, conn)

    # Simulate concurrent edit during _update -> raises CannotWrite, must NOT save mutated entries.
    orig_replace = Path.replace

    def fail_replace(self, dst):
        if dst == target.resolve():
            raise OSError("concurrent write")
        return orig_replace(self, dst)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError):
        livebib.update(cfg, conn, "bets")
    state = records.read_json(livebib.state_path(cfg))
    assert state["files"][str(target)].get("entries", {}) == {}
    assert state["files"][str(target)].get("problem")

    # Duplicate span protection in revise().
    work1 = works.load_one(cfg, ids["h1"])
    orig_entry = livebib.bib.entry(work1)
    work1_v2 = {**work1, "meta": {**work1["meta"], "year": 2002}}
    work2_dup = {**work1, "id": "w_dup", "meta": {**work1["meta"], "year": 2003}}
    known = {
        work1["id"]: {"key": work1["citekey"], "digests": [livebib._digest(orig_entry)]},
        "w_dup": {"key": work1["citekey"], "digests": [livebib._digest(orig_entry)]},
    }
    revised, done = livebib.revise(orig_entry + "\n", [work1_v2, work2_dup], known)
    assert done["updated"] == [work1["citekey"]]
    assert revised.count("@article{") == 1


def test_librarybib_overwrites_corrupt_utf8(env):
    cfg, conn, _, _ = env
    target = librarybib.path(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\xff\xfe\x80\x81 corrupt bytes")
    assert librarybib.write(cfg, conn) is True
    assert "library.bib" in target.read_text(encoding="utf-8")


# --- 12. Medium/Low fixes -----------------------------------------------------------------


def test_scan_disconnected_root_not_claimed_as_moved(env, tmp_path):
    cfg, conn, root, _ = env
    ext = tmp_path / "external_drive"
    ext.mkdir()
    (ext / "paper.pdf").write_bytes(b"%PDF-1.4 shared-content")
    cfg_file = Path(os.environ["REFS_CONFIG"])
    cfg_file.write_text(
        f'library = "{root / "papers-dump"}"\n'
        f'other_folders = ["{ext}"]\n'
    )
    cfg = config.load()
    scan.scan(cfg, conn)
    ext_stored = config.stored(str(ext / "paper.pdf"), cfg.base)
    assert conn.execute("SELECT 1 FROM paths WHERE path=?", (ext_stored,)).fetchone() is not None

    # Disconnect external_drive and place a copy of the same PDF in papers-dump/.
    (ext / "paper.pdf").unlink()
    ext.rmdir()
    (root / "papers-dump/paper.pdf").write_bytes(b"%PDF-1.4 shared-content")
    report = scan.scan(cfg, conn)
    assert report.moved == []
    assert conn.execute("SELECT 1 FROM paths WHERE path=?", (ext_stored,)).fetchone() is not None


def test_safety_combine_refuses_newer_schema_and_check_survives(env):
    cfg, _, _, _ = env
    wdir = works.works_dir(cfg)
    wdir.mkdir(parents=True, exist_ok=True)
    records.write_json(wdir / "w123.json", {"id": "w123", "user": {"tags": ["a"]}}, new=True)
    conflict = wdir / "w123 (conflicted copy).json"
    conflict.write_text(json.dumps({"id": "w123", "schema": records.SCHEMA + 1, "user": {"tags": ["b"]}}))

    safety.check(cfg)
    # Conflict file from newer schema must be left untouched, not downgraded or quarantined.
    assert conflict.exists()
    assert records.read_json(wdir / "w123.json")["user"]["tags"] == ["a"]


def test_appendices_link_work_multifile_and_unlink_collision_guard(env):
    cfg, conn, root, _ = env
    (root / "papers-dump/main.pdf").write_bytes(b"%PDF-1.4 main")
    (root / "papers-dump/a1.pdf").write_bytes(b"%PDF-1.4 a1")
    (root / "papers-dump/a2.pdf").write_bytes(b"%PDF-1.4 a2")
    scan.scan(cfg, conn)
    hm = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/main.pdf'").fetchone()[0]
    h1 = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/a1.pdf'").fetchone()[0]
    h2 = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/a2.pdf'").fetchone()[0]
    _write_read(cfg, hm, title="Main Paper", family="Berry", year=1995, doi="10.1/main")
    _write_read(cfg, h1, title="Extra Tables", family="Berry", year=1995)
    _write_read(cfg, h2, title="Extra Tables", family="Berry", year=1995)
    ids = works.sync(cfg)
    scan.scan(cfg, conn)
    main_id, other_id = ids[hm], ids[h1]
    assert set(works.load_one(cfg, other_id)["files"]) == {h1, h2}

    appendices.link_work(cfg, conn, main_id, other_id)
    assert set(works.load_one(cfg, main_id)["appendices"]) == {h1, h2}

    # Unlinking restores the multi-file work with BOTH files intact!
    res = appendices.unlink(cfg, conn, main_id, h1)
    assert res["restored"] is not None
    restored = works.load_one(cfg, other_id)
    assert set(restored["files"]) == {h1, h2}
    assert not works.load_one(cfg, main_id).get("appendices")


def test_keep_editions_never_bridges_published_and_wp_via_unknown():
    def mk(path, h, version):
        return keep.Copy(
            path=path, hash=h, pages=20, your_pages=0, your_marks=0, by_author={},
            latest=None, size=100, mtime=1.0, library=False, managed=None,
            version=version, tidy=False, suffixed=False, made=None,
        )

    groups = keep._editions([mk("a.pdf", "h1", "published"), mk("b.pdf", "h2", "unknown"), mk("c.pdf", "h3", "working paper")])
    assert len(groups) == 2
    for g in groups:
        versions = {c.version for c in g}
        assert not ({"published", "working paper"} <= versions)


def test_notes_merge_front_matter_flow_and_scalar_aliases():
    work = {
        "id": "w1",
        "citekey": "berry1995automobile",
        "meta": {"title": "Automobile Prices", "year": 1995, "authors": [{"given": "S.", "family": "Berry"}]},
        "user": {"read_status": "unread"},
    }
    for front in (
        "---\naliases: [BLP95, \"Berry, L (1995)\"]\n---\n",
        "---\naliases: []\n---\n",
        "---\naliases: BLP95\n---\n",
    ):
        merged = notes._merge_front_matter(front, work)
        assert "aliases:\n  - " in merged
        assert "aliases: [" not in merged
        assert "aliases: BLP95" not in merged
        assert '"Berry (1995)"' in merged


def test_budget_reraises_non_missing_table_operational_error():
    class LockedConn:
        def execute(self, *a, **kw):
            raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        budget.spent_this_month(LockedConn())  # type: ignore[arg-type]
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        budget.record(LockedConn(), 0.01)  # type: ignore[arg-type]


def test_searches_project_renamed_comma_separated(env):
    cfg, _, _, _ = env
    saved = searches.save(cfg, "Multi", "#bets,macro project:Bets/lit,other")
    searches.project_renamed(cfg, "bets", "gambling")
    after = {s["id"]: s["query"] for s in searches.listing(cfg)}[saved["id"]]
    assert after == "#gambling,macro project:gambling/lit,other"


def test_reading_pdf_date_utc_and_auto_dequeue_clears_metadata():
    assert reading.pdf_date("D:20261112093000-08'00'") == "2026-11-12T17:30:00"
    assert reading.pdf_date("D:20261112093000Z") == "2026-11-12T09:30:00"
    assert reading.pdf_date("D:20261112093000+05'30'") == "2026-11-12T04:00:00"

    work = {"user": {"read_status": "unread"}}
    reading.set_queued(work, True, note="for seminar", for_collection="bets", priority="next")
    assert reading.apply_detection(work, (20, 10, 20)) is True
    for k in ("queued", "queue_note", "queue_for", "queue_priority"):
        assert k not in work["user"]


def test_annotations_pull_sanitizes_slash_citekey(env):
    cfg, conn, root, _ = env
    p1 = root / "papers-dump/lib.pdf"
    p2 = root / "phd/research/bets/shared.pdf"
    p1.write_bytes(pdfs.make(["Page one"]))
    p2.write_bytes(pdfs.make(["Page one"], [pdfs.mark(author="Coauthor", content="note")]))
    os.utime(p1, (1_700_000_000, 1_700_000_000))
    os.utime(p2, (1_700_000_000, 1_700_000_000))
    scan.scan(cfg, conn)
    h1 = conn.execute("SELECT hash FROM paths WHERE path='papers-dump/lib.pdf'").fetchone()[0]
    h2 = conn.execute("SELECT hash FROM paths WHERE path='phd/research/bets/shared.pdf'").fetchone()[0]
    _write_read(cfg, h1, title="Paper", family="Smith", year=2020, doi="10.1/p")
    _write_read(cfg, h2, title="Paper", family="Smith", year=2020, doi="10.1/p")
    scan.scan(cfg, conn)
    [wid] = works.load_all(cfg)
    w = works.load_one(cfg, wid)
    w["citekey"] = "DBLP:conf/nips/Smith20"
    records.write_json(works.works_dir(cfg) / f"{wid}.json", w)

    res = annotations.pull(cfg, conn, wid, "phd/research/bets/shared.pdf")
    assert res["added"] == 1
    backup_path = cfg.absolute(res["backup"])
    assert backup_path.exists()
    assert backup_path.parent == cfg.absolute(cfg.state_dir) / "annotation-backups"


def test_storage_walk_pdfs_does_not_double_walk_nested_roots(tmp_path):
    (tmp_path / "papers-dump").mkdir()
    (tmp_path / "papers-dump/a.pdf").write_bytes(b"%PDF-1.4 a")
    (tmp_path / "other.pdf").write_bytes(b"%PDF-1.4 o")
    cfg = config.Config(
        base=tmp_path,
        index_db=tmp_path / "index.db",
        library="papers-dump",
        set_up=True,
        other_folders=[config.WHOLE],
    )
    found = [f.rel for f in storage.walk_pdfs(cfg)]
    assert sorted(found) == ["other.pdf", "papers-dump/a.pdf"]


def test_inbox_ignores_shared_folder_appendices(env):
    from refs import inbox

    cfg, conn, root, _ = env
    shared_dir = root / "phd/research/bets"
    collection.register(cfg, "bets", folder=str(shared_dir), shared=True)
    cfg = config.load()
    (shared_dir / "main.pdf").write_bytes(b"%PDF-1.4 main paper")
    (shared_dir / "supp.pdf").write_bytes(b"%PDF-1.4 supplement")
    scan.scan(cfg, conn)
    hm = conn.execute("SELECT hash FROM paths WHERE path='phd/research/bets/main.pdf'").fetchone()[0]
    hs = conn.execute("SELECT hash FROM paths WHERE path='phd/research/bets/supp.pdf'").fetchone()[0]
    _write_read(cfg, hm, title="Main Paper", family="Berry", year=1995, doi="10.1/main")
    _write_read(cfg, hs, title="Supplement to Main Paper", family="Berry", year=1995)
    scan.scan(cfg, conn)

    offered = inbox.listing(cfg, conn)["items"]
    assert [i["path"] for i in offered] == ["phd/research/bets/main.pdf"]


def test_watch_stop_joins_thread_before_closing_lock(env):
    cfg, _, _, _ = env
    watcher = watch.Watcher(cfg, quiet=0.01, notifier=None)
    events: list[str] = []

    class FakeThread:
        def join(self, timeout=None):
            events.append("join")

    class FakeLockFile:
        def close(self):
            events.append("close")

    watcher._thread = FakeThread()  # type: ignore[assignment]
    watcher._lock_file = FakeLockFile()  # type: ignore[assignment]
    watcher.stop()
    assert events == ["join", "close"]
    assert watcher._thread is None and watcher._lock_file is None

