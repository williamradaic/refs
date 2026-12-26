"""Reading and changing config.toml from the web page.

The settings file stays the one source of truth: the page shows what it says
(and the defaults it leaves alone), and saving writes only the keys you
changed. Comments and layout in the file are kept (tomlkit edits the file in
place instead of rewriting it), and the previous version is kept next to it as
config.toml.bak.

Every change is checked before anything is written: each value on its own
(a folder to watch must exist, the notes folder
must be somewhere that exists), then the whole file, by loading it exactly as refs will.

The lists that keep files away from the app (exclude_paths, no_llm) only ever
add to the built-in defaults, so the page shows the defaults as fixed and
stores only your additions. A few rarely needed settings are only in the file:
ignore_dirs and no_rename, for example.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import threading
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import chatapps, cite, config, notes, onboarding, providers, records, subjects
from .brand import APP

_save_lock = threading.Lock()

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
    Section("subjects", "Library", "Fields and methods", f"The words {APP} may tag papers with."),
    Section("notes", "Library", "Notes and citations", "Reading notes, highlights, and how papers are cited."),
    Section("privacy", "Library", "Privacy", f"What {APP} may read, and what may leave this Mac."),
    Section("ai", "Reading and search", "AI service",
            "Reads new PDFs and helps with unsure searches, on your own key or with a model on this Mac."),
    Section("search", "Reading and search", "Search",
            "Search runs on this Mac. The AI steps in only when it is unsure."),
    Section("chat", "Reading and search", "Chat apps",
            f"Let Claude or ChatGPT look up and read the papers in {APP}. They cannot change anything."),
    Section("sources", "Reading and search", "Paper sources",
            f"Where {APP} looks papers up, and how it gets past paywalls."),
    Section("file", "Advanced", "Settings file", "Everything here is also a text file you can edit."),
]


@dataclass(frozen=True)
class Field:
    """One setting as the page shows it."""

    key: str
    section: str     # a Section's id
    label: str
    help: str
    kind: str        # library | folders | local | names | globs | rules | notes | text | number | choice | authors | tags | flag
    choices: list[str] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)   # what the page calls a choice, if not itself
    placeholder: str = ""    # (of a flag: what is written beside its box)


EFFORT_LABELS = {level: level.capitalize() for level in providers.EFFORTS}

FIELDS = [
    Field("mode", "look", "Mode", kind="choice", choices=list(config.MODES),
          labels={"auto": "Match the Mac", "light": "Light", "dark": "Dark"},
          help="Every palette has a light and a dark version."),
    Field("theme", "look", "Palette", kind="choice", choices=list(config.THEMES), labels=config.THEMES,
          help="Projects keep their own colors in all of them."),
    Field("helper", "look", "Helper", kind="flag",
          help="On empty screens, in setup and during long reads. Never while you work."),

    Field("library", "folders", "Library folder", kind="library", placeholder=f"~/Documents/{config.LIBRARY_NAME}",
          help=f"Papers you add go here, and {APP} gives the PDFs in it tidy names. Each folder in it is a project. "
               "If you choose another, the papers in this one stay where they are and in the list."),
    Field("other_folders", "folders", "Other folders", kind="folders", placeholder="Add a folder",
          help=f"Optional. If you also keep papers elsewhere on this Mac, {APP} lists them from where they are and never "
               "renames them on its own. Each folder inside one is a project."),
    Field("downloads_folder", "folders", "Downloads folder", kind="local", placeholder="~/Downloads",
          help="Where your browser saves PDFs. Nothing there is sent anywhere until you take it in. "
               "Empty turns the Downloads view off."),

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
    Field("cite_style", "notes", "Default citation style", kind="choice", choices=list(cite.STYLES), labels=cite.STYLES,
          help="What the Citation button and c copy. The right-click menu has the others, under Copy as."),
    Field("bib_files", "notes", "Project .bib files", kind="globs", placeholder="Add a path or pattern",
          help=f"{APP} learns the keys your projects use. It only reads these files. ~/research/*/main.bib is a "
               "pattern on this Mac; a path without ~ or / starts from the folder that holds your library folder."),

    Field("exclude_paths", "privacy", "Left out entirely", kind="folders", placeholder="Add a folder",
          help="Never read, indexed or sent anywhere."),
    Field("no_llm", "privacy", "Never sent to the AI", kind="folders", placeholder="Add a folder",
          help="Indexed and searchable, but the text stays on this Mac. For manuscripts you referee, for example."),

    Field("ai_provider", "ai", "Service", kind="choice", choices=list(providers.PROVIDERS),
          labels={p.id: p.label for p in providers.PROVIDERS.values()},
          help="Papers already read stay as they are."),
    Field("ai_model", "ai", "Model", kind="text",
          help="Another model must accept a JSON schema, and images if you have scanned PDFs."),
    Field("ai_address", "ai", "Address", kind="text", placeholder="Found by itself",
          help="Only if the server is not at its usual address, like http://localhost:8080."),
    Field("auto_process", "ai", "Read new PDFs", kind="choice", choices=["all", "library", "none"],
          labels={"all": "All", "library": "Library folder", "none": "Never"},
          help="On their own, as they arrive in any of your folders, or only in the library folder."),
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

    Field("chat_notes", "chat", "Notes and highlights", kind="flag", placeholder="Let chat apps read them",
          help="Off, they still help a search find a paper, but a chat app never sees what they say."),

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
        value = [v for v in value if str(v).lower() not in builtin]
    if BY_KEY[key].kind == "folders":
        return [_home(cfg.absolute(folder)) for folder in value]
    if key == "library":
        return _home(cfg.absolute(value)) if cfg.set_up else ""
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
        "chat": chatapps.about(),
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
    """Of the chosen AI service: "set" (in the Keychain), "environment" or "missing".
    A model on this Mac: "unneeded", or "missing" until you choose which."""
    from . import keys
    if cfg.ai_provider == providers.LOCAL and not cfg.ai_model:
        return "missing"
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


def _folder(key: str, text: str, base: Path) -> str:
    """A folder as config.toml names it: "~/...". One without "~" or "/" in
    front starts from the base folder (config.py)."""
    text = unicodedata.normalize("NFC", text.strip())
    if ".." in Path(text).parts:
        raise SettingError(key, f"Give {text!r} in full, like ~/Dropbox/Research.")
    return _home((base / Path(text).expanduser()).resolve())


def normalize(key: str, value, before: config.Config, library: str = ""):
    """Check one changed value and put it in the form config.toml stores.
    `library`: the library folder being saved with it, which may be new."""
    spec = BY_KEY.get(key)
    if spec is None:
        raise SettingError(key, f"{key} cannot be changed here")
    kind = spec.kind

    if kind == "library":
        text = str(value).strip()
        if not text:
            raise SettingError(key, "Choose a folder.")
        name = _folder(key, text, before.base)
        folder = Path(name).expanduser()
        # refs renames what is in it: never your whole home folder or Dropbox.
        if folder in onboarding.shared_places():
            raise SettingError(key, f"{name} holds more than papers. Choose a folder in it, like {name}/{config.LIBRARY_NAME}.")
        # A new folder goes in one that exists: a longer missing path is a typo.
        if not folder.is_dir() and (folder.exists() or not folder.parent.is_dir()):
            raise SettingError(key, f"There is no folder {name}.")
        return name

    if kind == "folders":                        # (save() checks that watched folders exist)
        builtin = set(config.DEFAULTS[key]) if key in config.PROTECTIVE else set()
        return list(dict.fromkeys(_folder(key, v, before.base) for v in _strings(key, value) if v and v not in builtin))

    if kind == "globs":
        return [v for v in _strings(key, value) if v]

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
        if not folder.is_dir() and not folder.parent.is_dir() and notes.vault_of(folder) is None \
                and _home(folder.parent) != library:
            raise SettingError(key, f"there is no folder {_home(folder.parent)} to make the notes folder in")
        if folder.exists() and not folder.is_dir():
            raise SettingError(key, f"{text} is not a folder")
        return _home(folder)

    if kind == "local":                          # a folder on this Mac that refs does not watch
        text = str(value).strip()
        if not text:
            return ""                            # off
        folder = Path(text).expanduser()
        if not folder.is_dir():
            raise SettingError(key, f"{text} is not a folder on this Mac")
        if before.is_watched(before.relative(folder.resolve())):
            raise SettingError(key, f"{APP} watches that folder already. Choose another.")
        return _home(folder.resolve())

    if kind == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise SettingError(key, "Give a number, like 5.") from None
        if not math.isfinite(number) or number < 0:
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
    if key == "ai_address":
        from . import local
        try:
            return local.clean_address(text)
        except ValueError as error:
            raise SettingError(key, str(error)) from None
    if key == "library_proxy" and text and not text.lower().startswith("https://"):
        raise SettingError(key, "a proxy address starts with https://")
    if key == "contact_email" and text and "@" not in text:
        raise SettingError(key, f"{text!r} is not an email address")
    return text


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
    with _save_lock, records.turn(path.parent):
        before = config.load(path)

        library = normalize("library", changes["library"], before) if "library" in changes else ""
        clean = {key: normalize(key, value, before, library) for key, value in changes.items()}

        # A model belongs to its service: another service starts with its own default.
        if clean.get("ai_provider", before.ai_provider) != before.ai_provider and "ai_model" not in clean:
            clean["ai_model"] = ""

        known = {_home(before.absolute(folder)) for folder in before.other_folders}
        for folder in clean.get("other_folders", []):
            if folder not in known and not Path(folder).expanduser().is_dir():     # (one on a disk not connected stays)
                raise SettingError("other_folders", f"There is no folder {folder}.")

        text = path.read_text(encoding="utf-8") if path.is_file() else HEADER
        try:
            document = tomlkit.parse(text)
        except tomlkit.exceptions.TOMLKitError as error:
            raise SettingError(None, f"{_home(path)} cannot be read ({error}); fix it by hand first") from None
        if only_unset:
            clean = {key: value for key, value in clean.items() if key not in document}
            if not clean:
                return before
        if clean.keys() & {"library", "other_folders"}:
            # In full, as they are relative to a base folder that may now be another:
            # what was private must stay private.
            for key in ("exclude_paths", "no_llm"):
                if key not in clean and (value := _value(before, key)):
                    clean[key] = value
            if any(not p.startswith(config.OUTSIDE) for p in before.bib_files):
                clean.setdefault("bib_files", [p if p.startswith(config.OUTSIDE) else _home(before.base / p) for p in before.bib_files])
            clean |= _folder_settings(clean, before)
            for key in (*config.OLD_NAMES, "base_folder", "state_dir"):
                document.pop(key, None)
        for key, value in clean.items():
            document[key] = _toml(value)
        if "notes_folder" in clean:                  # what older versions had instead
            for key in ("obsidian_vault", "obsidian_folder"):
                document.pop(key, None)
        new_text = tomlkit.dumps(document)

        # The whole file, loaded in memory exactly as refs will load it .
        try:
            after = config.from_toml_text(new_text)
        except SystemExit as error:
            raise SettingError(None, str(error).removeprefix("config.toml: ")) from None

        # Made before saving, so that a place refs may not write to is refused.
        if "library" in changes:
            try:
                after.absolute(after.library).mkdir(exist_ok=True)
            except OSError as error:
                raise SettingError("library", f"The library folder cannot be made ({error.strerror}).") from None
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

        return after


def _folder_settings(clean: dict, before: config.Config) -> dict:
    """The folder settings to write with a changed `library` or `other_folders`:
    all of them, under today's names (config.OLD_NAMES), and so that nothing you
    have is left behind. refs' records stay where they are, unless the new library
    folder has its own, in it or beside it (you moved the folder, or use it on
    another Mac), and the papers in the old library folder stay in the list."""
    was = before.absolute(before.library)
    now = Path(clean["library"]).expanduser() if "library" in clean else was
    out: dict = {"library": _home(now)}
    others = clean.get("other_folders", [_home(before.absolute(f)) for f in before.other_folders])
    if before.set_up and now != was and was.is_dir() and not was.is_relative_to(now):
        others = [*others, _home(was)]
    out["other_folders"] = [f for f in dict.fromkeys(others) if f != out["library"]]
    base, state = before.base, before.absolute(before.state_dir)
    if now != was or not before.set_up:
        own = next((d for d in (now / ".refs", now.parent / ".refs") if (d / "works").is_dir()), None)
        if own or not (before.set_up and state.is_dir()):
            base, state = now.parent, own or now / ".refs"
    if base != now.parent:
        out["base_folder"] = _home(base)
    if state != now / ".refs":
        out["state_dir"] = _home(state)
    return out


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
