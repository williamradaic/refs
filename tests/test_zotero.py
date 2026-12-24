"""Bringing in a Zotero library, once, during setup (zotero.py)."""

import json
import sqlite3
from contextlib import closing

import pymupdf
import pytest
from fastapi.testclient import TestClient

from refs import cli, config, highlights, index, ingest, scan, works, zotero
from refs.watch import Watcher
from refs.web.app import create_app

pytestmark = pytest.mark.generic_defaults
H = {"X-Refs": "1"}

# The tables refs reads, with the columns Zotero gives them.
SCHEMA = """
CREATE TABLE libraries (libraryID INTEGER PRIMARY KEY, type TEXT);
CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INT, dateAdded TEXT, dateModified TEXT, libraryID INT, key TEXT);
CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value);
CREATE TABLE itemData (itemID INT, fieldID INT, valueID INT);
CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
CREATE TABLE creatorTypes (creatorTypeID INTEGER PRIMARY KEY, creatorType TEXT);
CREATE TABLE itemCreators (itemID INT, creatorID INT, creatorTypeID INT, orderIndex INT);
CREATE TABLE collections (collectionID INTEGER PRIMARY KEY, collectionName TEXT);
CREATE TABLE deletedCollections (collectionID INTEGER PRIMARY KEY);
CREATE TABLE collectionItems (collectionID INT, itemID INT);
CREATE TABLE tags (tagID INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE itemTags (itemID INT, tagID INT, type INT);
CREATE TABLE itemNotes (itemID INTEGER PRIMARY KEY, parentItemID INT, note TEXT, title TEXT);
CREATE TABLE itemAttachments (itemID INTEGER PRIMARY KEY, parentItemID INT, linkMode INT, contentType TEXT, path TEXT);
CREATE TABLE itemAnnotations (itemID INTEGER PRIMARY KEY, parentItemID INT, type INT, authorName TEXT, text TEXT,
    comment TEXT, color TEXT, pageLabel TEXT, sortIndex TEXT, position TEXT, isExternal INT);
CREATE TABLE groupItems (itemID INTEGER PRIMARY KEY, createdByUserID INT, lastModifiedByUserID INT);
CREATE TABLE settings (setting TEXT, key TEXT, value);
INSERT INTO libraries VALUES (1, 'user'), (2, 'feed'), (3, 'group');
INSERT INTO settings VALUES ('account', 'userID', 7);
INSERT INTO creatorTypes VALUES (1, 'author');
"""


class Zotero:
    """A small Zotero library on disk."""

    def __init__(self, folder):
        self.folder, self.n = folder, 0
        folder.mkdir(parents=True)
        self.db = sqlite3.connect(folder / "zotero.sqlite")
        self.db.executescript(SCHEMA)

    def _add(self, table, *values):
        self.n += 1
        self.db.execute(f"INSERT INTO {table} VALUES ({','.join('?' * (len(values) + 1))})", (self.n, *values))
        return self.n

    def item(self, kind, library=1):
        row = self.db.execute("SELECT itemTypeID FROM itemTypes WHERE typeName=?", (kind,)).fetchone()
        type_id = row[0] if row else self._add("itemTypes", kind)
        item = self._add("items", type_id, "2024-01-02 03:04:05", "2024-02-03 04:05:06", library, "")
        self.db.execute("UPDATE items SET key=? WHERE itemID=?", (f"KEY{item:05}", item))
        return item

    def paper(self, title, family, year=2020, collections=(), library=1, **fields):
        item = self.item("journalArticle", library)
        for name, value in {"title": title, "date": f"{year}-00-00 {year}", **fields}.items():
            self.db.execute("INSERT INTO itemData VALUES (?,?,?)",
                            (item, self._add("fields", name), self._add("itemDataValues", value)))
        self.db.execute("INSERT INTO itemCreators VALUES (?,?,1,0)", (item, self._add("creators", "A.", family)))
        for name in collections:
            self.db.execute("INSERT INTO collectionItems VALUES (?,?)", (self._add("collections", name), item))
        return item

    def pdf(self, parent, name, source=None, linked=None):
        item = self.item("attachment")
        self.db.execute("INSERT INTO itemAttachments VALUES (?,?,?,?,?)",
                        (item, parent, 2 if linked else 0, "application/pdf", linked or f"storage:{name}"))
        if source is not None:
            stored = self.folder / "storage" / f"KEY{item:05}" / name
            stored.parent.mkdir(parents=True)
            stored.write_bytes(source)
        return item

    def mark(self, pdf, kind=1, text=None, comment=None, external=0, **position):
        item = self.item("annotation")
        self.db.execute("INSERT INTO itemAnnotations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (item, pdf, kind, None, text, comment, "#ffd400", "1", f"{item:05}",
                         json.dumps({"pageIndex": 0, **position}), external))
        return item

    def note(self, parent, text):
        self.db.execute("INSERT INTO itemNotes VALUES (?,?,?,'')", (self.item("note"), parent, text))


