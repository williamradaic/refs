"""Settings: where Dropbox is, which folders to scan, and what to leave alone.

Defaults live in this file and are generic: nothing here assumes one person's
folders. To change one, create `~/.config/refs/config.toml` and set only the
keys you want to override, for example:

    roots = ["phd", "papers-dump", "Theory Reading Group"]

The lists that keep files away from the app (exclude_paths, ignore_dirs,
no_llm, no_rename) are the exception: entries in the file are added to the
defaults, never in place of them.

All folder settings are written relative to the Dropbox root (never as
`/Users/...`), so the same settings work on another Mac or on a server.
"""

from __future__ import annotations

import os
import pwd
import tomllib
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from . import cite, contexts, providers, subjects


def _macos_full_name() -> str:
    """This Mac account's full name ("Jane Doe"), which Preview writes as the
    author of your highlights and notes. "" if the account has none."""
    try:
        return pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
    except (KeyError, OSError):
        return ""


# --- Defaults ---------------------------------------------------------------

DEFAULTS: dict = {
    # Folders (relative to the Dropbox root) that are scanned for PDFs. None
    # until you choose: refs never guesses which of your folders hold papers.
    # The folders of shared collections (collections.json) are watched too.
    "roots": [],
    # Inboxes: folders refs lists but does not index (course folders, a course
    # site's sync folder). The Inbox view shows the papers in them that the
    # library lacks, to take in with their course filled in.
    "inboxes": [],
    # The quick-add folder: the one place the app is allowed to rename freely.
    "dump": "papers-dump",
    # Where the app keeps its own record files inside Dropbox. Never scanned.
    "state_dir": ".refs",
    # Folders left out entirely, e.g. visa, immigration and insurance paperwork:
    # not references, and they must never reach an index or an LLM. Single
    # files can be listed too (say, a transcript inside a course folder).
    "exclude_paths": [],
    # Folder names skipped everywhere (compared case-insensitively). Figure
    # folders hold plots, not documents; `_versions` holds old synced copies.
    "ignore_dirs": [
        ".git", ".claude", ".venv", "node_modules", "__pycache__",
        "_versions", "fig", "figs", "figures",
    ],
    # Path prefixes whose contents are never sent to an LLM (confidential).
    "no_llm": [],
    # Folder names whose files the app must never rename (managed by other
    # tools; Overleaf's Dropbox sync is the common one).
    "no_rename": ["overleaf"],
    # What the folder watcher (part of `refs serve`) reads when a new PDF
    # appears: "all" = new PDFs anywhere under the roots (about $0.001 each),
    # "dump" = only those saved into the dump, "none" = keep the index current
    # but leave reading to `refs process`. Renaming happens only in the dump.
    "auto_process": "all",
    # Project .bib files whose citation keys refs learns (bibkeys.py), so a
    # paper cited as `BLP95` in a project is found by that key too. Read only.
    # "~/..." or "/..." = a path on this Mac; anything else = inside Dropbox.
    # `**` = any depth. List your own projects' files, not course ones: a
    # course's .bib holds someone else's keys.
    "bib_files": [],
    # How folders become courses and projects (contexts.py). "folders": each
    # folder directly inside a watched folder is one. "phd": phd/coursework/
    # <term>/<course>, phd/research/<project>, ... Rules in `contexts` are
    # tried first, e.g. ["Classes/{term}/{course}", "Research/{name}"].
    "layout": "folders",
    "contexts": [],
    # Folder names whose PDFs are course material (slides, handouts synced
    # from a course website), not papers, whatever their names suggest.
    "material_dirs": [],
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
    # "openai", "google" or "openrouter", on your own key for it.
    "ai_provider": providers.DEFAULT,
    # A model of that service. "" = the small, cheap one refs picks for it.
    "ai_model": "",
    # How hard the model thinks, "low", "medium" or "high": more costs more and
    # takes longer. `refs compare` measures the difference on your own papers:
    # with Haiku 5.5, all three levels got 20 of 20 titles and author lists right.
    "read_effort": "low",
    "ask_effort": "low",
    # Asking the model (ask.py) to rank candidates for a search that reads like a
    # description ("IO paper on ice cream"). "auto" = only when the local
    # results look unsure, or when the query starts with "?"; "never" = never.
    "ask": "auto",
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
    # UC Berkeley: "https://libproxy.berkeley.edu/login?qurl=". "" = none.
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
    # The citation style that `c` copies on the page: "apa", "chicago" or "aer" (cite.py).
    "cite_style": "apa",
}

