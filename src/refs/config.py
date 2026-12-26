"""Settings: where the library is, which other folders to scan, and what to leave alone.

Defaults live in this file and are generic: nothing here assumes one person's
folders. To change one, create `~/.config/refs/config.toml` and set only the
keys you want to override, for example:

    library = "~/Dropbox/papers-dump"
    other_folders = ["~/Dropbox/Research", "~/projects/oil/papers"]

The lists that keep files away from the app (exclude_paths, ignore_dirs,
no_llm, no_rename) are the exception: entries in the file are added to the
defaults, never in place of them.

Inside refs a file is known by its path from the folder that holds the library
folder (`Config.base`): "papers-dump/blp.pdf". A file outside it is "~/..." from
your home folder, or its full path. So the records mean the same on another Mac,
under another account name. `Config.absolute` and `Config.relative` convert.
"""

from __future__ import annotations

import os
import pwd
import tomllib
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from . import cite, providers, subjects


def _macos_full_name() -> str:
    """This Mac account's full name ("Jane Doe"), which Preview writes as the
    author of your highlights and notes. "" if the account has none."""
    try:
        return pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
    except (KeyError, OSError):
        return ""


# --- Defaults ---------------------------------------------------------------

DEFAULTS: dict = {
    # The library folder: where the papers you add go, and the one place refs
    # renames files freely. "" until you choose it: refs never guesses.
    "library": "",
    # Folders anywhere on this Mac that are scanned for PDFs too, where they
    # are. The folders of shared projects (collections.json) are as well.
    "other_folders": [],
    # Rarely needed: the folder that paths without "~" or "/" in front start
    # from, here and in refs' records. "" = the folder that holds the library folder.
    "base_folder": "",
    # Where refs keeps its own record files. Never scanned. "" = ".refs" in the
    # library folder.
    "state_dir": "",
    # Folders left out entirely, e.g. visa, immigration and insurance paperwork:
    # not references, and they must never reach an index or an LLM. Single
    # files can be listed too (say, a transcript inside a course folder).
    "exclude_paths": [],
    # Folder names skipped everywhere (compared case-insensitively). Figure
    # folders hold plots, not documents; `_versions` holds old synced copies.
    "ignore_dirs": [
        ".git", ".refs", ".claude", ".venv", "node_modules", "__pycache__",
        "_versions", "fig", "figs", "figures",
    ],
    # Path prefixes whose contents are never sent to an LLM (confidential).
    "no_llm": [],
    # Folder names whose files the app must never rename (managed by other
    # tools; Overleaf's Dropbox sync is the common one).
    "no_rename": ["overleaf"],
    # What the folder watcher (part of `refs serve`) reads when a new PDF
    # appears: "all" = new PDFs in every watched folder (about $0.001 each),
    # "library" = only those saved into the library folder, "none" = keep the
    # index current but leave reading to `refs process`. Only files in the
    # library folder are renamed.
    "auto_process": "all",
    # Project .bib files whose citation keys refs learns (bibkeys.py), so a
    # paper cited as `BLP95` in a project is found by that key too. Read only.
    # "~/..." or "/..." = a path on this Mac; anything else starts from
    # `base_folder`.
    # `**` = any depth. List only files with your own keys.
    "bib_files": [],
    # Optional. Crossref and OpenAlex allow more requests per second to clients
    # that identify themselves with an email. Empty = send none.
    "contact_email": "",
    # Reading notes (notes.py): one Markdown file per paper, named by citekey,
    # in this folder, a path on this Mac ("~/..."). Any folder works; in one
    # inside an Obsidian vault, notes also open in Obsidian. "" = notes are off.
    # (Older files say obsidian_vault and obsidian_folder instead: still read.)
    "notes_folder": "",
    # Semantic search (embed.py): the local model that turns each paper's text
    # into a vector. Changing it re-embeds the library at the next scan (about
    # a minute). "BAAI/bge-base-en-v1.5" is the larger, somewhat better option.
    "embedding_model": "BAAI/bge-small-en-v1.5",
    # The broad fields and the methods the model tags papers with (subjects.py has
    # lists for other subjects). Papers already read keep the tags they have.
    "fields": subjects.BY_NAME[subjects.DEFAULT].fields,
    "methods": subjects.BY_NAME[subjects.DEFAULT].methods,
    # Whose model reads papers and ranks searches (providers.py): "anthropic",
    # "openai", "google" or "openrouter", on your own key for it, or "local" for a
    # model that runs on this Mac (local.py), which needs `ai_model` to be set.
    "ai_provider": providers.DEFAULT,
    # A model of that service. "" = the small, cheap one refs picks for it.
    "ai_model": "",
    # Where the server of a model on this Mac answers. "" = LM Studio or Ollama at
    # its usual address.
    "ai_address": "",
    # How hard the model thinks, "low", "medium" or "high": more costs more and
    # takes longer. `refs compare` measures the difference on your own papers:
    # with Haiku 5.5, all three levels got 20 of 20 titles and author lists right.
    "read_effort": "low",
    "ask_effort": "low",
    # Asking the model (ask.py) to rank candidates for a search that reads like a
    # description ("IO paper on ice cream"). "auto" = only when the local
    # results look unsure, or when the query starts with "?"; "never" = never.
    "ask": "auto",
    # May a chat app connected to refs (mcp_server.py) read your notes and highlights?
    # The text of papers it can always read, but never anything in a `no_llm` folder.
    "chat_notes": False,
    # Dollars per calendar month that asking may spend (about $0.0005 a question).
    # Once reached, searches stay local until the next month.
    "ask_monthly_cap": 1.0,
    # Dollars per calendar month that reading new PDFs on its own (the folder
    # watcher) may spend, about $0.001 a PDF (budget.py). Papers you add
    # yourself are always read.
    "read_monthly_cap": 10.0,
    # Your library's proxy, for paywalled papers (the bookmarklet sends a
    # paywalled page through it, signed in as you in the browser). The
    # address goes after it, URL-encoded when it ends in "qurl=" (EZproxy).
    # For example "https://libproxy.example.edu/login?qurl=". "" = none.
    "library_proxy": "",
    # Where your browser saves downloads, a folder on this Mac ("~/..."), not
    # in the library. The page lists the PDFs in it that look like papers, to
    # bring into refs in a batch. "" = off: refs never looks there.
    "downloads_folder": "~/Downloads",
    # Annotation authors that mean you (reading.py). Your highlights and notes
    # in a PDF mark it as being read or read; marks by anyone else (an
    # instructor's highlights on a course reading) are not counted. Preview
    # writes your macOS name, the iPad apps the device name; "" counts marks
    # saved with no author. Compared without regard to case. The default is
    # this Mac account's name; add your iPad's name in config.toml.
    "annotation_authors": [name for name in [_macos_full_name()] if name] + [""],
    # How the page looks: one of THEMES, in "light", "dark" or "auto" (follow the Mac).
    "theme": "paper-orange",
    "mode": "auto",
    # The helper character on empty screens, in setup, during long reads and in About.
    "helper": True,
    # The citation style that `c` copies on the page: a key of cite.STYLES ("apa", "mla", "ieee"…).
    "cite_style": "apa",
}

