"""Icons and colors of projects: the defaults, the choices, and
that nothing but you changes a project's color."""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_collection import BETS, SALIENCE, lib  # noqa: F401  (the fixture)

from refs import cli, collection, looks
from refs.web.app import create_app

STATIC = Path(looks.__file__).parent / "web/static"
H = {"X-Refs": "1"}


def row(name, at=0, **chosen):
    return {"name": name, "created_at": at, **chosen}


def shown(lib):  # noqa: F811
    return {r["name"]: (r["icon"], r["color"]) for r in collection.listing(lib.cfg, lib.conn)}


# --- The defaults ---------------------------------------------------------------------------

def test_projects_are_dealt_different_hues_in_the_order_they_were_made():
    names = [f"p{n}" for n in range(len(looks.DEALT_HUES))]
    dealt = looks.deal([row(n, at=i) for i, n in enumerate(names)])
    assert [dealt[n][1] for n in names] == list(looks.DEALT_HUES)
    assert len({dealt[n][0] for n in names}) == len(names)             # and different icons
    # A newer project takes what is left; the older ones stay as they are.
    more = looks.deal([row("new", at=99), *(row(n, at=i) for i, n in enumerate(names))])
    assert {n: more[n] for n in names} == dealt


def test_a_part_looks_like_its_project():
    dealt = looks.deal([row("219a", icon="graduation-cap", color="gray"), row("219a/tax"),
                        row("bets", color="pink-dark", icon="cat"), row("bets/lit")])
    assert dealt["219a"] == dealt["219a/tax"] == ("graduation-cap", "gray")
    assert dealt["bets"] == dealt["bets/lit"] == ("cat", "pink-dark")


def test_a_part_can_have_its_own_icon_or_color():
    dealt = looks.deal([row("cw/220a/iv"), row("cw/220a", color="teal"), row("cw/230a", icon="cat", color="red"),
                        row("cw", color="gray", icon="key")])
    assert dealt["cw/220a"] == dealt["cw/220a/iv"] == ("key", "teal")    # the rest from what it is in
    assert dealt["cw/230a"] == ("cat", "red")


def test_a_chosen_hue_is_not_dealt_again():
    dealt = looks.deal([row("a", at=1), row("b", at=2, color="red-light")])
    assert dealt["a"][1] == "amber"


@pytest.mark.parametrize("name, icon", [
    ("housing-supply", "house"), ("household-debt", "house"), ("defaults", "credit-card"),
    ("two-sided", "scales"), ("bets", "game-controller"), ("labor-lit", "briefcase"), ("ai", "brain"),
    ("aid", None), ("xyz", None)])
def test_icons_that_fit_the_name(name, icon):
    assert looks.suggested_icon(name) == icon


def test_every_dealt_and_suggested_look_exists():
    assert len(looks.COLORS) == 42 and set(looks.DEALT_HUES) < set(looks.COLORS)
    assert set(looks.DEALT_ICONS) | {looks.COURSE_ICON} == set(looks.ICONS)
    assert set(looks.SUGGESTS) <= set(looks.ICONS)


# --- Choosing, and what may not change --------------------------------------------------------

def test_choosing_a_look_and_going_back_to_the_default(lib):  # noqa: F811
    icon, color = shown(lib)["220a"]
    assert collection.set_look(lib.cfg, "220a", lib.conn, color="teal") == (icon, "teal")
    assert "220a" in collection.load(lib.cfg)                  # registered
    assert collection.set_look(lib.cfg, "220a", lib.conn, icon="cat") == ("cat", "teal")
    collection.set_look(lib.cfg, "220a", lib.conn, icon="", color="")
    assert shown(lib)["220a"] == (icon, color)
    for wrong in ({"icon": "unicorn"}, {"color": "beige"}):
        with pytest.raises(collection.Invalid):
            collection.set_look(lib.cfg, "220a", lib.conn, **wrong)
    collection.change(lib.cfg, [lib.work[SALIENCE]], "bets/lit")
    of_bets = shown(lib)["bets"]
    assert collection.set_look(lib.cfg, "bets/lit", lib.conn, color="teal") == (of_bets[0], "teal")
    assert shown(lib)["bets"] == of_bets
    collection.set_look(lib.cfg, "bets", lib.conn, icon="cat", color="pink")
    assert shown(lib)["bets/lit"] == ("cat", "teal")
    assert collection.set_look(lib.cfg, "bets/lit", lib.conn, icon="", color="") == ("cat", "pink")


