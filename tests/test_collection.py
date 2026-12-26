"""Collections: the registry, memberships on works, projects that come
from folders, the #name / project: filters, library.bib, and the CLI."""

import json
import os
from types import SimpleNamespace

import pytest

from refs import cli, collection, config, contexts, index, librarybib, records, scan, works

BLP = "phd/coursework/2026-fall/220a/readings/03-demand/berry-1995-automobile-prices.pdf"
SALIENCE = "papers-dump/chetty-2009-salience.pdf"
BETS = "phd/research/bets/readings/lit/odonoghue-2001-choice.pdf"


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """Three read papers: one in a course folder, one in the quick-add folder,
    one in a project folder. Scanned, so each has a work."""
    root = tmp_path / "Dropbox"
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    (root / "papers-dump").mkdir(parents=True)
    papers = {BLP: ("Automobile Prices in Market Equilibrium", "Berry", 1995),
              SALIENCE: ("Salience and Taxation", "Chetty", 2009),
              BETS: ("Choice and Procrastination", "O'Donoghue", 2001)}
    for n, rel in enumerate(papers):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(f"pdf {n}".encode())
    cfg = config.load()
    conn = index.connect(cfg)
    scan.scan(cfg, conn)
    hashes = {r["path"]: r["hash"] for r in conn.execute("SELECT path, hash FROM paths")}
    for rel, (title, family, year) in papers.items():
        reading = {"kind": "paper", "title": title, "year": year, "venue": None,
                   "authors": [{"given": "A.", "family": family}], "is_working_paper": False,
                   "description": "", "fields": [], "methods": [], "topics": []}
        records.write_json(records.reads_dir(cfg) / f"{hashes[rel]}.json",
                           {"status": "extracted", "issues": [], "reading": reading, "registry": None})
    scan.scan(cfg, conn)
    work_of = {rel: conn.execute("SELECT work_id FROM files WHERE hash=?", (h,)).fetchone()[0]
               for rel, h in hashes.items()}
    return SimpleNamespace(cfg=cfg, conn=conn, root=root, work=work_of)


def titles(results):
    return sorted(r["title"] for r in results)


# --- Names and the registry ---------------------------------------------------------------

def test_names_are_cleaned_and_checked():
    assert collection.clean_name("#Econ 220A") == "econ-220a"
    assert collection.clean_name("219A / Public Economics") == "219a/public-economics"
    assert collection.clean_name("field_syllabi") == "field_syllabi"
    with pytest.raises(collection.Invalid):
        collection.clean_name("//")
    assert collection.matches("219a/public-economics", "219a")
    assert not collection.matches("219ab", "219a")


def test_register_keeps_what_is_not_given(lib):
    collection.register(lib.cfg, "bets", folder="phd/research/bets/readings/lit",
                        shared=True, bib_file="~/phd/research/bets/refs.bib")
    collection.register(lib.cfg, "bets")                    # changes nothing else
    entry = collection.load(lib.cfg)["bets"]
    assert entry["shared"] and entry["folder"] == "phd/research/bets/readings/lit"
    assert entry["bib_file"] == "~/phd/research/bets/refs.bib"
    # A folder in full is kept from the base folder if it is in there, and from your home folder if not.
    assert collection.register(lib.cfg, "x", folder=str(lib.cfg.base / "phd/x"))["folder"] == "phd/x"
    assert collection.register(lib.cfg, "x", folder="~/x")["folder"] == "~/x"
    with pytest.raises(collection.Invalid):
        collection.register(lib.cfg, "x", folder="phd/../x")
    # The registry carries the data version, like every file refs keeps in Dropbox.
    assert json.loads(collection.registry_path(lib.cfg).read_text())["schema"] == records.SCHEMA


def test_folder_contexts_stand_for_collections(lib):
    derive = contexts.layout_for(lib.cfg).derive
    assert collection.implicit(derive(BLP)) == "220a"
    assert collection.implicit(derive(BETS)) == "bets"
    assert collection.implicit(derive(SALIENCE)) is None                 # the library itself
    assert collection.implicit(derive("phd/stray.pdf")) is None