THEMES = {"paper-orange": "Paper orange", "paper-blue": "Paper blue", "bondi": "Bondi", "harbor": "Harbor"}
MODES = ("auto", "light", "dark")

# Settings that only the page uses: changing them needs no scan of the folders.
PAGE_ONLY = ("theme", "mode", "helper", "cite_style")


# Settings whose config.toml values are added to the defaults instead of replacing them.
PROTECTIVE = ("exclude_paths", "ignore_dirs", "no_llm", "no_rename")


# As a watched folder: the base folder itself, with everything in it.
WHOLE = "."
# The library folder offered to someone who has none.
LIBRARY_NAME = "papers-dump"


@dataclass(frozen=True)
class Config:
    """Resolved settings for one run of the program."""

    base: Path                  # what stored paths start from; absolute, symlinks resolved
    index_db: Path              # local SQLite index (rebuildable cache)
    library: str = LIBRARY_NAME          # the library folder, as a stored path
    set_up: bool = False                 # has it been chosen?
    other_folders: list[str] = field(default_factory=list)
    # Folders of collections shared with coauthors (collections.json), watched
    # too, and the collection each belongs to. Read when the settings load.
    shared_folders: list[str] = field(default_factory=list)
    shared_collections: dict[str, str] = field(default_factory=dict)   # folder -> name
    state_dir: str = f"{LIBRARY_NAME}/.refs"
    exclude_paths: list[str] = field(default_factory=list)
    ignore_dirs: frozenset[str] = frozenset()
    no_llm: list[str] = field(default_factory=list)
    no_rename: list[str] = field(default_factory=list)
    auto_process: str = "all"
    bib_files: list[str] = field(default_factory=list)
    notes_folder: Path | None = None     # None = notes are off
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    fields: list[str] = field(default_factory=lambda: list(DEFAULTS["fields"]))
    methods: list[str] = field(default_factory=lambda: list(DEFAULTS["methods"]))
    ai_provider: str = providers.DEFAULT
    ai_model: str = ""          # "" = the service's default (providers.py)
    ai_address: str = ""        # of a model's server on this Mac; "" = wherever one is found
    read_effort: str = "low"
    ask_effort: str = "low"
    ask: str = "auto"
    chat_notes: bool = False
    ask_monthly_cap: float = 1.0
    read_monthly_cap: float = 10.0
    annotation_authors: list[str] = field(default_factory=list)
    contact_email: str = ""     # also read on its own by contact_email() below
    library_proxy: str = ""     # e.g. EZproxy's ".../login?qurl="; "" = none
    downloads_folder: Path | None = None   # None = off: the Downloads view is hidden
    theme: str = "paper-orange"
    mode: str = "auto"
    helper: bool = True
    cite_style: str = "apa"

    def absolute(self, rel: str) -> Path:
        """Turn a stored path into a real path on this machine."""
        if rel == "~" or rel.startswith("~/"):
            return self._home / rel[2:]
        return self.base / rel                     # (a full path stays itself)

    def relative(self, path: Path | str) -> str:
        """The stored path of a file or folder on this machine (absolute, with
        no links in it): from the base folder, or "~/...", or in full."""
        return _relative(str(path), str(self.base), str(self._home))

    @cached_property
    def _home(self) -> Path:
        return Path.home().resolve()

    @cached_property
    def watched(self) -> list[str]:
        """Every folder refs indexes: the library folder, the other folders,
        and each shared collection's folder that is not inside one of them."""
        if not self.set_up:
            return []
        chosen = list(dict.fromkeys([self.library, *self.other_folders]))
        shared = [f for f in self.shared_folders if not any(inside(f, folder) for folder in chosen)]
        return [*chosen, *shared]

    def watched_names(self) -> list[str]:
        """The watched folders, as people read them."""
        return [short_home(self.absolute(r)) for r in self.watched]

    @cached_property
    def _watched_match(self) -> tuple[frozenset[str], tuple[str, ...]]:
        clean = [r.rstrip("/") for r in self.watched]
        return frozenset(clean), tuple(r + "/" for r in clean if r)

    def is_watched(self, rel: str) -> bool:
        """Is this stored path (a file or a folder) inside a watched folder?"""
        exact, prefixes = self._watched_match
        rel = rel.rstrip("/")
        return rel in exact or rel.startswith(prefixes) \
            or (WHOLE in exact and bool(rel) and not rel.startswith(OUTSIDE))

    @cached_property
    def _no_llm_match(self) -> tuple[frozenset[str], tuple[str, ...]]:
        clean = [p.rstrip("/") for p in self.no_llm]
        return frozenset(clean), tuple(p + "/" for p in clean if p)

    def is_confidential(self, rel: str) -> bool:
        """True if `rel` is inside a no-LLM (confidential) folder."""
        if not self.no_llm:
            return False
        exact, prefixes = self._no_llm_match
        rel = rel.rstrip("/")
        return rel in exact or rel.startswith(prefixes) \
            or (WHOLE in exact and bool(rel) and not rel.startswith(OUTSIDE))


