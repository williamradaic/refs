"""What the page's files (web/static) must keep to, checked without a browser:
there is no build step to notice a wrong import."""

import re
from pathlib import Path

from refs.web import app

STATIC = Path(app.__file__).parent / "static"
MODULES = {p.name: p.read_text(encoding="utf-8") for p in (STATIC / "js").glob("*.js")}
PAGES = {p.name: p.read_text(encoding="utf-8") for p in STATIC.glob("*.html")}


def code(text):
    """Without comments."""
    lines = (line for line in text.splitlines() if not re.match(r"\s*(//|/?\*)", line))
    return "\n".join(re.sub(r"\s//\s.*$", "", line) for line in lines)


def exported(name):
    text = MODULES[name]
    names = set(re.findall(r"^export (?:async )?(?:function\*?|const|let|class) ([\w$]+)", text, re.M))
    for block in re.findall(r"^export \{([^}]*)\}", text, re.M):
        names |= {part.split(" as ")[-1].strip() for part in block.split(",") if part.strip()}
    return names


def test_every_import_names_something_that_is_exported():
    everything = {**MODULES, "app.js": (STATIC / "app.js").read_text(encoding="utf-8"), **PAGES}
    missing = [f"{file}: {name.strip()} from {source}"
               for file, text in everything.items()
               for names, source in re.findall(r'^\s*(?:import|export) \{([^}]*)\} from "[^"]*?([\w-]+\.js)"', text, re.M)
               for name in names.split(",") if name.strip() and name.split(" as ")[0].strip() not in exported(source)]
    assert missing == []


def test_the_page_asks_in_its_own_windows():
    for name, text in {**MODULES, **PAGES}.items():
        assert not re.search(r"(?<![\w.])(confirm|prompt|alert)\(", code(text)), f"{name}: use js/ask.js"


def test_the_helper_is_named_in_one_place():
    name = re.search(r'HELPER = \{\s*name: "(\w+)"', MODULES["brand.js"])[1]
    assert [file for file, text in {**MODULES, **PAGES}.items() if re.search(rf"\b{name}\b", code(text))] == ["brand.js"]


# Windows and messages that say the app's name take it from brand.js. The command
# typed in Terminal ("refs service restart") is not the app's name.
NAMED = ["about", "access", "activity", "adding", "ask", "empty", "forms", "importer", "messages", "onboarding", "pickers", "questions"]


def test_the_app_is_named_in_one_place():
    for name in NAMED:
        text = re.sub(r"refs (service|process|init)\b", "", code(MODULES[f"{name}.js"]))
        assert not re.search(r"(?<![\w/#.-])refs(?![\w-])", text), f"{name}.js: use APP from brand.js"