def test_courses_of_older_versions_become_projects(lib):
    old = {"220a": {"kind": "course", "term": "2025-fall", "bib_file": "~/x.bib"},
           "240b": {"kind": "course", "term": "2026-spring", "color": "teal", "hidden": True},
           "240b/iv": {"kind": "course", "term": "2026-spring", "order": 3, "label": "IV"},
           "thesis": {"kind": "project"}, "bets": {"kind": "project", "order": 1}}
    path = collection.registry_path(lib.cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, "collections": old}))
    saved = path.read_text()
    now = collection.load(lib.cfg)
    assert path.read_text() == saved                                     # reading changes nothing
    assert {e["kind"] for e in now.values()} == {"project"}
    # After the projects, the newest term first; parts keep their place in the reading list.
    tops = sorted((n for n in now if "/" not in n), key=lambda n: now[n]["order"])
    assert tops == ["bets", "thesis", "240b", "220a"] and now["240b/iv"]["order"] == 3
    assert (now["220a"]["icon"], now["220a"]["color"]) == ("graduation-cap", "gray")
    assert now["220a"]["bib_file"] == "~/x.bib"
    assert (now["240b"]["icon"], now["240b"]["color"], now["240b"]["hidden"]) == ("graduation-cap", "teal", True)
    # Any change writes it back, and from then on the order is yours.
    collection.arrange(lib.cfg, ["220a", "240b", "bets", "thesis"], lib.conn)
    assert collection.load(lib.cfg)["220a"]["order"] == 1
    assert "course" not in path.read_text()


# --- Membership and search -----------------------------------------------------------------

def test_folder_collections_are_searchable_without_any_setup(lib):
    assert titles(index.search(lib.conn, [], {"collection": "220a"})) == \
        ["Automobile Prices in Market Equilibrium"]
    assert titles(index.search(lib.conn, [], {"project": "bets"})) == ["Choice and Procrastination"]
    found = index.search(lib.conn, [], {"project": "220a"})[0]
    assert found["collections"] == ["220a"]


def test_explicit_membership_follows_the_paper_not_the_folder(lib):
    salience = lib.work[SALIENCE]
    assert collection.change(lib.cfg, [salience], "219a/public-economics") == [salience]
    assert collection.change(lib.cfg, [salience], "219a/public-economics") == []   # once is enough
    index.update_collections(lib.conn, works.load_all(lib.cfg)[salience])

    # A parent takes in its sub-collections; #name and project: agree
    # (so does course:, for searches saved when there were courses).
    for filters in ({"collection": "219a"}, {"course": "219a"}, {"collection": "219a/public-economics"}):
        assert titles(index.search(lib.conn, [], filters)) == ["Salience and Taxation"]
    assert index.search(lib.conn, [], {"collection": "219a/other"}) == []

    # Moving the PDF elsewhere keeps the membership; a rescan agrees.
    os.rename(lib.root / SALIENCE, lib.root / "phd/coursework/2026-fall/220a/salience.pdf")
    scan.scan(lib.cfg, lib.conn)
    found = index.search(lib.conn, ["salience"])[0]
    assert found["collections"] == ["219a/public-economics", "220a"]
    # Several #names must all hold.
    assert titles(index.search(lib.conn, [], {"collection": "219a,220a"})) == ["Salience and Taxation"]

    # Taking it out of the parent takes it out of the parts too; only the
    # explicit membership goes (220a stays: the PDF is in 220a's folder).
    assert collection.change(lib.cfg, [salience], "219a", add=False) == [salience]
    assert index.update_collections(lib.conn, works.load_all(lib.cfg)[salience]) == ["220a"]


def test_hash_names_in_a_query_become_a_collection_filter():
    assert cli._split_query(["demand", "#220A", "#bets", "year:1995"]) == \
        (["demand"], {"collection": "220a,bets", "year": "1995"})
    assert cli._split_query(["#"]) == (["#"], {})


def test_rename_moves_sub_collections_and_memberships(lib):
    salience = lib.work[SALIENCE]
    collection.change(lib.cfg, [salience], "219a/pf")
    assert collection.rename(lib.cfg, "219a", "219b") == 1
    assert works.load_all(lib.cfg)[salience]["user"]["collections"] == ["219b/pf"]
    assert set(collection.load(lib.cfg)) == {"219b/pf"}


def test_listing_counts_papers_and_marks_folder_born_collections(lib):
    collection.change(lib.cfg, [lib.work[SALIENCE]], "bets")
    collection.register(lib.cfg, "thesis")                       # registered, still empty
    scan.scan(lib.cfg, lib.conn)
    rows = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}
    assert rows["220a"]["implicit"] and rows["220a"]["works"] == 1
    assert rows["bets"]["works"] == 2 and not rows["bets"]["implicit"]
    assert rows["thesis"]["works"] == 0 and rows["thesis"]["registered"]


