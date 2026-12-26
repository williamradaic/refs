"""Searching inside the PDFs (fulltext.py): reading the text, finding it, and
the sentence that is shown."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from refs import ask, cli, config, fulltext, index, pdf, query, records, scan
from refs.web.app import create_app

import pdfs

FILL = "We describe the data and the setting of the study at some length here. " * 6
CREAM = "papers-dump/sullivan-2020-split-apart.pdf"
CARS = "papers-dump/berry-1995-automobile-prices.pdf"
SECRET = "phd/referee/econometrica-2026/submission.pdf"
LOOSE = "papers-dump/scan0012.pdf"
SCANNED = "papers-dump/old-1950-pictures.pdf"


def paper(title, *pages):
    return pdfs.make([title + "\n" + FILL, *pages])


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    files = {
        CREAM: paper("Split Apart", FILL + "Flavors are chosen to soften price competition. " + FILL,
                     "The outside option is gelato, which we do not observe. " + FILL,
                     "References\n" + "Berry, S. (1995). Automobile prices. Taste shocks 1995 1996 1997 1998 1999."),
        CARS: paper("Automobile Prices", "Consumers have random coefficients over size. " + FILL,
                    "A taste shock shifts demand. Its price does not. " + FILL),
        SECRET: paper("A Secret Submission", "Our gelato experiment was never published. " + FILL),
        LOOSE: paper("Something", "Nobody has identified the zanzibar effect yet. " + FILL),
        SCANNED: pdfs.make(["", ""]),
    }
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    cfg = config.load()
    conn = index.connect(cfg)
    scan.scan(cfg, conn)
    hashes = {r["path"]: r["hash"] for r in conn.execute("SELECT path, hash FROM paths")}
    for rel, (title, family, status) in {CREAM: ("Split Apart", "Sullivan", "extracted"), CARS: ("Automobile Prices", "Berry", "extracted"),
                                         SECRET: ("A Secret Submission", "Anonymous", "confidential"),
                                         SCANNED: ("Pictures", "Old", "extracted")}.items():
        records.write_json(records.reads_dir(cfg) / f"{hashes[rel]}.json", {
            "status": status, "issues": [], "registry": None,
            "reading": {"kind": "paper", "title": title, "year": 2000, "venue": None, "authors": [{"given": "A.", "family": family}],
                        "is_working_paper": False, "description": None, "fields": [], "methods": [], "topics": []}})
    scan.scan(cfg, conn)
    fulltext.refresh(cfg, conn)
    return SimpleNamespace(cfg=cfg, conn=conn, root=root, hashes=hashes)


def inside(lib, *terms, **filters):
    found = index.search(lib.conn, list(terms), filters, inside=True)
    return fulltext.show(lib.conn, list(terms), found)[0]


def titles(items):
    return [i["title"] for i in items]


# --- Finding -------------------------------------------------------------------------

def test_a_paper_is_found_by_a_sentence_inside_it(lib):
    assert index.search(lib.conn, ["gelato"], {"status": "extracted"}) == []
    [found] = inside(lib, "gelato", status="extracted")
    assert (found["title"], found["match"]) == ("Split Apart", "text")
    said = found["passage"]
    assert (said["page"], said["path"], said["pages"]) == (3, CREAM, 1)
    assert said["parts"] == ["The outside option is ", "gelato", ", which we do not observe."]


def test_all_the_words_must_be_on_one_page(lib):
    assert titles(inside(lib, "gelato", "observe")) == ["Split Apart"]
    assert inside(lib, "gelato", "competition") == []


def test_words_in_quotes_must_stand_together(lib):
    assert titles(inside(lib, "taste", "price")) == ["Automobile Prices", "Split Apart"]
    assert titles(inside(lib, '"taste', 'shock"')) == ["Automobile Prices", "Split Apart"]
    assert inside(lib, '"shock', 'taste"') == []
    assert titles(inside(lib, "“shifts", "demand”")) == ["Automobile Prices"]


def test_quotes_are_exact_for_titles_and_turn_meaning_off(lib):
    report = {}
    assert titles(index.search(lib.conn, ['"split', 'apart"'], semantic=True, report=report)) == ["Split Apart"]
    assert index.search(lib.conn, ['"apart', 'split"'], semantic=True, report=report) == []
    assert report["semantic_used"] is False


def test_what_the_title_says_comes_first(lib):
    found = inside(lib, "automobile")
    assert [(i["title"], i["match"]) for i in found] == [("Automobile Prices", "words"), ("Split Apart", "text")]


def test_the_references_count_less(lib):
    # "Taste shocks" is only in the references of one, and in a sentence of the other.
    assert titles(inside(lib, "taste", "shock"))[0] == "Automobile Prices"
    rows = lib.conn.execute("SELECT page, reference FROM texts WHERE hash=?", (lib.hashes[CREAM],))
    assert [tuple(r) for r in rows] == [(1, 0), (2, 0), (3, 0), (4, 1)]
    listed = "Berry (1995). Nevo (2001). Hart (1986). Arrow (1963). Spence (1973)."
    assert fulltext._in_references(["a", "b", "References\n" + listed, listed, listed, "Appendix A\nProofs 1990"]) == {2, 3, 4}
    assert fulltext._in_references(["a", "b", "The end. " * 40 + "\nReferences\n" + listed, "Lemma 1 is proved here."]) == set()


def test_commands_that_act_on_what_they_find_do_not_look_inside(lib):
    assert index.search(lib.conn, ["gelato"], semantic=True) == []


def test_too_little_to_look_for(lib):
    for words in (["the"], ["a"], ["1995"], ["of", "in"], ["?!"], ['"']):
        assert fulltext.find(lib.conn, words) == {}


def test_a_search_that_would_break_the_index_language(lib):
    for words in (['gelato"'], ["gelato*"], ["(gelato"], ["gelato", "AND"], ["NEAR(gelato"], ["-gelato"], ["gelato:x"]):
        inside(lib, *words)


# --- Reading -------------------------------------------------------------------------

def test_each_pdf_is_read_once_and_forgotten_when_gone(lib):
    assert fulltext.refresh(lib.cfg, lib.conn) == 0
    assert fulltext.counts(lib.conn) == {"searchable": 4, "without_text": 1, "waiting": 0}
    (lib.root / CREAM).unlink()
    scan.scan(lib.cfg, lib.conn)
    fulltext.refresh(lib.cfg, lib.conn)
    assert inside(lib, "gelato", status="extracted") == []
    assert lib.conn.execute("SELECT COUNT(*) FROM texts WHERE hash=?", (lib.hashes[CREAM],)).fetchone()[0] == 0
    lib.conn.execute("INSERT INTO texts_index (texts_index) VALUES ('integrity-check')")
    assert not lib.conn.execute("SELECT 1 FROM texts_index WHERE texts_index MATCH 'soften'").fetchone()


def test_an_annotated_pdf_is_found_once(lib):
    pdfs.add(lib.root / CREAM, pdfs.mark("Me", page=1))
    scan.scan(lib.cfg, lib.conn)
    assert fulltext.refresh(lib.cfg, lib.conn) == 1
    [found] = inside(lib, "gelato", status="extracted")
    assert found["passage"]["path"] == CREAM


def test_a_damaged_pdf_does_not_stop_the_others(lib):
    (lib.root / "papers-dump/aaa.pdf").write_bytes(b"not a pdf")
    (lib.root / "papers-dump/zzz.pdf").write_bytes(paper("New", "A quokka is studied. " + FILL))
    scan.scan(lib.cfg, lib.conn)
    assert fulltext.refresh(lib.cfg, lib.conn) == 2
    assert len(inside(lib, "quokka")) == 1
    assert fulltext.refresh(lib.cfg, lib.conn) == 0              # nor is it tried again


def test_it_can_stop_in_the_middle_and_go_on(lib):
    for file_hash in lib.hashes.values():
        fulltext.forget(lib.conn, file_hash)
    lib.conn.commit()
    answers = iter([False, False, True])
    assert fulltext.refresh(lib.cfg, lib.conn, halted=lambda: next(answers)) == 2
    assert fulltext.refresh(lib.cfg, lib.conn) == 3


def test_an_index_from_before_gets_the_tables(lib):
    for table in ("texts", "texts_index", "texts_done"):
        lib.conn.execute(f"DROP TABLE {table}")
    lib.conn.commit()
    lib.conn.close()
    conn = index.connect(lib.cfg)
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 5
    assert fulltext.refresh(lib.cfg, conn) == 5


def test_the_reader_works_in_the_background(lib):
    for file_hash in lib.hashes.values():
        fulltext.forget(lib.conn, file_hash)
    lib.conn.commit()
    said = []
    reader = fulltext.Reader(lib.cfg, log=said.append)
    assert reader.run_once() == 5
    assert reader.progress is None
    assert titles(inside(lib, "gelato", status="extracted")) == ["Split Apart"]


def test_letters_and_broken_words():
    said = fulltext.tidy(["the e\ufb00ect of coe\ufb03cients is e\u21b5ective, by Geo\u21b5", "an esti-\nmate of the well-\nknown and Levinsohn-\nPakes",
                          "a well-known fact by B\u00a8uhlmann"])
    assert said == ["the effect of coefficients is effective, by Geoff", "an estimate of the well-known and Levinsohn-Pakes",
                    "a well-known fact by Bühlmann"]


def test_a_page_of_dots_is_read_quickly():
    page = (". " * 2000 + "\n") * 5
    fulltext._in_references([page] * 6)         # took minutes with a careless pattern
    fulltext.tidy([page] * 6)


# --- The sentence ----------------------------------------------------------------------

def sentence(text, *terms, lead=40):
    return fulltext.passage(text, fulltext._words(terms, True), lead=lead)


def test_the_sentence_with_most_of_the_words():
    text = "Demand is large. As J. Tirole et al. (2003) show, demand on two sides sets the price. The price is low."
    assert "".join(sentence(text, "demand", "price")) == "As J. Tirole et al. (2003) show, demand on two sides sets the price."


def test_a_long_sentence_is_cut_near_the_match():
    text = "word " * 100 + "gelato " + "word " * 100 + "end."
    parts = sentence(text, "gelato")
    assert parts[0].startswith("… word") and len(parts[0]) <= 45
    assert parts[1] == "gelato" and parts[-1].endswith("…")
    assert len("".join(parts)) < fulltext.LONGEST + 20


def test_accents_and_short_words():
    assert sentence("Later work by Bühlmann agrees with this.", "buhlmann")[1] == "Bühlmann"
    assert fulltext._words(["tax"], True)[0].quoted == '"tax"'          # not "taxi"
    assert sentence("Here the taxi and the tax differ a lot.", "tax") == ["Here the taxi and the ", "tax", " differ a lot."]
    assert sentence("A regression discontinuity design is used here.", "RDD")[1] == "regression discontinuity"


def test_quotes():
    assert query.phrases(["a", '"b', 'c"', "d"]) == (["a", "b c", "d"], True)
    assert query.phrases(['"b', "c"]) == (["b c"], True)                 # still being typed
    assert query.phrases(["a", "b"]) == (["a", "b"], False)


# --- Where it shows --------------------------------------------------------------------

def test_the_page_gets_the_sentence_and_all_passages(lib):
    client = TestClient(create_app(watch=False))
    assert client.get("/api/search?q=gelato").json()["items"] == []     # pickers and such: titles only
    answer = client.get("/api/search?q=gelato&inside=1").json()
    assert sorted(i["title"] for i in answer["items"]) == ["A Secret Submission", "Split Apart"]
    assert answer["inside"] == 2
    item = next(i for i in answer["items"] if i["title"] == "Split Apart")
    assert item["passage"]["page"] == 3
    found = client.get(f"/api/passages?id={item['id']}&q=gelato").json()
    assert found["pages"] == 1 and found["passages"][0]["page"] == 3
    assert client.get(f"/api/passages?id={item['id']}&q=nothing").json() == {"pages": 0, "passages": []}
    assert client.get("/api/passages?id=no-such&q=gelato").json() == {"pages": 0, "passages": []}


def test_a_pdf_not_identified_is_found_by_its_text(lib):
    answer = TestClient(create_app(watch=False)).get("/api/search?q=zanzibar&inside=1").json()
    assert answer["items"] == []
    [item] = answer["unidentified"]["items"]
    assert item["passage"]["page"] == 2


def test_an_appendix_speaks_for_its_paper(lib):
    path = lib.root / "papers-dump/extra.pdf"
    path.write_bytes(paper("Online Appendix", "The walrus survey is here. " + FILL))
    scan.scan(lib.cfg, lib.conn)
    extra = lib.conn.execute("SELECT hash FROM paths WHERE path='papers-dump/extra.pdf'").fetchone()[0]
    [work_id] = [r[0] for r in lib.conn.execute("SELECT work_id FROM files WHERE hash=?", (lib.hashes[CARS],))]
    lib.conn.execute("UPDATE files SET work_id=?, appendix='Online appendix' WHERE hash=?", (work_id, extra))
    fulltext.refresh(lib.cfg, lib.conn)
    [found] = inside(lib, "walrus")
    assert found["title"] == "Automobile Prices"
    assert (found["passage"]["appendix"], found["passage"]["path"]) == ("Online appendix", "papers-dump/extra.pdf")


def test_nothing_of_the_text_goes_to_the_ai(lib, monkeypatch):
    sent = []
    monkeypatch.setattr(ask.llm, "complete", lambda api, choice, **said: (sent.append(json.dumps(said, default=str)), (None, {}, "stop"))[1])
    monkeypatch.setattr(ask.llm, "cost", lambda usage: 0.0)
    ask.search(lib.cfg, lib.conn, ["automobile", "gelato"], {}, mode="force", inside=True, api=object())
    assert sent and "outside option" not in sent[0] and "Secret" not in sent[0]


def test_refs_find_and_scan(lib, capsys):
    lib.conn.commit()
    assert cli.main(["find", "gelato", "status:extracted"]) == 0
    assert "inside, p. 3: “The outside option is gelato, which we do not observe.”" in capsys.readouterr().out
    assert cli.main(["find", "gelato", "status:extracted", "--json"]) == 0
    [item] = json.loads(capsys.readouterr().out)
    assert item["passage"]["absolute_path"].endswith(CREAM)


def test_a_pdf_that_needs_a_password_is_not_read_again(lib, monkeypatch):
    def refuse(path):
        raise pdf.PdfError("it needs a password")
    monkeypatch.setattr(fulltext, "read", refuse)
    (lib.root / "papers-dump/locked.pdf").write_bytes(paper("Locked", FILL))
    scan.scan(lib.cfg, lib.conn)
    assert fulltext.refresh(lib.cfg, lib.conn) == 1
    assert lib.conn.execute("SELECT COUNT(*) FROM texts_done WHERE why='it needs a password'").fetchone()[0] == 1