# --- Stored paths -----------------------------------------------------------

# How a stored path starts when it is not in the base folder.
OUTSIDE = ("~/", "/")


def inside(rel: str, folder: str) -> bool:
    """Is this stored path in `folder` (another one), or the folder itself?"""
    if folder == WHOLE:
        return not rel.startswith(OUTSIDE)
    return rel == folder or rel.startswith(folder + "/")


def _relative(path: str, base: str, home: str) -> str:
    for top, start in ((base, ""), (home, "~/")):
        if path == top:
            return start or WHOLE
        if path.startswith(top.rstrip("/") + "/"):
            return unicodedata.normalize("NFC", start + path[len(top.rstrip("/")) + 1:])
    return unicodedata.normalize("NFC", path)


def stored(text: str, base: Path) -> str:
    """A folder or file as settings and records name it ("~/x", "/x", or "x" from
    the base folder), as a stored path."""
    if text.startswith(("~", "/")):
        return _relative(str(Path(text).expanduser().resolve()), str(base), str(Path.home().resolve()))
    return unicodedata.normalize("NFC", text.strip("/"))


# --- Loading ----------------------------------------------------------------

def find_dropbox() -> Path | None:
    """Locate the Dropbox folder: modern macOS location first, then the classic one."""
    candidates = [
        Path.home() / "Library" / "CloudStorage" / "Dropbox",
        Path.home() / "Dropbox",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            # resolve() follows symlinks, so ~/Dropbox and the CloudStorage path
            # end up as the same string. Stored paths depend on it.
            return candidate.resolve()
    return None


def _new_names(user: dict) -> dict:
    """The folder settings of an older settings file, under today's names. Then
    everything was in one large folder (`dropbox_root`, found when it was a
    Dropbox): the folders to watch in it (`roots`), and the one for new papers
    (`dump`). settings.save() writes the new names when a folder is changed."""
    if not OLD_NAMES & user.keys() or "library" in user:
        return user
    new = {key: value for key, value in user.items() if key not in OLD_NAMES}
    large = user.get("dropbox_root") or os.environ.get("REFS_BASE_FOLDER") or find_dropbox()
    if not user.get("roots"):                    # setup was never finished
        return new
    if not large:
        raise SystemExit(
            "Could not find the library folder (no Dropbox found). Set it on the settings page, "
            "or add `library = \"/path/to/folder\"` to ~/.config/refs/config.toml.")
    new["base_folder"] = str(large)
    new["library"] = str(user.get("dump") or LIBRARY_NAME).strip("/")
    new["other_folders"] = [r for r in user["roots"] if r.strip("/") != new["library"]]
    new.setdefault("state_dir", ".refs")
    return new


OLD_NAMES = {"dropbox_root", "roots", "dump"}


def _places(settings: dict) -> tuple[Path, str, bool]:
    """The base folder, the library folder (a stored path) and whether it was
    chosen. Until it is, a new folder in Dropbox or your home folder stands in,
    so refs starts and setup can ask."""
    library = str(settings["library"]).strip()
    base = os.environ.get("REFS_BASE_FOLDER") or str(settings["base_folder"]).strip()
    if base:
        base = Path(base).expanduser().resolve()
    elif not library:
        base = (find_dropbox() or Path.home()).resolve()
    elif library.startswith(("~", "/")):
        base = Path(library).expanduser().resolve().parent
    else:
        raise SystemExit(f"config.toml: give the library folder in full, like library = \"~/{library}\".")
    return base, stored(library or LIBRARY_NAME, base), bool(library)


def config_path() -> Path:
    """Where your settings file is: ~/.config/refs/config.toml, or REFS_CONFIG."""
    return Path(os.environ.get("REFS_CONFIG", Path.home() / ".config" / "refs" / "config.toml"))


def _build(user: dict | None = None) -> Config:
    """Build a Config from DEFAULTS merged with an optional parsed TOML dict."""
    settings = dict(DEFAULTS)
    if user:
        merged = _new_names(user)
        # Lists that protect files only ever grow: what config.toml lists is
        # added to the defaults, so excluding one more folder there can never
        # quietly un-exclude the default ones.
        for key in PROTECTIVE:
            if key in merged:
                merged[key] = list(dict.fromkeys([*DEFAULTS[key], *merged[key]]))
        settings.update(merged)

    base, library, chosen = _places(settings)
    state_dir = stored(settings["state_dir"], base) or f"{library}/.refs"

    # The index is a cache and stays out of synced folders: syncing a live SQLite file
    # between machines corrupts it.
    index_setting = os.environ.get("REFS_INDEX_DB") or settings.get("index_db")
    index_db = (
        Path(index_setting).expanduser()
        if index_setting
        else Path.home() / "Library" / "Application Support" / "refs" / "index.db"
    )

    shared = _shared_folders(base, state_dir)

    def folders(key: str) -> list[str]:
        return list(dict.fromkeys(stored(f, base) for f in settings[key] if f.strip()))

    return Config(
        base=base,
        index_db=index_db,
        library=library,
        set_up=chosen,
        other_folders=[f for f in folders("other_folders") if f != library],
        shared_folders=sorted(shared),
        shared_collections=shared,
        state_dir=state_dir,
        exclude_paths=folders("exclude_paths"),
        ignore_dirs=frozenset(name.lower() for name in settings["ignore_dirs"]),
        no_llm=folders("no_llm"),
        no_rename=list(settings["no_rename"]),
        bib_files=list(settings["bib_files"]),
        notes_folder=_notes_folder(settings, user or {}),
        # ("dump": the library folder's name in older files.)
        auto_process=_choice("library" if settings["auto_process"] == "dump" else settings["auto_process"],
                             "auto_process", {"all", "library", "none"}),
        embedding_model=str(settings["embedding_model"]),
        fields=_tags(settings, "fields"),
        methods=_tags(settings, "methods"),
        ai_provider=_choice(settings["ai_provider"], "ai_provider", set(providers.PROVIDERS)),
        ai_model=str(settings["ai_model"]).strip(),
        ai_address=_address(settings["ai_address"]),
        read_effort=_choice(settings["read_effort"], "read_effort", set(providers.EFFORTS)),
        ask_effort=_choice(settings["ask_effort"], "ask_effort", set(providers.EFFORTS)),
        ask=_choice(settings["ask"], "ask", {"auto", "never"}),
        chat_notes=_flag(settings["chat_notes"], "chat_notes"),
        ask_monthly_cap=float(settings["ask_monthly_cap"]),
        read_monthly_cap=float(settings["read_monthly_cap"]),
        annotation_authors=[str(name) for name in settings["annotation_authors"]],
        contact_email=str(settings["contact_email"]).strip(),
        library_proxy=str(settings["library_proxy"]).strip(),
        # Expanded now, so "~" means the HOME of this run (the tests use a fake one).
        downloads_folder=(Path(settings["downloads_folder"]).expanduser()
                          if str(settings["downloads_folder"]).strip() else None),
        theme=_choice(settings["theme"], "theme", set(THEMES)),
        mode=_choice(settings["mode"], "mode", set(MODES)),
        helper=_flag(settings["helper"], "helper"),
        cite_style=_choice(settings["cite_style"], "cite_style", set(cite.STYLES)),
    )


def _notes_folder(settings: dict, user: dict) -> Path | None:
    """Where the notes are. A file from before `notes_folder` names an Obsidian
    vault and a folder in it; saving the setting replaces the two (settings.py)."""
    if "notes_folder" not in user and "obsidian_vault" in user:
        vault = str(user["obsidian_vault"]).strip()
        return Path(vault).expanduser() / str(user.get("obsidian_folder", "refs")).strip("/") if vault else None
    # An empty setting must mean "off", not Path("") (the current folder).
    text = str(settings["notes_folder"]).strip()
    return Path(text).expanduser() if text else None


def from_toml_text(text: str) -> Config:
    """Parse and validate a TOML config string in memory (no temp file needed)."""
    return _build(tomllib.loads(text))


def load(config_file: Path | None = None) -> Config:
    """Build the Config from defaults, then the optional file, then environment.

    `config_file` reads another file instead of config_path() (settings.py
    uses it to check a change before saving it).

    Environment variables (used mainly by the tests):
      REFS_CONFIG        path to a config file other than ~/.config/refs/config.toml
      REFS_BASE_FOLDER   the base folder to use
      REFS_INDEX_DB      where to keep the SQLite index
    """
    # Optional user file: only the keys present there replace the defaults.
    config_file = config_file or config_path()
    user = None
    if config_file.is_file():
        with config_file.open("rb") as handle:
            try:
                user = tomllib.load(handle)
            except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
                raise SystemExit(f"{short_home(config_file)} cannot be read: {error}. Fix that line, or put back "
                                 f"the version before the last save, {config_file.name}.bak.") from None
    return _build(user)


def short_home(path: Path | str | None) -> str:
    """Format a path with `~` when inside the user's home directory."""
    if not path:
        return ""
    text, home = str(path), str(Path.home())
    if text == home:
        return "~"
    if text.startswith(home + "/"):
        return "~" + text[len(home):]
    return text


def _shared_folders(base: Path, state_dir: str) -> dict[str, str]:
    """The folders of shared collections in collections.json (collection.py),
    each with its collection's name, read directly: a missing or half-written
    file means none."""
    import json
    try:
        registry = Path(state_dir).expanduser() if state_dir.startswith("~") else base / state_dir
        entries = json.loads((registry / "collections.json").read_text()).get("collections") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {stored(str(e["folder"]), base): name for name, e in sorted(entries.items())
            if isinstance(e, dict) and e.get("shared") and e.get("folder")}


def not_set_up(cfg: Config) -> str | None:
    """Why refs cannot do its job yet, or None when it can. No folder is
    scanned until you choose your library folder."""
    if not cfg.set_up:
        return ("Not set up yet: no library folder. Run `refs init`, or open "
                "http://refs.localhost:8377 (or `refs serve --open`), to choose it.")
    return None


def _tags(settings: dict, key: str) -> list[str]:
    """The `fields` or `methods` list. A paper always has a field to go under."""
    value = settings[key]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SystemExit(f"config.toml: {key} must be a list of names.")
    names = subjects.clean(value)
    if key == "fields" and not names:
        raise SystemExit("config.toml: fields needs at least one name.")
    return names


def _choice(value: str, key: str, allowed: set[str]) -> str:
    """A setting that must be one of a few words; say so clearly if it is not."""
    if value not in allowed:
        raise SystemExit(f"config.toml: {key} must be one of {', '.join(sorted(allowed))}, not {value!r}.")
    return value


def _address(value: str) -> str:
    from . import local
    try:
        return local.clean_address(str(value))
    except ValueError as error:
        raise SystemExit(f"config.toml: ai_address: {error}.") from None


def _flag(value: bool, key: str) -> bool:
    """A setting that is on or off."""
    if not isinstance(value, bool):
        raise SystemExit(f"config.toml: {key} must be true or false, not {value!r}.")
    return value


def contact_email() -> str:
    """The email to show registries, if you chose to set one in config.toml."""
    config_file = config_path()
    try:
        with config_file.open("rb") as handle:
            return str(tomllib.load(handle).get("contact_email", "")).strip()
    except (OSError, tomllib.TOMLDecodeError):
        return ""