# --- library.bib ------------------------------------------------------------------------------

def test_library_bib_has_every_paper_with_its_pdf_and_collections(lib):
    collection.change(lib.cfg, [lib.work[SALIENCE]], "219a")
    collection.change(lib.cfg, [lib.work[BETS]], "thesis")
    scan.scan(lib.cfg, lib.conn)
    assert librarybib.write(lib.cfg, lib.conn)
    assert not librarybib.write(lib.cfg, lib.conn)                # unchanged: not rewritten
    text = librarybib.path(lib.cfg).read_text()
    assert text.count("\n@") + text.startswith("@") == 3
    # Relative to the .bib (in the state folder), in JabRef's format.
    state = lib.cfg.absolute(lib.cfg.state_dir)
    rel = os.path.relpath(lib.root / SALIENCE, state)
    assert f"file     = {{:{rel}:PDF}}" in text
    assert (state / rel).resolve() == (lib.root / SALIENCE).resolve()
    assert "keywords = {219a}" in text
    assert "keywords = {thesis, bets}" in text                   # yours first, then the folder's
    assert "keywords = {220a}" in text


def test_jabref_escapes_colons_in_file_names():
    assert librarybib._escape_jabref("a:b;c\\d.pdf") == "a\\:b\\;c\\\\d.pdf"


def test_exporter_writes_after_a_poke(lib):
    exporter = librarybib.Exporter(lib.cfg, debounce=0.01, check=0.05)
    assert exporter.run_once(force=True)
    assert not exporter.run_once()                                # nothing changed
    collection.change(lib.cfg, [lib.work[SALIENCE]], "new-one")
    assert exporter.run_once()                                    # a work file changed
    assert "new-one" in librarybib.path(lib.cfg).read_text()


# --- The command line -------------------------------------------------------------------------

def test_project_new_registers_and_makes_the_folder(lib, capsys):
    assert cli.main(["project", "new", "Bets", "--folder", "phd/research/bets/readings", "--make-folder", "--shared",
                     "--bib", "~/phd/research/bets/refs.bib"]) == 0
    entry = collection.load(lib.cfg)["bets"]
    assert entry["folder"] == "phd/research/bets/readings" and entry["shared"]
    assert (lib.root / "phd/research/bets/readings").is_dir()
    # Shared without a folder makes no sense.
    assert cli.main(["project", "new", "x", "--shared"]) == 2
    assert cli.main(["project", "new", "x", "--make-folder"]) == 2


def test_collection_add_remove_and_list(lib, capsys):
    assert cli.main(["project", "add", "thesis", "salience"]) == 0
    assert "added to thesis" in capsys.readouterr().out
    assert works.load_all(lib.cfg)[lib.work[SALIENCE]]["user"]["collections"] == ["thesis"]
    assert titles(index.search(lib.conn, [], {"collection": "thesis"})) == ["Salience and Taxation"]

    assert cli.main(["collection", "list"]) == 0           # its older name
    assert "thesis" in capsys.readouterr().out
    assert cli.main(["project", "list", "--json"]) == 0
    names = {r["name"] for r in json.loads(capsys.readouterr().out)}
    assert {"220a", "bets", "thesis"} <= names

    assert cli.main(["collection", "remove", "220a", "automobile"]) == 0
    assert "stays in it until the file moves" in capsys.readouterr().out
    assert cli.main(["collection", "remove", "thesis", "salience"]) == 0
    assert works.load_all(lib.cfg)[lib.work[SALIENCE]]["user"]["collections"] == []


def test_bib_append_uses_the_collections_bib_file(lib, tmp_path, capsys):
    target = lib.root / "phd/research/bets/refs.bib"
    collection.register(lib.cfg, "bets", bib_file="phd/research/bets/refs.bib")
    assert cli.main(["bib", "#bets", "--append"]) == 0
    assert "@unpublished{odonoghue2001choice" in target.read_text()
    assert cli.main(["bib", "#220a", "--append"]) == 2          # 220a has no .bib


def test_delete_forgets_the_collection_and_its_parts(lib):
    salience = lib.work[SALIENCE]
    collection.change(lib.cfg, [salience], "219a/pf")
    collection.change(lib.cfg, [salience], "thesis")
    assert collection.delete(lib.cfg, "219a") == 1
    assert works.load_all(lib.cfg)[salience]["user"]["collections"] == ["thesis"]
    assert set(collection.load(lib.cfg)) == {"thesis"}


