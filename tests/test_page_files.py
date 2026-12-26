"""What the page's files (web/static) must keep to, checked without a browser:
there is no build step to notice a wrong import."""

import re
from pathlib import Path

from refs import brand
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


def test_the_name_and_the_logo_are_imported_where_they_are_used():
    for file, text in MODULES.items():
        for name in ("APP", "HELPER", "wordmark", "appIcon"):
            if file not in ("brand.js", "logo.js") and re.search(rf"\b{name}\b", code(re.sub(r"^import .*", "", text, flags=re.M))):
                assert re.search(rf"^import \{{[^}}]*\b{name}\b", text, re.M), f"{file} uses {name}"


def test_the_page_asks_in_its_own_windows():
    for name, text in {**MODULES, **PAGES}.items():
        assert not re.search(r"(?<![\w.])(confirm|prompt|alert)\(", code(text)), f"{name}: use js/ask.js"


def test_the_helper_is_named_in_one_place():
    name = re.search(r'HELPER = \{\s*name: "(\w+)"', MODULES["brand.js"])[1]
    assert [file for file, text in {**MODULES, **PAGES}.items() if re.search(rf"\b{name}\b", code(text))] == ["brand.js"]


def test_the_app_is_named_in_one_place():
    """Sentences take the name from brand.js. `refs service restart`, typed in
    Terminal, is not the app's name; nor are ids, keys and events like refs-pref."""
    for file, text in {**MODULES, "app.js": (STATIC / "app.js").read_text(encoding="utf-8")}.items():
        text = re.sub(r"refs (service|process|init|doctor)\b", "", code(text))
        text = re.sub(r'(KEEP_SECTIONS = new Set\(\["library", |add\()"refs"', "", text)       # the section's id
        assert not re.search(r"(?<![\w/#.-])refs(?![\w:-])", text), f"{file}: use APP from brand.js"


def test_the_page_and_the_server_use_the_same_name():
    assert re.search(r'APP = "([^"]+)"', MODULES["brand.js"])[1] == brand.APP
    for file, text in PAGES.items():
        assert re.search(r"<title>(.*)</title>", text)[1] == brand.APP, file


def test_the_logo_has_its_files():
    for path in re.findall(r"/static/(icons/[\w-]+)", MODULES["logo.js"].replace("${mode}", "light")
                           + MODULES["logo.js"].replace("${mode}", "dark")):
        assert (STATIC / f"{path}.svg").exists(), path


def test_only_the_page_says_the_new_name():
    """And what a chat app shows (chatapps.py, mcp_server.py). While the name is being tried, everything technical is still called refs."""
    says = {p.name for p in Path(app.__file__).parents[1].rglob("*.py") if re.search(rf"\b(APP|{brand.APP})\b", p.read_text(encoding="utf-8"))}
    assert says == {"brand.py", "app.py", "settings.py", "watch.py", "chatapps.py", "mcp_server.py"}


def test_what_a_row_of_the_list_shows_stays_on_one_line():
    """text-wrap also undoes white-space: nowrap, so a rule for `.hint` or `.flag` anywhere
    (they are in dialogs too) makes a title take two lines, over the rows around it."""
    wrapping = [f"{file.name}: {selector.strip()}"
                for file in (STATIC / "css").glob("*.css")
                for selectors, rules in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", file.read_text(encoding="utf-8"), flags=re.S))
                if re.search(r"text-wrap|white-space: *(normal|pre-wrap)", rules)
                for selector in selectors.split(",") if re.match(r"\.(row|hint|flag)\b", selector.strip())]
    assert wrapping == []