THEMES = {"paper-orange": "Paper orange", "paper-blue": "Paper blue", "bondi": "Bondi", "harbor": "Harbor"}
MODES = ("auto", "light", "dark")

# Settings that only the page uses: changing them needs no scan of the folders.
PAGE_ONLY = ("theme", "mode", "helper", "cite_style")


# Settings whose config.toml values are added to the defaults instead of replacing them.
PROTECTIVE = ("exclude_paths", "ignore_dirs", "no_llm", "no_rename")


@dataclass(frozen=True)
class Config:
    """Resolved settings for one run of the program."""

    dropbox_root: Path          # absolute, symlinks resolved
    index_db: Path              # local SQLite index (rebuildable cache)
    roots: list[str] = field(default_factory=list)
    inboxes: list[str] = field(default_factory=list)
    # Folders of collections shared with coauthors (collections.json), watched
    # like roots, and the collection each belongs to. Read when the settings load.
    shared_folders: list[str] = field(default_factory=list)
    shared_collections: dict[str, str] = field(default_factory=dict)   # folder -> name
    dump: str = "papers-dump"
    state_dir: str = ".refs"
    exclude_paths: list[str] = field(default_factory=list)
    ignore_dirs: frozenset[str] = frozenset()
    no_llm: list[str] = field(default_factory=list)
    no_rename: list[str] = field(default_factory=list)
    auto_process: str = "all"
    bib_files: list[str] = field(default_factory=list)
    layout: str = "folders"
    contexts: list[str] = field(default_factory=list)
    material_dirs: list[str] = field(default_factory=list)
    notes_folder: Path | None = None     # None = notes are off
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    fields: list[str] = field(default_factory=lambda: list(DEFAULTS["fields"]))
    methods: list[str] = field(default_factory=lambda: list(DEFAULTS["methods"]))
    ai_provider: str = providers.DEFAULT
    ai_model: str = ""          # "" = the service's default (providers.py)
    read_effort: str = "low"
    ask_effort: str = "low"
    ask: str = "auto"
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
        """Turn a Dropbox-relative path into a real path on this machine."""
        return self.dropbox_root / rel

    @cached_property
    def watched(self) -> list[str]:
        """Every folder refs indexes: the roots, plus each shared collection's
        folder that is not inside one of them already."""
        root_prefixes = tuple(r.rstrip("/") + "/" for r in self.roots)
        root_set = set(self.roots)
        extra = [f for f in self.shared_folders
                 if f not in root_set and not f.startswith(root_prefixes)]
        return list(dict.fromkeys([*self.roots, *extra]))

    @cached_property
    def _watched_match(self) -> tuple[frozenset[str], tuple[str, ...]]:
        clean = [r.strip("/") for r in self.watched]
        return frozenset(clean), tuple(r + "/" for r in clean if r)

    def is_watched(self, rel: str) -> bool:
        """Is this library-relative path (a file or a folder) inside a watched folder?"""
        rel = rel.strip("/")
        exact, prefixes = self._watched_match
        return rel in exact or rel.startswith(prefixes)

    @cached_property
    def _no_llm_match(self) -> tuple[frozenset[str], tuple[str, ...]]:
        clean = [p.rstrip("/") for p in self.no_llm]
        return frozenset(clean), tuple(p + "/" for p in clean if p)

    def is_confidential(self, rel: str) -> bool:
        """True if `rel` is inside a no-LLM (confidential) folder."""
        if not self.no_llm:
            return False
        exact, prefixes = self._no_llm_match
        return rel in exact or rel.startswith(prefixes)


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
            # end up as the same string. Every stored path is relative to this.
            return candidate.resolve()
    return None


def _library_root(watched: list[str]) -> Path:
    """No library folder set: Dropbox if there is one. Before setup (nothing
    watched yet) your home folder stands in, so refs starts and onboarding can
    ask; once folders are watched, a missing library is an error, because
    scanning the wrong folder would make the whole library look deleted."""
    found = find_dropbox()
    if found is not None:
        return found
    if not watched:
        return Path.home().resolve()
    raise SystemExit(
        "Could not find the library folder (no Dropbox found). Set it on the settings page, "
        "or add `dropbox_root = \"/path/to/folder\"` to ~/.config/refs/config.toml."
    )


