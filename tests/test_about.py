"""The About window: papers counted once, and the PDFs in each folder."""

from fastapi.testclient import TestClient

from refs import __version__, about, index, records, scan as scanner, works
from refs.web.app import create_app

from test_appendices import TITLE, cfg, hash_of, paper_and_appendix, pdf, scan, write_read  # noqa: F401


def library(cfg):
    """Three papers with a PDF each: a, b and c."""
    for name in "abc":
        pdf(cfg.dropbox_root / f"papers-dump/{name}.pdf", f"the text of paper {name}")
    conn = scan(cfg)
    ids = {}
    for number, name in enumerate("abc"):
        write_read(cfg, hash_of(conn, f"papers-dump/{name}.pdf"), f"{TITLE} part {name * 9}",
                   doi=f"10.1000/{name}", family=("Berry", "Pakes", "Levinsohn")[number], year=1990 + number)
    scanner.scan(cfg, conn)
    for name in "abc":
        ids[name] = conn.execute("SELECT work_id FROM files WHERE hash=?",
                                 (hash_of(conn, f"papers-dump/{name}.pdf"),)).fetchone()[0]
    assert len(set(ids.values())) == 3
    return conn, ids


def mark(cfg, work_id, **user):
    path = works.works_dir(cfg) / f"{work_id}.json"
    work = works.load_all_readonly(cfg)[work_id]
    work.setdefault("user", {}).update(user)
    records.write_json(path, work)


def counts(found):
    return {row["status"]: row["count"] for row in found["reading"]}


def test_every_paper_is_counted_once(cfg):
    conn, ids = library(cfg)
    mark(cfg, ids["a"], queued=True)                    # unread and queued: only "queued"
    mark(cfg, ids["b"], read_status="read")
    found = about.numbers(cfg, conn)
    assert counts(found) == {"unread": 1, "queued": 1, "reading": 0, "skimmed": 0, "read": 1}
    assert found["papers"] == found["with_pdf"] == sum(counts(found).values()) == 3
    assert [row["status"] for row in found["reading"]] == list(about.ORDER)


def test_a_paper_whose_pdf_is_gone_is_still_a_paper(cfg):
    conn, _ = library(cfg)
    (cfg.dropbox_root / "papers-dump/a.pdf").unlink()
    scanner.scan(cfg, conn)
    found = about.numbers(cfg, conn)
    assert (found["papers"], found["with_pdf"]) == (3, 2)


def test_an_appendix_is_not_a_second_paper(cfg, paper_and_appendix):  # noqa: F811
    conn, _, _ = paper_and_appendix
    found = about.numbers(cfg, conn)
    assert (found["papers"], found["with_pdf"]) == (1, 1)


def test_an_empty_library(cfg):
    found = about.numbers(cfg, index.connect(cfg))
    assert (found["papers"], found["with_pdf"], set(counts(found).values())) == (0, 0, {0})


def test_the_page_can_ask(cfg):
    library(cfg)[0].close()
    found = TestClient(create_app()).get("/api/about").json()
    assert (found["version"], found["papers"]) == (__version__, 3)


def test_folders_say_how_many_pdfs_they_hold(cfg):
    pdf(cfg.dropbox_root / "phd/research/readings/one.pdf", "one")
    pdf(cfg.dropbox_root / "phd/research/readings/iv/two.pdf", "two")
    scan(cfg).close()
    found = TestClient(create_app()).get("/api/folders").json()
    assert set(found["pdfs"]) == set(found["folders"])
    assert found["pdfs"]["phd/research/readings"] == 2     # what is in its folders too
    assert found["pdfs"]["phd/research/readings/iv"] == 1