def pdf_bytes(text, rotate=0, crop=False):
    """A page with `text` on it, and where Zotero says the text is."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((100, 200), text, fontsize=12)
        if crop:
            page.set_cropbox(pymupdf.Rect(40, 60, 500, 700))
        page.set_rotation(rotate)
        x0, x1 = 100, 100 + pymupdf.get_text_length(text, fontsize=12)
        return doc.tobytes(), [[x0, 842 - 203, x1, 842 - 190]]


@pytest.fixture
def mac(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "Papers").mkdir(parents=True)
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "support" / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("refs.updates.load", lambda *a, **k: {"items": []})
    monkeypatch.setattr(ingest, "reader", lambda cfg: object())     # a key; nothing below is read with it
    mac.root, mac.tmp, mac.z = root, tmp_path, Zotero(tmp_path / "home" / "Zotero")
    return mac


def bring(mac, auto="none", **options):
    mac.z.db.commit()
    (mac.tmp / "config.toml").write_text(f'roots = ["Papers", "papers-dump"]\nauto_process = "{auto}"\n')
    cfg = config.load()
    zotero.request(cfg, mac.z.folder, **options)
    read = []

    def no_reading(cfg, conn, files, **_):
        read.extend(rel for rel, _ in files)
        return []

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ingest, "ingest", no_reading)
        watcher = Watcher(cfg, notifier=None)
        watcher._approved = True
        watcher.run_pass()
    return cfg, watcher.status()["zotero"], read


def papers(cfg):
    return {w["meta"]["title"]: w for w in works.load_all(cfg).values()}


def test_a_reference_comes_with_everything_in_it(mac):
    content, rects = pdf_bytes("Credit cards are costly")
    item = mac.z.paper("Costly Credit", "Doe", collections=["Card stuff"], extra="tex.x: 1\nCitation Key: doe20cc",
                       DOI="10.1/cc")
    mac.z.note(item, "<p>Read &amp; cite</p>")
    mac.z.mark(mac.z.pdf(item, "1-s2.0-main.pdf", content), text="Credit cards are costly", comment="why?", rects=rects)
    cfg, status, read = bring(mac)
    work = papers(cfg)["Costly Credit"]
    assert work["citekey"] == "doe20cc" and work["user"]["notes"] == "Read & cite"
    assert work["user"]["collections"] == ["card-stuff"] and work["meta"]["status"] == "imported"
    copy = cfg.absolute("papers-dump/doe-2020-costly-credit.pdf")
    with closing(index.connect(cfg)) as conn:
        [mark] = highlights.for_work(cfg, conn, work["id"])        # read back from the PDF itself
        assert index.search(conn, ["why"], {}, limit=None)[0]["work_id"] == work["id"]
    assert (mark["quote"], mark["comment"], mark["page"]) == ("Credit cards are costly", "why?", 1)
    assert mark["color"] == "#ffd400" and mark["date"] == "2024-02-03T04:05:06"
    assert "highlights" not in work["user"] and copy.is_file()
    assert status["state"] == "done" and read == []
    # Zotero's own file is as it was.
    assert next(mac.z.folder.glob("storage/*/*.pdf")).read_bytes() == content


@pytest.mark.parametrize("shape", [{"rotate": 90}, {"rotate": 180}, {"rotate": 270}, {"crop": True},
                                   {"crop": True, "rotate": 90}])
def test_marks_land_on_their_words_on_unusual_pages(tmp_path, shape):
    content, rects = pdf_bytes("Credit cards are costly", **shape)
    path = tmp_path / "x.pdf"
    path.write_bytes(content)
    mark = {"id": "zotero-A", "page": 1, "kind": "Highlight", "color": "#ffd400", "quote": "", "comment": "",
            "date": None, "position": {"pageIndex": 0, "rects": rects}}
    assert zotero.draw_marks(path, [mark], "") == []
    with pymupdf.open(path) as doc:
        page = doc[0]
        page.set_rotation(0)
        [annot] = page.annots()
        assert "Credit cards are costly" in page.get_textbox(annot.rect + (-2, -2, 2, 2))


def test_every_kind_of_mark_is_drawn(mac):
    content, rects = pdf_bytes("Credit cards are costly")
    pdf = mac.z.pdf(mac.z.paper("Costly Credit", "Doe"), "a.pdf", content)
    for kind in (1, 2, 3, 5, 6):
        mac.z.mark(pdf, kind, comment="c", rects=rects)
    mac.z.mark(pdf, 4, width=2, paths=[[100, 100, 150, 120, 200, 100]])
    mac.z.mark(pdf, 1, comment="in the file already", external=1, rects=rects)
    cfg, *_ = bring(mac)
    with pymupdf.open(next(cfg.absolute("papers-dump").glob("*.pdf"))) as doc:
        kinds = sorted(a.type[1] for a in doc[0].annots())
    assert kinds == ["FreeText", "Highlight", "Ink", "Square", "Text", "Underline"]


def test_a_pdf_you_already_have_is_not_written_to(mac):
    content, rects = pdf_bytes("Credit cards are costly")
    mine = mac.root / "Papers" / "mine.pdf"
    mine.write_bytes(content)
    linked = mac.root / "Papers" / "linked.pdf"
    linked.write_bytes(content + b"\n")
    mac.z.mark(mac.z.pdf(mac.z.paper("Stored", "Doe"), "a.pdf", content), text="cards", comment="mm hmm", rects=rects)
    mac.z.mark(mac.z.pdf(mac.z.paper("Linked", "Roe"), "", linked=str(linked)), text="costly", rects=rects)
    cfg, status, _ = bring(mac)
    assert mine.read_bytes() == content and linked.read_bytes() == content + b"\n"
    assert list(cfg.absolute("papers-dump").glob("*.pdf")) == []
    with closing(index.connect(cfg)) as conn:
        for title, quote in (("Stored", "cards"), ("Linked", "costly")):
            work = papers(cfg)[title]
            assert work["files"] and [h["quote"] for h in highlights.for_work(cfg, conn, work["id"])] == [quote]
        assert [r["title"] for r in index.search(conn, ["hmm"], {}, limit=None)] == ["Stored"]
    assert any("2 already in your folders" in line for line in status["lines"])


def test_files_with_the_same_name_do_not_replace_each_other(mac):
    first, second = pdf_bytes("one")[0], pdf_bytes("two")[0]
    mac.z.pdf(None, "Full Text.pdf", first)
    mac.z.pdf(None, "Full Text.pdf", second)
    item = mac.z.paper("Costly Credit", "Doe")
    mac.z.pdf(item, "Full Text.pdf", pdf_bytes("three")[0])
    mac.z.pdf(item, "Supplement.pdf", pdf_bytes("four")[0])
    cfg, *_ = bring(mac)
    assert sorted(p.name for p in cfg.absolute("papers-dump").iterdir()) == [
        "Full Text-2.pdf", "Full Text.pdf", "doe-2020-costly-credit-2.pdf", "doe-2020-costly-credit.pdf"]
    assert len(papers(cfg)["Costly Credit"]["files"]) == 2


def test_what_is_read_follows_what_you_chose(mac):
    mac.z.pdf(mac.z.paper("Costly Credit", "Doe"), "a.pdf", pdf_bytes("one")[0])
    mac.z.pdf(None, "loose.pdf", pdf_bytes("two")[0])
    cfg, _, read = bring(mac, auto="dump")
    assert read == []                                    # "only papers I add from now on"
    with closing(index.connect(cfg)) as conn:
        assert len(ingest.unread_files(cfg, conn)) == 2  # "everything"


def test_feeds_trash_and_others_marks_stay_behind(mac):
    content, rects = pdf_bytes("Credit cards are costly")
    mac.z.paper("From a feed", "Doe", library=2)
    mac.z.db.execute("INSERT INTO deletedItems VALUES (?)", (mac.z.paper("In the trash", "Doe"),))
    pdf = mac.z.pdf(mac.z.paper("Group paper", "Doe", library=3), "a.pdf", content)
    for user, text in ((7, "mine"), (8, "theirs")):
        mac.z.db.execute("INSERT INTO groupItems VALUES (?,?,?)",
                         (mac.z.mark(pdf, text=text, comment=text, rects=rects), user, user))
    mac.z.item("webpage")
    mac.z.note(None, "alone")
    cfg, status, _ = bring(mac)
    assert set(papers(cfg)) == {"Group paper"}
    with closing(index.connect(cfg)) as conn:
        assert [h["comment"] for h in highlights.for_work(cfg, conn, papers(cfg)["Group paper"]["id"])] == ["mine"]
    assert "1 note without a reference" in status["lines"][-1] and "web pages" in status["lines"][-1]


def test_without_copying_highlights_still_come(mac):
    content, rects = pdf_bytes("Credit cards are costly")
    mac.z.mark(mac.z.pdf(mac.z.paper("Costly Credit", "Doe"), "a.pdf", content), text="cards", rects=rects)
    cfg, *_ = bring(mac, copy_pdfs=False)
    work = papers(cfg)["Costly Credit"]
    assert work["files"] == [] and work["user"]["highlights"][0]["quote"] == "cards"


def test_a_failed_import_waits_for_you_and_repeats_nothing(mac):
    content, rects = pdf_bytes("Credit cards are costly")
    mac.z.mark(mac.z.pdf(mac.z.paper("Costly Credit", "Doe"), "a.pdf", content), text="cards", rects=rects)
    mac.z.pdf(None, "loose.pdf", pdf_bytes("two")[0])
    mac.z.db.commit()
    database = mac.z.folder / "zotero.sqlite"
    good = database.read_bytes()
    database.write_bytes(b"not a database" * 100)
    cfg, status, _ = bring(mac)
    assert status["state"] == "failed" and "Quit Zotero" in status["error"]
    database.write_bytes(good)
    for _ in range(2):                                   # the second time as after an interrupted run
        zotero.retry(cfg)
        Watcher(cfg, notifier=None).run_pass()
    assert zotero.status(cfg)["state"] == "done"
    assert len(works.load_all(cfg)) == 1 and len(list(cfg.absolute("papers-dump").iterdir())) == 2


def test_offered_on_the_first_run_only(mac, monkeypatch):
    mac.z.paper("Costly Credit", "Doe")
    mac.z.db.commit()
    client = TestClient(create_app())
    assert client.get("/api/onboarding").json()["zotero"] == str(mac.z.folder)
    assert client.get("/api/onboarding/zotero", params={"folder": str(mac.z.folder)}).json()["references"] == 1
    assert client.get("/api/onboarding/zotero", params={"folder": str(mac.root)}).status_code == 400
    asked = []
    monkeypatch.setattr(zotero, "request", lambda cfg, folder, **k: asked.append(folder))
    body = {"changes": {"roots": ["Papers"]}, "zotero_import": {"folder": str(mac.z.folder), "copy_pdfs": True}}
    for _ in range(2):
        assert client.post("/api/settings", headers=H, json=body).status_code == 200
    assert asked == [mac.z.folder]                       # not once refs is set up
    with pytest.raises(SystemExit):
        cli.main(["zotero-import"])


def test_init_in_the_terminal_brings_it_in(mac, monkeypatch, capsys):
    mac.z.pdf(mac.z.paper("Costly Credit", "Doe"), "a.pdf", pdf_bytes("one")[0])
    mac.z.db.commit()
    (mac.root / "Papers" / "x.pdf").write_bytes(pdf_bytes("x")[0])
    answers = iter(["1", "Papers", "", "", "", "", "", "", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr("refs.settings.api_key_status", lambda cfg: "set")
    assert cli.main(["init"]) == 0
    assert "1 reference from Zotero." in capsys.readouterr().out
    assert papers(config.load())["Costly Credit"]["files"]


def test_the_folder_set_in_zotero_is_found(mac):
    moved = mac.tmp / "elsewhere"
    mac.z.folder.rename(moved)
    assert zotero.find() is None
    prefs = mac.tmp / "home/Library/Application Support/Zotero/Profiles/abc.default/prefs.js"
    prefs.parent.mkdir(parents=True)
    prefs.write_text(f'user_pref("extensions.zotero.dataDir", {json.dumps(str(moved))});\n')
    assert zotero.find() == moved