def test_other_projects_keep_their_color_whatever_happens(lib):  # noqa: F811
    for name in ("aa", "bb", "cc"):
        collection.register(lib.cfg, name)
    before = shown(lib)
    # Taking a color another project has only by default does not move that one.
    collection.set_look(lib.cfg, "aa", lib.conn, color=before["cc"][1])
    assert shown(lib) == before | {"aa": (before["aa"][0], before["cc"][1])}
    before = shown(lib)
    collection.delete(lib.cfg, "bb", lib.conn)
    assert shown(lib) == {n: look for n, look in before.items() if n != "bb"}
    collection.rename(lib.cfg, "cc", "housing", lib.conn)      # not even to a house
    assert shown(lib)["housing"] == before["cc"]


@pytest.mark.parametrize("act", [
    lambda lib: collection.pin(lib.cfg, ["bets"], True, lib.conn),
    lambda lib: collection.set_hidden(lib.cfg, ["bets"], True, lib.conn),
    lambda lib: collection.arrange(lib.cfg, ["zz", "bets"], lib.conn)])
def test_placing_a_folder_project_leaves_the_colors(lib, act):  # noqa: F811
    collection.register(lib.cfg, "zz")
    before = shown(lib)
    act(lib)
    assert shown(lib) == before
    rows = {r["name"]: r for r in collection.listing(lib.cfg, lib.conn)}
    assert rows["bets"]["implicit"]                            # still there only by its folder


def test_the_page_can_set_a_look(lib):  # noqa: F811
    client = TestClient(create_app())
    body = {"name": "bets", "icon": "rocket", "color": "violet-light"}
    assert client.post("/api/collections/look", json=body).status_code == 403            # no X-Refs
    assert client.post("/api/collections/look", json=body, headers=H).json() == body
    rows = {c["name"]: c for c in client.get("/api/sidebar").json()["collections"]}
    assert (rows["bets"]["icon"], rows["bets"]["color"], rows["bets"]["color_chosen"]) \
        == ("rocket", "violet-light", True)
    assert rows["220a"]["icon"] != "rocket"
    for wrong in ({"name": "nope", "color": "red"}, {"name": "bets", "color": "beige"}):
        assert client.post("/api/collections/look", json=wrong, headers=H).status_code == 400
    # A new project comes with its look, and saving details later keeps it.
    new = {"name": "housing", "icon": "key", "color": "teal"}
    entry = client.post("/api/collections/new", json=new, headers=H).json()["entry"]
    assert (entry["icon"], entry["color"]) == ("key", "teal")
    client.post("/api/collections/new", json={"name": "housing", "bib_file": "~/x.bib"}, headers=H)
    entry = collection.load(lib.cfg)["housing"]
    assert (entry["icon"], entry["color"], entry["bib_file"]) == ("key", "teal", "~/x.bib")


def test_the_window_shows_the_look_a_new_project_would_get(lib):  # noqa: F811
    client = TestClient(create_app())
    ask = lambda **q: client.get("/api/collections/default-look", params=q).json()       # noqa: E731
    assert ask(name="housing") == {"icon": "house", "color": "cyan"}                     # bets has red, 220a amber
    made = client.post("/api/collections/new", json={"name": "housing"}, headers=H).json()["name"]
    assert shown(lib)[made] == ("house", "cyan")                                         # and it is what it gets
    assert client.get("/api/collections/default-look").json()["color"] not in {"red", "amber", "cyan"}
    # A part: what its project has, or would get.
    assert ask(name="housing/lit") == ask(name="housing/") | {"icon": "house", "color": "cyan"} == {"icon": "house", "color": "cyan"}
    assert ask(name="energy/lit") == ask(name="energy")


