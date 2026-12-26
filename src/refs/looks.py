"""How a project looks: an icon and a color.

A color is one of 14 hues, each in a light, a regular and a dark shade, saved
as its name ("teal", "teal-light", "teal-dark"). The page draws it in one tone
for light windows and one for dark ones (web/static/css/projects.css); it does
not change with the theme. An icon is the name of a drawing in
web/static/js/project-icons.js.

What you chose is saved with the collection (collections.json). One without a
choice still has a look: it gets the next hue no other project has, in the
order they were made, and an icon that fits its name ("housing" a house), else
the next unused one. A part has the icon and the color of the project it is
in, each until you choose one for the part. (What was a
course until December 2026 keeps its gray graduation cap until you give it
another look.)
"""

from __future__ import annotations

import re

HUES = ("red", "orange", "amber", "lime", "green", "teal", "cyan", "blue",
        "indigo", "violet", "purple", "magenta", "pink", "graphite")
SHADES = ("light", "", "dark")
COLORS = tuple(f"{hue}-{shade}" if shade else hue for hue in HUES for shade in SHADES)
# What a former course has until you give it a color: the page's quiet text color.
GRAY = "gray"

ICONS = ("house", "credit-card", "scales", "coins", "chart-bar", "bank", "briefcase", "graduation-cap",
         "book-open", "flask", "atom", "brain", "globe-hemisphere-west", "key", "flag", "lightning",
         "star", "heart", "leaf", "coffee", "cat", "ghost", "rocket", "game-controller")
COURSE_ICON = "graduation-cap"

# The order projects without a color take one in: neighbours in a list should
# be easy to tell apart. Graphite is left out: it reads as "no color".
DEALT_HUES = ("red", "amber", "cyan", "purple", "green", "blue", "pink", "orange",
              "teal", "indigo", "magenta", "lime", "violet")
# The same for icons, for names that suggest none. The cap is left out: it marks
# former courses.
DEALT_ICONS = ("star", "flag", "book-open", "key", "chart-bar", "globe-hemisphere-west", "leaf", "lightning",
               "atom", "briefcase", "coins", "scales", "brain", "flask", "rocket", "heart",
               "coffee", "house", "bank", "credit-card", "cat", "ghost", "game-controller")
# Beginnings of words in a name -> the icon they suggest. The first match in
# the name counts.
SUGGESTS = {
    "house": ("hous", "home", "mortgage", "rent", "urban", "suburb", "real-estate", "zoning"),
    "credit-card": ("credit", "card", "debt", "default", "consum", "payment", "fee", "loan", "borrow"),
    "scales": ("law", "legal", "court", "justice", "judge", "crim", "inequal", "two-sided", "platform", "fair"),
    "coins": ("money", "monet", "tax", "wage", "income", "price", "pricing", "inflation", "public-fin", "wealth"),
    "chart-bar": ("data", "statis", "stats", "growth", "macro", "metric", "econometric", "forecast", "market", "demand"),
    "bank": ("bank", "financ", "fed", "central", "asset", "invest"),
    "briefcase": ("job", "career", "jmp", "work", "labor", "labour", "firm", "business", "manag", "employ"),
    "graduation-cap": ("school", "educ", "teach", "student", "college"),
    "book-open": ("lit", "book", "read", "history", "survey", "review", "thesis", "dissert"),
    "flask": ("experiment", "lab", "chem", "rct", "trial"),
    "atom": ("physic", "quantum", "theory", "network"),
    "brain": ("brain", "behav", "psych", "neuro", "cogni", "learn", "ml", "ai", "belief"),
    "globe-hemisphere-west": ("global", "world", "trade", "international", "develop", "migra", "immig", "geogr"),
    "key": ("secur", "privacy", "crypto", "key"),
    "flag": ("politic", "elect", "vote", "voting", "war", "state", "nation", "brazil"),
    "lightning": ("energy", "electric", "power", "shock"),
    "heart": ("health", "care", "medic", "hospital", "marriage", "family"),
    "leaf": ("climate", "environ", "green", "agri", "farm", "land", "carbon"),
    "coffee": ("coffee", "food"),
    "cat": ("cat", "animal"),
    "rocket": ("innov", "startup", "space", "entrepren", "patent", "rd"),
    "game-controller": ("game", "bet", "auction", "play", "gambl"),
}
# So short that they only count as the whole word ("ai", not "aid").
_WHOLE = {"ml", "ai", "rd", "key", "war", "cat", "fee", "bet", "lit", "lab", "fed", "card", "care", "law"}


class Invalid(ValueError):
    """Not an icon or color refs has; the message says so."""


def check(icon: str | None, color: str | None) -> None:
    if icon and icon not in ICONS:
        raise Invalid(f"there is no icon {icon!r}; it is one of {', '.join(ICONS)}")
    if color and color not in COLORS:
        raise Invalid(f"there is no color {color!r}; it is one of {', '.join(HUES)}, "
                      "alone or with -light or -dark")


def suggested_icon(name: str) -> str | None:
    """The icon a project's name suggests: "housing-supply" -> "house"."""
    words = [w for w in re.split(r"[^a-z0-9]+", name.lower()) if w]
    for at, word in enumerate(words):
        rest = "-".join(words[at:])                    # for the two-word beginnings
        for icon, starts in SUGGESTS.items():
            for start in starts:
                if word in (start, start + "s") if start in _WHOLE else rest.startswith(start):
                    return icon
    return None


def deal(collections: list[dict]) -> dict[str, tuple[str, str]]:
    """The (icon, color) of every collection, by name. Each needs `name`,
    `created_at`, and `icon` and `color` if they were chosen.

    Chosen looks are taken first. The projects left are dealt theirs in the
    order they were made, so a new one never changes an older one's.
    """
    looks: dict[str, tuple[str, str]] = {}
    projects = [c for c in collections if "/" not in c["name"]]
    hues = {hue: 0 for hue in DEALT_HUES}              # how many projects have each
    icons = {icon: 0 for icon in DEALT_ICONS}
    for c in projects:
        if (hue := (c.get("color") or "").split("-")[0]) in hues:
            hues[hue] += 1
        if c.get("icon") in icons:
            icons[c["icon"]] += 1

    def made(c: dict) -> tuple[float, str]:
        at = c.get("created_at")
        return (float("inf") if at is None else at, c["name"])

    def next_of(counts: dict[str, int]) -> str:        # the first of the least used
        return min(counts, key=counts.__getitem__)

    for c in sorted(projects, key=made):
        color, icon = c.get("color"), c.get("icon")
        if not color:
            color = next_of(hues)
            hues[color] += 1
        if not icon:
            icon = suggested_icon(c["name"]) or next_of(icons)
            if icon in icons:
                icons[icon] += 1
        looks[c["name"]] = (icon, color)
    # Parts, the outer ones first: what was not chosen comes from what they are in.
    for c in sorted((c for c in collections if "/" in c["name"]), key=lambda c: c["name"].count("/")):
        icon, color = looks.get(c["name"].rsplit("/", 1)[0], (DEALT_ICONS[0], GRAY))
        looks[c["name"]] = (c.get("icon") or icon, c.get("color") or color)
    return looks