# --- The sidebar: order and hidden collections ---------------------------------------------

def test_arrange_orders_projects_and_registers_folder_born_ones(lib):
    collection.change(lib.cfg, [lib.work[SALIENCE]], "thesis")
    assert collection.arrange(lib.cfg, ["thesis", "bets"], lib.conn) == ["thesis", "bets"]
    rows = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}
    assert (rows["thesis"]["order"], rows["bets"]["order"]) == (1, 2)
    # bets existed only through its folder: registered now.
    assert "bets" in collection.load(lib.cfg) and rows["bets"]["from_folders"]
    collection.unarrange(lib.cfg, ["thesis", "bets"])
    assert all(r["order"] is None for r in collection.listing(lib.cfg, lib.conn))


def test_moving_into_a_project_and_back(lib):
    from fastapi.testclient import TestClient

    from refs.web.app import create_app

    client = TestClient(create_app(), headers={"X-Refs": "1"})
    move = lambda old, new, **more: client.post("/api/collections/rename", json={"old": old, "new": new, **more})   # noqa: E731
    now = lambda: {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}   # noqa: E731
    collection.change(lib.cfg, [lib.work[SALIENCE]], "thesis/lit")
    collection.register(lib.cfg, "coursework")
    collection.arrange(lib.cfg, ["coursework", "bets", "thesis"], lib.conn)
    before = now()["thesis"]
    assert move("thesis", "coursework/thesis").json()["name"] == "coursework/thesis"
    rows = now()
    # Its parts and papers go along; its place among the projects does not.
    assert rows["coursework/thesis/lit"]["works"] == rows["coursework"]["works"] == 1
    assert "thesis" not in rows and rows["coursework/thesis"]["order"] is None
    # It keeps its look, as in any rename; its own part takes it from there.
    assert all(rows[n][k] == before[k] for n in ("coursework/thesis", "coursework/thesis/lit") for k in ("icon", "color"))
    # Undone: the same place and look as before.
    assert move("coursework/thesis", "thesis", order=before["order"]).status_code == 200
    after = now()
    assert {k: after["thesis"][k] for k in ("order", "icon", "color")} == {k: before[k] for k in ("order", "icon", "color")}
    assert "coursework" in after                       # empty, and still there
    # A new name in the same place keeps the place.
    move("thesis", "job-market")
    assert now()["job-market"]["order"] == before["order"]


def test_hidden_collections_keep_their_papers_and_details(lib):
    collection.register(lib.cfg, "220a", folder="phd/coursework/2026-fall/220a")
    assert collection.set_hidden(lib.cfg, ["220a"], True, lib.conn) == ["220a"]
    rows = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}
    assert rows["220a"]["hidden"] and rows["220a"]["works"] == 1
    # Hiding a folder-born collection registers it.
    collection.set_hidden(lib.cfg, ["bets"], True, lib.conn)
    assert collection.load(lib.cfg)["bets"]["hidden"]
    # A rename keeps it hidden; showing it again leaves the rest of the entry.
    collection.rename(lib.cfg, "220a", "econ-220a")
    assert collection.load(lib.cfg)["econ-220a"]["hidden"]
    collection.set_hidden(lib.cfg, ["econ-220a"], False)
    entry = collection.load(lib.cfg)["econ-220a"]
    assert "hidden" not in entry and entry["folder"] == "phd/coursework/2026-fall/220a"


def test_sidebar_endpoints_hide_arrange_rename_and_export(lib):
    from fastapi.testclient import TestClient

    from refs.web.app import create_app

    H = {"X-Refs": "1"}
    client = TestClient(create_app())
    collection.change(lib.cfg, [lib.work[SALIENCE]], "thesis")
    assert client.post("/api/collections/hide", json={"names": ["thesis"]}).status_code == 403   # no X-Refs
    assert client.post("/api/collections/hide", json={"names": ["thesis"]}, headers=H).json()["hidden"]
    assert client.post("/api/collections/arrange", json={"names": ["thesis", "bets"]}, headers=H).json()["names"] \
        == ["thesis", "bets"]
    rows = {c["name"]: c for c in client.get("/api/sidebar").json()["collections"]}
    assert rows["thesis"]["hidden"] and rows["thesis"]["order"] == 1
    # Rename: refused onto an existing name, else memberships and details follow.
    assert client.post("/api/collections/rename", json={"old": "thesis", "new": "bets"}, headers=H).status_code == 400
    answer = client.post("/api/collections/rename", json={"old": "thesis", "new": "job-market"}, headers=H).json()
    assert answer == {"old": "thesis", "name": "job-market", "papers": 1}
    rows = {c["name"]: c for c in client.get("/api/sidebar").json()["collections"]}
    assert rows["job-market"]["hidden"] and "thesis" not in rows
    assert works.load_all(lib.cfg)[lib.work[SALIENCE]]["user"]["collections"] == ["job-market"]
    # BibTeX of a collection: every paper in it, folder-born members too.
    bibtex = client.get("/api/collections/bibtex", params={"name": "bets"}).json()
    assert bibtex["count"] == 1 and "Procrastination" in bibtex["bibtex"]
    # Finder: only a place the registry names.
    assert client.post("/api/collections/open", json={"name": "job-market"}, headers=H).status_code == 404


