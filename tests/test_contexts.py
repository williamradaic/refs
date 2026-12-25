"""Which project a file's folders put it in."""

from refs import config
from refs.contexts import Layout, layout_for, pretty_topic

LAYOUT = Layout(["Papers", "Research", "Research/Joint work", "inbox"], "inbox", {"Shared with Jane/lit": "bets"})
derive = LAYOUT.derive


def test_each_folder_in_a_watched_one_is_a_project():
    ctx = derive("Papers/IO/readings/03-demand-estimation-ii/berry-levinsohn-pakes-1995.pdf")
    assert (ctx.key, ctx.area, ctx.slug, ctx.section) == ("Papers/IO", "Papers", "IO", "readings")
    assert (ctx.topic, ctx.topic_order) == ("Demand estimation II", 3)
    ctx = derive("Research/bets/readings/lit/some-paper.pdf")
    assert (ctx.key, ctx.topic, ctx.topic_order) == ("Research/bets", "Lit", None)
    # Folders outside a "readings" one are sections, not topics.
    ctx = derive("Papers/IO/slides/week-4/x.pdf")
    assert (ctx.section, ctx.topic) == ("slides", None)


def test_loose_files_belong_to_the_watched_folder():
    assert (derive("Papers/loose.pdf").key, derive("Papers/loose.pdf").slug) == ("Papers", None)


def test_the_inner_of_two_watched_folders_counts():
    assert derive("Research/Joint work/taxes/x.pdf").key == "Joint work/taxes"
    assert derive("Research/Joint work/x.pdf").key == "Joint work"
    assert derive("Research/Jointly/x.pdf").key == "Research/Jointly"


def test_library_shared_and_unwatched_folders():
    assert derive("inbox/w32515.pdf").key == "dump"
    ctx = derive("Shared with Jane/lit/tax/x.pdf")
    assert (ctx.key, ctx.area, ctx.slug, ctx.section) == ("shared/bets", "shared", "bets", "tax")
    assert derive("Elsewhere/a/x.pdf").key == "Elsewhere"


def test_the_layout_follows_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(tmp_path))
    cfg = config.from_toml_text('roots = ["Papers"]\ndump = "inbox"\n')
    assert layout_for(cfg).derive("Papers/IO/x.pdf").key == "Papers/IO"


def test_pretty_topic():
    assert pretty_topic("10-insurance-markets-and-choice-frictions") == (
        "Insurance markets and choice frictions", 10)
    assert pretty_topic("02-demand-estimation-i") == ("Demand estimation I", 2)
    assert pretty_topic("extra") == ("Extra", None)
