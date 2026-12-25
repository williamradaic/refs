"""Importing a folder, once: what is found in it, what is left out, and that
the folder itself never changes. `refs add` is a stand-in: nothing is read."""

import os

import pytest
from fastapi.testclient import TestClient
from test_downloads import PAPER, RECEIPT, H, make_pdf
from test_downloads import home  # noqa: F401  (the fixture)

from refs import config, downloads, folderimport, index
from refs.web.app import create_app


@pytest.fixture
def old(home, tmp_path):  # noqa: F811
    """A folder outside the library, with papers at several depths."""
    top = tmp_path / "Old laptop"
    (top / "2019/readings").mkdir(parents=True)
    make_pdf(top / "2019/readings/nevo.pdf", [PAPER[0] + " Another one.", *PAPER[1:]])
    make_pdf(top / "2019/receipt.pdf", RECEIPT)
    make_pdf(top / "blp.pdf", PAPER)                               # the library has this one
    make_pdf(top / "2019/blp again.pdf", PAPER)                    # and here it is again
    return top


def listing(folder, **options):
    cfg = config.load()
    return folderimport.listing(cfg, index.connect(cfg), str(folder), **options)


def test_papers_are_found_at_every_depth(old):
    found = listing(old)
    items = {i["name"]: i for i in found["items"]}
    assert set(items) == {"nevo.pdf", "receipt.pdf", "blp.pdf"} and found["unseen"] == 0
    assert items["nevo.pdf"]["kind"] == "paper" and items["nevo.pdf"]["folder"] == "2019/readings"
    assert items["receipt.pdf"]["kind"] == "other"
    assert items["blp.pdf"]["in_refs"].endswith("blp.pdf") and items["nevo.pdf"]["in_refs"] is None


def test_a_large_folder_comes_in_parts(old):
    downloads._seen.clear()
    assert listing(old, seconds=-1)["unseen"] == 4                 # no time to read any
    assert listing(old)["unseen"] == 0
    assert listing(old, seconds=-1)["unseen"] == 0                 # what was read once is remembered


def test_private_folders_and_links_are_left_out(old, tmp_path, monkeypatch):
    monkeypatch.setitem(config.DEFAULTS, "roots", ["papers-dump"])
    root = config.load().dropbox_root
    for rel in ("phd/referee/report.pdf", "phd/admission/visit.pdf", "phd/ok/x.pdf", "phd/ok/admin/y.pdf", "papers-dump/z.pdf"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        make_pdf(root / rel, [PAPER[0] + rel, *PAPER[1:]])
    os.symlink(old, root / "phd/link")
    names = {i["name"] for i in listing(root)["items"]}
    assert "x.pdf" in names and not names & {"report.pdf", "visit.pdf", "y.pdf", "z.pdf", "nevo.pdf"}
    with pytest.raises(folderimport.Refused, match="private"):
        listing(root / "phd/referee")
    with pytest.raises(folderimport.Refused, match="library folder"):
        listing(root / "papers-dump")
    for wrong in ("", "Old laptop", str(tmp_path / "nowhere")):
        with pytest.raises(folderimport.Refused):
            listing(wrong)


def test_taking_copies_and_leaves_the_folder_alone(old, tmp_path):
    cfg = config.load()
    make_pdf(tmp_path / "secret.pdf", PAPER)
    before = {p: p.read_bytes() for p in old.rglob("*.pdf")}
    result = folderimport.take(cfg, index.connect(cfg), str(old), [
        str(old / "2019/readings/nevo.pdf"), str(old / "blp.pdf"), str(tmp_path / "secret.pdf"),
        str(old / "../secret.pdf")])
    assert result["taken"] == ["papers-dump/nevo.pdf"]
    assert [path for path, _ in result["known"]] == [str(old / "blp.pdf")]
    assert len(result["refused"]) == 2                             # only what is in the folder
    assert cfg.absolute("papers-dump/nevo.pdf").read_bytes() == before[old / "2019/readings/nevo.pdf"]
    assert {p: p.read_bytes() for p in old.rglob("*.pdf")} == before


def test_the_page_imports_a_folder(old):
    client = TestClient(create_app(watch=False))
    assert client.post("/api/folder-import", json={"folder": str(old)}).status_code == 403
    found = client.post("/api/folder-import", json={"folder": str(old)}, headers=H).json()
    assert found["name"] == "Old laptop" and len(found["items"]) == 3
    answer = client.post("/api/folder-import/take", headers=H, json={
        "folder": str(old), "paths": [str(old / "2019/readings/nevo.pdf")], "collections": ["thesis"]}).json()
    assert answer["taken"] == ["papers-dump/nevo.pdf"] and answer["job"]
    bad = client.post("/api/folder-import", json={"folder": "/no/such"}, headers=H)
    assert bad.status_code == 409 and "no folder" in bad.json()["detail"]
