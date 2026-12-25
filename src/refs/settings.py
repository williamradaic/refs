"""Reading and changing config.toml from the web page.

The settings file stays the one source of truth: the page shows what it says
(and the defaults it leaves alone), and saving writes only the keys you
changed. Comments and layout in the file are kept (tomlkit edits the file in
place instead of rewriting it), and the previous version is kept next to it as
config.toml.bak.

Every change is checked before anything is written: each value on its own
(a watched folder must exist inside the library folder, the notes folder
must be somewhere that exists), then the whole file, by loading it exactly as refs will.

The lists that keep files away from the app (exclude_paths, ignore_dirs,
no_llm, no_rename) only ever add to the built-in defaults, so the page shows
the defaults as fixed and stores only your additions.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import cite, config, notes, providers, subjects

HEADER = """\
# refs settings. Only the keys set here override the defaults in
# src/refs/config.py. The settings page in refs edits this file; comments you
# write here are kept.
"""

EMBEDDING_MODELS = ["BAAI/bge-small-en-v1.5", "BAAI/bge-base-en-v1.5"]


@dataclass(frozen=True)
class Section:
    """One page of the settings window, and the heading it is listed under."""

    id: str
    group: str
    title: str
    intro: str


SECTIONS = [
    Section("look", "General", "Appearance", "Changes show right away."),
    Section("show", "General", "Sidebar and list", "What the main window shows. Changes show right away."),
    Section("folders", "Library", "Folders", "Where your papers live."),
    Section("organize", "Library", "Courses and projects", "How folders become courses and projects."),
    Section("subjects", "Library", "Fields and methods", "The words refs may tag papers with."),
    Section("notes", "Library", "Notes and citations", "Reading notes, highlights, and how papers are cited."),
    Section("privacy", "Library", "Privacy", "What refs may read, and what may leave this Mac."),
    Section("ai", "Reading and search", "AI service",
            "Reads new PDFs and helps with unsure searches, on your own key."),
    Section("search", "Reading and search", "Search",
            "Search runs on this Mac. The AI steps in only when it is unsure."),
    Section("sources", "Reading and search", "Paper sources",
            "Where refs looks papers up, and how it gets past paywalls."),
    Section("file", "Advanced", "Settings file", "Everything here is also a text file you can edit."),
]


@dataclass(frozen=True)
class Field:
    """One setting as the page shows it."""

    key: str
    section: str     # a Section's id
    label: str
    help: str
    kind: str        # library | folders | folder | local | names | globs | rules | notes | text | number | choice | authors | tags | flag
    choices: list[str] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)   # what the page calls a choice, if not itself
    placeholder: str = ""


EFFORT_LABELS = {level: level.capitalize() for level in providers.EFFORTS}

FIELDS = [
    Field("mode", "look", "Mode", kind="choice", choices=list(config.MODES),
          labels={"auto": "Match the Mac", "light": "Light", "dark": "Dark"},
          help="Every palette has a light and a dark version."),
    Field("theme", "look", "Palette", kind="choice", choices=list(config.THEMES), labels=config.THEMES,
          help="Projects keep their own colors in all of them."),
    Field("helper", "look", "Helper", kind="flag",
          help="On empty screens, in setup, during long reads and in About. Never while you work."),

    Field("dropbox_root", "folders", "Library folder", kind="library",
          help="The folder refs indexes, usually your Dropbox. Every folder below is inside it."),
    Field("roots", "folders", "Watched folders", kind="folders", placeholder="Add a folder",
          help="Scanned for PDFs, with everything inside them."),
    Field("inboxes", "folders", "Inbox folders", kind="folders", placeholder="Add a folder",
          help="Listed but not indexed. The Inbox view shows the papers in them that your library lacks."),
    Field("dump", "folders", "Quick-add folder", kind="folder",
          help="Where added papers go, and the one folder refs renames freely. Created if it does not exist."),
    Field("downloads_folder", "folders", "Downloads folder", kind="local", placeholder="~/Downloads",
          help="Where your browser saves PDFs. Nothing there is sent anywhere until you take it in. "
               "Empty turns the Downloads view off."),

    Field("layout", "organize", "Layout", kind="choice", choices=["folders", "phd"],
          labels={"folders": "By folder", "phd": "PhD"},
          help="By folder: each folder inside a watched folder is a course or project, so research/bets "
               "becomes bets. PhD: the term is read too, so coursework/2026-fall/220a becomes 220a in Fall 2026."),
    Field("contexts", "organize", "Your own rules", kind="rules",
          placeholder="e.g. Classes/{term}/{course}",
          help="Tried before the layout. {term} is a term folder (Fall 2026), {course} a course (Econ 240A), "
               "{name} any folder, {area} any folder that names the area."),
    Field("material_dirs", "organize", "Course folders", kind="names", placeholder="Add a folder name",
          help="Their PDFs are slides and handouts, not papers."),
    Field("no_rename", "organize", "Never rename in", kind="names", placeholder="Add a folder name",
          help="Folders that another tool keeps in sync."),

    Field("fields", "subjects", "Fields", kind="tags", placeholder="Add a field",
          help="What a paper is about. New papers get one or two of these, and the sidebar lists the most used."),
    Field("methods", "subjects", "Methods", kind="tags", placeholder="Add a method",
          help="How it gets there. Papers already read keep their tags, unless you select them and choose "
               "to read them again, which costs the same as the first time."),

    Field("notes_folder", "notes", "Notes folder", kind="notes", placeholder="e.g. ~/Documents/paper-notes",
          help="One Markdown file per paper, named by its citekey. Inside an Obsidian vault, notes also open "
               "in Obsidian. Changing it does not move the notes you have. Empty turns notes off."),
    Field("annotation_authors", "notes", "Your names in PDFs", kind="authors", placeholder="Add a name",
          help="The names your highlights carry. They mark a PDF as being read. Marks by anyone else do not count."),
    Field("cite_style", "notes", "Citation style", kind="choice", choices=list(cite.STYLES), labels=cite.STYLES,
          help="What c copies. The menus have the other two."),
    Field("bib_files", "notes", "Project .bib files", kind="globs", placeholder="Add a path or pattern",
          help="refs learns the keys your projects use. It only reads these files. ~/research/*/main.bib is a "
               "pattern on this Mac; a path without ~ or / is inside the library folder."),

    Field("exclude_paths", "privacy", "Left out entirely", kind="folders", placeholder="Add a folder",
          help="Never read, indexed or sent anywhere."),
    Field("no_llm", "privacy", "Never sent to the AI", kind="folders", placeholder="Add a folder",
          help="Indexed and searchable, but the text stays on this Mac. For manuscripts you referee, for example."),
    Field("ignore_dirs", "privacy", "Skipped folder names", kind="names", placeholder="e.g. admin",
          help="Any folder with one of these names, at any depth."),

    Field("ai_provider", "ai", "Service", kind="choice", choices=list(providers.PROVIDERS),
          labels={p.id: p.label for p in providers.PROVIDERS.values()},
          help="Papers already read stay as they are."),
    Field("ai_model", "ai", "Model", kind="text",
          help="Another model must accept a JSON schema, and images if you have scanned PDFs."),
    Field("auto_process", "ai", "Read new PDFs", kind="choice", choices=["all", "dump", "none"],
          labels={"all": "All", "dump": "Quick-add", "none": "Never"},
          help="On their own, as they arrive in a watched folder, or only in the quick-add folder."),
    Field("read_effort", "ai", "Reading effort", kind="choice", choices=providers.EFFORTS, labels=EFFORT_LABELS,
          help="How hard the model thinks about each PDF. Low is enough for most papers."),
    Field("read_monthly_cap", "ai", "Monthly limit", kind="number",
          help="For reading on its own. Papers you add yourself are always read, and more than "
               "25 new PDFs at once wait for your OK."),

    Field("ask", "search", "Ask the AI when unsure", kind="choice", choices=["auto", "never"],
          labels={"auto": "Auto", "never": "Never"},
          help="It sees titles, authors and summaries, never notes."),
    Field("ask_effort", "search", "Search effort", kind="choice", choices=providers.EFFORTS, labels=EFFORT_LABELS,
          help="You wait for this one."),
    Field("ask_monthly_cap", "search", "Monthly limit", kind="number",
          help="Once reached, searches stay local until next month."),
    Field("embedding_model", "search", "Search model", kind="choice", choices=EMBEDDING_MODELS,
          labels={"BAAI/bge-small-en-v1.5": "bge-small-en-v1.5",
                  "BAAI/bge-base-en-v1.5": "bge-base-en-v1.5 (larger, somewhat better)"},
          help="Runs on this Mac. Changing it re-reads the library at the next scan."),

    Field("contact_email", "sources", "Contact email", kind="text", placeholder="Optional",
          help="Crossref and OpenAlex answer faster to clients that give one."),
    Field("library_proxy", "sources", "Library proxy", kind="text",
          placeholder="https://libproxy.example.edu/login?qurl=",
          help="At a paywall, the bookmarklet opens the page through your university’s proxy."),
]
BY_KEY = {f.key: f for f in FIELDS}


class SettingError(ValueError):
    """A change that cannot be saved; `key` is the setting it is about (or None)."""

    def __init__(self, key: str | None, message: str) -> None:
        super().__init__(message)
        self.key = key


# --- Showing ----------------------------------------------------------------------

_home = config.short_home


def _value(cfg: config.Config, key: str):
    """A setting's current value as the page edits it."""
    value = getattr(cfg, key)
    if key in config.PROTECTIVE:           # only your additions; the defaults are fixed
        builtin = {str(v).lower() for v in config.DEFAULTS[key]}
        return [v for v in value if str(v).lower() not in builtin]
    if key == "dropbox_root":
        return _home(value)
    if key in {"notes_folder", "downloads_folder"}:
        return _home(value) if value else ""
    if isinstance(value, frozenset):
        return sorted(value)
    return value


