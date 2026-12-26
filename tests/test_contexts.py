"""Which project a file's folders put it in."""

from refs import config
from refs.contexts import Layout, layout_for

LAYOUT = Layout("inbox", ["Papers", "Research", "Research/Joint work", "~/thesis"], {"Shared with Jane/lit": "bets"})
derive = LAYOUT.derive


def test_each_folder_in_a_watched_one_is_a_project():
    ctx = derive("Papers/IO/readings/03-demand-estimation-ii/berry-levinsohn-pakes-1995.pdf")
    assert (ctx.key, ctx.area, ctx.slug) == ("Papers/IO", "Papers", "IO")
    assert (ctx.below, ctx.in_readings) == ("readings/03-demand-estimation-ii", True)
    assert not derive("Papers/IO/readings/x.pdf").in_readings
    assert not derive("Papers/IO/slides/week-4/x.pdf").in_readings


def test_loose_files_belong_to_the_watched_folder():
    assert (derive("Papers/loose.pdf").key, derive("Papers/loose.pdf").slug) == ("Papers", None)


def test_the_inner_of_two_watched_folders_counts():
    assert derive("Research/Joint work/taxes/x.pdf").key == "Joint work/taxes"
    assert derive("Research/Joint work/x.pdf").key == "Joint work"
    assert derive("Research/Jointly/x.pdf").key == "Research/Jointly"


def test_library_shared_and_unwatched_folders():
    assert (derive("inbox/w32515.pdf").key, derive("inbox/w32515.pdf").slug) == ("library", None)
    assert (derive("inbox/tax/x.pdf").key, derive("inbox/tax/x.pdf").slug) == ("library/tax", "tax")
    assert derive("~/thesis/auctions/x.pdf").key == "thesis/auctions"        # a folder beside the others
    ctx = derive("Shared with Jane/lit/tax/x.pdf")
    assert (ctx.key, ctx.area, ctx.slug, ctx.below) == ("shared/bets", "shared", "bets", "tax")
    assert derive("Elsewhere/a/x.pdf").key == "Elsewhere"


def test_the_layout_follows_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("REFS_BASE_FOLDER", str(tmp_path))
    cfg = config.from_toml_text('library = "inbox"\nother_folders = ["Papers"]\n')
    assert layout_for(cfg).derive("Papers/IO/x.pdf").key == "Papers/IO"