def test_names_imported_as_written_are_read_cleaned_and_can_be_deleted(lib):
    """A Zotero import stored "Card-Dahl style" as written: refs reads it as
    card-dahl-style, so #card-dahl-style, rename and delete find it."""
    from fastapi.testclient import TestClient

    from refs.web.app import create_app

    salience = lib.work[SALIENCE]
    work = works.load_all(lib.cfg)[salience]
    work["user"]["collections"] = ["Card-Dahl style", "Suburbia"]
    records.write_json(works.works_dir(lib.cfg) / f"{salience}.json", work)
    scan.scan(lib.cfg, lib.conn)
    work = works.load_all(lib.cfg)[salience]
    assert collection.explicit(work) == ["card-dahl-style", "suburbia"]
    names = {c["name"] for c in collection.listing(lib.cfg, lib.conn)}
    assert {"card-dahl-style", "suburbia"} <= names and "Suburbia" not in names
    assert titles(index.search(lib.conn, [], {"collection": "suburbia"}, limit=None)) == ["Salience and Taxation"]
    H = {"X-Refs": "1"}
    client = TestClient(create_app())
    assert client.post("/api/collections/delete", json={"name": "suburbia"}, headers=H).json()["papers"] == 1
    assert works.load_all(lib.cfg)[salience]["user"]["collections"] == ["card-dahl-style"]
    # A name no collection has is refused, not reported as deleted.
    answer = client.post("/api/collections/delete", json={"name": "suburbia"}, headers=H)
    assert answer.status_code == 400 and "no project" in answer.json()["detail"]


def test_zotero_import_cleans_collection_names(lib):
    importer = works.Importer(lib.cfg)
    record = {"title": "A New Paper", "year": 2020, "authors": [{"given": "B.", "family": "Doe"}]}
    work = importer.add(record, file_hashes=[], external={}, tags=[], collections=["Card-Dahl style", "card-dahl-style"],
                        notes=[])
    assert work["user"]["collections"] == ["card-dahl-style"]


def test_pins_go_after_earlier_ones_and_can_be_rearranged(lib):
    collection.pin(lib.cfg, ["bets"], True, lib.conn)
    collection.pin(lib.cfg, ["220a", "bets"], True, lib.conn)        # bets stays where it was
    registry = collection.load(lib.cfg)
    assert (registry["bets"]["pinned"], registry["220a"]["pinned"]) == (1, 2)
    collection.arrange(lib.cfg, ["220a", "bets"], lib.conn, field="pinned")
    rows = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}
    assert (rows["220a"]["pinned"], rows["bets"]["pinned"]) == (1, 2)
    collection.pin(lib.cfg, ["220a"], False)
    assert "pinned" not in collection.load(lib.cfg)["220a"]
    with pytest.raises(collection.Invalid):
        collection.arrange(lib.cfg, ["bets"], field="hidden")


def test_listing_dates_for_sorting(lib):
    """created_at: when the collection was made, else its first paper;
    used_at: when papers last went in, else its newest paper."""
    rows = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}
    assert rows["bets"]["created_at"] is not None and rows["bets"]["used_at"] is not None
    collection.register(lib.cfg, "thesis")
    assert {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}["thesis"]["used_at"] is None
    collection.change(lib.cfg, [lib.work[SALIENCE]], "thesis")
    entry = collection.load(lib.cfg)["thesis"]
    assert entry["touched"] >= entry["created"]
    row = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}["thesis"]
    assert row["used_at"] >= row["created_at"]