def current(cfg: config.Config | None = None, path: Path | None = None) -> dict:
    """Everything the settings page shows."""
    path = path or config.config_path()
    cfg = cfg or config.load(path)
    return {
        "file": _home(path),
        "file_exists": path.is_file(),
        "not_set_up": config.not_set_up(cfg),
        "ai": providers.of(cfg).about(),
        "ai_services": ai_services(cfg),
        "openalex": openalex(),
        "subjects": subjects.listing(),
        "notes_folders": [f"{v}/{NOTES_IN_VAULT}" for v in obsidian_vaults()],
        "spending": spending(cfg),
        "sections": [asdict(s) for s in SECTIONS],
        "fields": [{**asdict(f), "value": _value(cfg, f.key),
                    "builtin": list(config.DEFAULTS[f.key]) if f.key in config.PROTECTIVE else []}
                   for f in FIELDS],
    }


def page_only(cfg: config.Config) -> dict:
    """The settings that only change how the page looks and copies."""
    return {key: getattr(cfg, key) for key in config.PAGE_ONLY}


def spending(cfg: config.Config) -> dict:
    """Dollars spent this calendar month, by what each monthly limit covers."""
    from contextlib import closing

    from . import ask, budget, index
    if not cfg.index_db.is_file():               # nothing indexed, so nothing spent
        return {"read": 0.0, "ask": 0.0}
    with closing(index.connect(cfg)) as conn:
        return {"read": budget.spent_this_month(conn), "ask": ask.spent_this_month(conn)}


