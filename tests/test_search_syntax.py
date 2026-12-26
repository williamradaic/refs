"""Filters, ranges, what a minus leaves out, and the hint after a slip of the keyboard."""

import json

import pytest

from refs import cli, index, query, suggest
from test_search import lib, titles  # noqa: F401  (lib is a fixture)

BLP, ICE, SALIENCE = "Automobile Prices in Market Equilibrium", "Split Apart: Differentiation and Coordination", "Salience and Taxation"


def find(lib, text):  # noqa: F811
    terms, filters = query.split(text.split())
    return set(titles(index.search(lib.conn, terms, filters, limit=None)))


@pytest.mark.parametrize("text, wanted", [
    ("2019", (2019, 2019)), ("2010-2015", (2010, 2015)), ("2015-2010", (2010, 2015)),
    ("2010–2015", (2010, 2015)), ("2010..2015", (2010, 2015)), ("2010-15", (2010, 2015)), ("1998-02", (1998, 2002)),
    ("2010-", (2010, 9999)), ("-2015", (0, 2015)), (">2015", (2016, 9999)), (">=2015", (2015, 9999)),
    ("<2015", (0, 2014)), ("<=2015", (0, 2015)), ("20", None), ("2010-201", None), (">20", None), ("-", None),
])
def test_years(text, wanted):
    assert query.years(text) == wanted


def test_a_year_that_is_no_year_says_how(lib):  # noqa: F811
    with pytest.raises(ValueError, match="year:2010-2015"):
        find(lib, "year:recent")


@pytest.mark.parametrize("text, terms, filters", [
    ('demand -survey', ["demand"], {"-": (("", "survey"),)}),
    ('−survey', [], {"-": (("", "survey"),)}),
    ('-"field experiment" demand', ["demand"], {"-": (("", "field experiment"),)}),
    ('-"field expe', [], {"-": (("", "field expe"),)}),
    ('-"survey" demand', ["demand"], {"-": (("", "survey"),)}),
    ('-author:Smith -#Bets', [], {"-": (("author", "Smith"), ("collection", "bets"))}),
    ('demand - -author: -# -"', ["demand"], {}),
    ('"price - cost" #a', ['"price', "-", 'cost"'], {"collection": "a"}),
    ('"see year:2019" year:2020', ['"see', 'year:2019"'], {"year": "2020"}),
    ('long-run', ["long-run"], {}),
])
def test_split(text, terms, filters):
    assert query.split(text.split()) == (terms, filters)


@pytest.mark.parametrize("text, found", [
    ("year:1995-2009", {BLP, SALIENCE}), ("year:>2009", {ICE, "A Secret Submission About Gelato"}),
    ("year:199", set()), ("paper -author:berry -year:2015-", {SALIENCE}),
    ("automobile", {BLP}), ("automobile -coefficient", set()), ("automobile -coeff", {BLP}),
    ('-"random coefficients" year:-2010', {SALIENCE}), ("-tag:industrial-organization", {SALIENCE}),
    ("tag:industrial-organization year:1995", {BLP}),
])
def test_finding(lib, text, found):  # noqa: F811
    assert find(lib, text) == found


def test_a_dash_in_a_tag_is_found(lib):  # noqa: F811
    lib.conn.execute("""UPDATE files SET tags = '["machine-learning"]' WHERE g_title = ?""", (BLP,))
    assert find(lib, "tag:machine-learning") == {BLP}


def better(lib, text, results=()):  # noqa: F811
    return suggest.better(lib.conn, text.split(), list(results))


@pytest.mark.parametrize("text, meant", [
    ("autombile", "automobile"), ("salience taxatoin", "salience taxation"), ("author:Bery", "author:berry"),
    ("tag:industrial-organisation", "tag:industrial-organization"), ("author:bery automobile", "author:berry automobile"),
])
def test_a_slip_is_put_right(lib, text, meant):  # noqa: F811
    assert better(lib, text)["query"] == meant


@pytest.mark.parametrize("text", [
    "automobile",                  # it is there
    "autom",                       # still being typed
    "zzzzzz", "tax",               # nothing near; too short to say
    '"autombile prices"',          # between quotes: exactly that
    "autombile year:2020",         # what was meant is not there either
])
def test_no_hint(lib, text):  # noqa: F811
    assert better(lib, text) is None


def test_no_hint_when_something_was_found(lib):  # noqa: F811
    assert better(lib, "autombile", [{"match": "text"}]) is None
    assert better(lib, "autombile", [{"match": "meaning"}])["words"] == ["automobile"]


def test_a_swap_is_one_slip():
    assert suggest.distance("taxatoin", "taxation", 2) == 1
    assert suggest.distance("demand", "supply", 2) == 3


def test_the_terminal_takes_a_minus(lib, capsys):  # noqa: F811
    assert cli.main(["find", "paper", "-author:berry", "-gelato", "--json"]) == 0
    assert {i["title"] for i in json.loads(capsys.readouterr().out)} == {ICE, SALIENCE}
    assert cli.main(["find", "author:bery"]) == 1
    assert "refs find author:berry" in capsys.readouterr().out