def config_path() -> Path:
    """Where your settings file is: ~/.config/refs/config.toml, or REFS_CONFIG."""
    return Path(os.environ.get("REFS_CONFIG", Path.home() / ".config" / "refs" / "config.toml"))


def _build(user: dict | None = None) -> Config:
    """Build a Config from DEFAULTS merged with an optional parsed TOML dict."""
    settings = dict(DEFAULTS)
    if user:
        merged = dict(user)
        # Lists that protect files only ever grow: what config.toml lists is
        # added to the defaults, so excluding one more folder there can never
        # quietly un-exclude the default ones.
        for key in PROTECTIVE:
            if key in merged:
                merged[key] = list(dict.fromkeys([*DEFAULTS[key], *merged[key]]))
        settings.update(merged)

    root_setting = os.environ.get("REFS_DROPBOX_ROOT") or settings.get("dropbox_root")
    dropbox_root = (Path(root_setting).expanduser().resolve() if root_setting
                    else _library_root(list(settings["roots"])))

    # The index is a cache and stays OUT of Dropbox: syncing a live SQLite file
    # between machines corrupts it.
    index_setting = os.environ.get("REFS_INDEX_DB") or settings.get("index_db")
    index_db = (
        Path(index_setting).expanduser()
        if index_setting
        else Path.home() / "Library" / "Application Support" / "refs" / "index.db"
    )

    shared = _shared_folders(dropbox_root / settings["state_dir"] / "collections.json")
    return Config(
        dropbox_root=dropbox_root,
        index_db=index_db,
        roots=list(settings["roots"]),
        inboxes=[str(f).strip("/") for f in settings["inboxes"]],
        shared_folders=sorted(shared),
        shared_collections=shared,
        dump=settings["dump"],
        state_dir=settings["state_dir"],
        exclude_paths=list(settings["exclude_paths"]),
        ignore_dirs=frozenset(name.lower() for name in settings["ignore_dirs"]),
        no_llm=list(settings["no_llm"]),
        no_rename=list(settings["no_rename"]),
        bib_files=list(settings["bib_files"]),
        layout=_choice(settings["layout"], "layout", set(contexts.PRESETS)),
        contexts=_rules(settings["contexts"]),
        material_dirs=[str(name) for name in settings["material_dirs"]],
        notes_folder=_notes_folder(settings, user or {}),
        auto_process=_choice(settings["auto_process"], "auto_process", {"all", "dump", "none"}),
        embedding_model=str(settings["embedding_model"]),
        fields=_tags(settings, "fields"),
        methods=_tags(settings, "methods"),
        ai_provider=_choice(settings["ai_provider"], "ai_provider", set(providers.PROVIDERS)),
        ai_model=str(settings["ai_model"]).strip(),
        read_effort=_choice(settings["read_effort"], "read_effort", set(providers.EFFORTS)),
        ask_effort=_choice(settings["ask_effort"], "ask_effort", set(providers.EFFORTS)),
        ask=_choice(settings["ask"], "ask", {"auto", "never"}),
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
      REFS_DROPBOX_ROOT  Dropbox folder to use
      REFS_INDEX_DB      where to keep the SQLite index
    """
    # Optional user file: only the keys present there replace the defaults.
    config_file = config_file or config_path()
    user = None
    if config_file.is_file():
        with config_file.open("rb") as handle:
            user = tomllib.load(handle)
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


def _shared_folders(registry: Path) -> dict[str, str]:
    """The folders of shared collections in collections.json (collection.py),
    each with its collection's name, read directly: a missing or half-written
    file means none."""
    import json
    try:
        entries = json.loads(registry.read_text()).get("collections") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(e["folder"]).strip("/"): name for name, e in sorted(entries.items())
            if isinstance(e, dict) and e.get("shared") and e.get("folder")}


def not_set_up(cfg: Config) -> str | None:
    """Why refs cannot do its job yet, or None when it can. With the generic
    defaults no folder is scanned until you choose some."""
    if not cfg.roots:
        return ("refs is not set up yet: no folders to watch. Run `refs init`, or open "
                "http://refs.localhost:8377 (or `refs serve --open`), to choose them.")
    return None


def _rules(texts: list[str]) -> list[str]:
    """`contexts` rules, checked now so a typo is reported at once, by name."""
    for text in texts:
        try:
            contexts.Rule.parse(str(text))
        except contexts.RuleError as error:
            raise SystemExit(f"config.toml: contexts: {error}.") from None
    return [str(text) for text in texts]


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