def api_key_status(cfg: config.Config) -> str:
    """Of the chosen AI service: "set" (in the Keychain), "environment" or "missing"."""
    from . import keys
    return keys.api_key_status(cfg.ai_provider)


def ai_services(cfg: config.Config) -> list[dict]:
    """Every AI service as the page offers it, with what reading a PDF costs there."""
    from . import keys
    out = []
    for p in providers.PROVIDERS.values():
        chosen = p.id == cfg.ai_provider
        choice = providers.of(cfg) if chosen else providers.Choice(p, p.model)
        out.append({**choice.about(), "label": p.label, "default_model": p.model,
                    "models": list(p.prices), "key_page": p.key_page, "key_env": p.key_env,
                    "key_prefix": p.key_prefix, "key": keys.api_key_status(p.id)})
    return out


def openalex() -> dict:
    """The optional OpenAlex key ("set", "environment" or "missing"), where to
    get one, and until when today's allowance is used up (a time, or None)."""
    import time

    from . import keys, resolve
    left = resolve.blocked_for(resolve.OPENALEX)
    return {"key": keys.openalex_status(), "page": keys.OPENALEX_PAGE,
            "limited_until": round(time.time() + left) if left else None}


# The folder for notes suggested inside an Obsidian vault, so they stay apart.
NOTES_IN_VAULT = "refs"