def test_choosing_a_bib_file_on_the_page(lib, monkeypatch, tmp_path):  # noqa: F811
    from refs import settings

    client = TestClient(create_app())
    body = {"kind": "bib", "prompt": "The .bib file"}
    monkeypatch.setattr(settings, "choose_bib", lambda prompt, start: tmp_path / "home/thesis/refs.bib")
    assert client.post("/api/settings/folder", json=body, headers=H).json() == {"path": "~/thesis/refs.bib"}
    monkeypatch.setattr(settings, "choose_bib", lambda prompt, start: None)              # cancelled
    assert client.post("/api/settings/folder", json=body, headers=H).json() == {"path": None}


def test_the_command_line_sets_a_look(lib, capsys):  # noqa: F811
    assert cli.main(["project", "new", "bets", "--icon", "coins", "--color", "teal-dark"]) == 0
    entry = collection.load(lib.cfg)["bets"]
    assert (entry["icon"], entry["color"]) == ("coins", "teal-dark")
    assert cli.main(["project", "new", "bets", "--color", "beige"]) == 2
    assert "no color 'beige'" in capsys.readouterr().err


# --- The page has every icon and color --------------------------------------------------------

def test_the_page_draws_every_icon():
    script = (STATIC / "js/project-icons.js").read_text()
    assert tuple(re.findall(r'^  "([a-z-]+)": \[', script, re.M)) == looks.ICONS


def _tones():
    """{color: (icon in light windows, title in light windows, icon in dark ones)}"""
    css = (STATIC / "css/projects.css").read_text()
    return {name: (light, title or light, dark) for name, light, title, dark in re.findall(
        r"\.pc-([a-z-]+) *\{ *--pl: (#\w{6});(?: --pt: (#\w{6});)? --pd: (#\w{6}); *\}", css)}


def test_the_page_has_every_color():
    assert tuple(_tones()) == looks.COLORS


def _contrast(a, b):
    def light(hx):
        parts = [int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in parts]
        return .2126 * r + .7152 * g + .0722 * b
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + .05) / (lo + .05)


@pytest.mark.parametrize("panel, dark", [
    ("#fdfbf6", False), ("#fbfeff", False), ("#ffffff", False),        # Paper, Bondi, Harbor
    ("#1a1713", True), ("#14191b", True), ("#151b23", True)])
def test_colors_can_be_seen_in_every_theme(panel, dark):
    """On the list: icons at least 3:1, a project's title at least 4.5:1."""
    for name, (icon, title, night) in _tones().items():
        assert _contrast(night if dark else icon, panel) >= 3, name
        assert _contrast(night if dark else title, panel) >= 4.5, name


# --- Several changes at once ------------------------------------------------------------------

def test_changes_made_at_the_same_moment_are_all_kept(lib):  # noqa: F811
    names = [f"c{n}" for n in range(12)]
    for name in names:
        collection.register(lib.cfg, name)
    # Each reads the registry, changes one entry and writes it whole, so without
    # taking turns one would undo another. The page sends such changes in a row.
    jobs = [lambda n=n: collection.set_hidden(lib.cfg, [n]) for n in names]
    jobs += [lambda n=n: collection.pin(lib.cfg, [n]) for n in names]
    with ThreadPoolExecutor(8) as pool:
        for done in [pool.submit(job) for job in jobs]:
            done.result()
    entries = collection.load(lib.cfg)
    assert all(entries[n].get("hidden") and entries[n].get("pinned") for n in names)