def notes_folder_in(chosen: Path) -> Path:
    """The notes folder for a folder picked in the dialog: for a vault itself,
    a folder in it."""
    return chosen / NOTES_IN_VAULT if (chosen / ".obsidian").is_dir() else chosen


def obsidian_vaults() -> list[str]:
    """Vaults Obsidian knows on this Mac (its own list), most recently opened first."""
    known = Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    try:
        vaults = json.loads(known.read_text()).get("vaults", {}).values()
    except (OSError, ValueError, AttributeError):
        return []
    found = sorted((v for v in vaults if isinstance(v, dict) and v.get("path")),
                   key=lambda v: -(v.get("ts") or 0))
    return [_home(v["path"]) for v in found if (Path(v["path"]) / ".obsidian").is_dir()]


# --- Checking one value -------------------------------------------------------------

def _strings(key: str, value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SettingError(key, "expected a list of names")
    return list(dict.fromkeys(v.strip() for v in value))


def _inside(key: str, text: str, root: Path) -> str:
    """A folder as refs stores it: relative to the library folder, NFC, no slashes
    at the ends. Accepts a full path (what the folder dialog returns) too."""
    text = unicodedata.normalize("NFC", text.strip())
    if text.startswith(("/", "~")):
        full = Path(text).expanduser().resolve()
        try:
            text = str(full.relative_to(root))
        except ValueError:
            raise SettingError(key, f"This folder is not inside the library folder, {_home(root)}. Choose one inside it.") from None
    text = text.strip("/")
    if text in {"", "."} or ".." in Path(text).parts:
        raise SettingError(key, f"{text!r} is not a folder inside the library folder")
    return text


def normalize(key: str, value, root: Path):
    """Check one changed value and put it in the form config.toml stores."""
    spec = BY_KEY.get(key)
    if spec is None:
        raise SettingError(key, f"{key} cannot be changed here")
    kind = spec.kind

    if kind == "library":
        folder = Path(str(value).strip()).expanduser()
        if not folder.is_dir():
            raise SettingError(key, f"there is no folder {value!r}")
        return _home(folder.resolve())

    if kind == "folders":                        # (save() checks that watched folders exist)
        folders = [_inside(key, v, root) for v in _strings(key, value) if v]
        return _without_builtin(key, folders)

    if kind == "folder":
        return _inside(key, str(value), root)

    if kind in {"names", "globs", "rules"}:
        names = [v for v in _strings(key, value) if v]
        if kind == "names" and any("/" in name for name in names):
            raise SettingError(key, "folder names only, without slashes")
        return _without_builtin(key, names)

    if kind == "tags":                           # "a, b" typed or pasted is two names
        names = subjects.clean([name for v in _strings(key, value) for name in v.split(",")])
        if key == "fields" and not names:
            raise SettingError(key, "keep at least one field")
        return names

    if kind == "authors":
        return _strings(key, value)              # "" is allowed: marks with no author

    if kind == "notes":                          # (save() creates it if new)
        text = str(value).strip()
        if not text:
            return ""                            # notes off
        if not text.startswith(("/", "~")):
            raise SettingError(key, f"give the notes folder in full, like ~/Documents/{text}")
        folder = Path(text).expanduser().resolve()
        # A new folder goes in one that exists: a longer missing path is a typo.
        if not folder.is_dir() and not folder.parent.is_dir() and notes.vault_of(folder) is None:
            raise SettingError(key, f"there is no folder {_home(folder.parent)} to make the notes folder in")
        if folder.exists() and not folder.is_dir():
            raise SettingError(key, f"{text} is not a folder")
        return _home(folder)

    if kind == "local":                          # a folder on this Mac, outside the library
        text = str(value).strip()
        if not text:
            return ""                            # off
        folder = Path(text).expanduser()
        if not folder.is_dir():
            raise SettingError(key, f"{text} is not a folder on this Mac")
        if folder.resolve().is_relative_to(Path(root).resolve()):
            raise SettingError(key, "that folder is inside the library; pick one outside it")
        return _home(folder.resolve())

    if kind == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise SettingError(key, "Give a number, like 5.") from None
        if number < 0:
            raise SettingError(key, "Give a number, 0 or more.")
        return number

    if kind == "flag":
        if not isinstance(value, bool):
            raise SettingError(key, "must be on or off")
        return value

    if kind == "choice":
        if value not in spec.choices:
            raise SettingError(key, f"must be one of {', '.join(spec.choices)}")
        return value

    text = str(value).strip()                    # kind == "text"
    if key == "ai_model" and any(c.isspace() for c in text):
        raise SettingError(key, "a model's name has no spaces, like claude-haiku-5-5")
    if key == "library_proxy" and text and not text.lower().startswith("https://"):
        raise SettingError(key, "a proxy address starts with https://")
    if key == "contact_email" and text and "@" not in text:
        raise SettingError(key, f"{text!r} is not an email address")
    return text


def _without_builtin(key: str, values: list[str]) -> list[str]:
    """The protective lists store only additions to their defaults."""
    if key not in config.PROTECTIVE:
        return values
    builtin = {str(v).lower() for v in config.DEFAULTS[key]}
    return [v for v in values if v.lower() not in builtin]


# --- Saving -------------------------------------------------------------------------

def _toml(value):
    """A value as tomlkit writes it: lists one item per line, like the file's own."""
    if isinstance(value, list):
        import tomlkit
        array = tomlkit.array()
        array.extend(value)
        return array.multiline(len(value) > 1)
    return value


def save(changes: dict, path: Path | None = None, *, only_unset: bool = False) -> config.Config:
    """Check `changes` ({key: new value}), write them into config.toml and
    return the settings as refs will now load them. Raises SettingError, and
    writes nothing, if any change cannot work. `only_unset` leaves alone the
    keys the file already has."""
    import tomlkit

    path = path or config.config_path()
    before = config.load(path)

    # The library folder first: the other folders are checked against it.
    clean: dict = {}
    if "dropbox_root" in changes:
        clean["dropbox_root"] = normalize("dropbox_root", changes["dropbox_root"], before.dropbox_root)
    root = Path(clean["dropbox_root"]).expanduser() if "dropbox_root" in clean else before.dropbox_root
    for key, value in changes.items():
        if key != "dropbox_root":
            clean[key] = normalize(key, value, root)

    # A model belongs to its service: another service starts with its own default.
    if clean.get("ai_provider", before.ai_provider) != before.ai_provider and "ai_model" not in clean:
        clean["ai_model"] = ""

    # The quick-add folder is always watched: a paper saved there must be found.
    # (It is created below if new, so it need not exist yet.)
    roots = clean.get("roots", before.roots)
    dump = clean.get("dump", before.dump)
    if roots and not any(dump == r or dump.startswith(r + "/") for r in roots):
        clean["roots"] = roots = [*roots, dump]
    if "roots" in clean or "dropbox_root" in clean:
        for folder in roots:
            if folder != dump and not (root / folder).is_dir():
                raise SettingError("roots", f"there is no folder {folder!r} in the library folder")

    text = path.read_text(encoding="utf-8") if path.is_file() else HEADER
    try:
        document = tomlkit.parse(text)
    except tomlkit.exceptions.TOMLKitError as error:
        raise SettingError(None, f"{_home(path)} cannot be read ({error}); fix it by hand first") from None
    if only_unset:
        clean = {key: value for key, value in clean.items() if key not in document}
        if not clean:
            return before
    for key, value in clean.items():
        document[key] = _toml(value)
    if "notes_folder" in clean:                  # what older versions had instead
        for key in ("obsidian_vault", "obsidian_folder"):
            document.pop(key, None)
    new_text = tomlkit.dumps(document)

    # The whole file, loaded in memory exactly as refs will load it (layout names, rules).
    try:
        after = config.from_toml_text(new_text)
    except SystemExit as error:
        raise SettingError(None, str(error).removeprefix("config.toml: ")) from None

    # Made before saving, so that a place refs may not write to is refused.
    if clean.get("notes_folder"):
        try:
            after.notes_folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise SettingError("notes_folder", f"the notes folder cannot be made ({error.strerror})") from None

    # Keep the previous version, then swap the new file in (never half-written).
    # (Not for a change of looks: trying the palettes would leave no version worth having.)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and not set(clean) <= set(config.PAGE_ONLY):
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_text(new_text, encoding="utf-8")
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

    # A new quick-add folder is created, so adding a paper never fails on it.
    if "dump" in clean:
        after.absolute(after.dump).mkdir(parents=True, exist_ok=True)
    return after


def ensure_file(path: Path | None = None) -> Path:
    """config.toml, made with only its header if you have changed nothing yet."""
    path = path or config.config_path()
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(HEADER, encoding="utf-8")
    return path


# --- Helpers for the page -----------------------------------------------------------

def _applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def choose_folder(prompt: str, start: Path | None = None) -> Path | None:
    """The macOS folder dialog. The chosen folder, or None if cancelled."""
    return _choose(f"choose folder with prompt {_applescript(prompt)}", start)


def _choose(ask: str, start: Path | None) -> Path | None:
    if start is not None and start.is_dir():
        ask += f" default location (POSIX file {_applescript(str(start))})"
    # `activate` brings the dialog in front of the browser window.
    done = subprocess.run(["osascript", "-e", "activate", "-e", f"POSIX path of ({ask})"],
                          capture_output=True, text=True, timeout=900)
    chosen = done.stdout.strip()
    return Path(chosen) if done.returncode == 0 and chosen else None


def choose_bib(prompt: str, start: Path | None = None) -> Path | None:
    """The macOS file dialog, for a .bib file. None if cancelled."""
    ask = f"choose file with prompt {_applescript(prompt)} of type {{\"bib\"}}"
    return _choose(ask, start)


def annotation_authors(cfg: config.Config, conn) -> list[dict]:
    """Every author name on highlights and notes in the library's PDFs, with
    how many files and marks carry it, most files first. Reuses the index's
    cached per-file mark counts and only opens PDFs not yet counted."""
    from . import reading, storage

    files: Counter[str] = Counter()
    marks: Counter[str] = Counter()
    cursor = conn.execute(
        "SELECT f.marks_by, MIN(p.path) AS path FROM paths p "
        "LEFT JOIN files f ON f.hash = p.hash GROUP BY p.hash"
    )
    for row in cursor:
        if row["marks_by"] is not None:
            found = json.loads(row["marks_by"])
        else:
            full = cfg.absolute(row["path"])
            try:
                if getattr(os.lstat(full), "st_flags", 0) & storage.SF_DATALESS:
                    continue
            except OSError:
                continue
            found = reading.marks_by_author(full)
        for name, count in found.items():
            files[name] += 1
            marks[name] += count
    mine = {name.strip().lower() for name in cfg.annotation_authors}
    return [{"name": name, "files": n, "marks": marks[name], "mine": name.lower() in mine}
            for name, n in files.most_common()]
