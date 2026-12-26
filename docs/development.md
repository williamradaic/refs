# Developing refs

## Setup

```sh
git clone https://github.com/williamradaic/refs && cd refs
uv sync                                  # .venv with the dev tools
uv run pytest                            # the tests (no network, no real library)
uv run --isolated --no-project --with-editable . --with pytest pytest
                                         # the same with the newest dependencies: what `uv tool install`
                                         # gives people, as it does not read uv.lock
uv tool install --editable . --force     # the `refs` command, running this checkout
```

The `refs` command runs from its own environment. Code changes reach it
through the editable install (`refs service restart` to load them into the
background service); a new dependency in `pyproject.toml` needs the
`uv tool install` line again first.

The agent skill lives in `src/refs/skill/SKILL.md` (shipped with the package;
`extras/agent-skill/refs` links to it). For a skill that follows your edits,
link it instead of copying it, which `refs skill install` then leaves alone:

```sh
ln -s "$PWD/src/refs/skill" ~/.claude/skills/refs
ln -s "$PWD/src/refs/skill" ~/.codex/skills/refs
```

## Trying changes without touching your library

`uv run python tests/demo.py` serves a made-up library at `http://127.0.0.1:8765`,
in a temporary folder with its own settings and Downloads. It is the quickest way
to look at the page, on Linux too; `--empty` and `--setup` show the other starts.

`.claude/launch.json` defines four local servers:

| Entry | Port | What it serves |
|---|---|---|
| `refs` | 8377 | your real library and settings |
| `refs-dev` | 8378 | the same, without the folder watcher |
| `refs-demo` | 8381 | the made-up library of `tests/demo.py` |
| `refs-first-run` | 8380 | the same with `--setup`: the first-run screens |

The README screenshots in `docs/screenshots/` are 1440×860 captures at 2× of a
made-up library, taken with headless Chrome (deep links such as `#c=bets&w=<id>`
select the view). Never capture your real library for them. The folder holds only
what the README shows: a pull request's screenshots are added in one commit,
linked by that commit, and taken out in the next.

## Map of the code

| Module | Job |
|---|---|
| `brand.py` | the app's name on the page and in notifications (the rest is called refs) |
| `config.py` | settings: generic defaults, `~/.config/refs/config.toml`, environment |
| `settings.py` | the settings window's back end: its sections and settings, checks a change, writes it with tomlkit (comments kept) |
| `onboarding.py` | first run: library candidates, the folder survey, private-folder suggestions |
| `contexts.py` | folders → project (`Layout`: each folder in a watched one, shared folders) |
| `collection.py` | collections (projects): the registry, memberships on works, the collections folders stand for |
| `looks.py` | the icon and color of each collection: the choices, and what one gets without a choice |
| `librarybib.py` | `library.bib`, every work with its PDF and collections, rewritten by the watcher's process |
| `library.py` | the library folder: which copy is the library's, placing a PDF there under its canonical name (journaled) |
| `shared.py` | collections shared with coauthors: copies in their folders, recorded copies, `collect` (memberships + copies + index) |
| `inbox.py` | papers coauthors added to shared folders that the library lacks; taking them in |
| `folderimport.py` | importing any folder once: its papers, judged like Downloads, and copying the ticked ones |
| `annotations.py` | each copy's marks by author and date, flags, and the pull merge into the library copy |
| `keep.py` | which copy of a paper to keep (marks, version, place, name) and doing it: the Copies review |
| `access.py` | folders macOS or file permissions keep refs out of: telling that from an empty folder, and what to do about it |
| `storage.py`, `scan.py` | walk the watched folders, hash, reconcile with the index |
| `index.py`, `embed.py` | the SQLite index (a rebuildable cache) and semantic search |
| `fulltext.py` | search inside the PDFs: reading each page's text into the index (in the watching process, or `refs scan`), finding pages, picking the sentence |
| `bert.py` | the search model: downloading it, and running it with numpy (no inference package, whose Python and macOS versions would limit refs') |
| `pdf.py`, `pdfmarks.py` | the only places that open PDFs: reading text, marks and page images; adding marks |
| `extract.py`, `llm.py`, `resolve.py`, `pipeline.py` | reading a PDF: text and identifiers, the model's transcription, registry lookup, status |
| `works.py`, `records.py` | works (one per paper) and read records, the JSON files kept in the library |
| `safety.py` | daily copies of the records, damaged ones mended, a sync service's second copies combined |
| `appendices.py` | online appendices: recognising one, finding its paper, attaching and detaching by hand |
| `ingest.py`, `watch.py` | read new PDFs; follow the folders (FSEvents) |
| `providers.py` | the AI services: default models, prices, the shared chat completions client, checking keys |
| `local.py` | models on this Mac: finding LM Studio, Ollama or another server, and asking its models |
| `subjects.py` | the fields and methods papers are tagged with: ready-made lists by subject, economics first |
| `compare.py` | `refs compare`: effort levels and models scored against registry records |
| `notices.py` | retractions and corrections: the weekly check with Crossref (50 DOIs a request, in the watching process), `notices.json`, what you marked as seen |
| `budget.py` | the reading ledger, the monthly limit, approval of large batches |
| `reading.py`, `notes.py` | read status from your markup; your Markdown notes |
| `livebib.py` | project `.bib` files kept up to date (`bib_live`): adds missing papers, updates only entries refs wrote |
| `bib.py`, `bibkeys.py` | BibTeX; keys learned from project `.bib` files |
| `ris.py` | RIS files, read (for the batch importer) and written |
| `cite.py` | finished references in eight styles (APA, Chicago, AER, MLA, Vancouver, IEEE), as plain text and HTML |
| `journals.py` | journal titles as Vancouver and IEEE shorten them, from a table that `extras/journals/build.py` makes out of JabRef's lists |
| `bibfiles.py` | the PDFs a `.bib` or RIS file names: reading each program's way of writing them, finding them, copying them in |
| `batch.py`, `latex.py` | the batch importer: `.bib` and `.ris` files, links, reading lists; LaTeX accents and markup to Unicode |
| `zotero.py` | bringing in a Zotero library, once, during setup: reading its database, copying PDFs, drawing the highlights of its reader into the copies |
| `rename.py`, `organize.py` | tidy names, copies into a shared folder, new folders, identical files (journaled, undoable) |
| `downloads.py` | PDFs in ~/Downloads: which look like papers (read on this Mac, free), taking them into the library, trashing copies refs has |
| `capture.py` | quick add: reading links and identifiers, finding a PDF, the bookmarklet's key |
| `searches.py` | saved searches: their names and texts, in `searches.json` |
| `suggest.py` | what a search that found nothing probably meant ("mortage" for "mortgage") |
| `ask.py` | the model ranks a shortlist when local search is unsure |
| `doctor.py`, `agents.py`, `service.py`, `keys.py` | `refs doctor` and `uninstall`, the agent skill, the login service, the Keychain |
| `mcp_server.py` | `refs mcp`, the server chat apps start: its tools, and what they must never tell (`Shelf`) |
| `chatapps.py` | connecting chat apps to it: the extension for Claude, the settings of ChatGPT and Codex |
| `web/app.py`, `web/static/` | the local server and JSON API; the page (plain HTML, CSS and JavaScript, no build step; see [interface.md](interface.md)); `bookmarklet.html` builds the bookmarklet, `capture.html` is the window it opens |
| `web/undo.py` | what the page changed about papers, kept in memory so that it can be undone |
| `cli.py` | the `refs` command |
| `desktop/` | the trial desktop app (Electron), a window around the page; see its [README](../desktop/README.md) |

## How it identifies files

A file is its content (SHA-256 hash), not its path. One scan classifies every PDF:

| Situation | How it is recognised | Reported as |
|---|---|---|
| Same path, same size and time | no need to re-read | unchanged |
| New path, inode of a vanished path | the disk's own file ID survived | moved |
| New path, known content, old path vanished | hash | moved |
| New path, known content, old path still there | hash | copy |
| Same path, new content | hash; new version points to the old | modified |
| New path, inode of a vanished path, new content | moved, then edited between scans; new version points to the old | moved + modified |

## How metadata is produced

The rule: the model never authors a bibliographic fact.

1. `extract.py` reads the first three pages and any identifier printed on the
   first two (DOI, arXiv, NBER, SSRN, JSTOR).
2. `llm.py` has the chosen model transcribe kind, title, authors, year and venue as
   printed, and write a description and tags. It never sees the file name.
3. `resolve.py` looks the identifier up, or searches Crossref and OpenAlex for
   the transcribed title. A candidate is accepted only if the title is at least
   90% similar and at least half the printed authors appear; the right version
   is then chosen by year (published article vs working paper vs reprint).
   A registry that is offline, failing or over its limit raises
   `resolve.Unavailable`, which is not the same as "no record": the paper is
   marked pending and `ingest.look_up_again` retries it, hourly from the watcher.
4. `pipeline.py` assigns a status (README, "The record status") and saves one
   record per file hash.

Without an API key, `pipeline.by_identifier` replaces steps 2 and 3: it looks up
each printed DOI, arXiv or NBER number and keeps a record only if its title opens
the document with one of its authors nearby (so a cited DOI, a comment or a
syllabus is not mistaken for the paper). The number arXiv stamps in the margin of
page 1 is the PDF's own, so there two matching authors are enough: a title that
changed between versions gives `needs-review`, or `verified` when the published
record has the printed title. The record says `identified_by:
"identifier"`, and `refs process` reads it again once there is a key. A PDF that
matches nothing gets no record; the `lookups` table remembers that it was tried.

Known gap: many pre-2000 articles (old *AER* issues on JSTOR, for instance)
have no usable registry record and end as extracted or needs-review.

### Appendices

A work file lists its appendices apart from its `files`, in `appendices`
(content hash → label, who filed it). So whatever goes through `files` (the
record, the copies review, read status) never sees them. The index gives an
appendix's row the paper's `work_id` and its label in `files.appendix`: **a query
on `files.work_id` that means the paper itself needs `appendix IS NULL`**. An
appendix has no search row; its file name and your highlights in it are part of
the paper's. `works.sync` files the ones `appendices.detect` recognises; one that
is already a work by itself is left there, and the page offers to attach it.
`user.not_appendices` holds the files you said are not appendices.

### Chat apps

`mcp_server.py` uses the official Python SDK, which speaks both the protocol of
July 2026 and the older one that most apps still start with. To try the tools
without a chat app: `npx @modelcontextprotocol/inspector uv run refs mcp`. Two
rules for a new tool: get papers from `Shelf` only, since that is where private
folders are left out, and do not let it change or fetch anything, since the text
of a paper can carry instructions to the AI reading it.

## Where things live

| What | Where |
|---|---|
| Settings | `~/.config/refs/config.toml` (`.bak` = the version before the last save) |
| Index (rebuildable cache), the text of the PDFs (about 120 MB per 1,000 papers), search vectors, AI answers, reading ledger | `~/Library/Application Support/refs/index.db` |
| Daily copies of the records, messages about them | `~/Library/Application Support/refs/copies/<library>/` |
| Search model (about 130 MB, downloaded once), registry cache | `~/Library/Caches/refs/` |
| Works, read records, rename journal, `review.json`, `collections.json`, `searches.json`, `notices.json`, `library.bib`, annotation backups (synced) | `.refs/` in the library folder, or `state_dir` |
| Reading notes | `<notes_folder>/<citekey>.md` (`obsidian_vault` and `obsidian_folder` in older settings files are still read) |
| AI service keys (one each), OpenAlex key (optional) | macOS Keychain, item `refs` |
| Login service, log | `~/Library/LaunchAgents/com.williamradaic.refs.plist`, `~/Library/Logs/refs.log` |

The JSON files in the library carry a data version (`"schema"`,
`records.SCHEMA`). Raise it when their shape changes in a way an older refs
would get wrong, and teach `records.read_json` to upgrade older files. refs
never overwrites a file from a newer version (`records.NewerData`), so an old
copy on a second Mac cannot undo a newer one's data. The index has its own
`SCHEMA_VERSION` and is simply rebuilt when it changes.

## Keeping records whole

Several things change a work file at once: two requests from the page, a scan,
the command line, another Mac. Nobody holds a lock while it thinks. Instead
`records.read_json` returns a `Loaded` dict that remembers the text it was read
from, and `records.write_json` takes the folder's lock, reads the file again,
and combines both changes (`records.merge`) if it is not that text any more.
So change a work you got from `works.load_one` or `load_all`, or a
`copy.deepcopy` of one; `{**work}` and `dict(work)` forget what was read, and
overwrite. Pass `new=True` for a record you just made.

- A file that is there but cannot be parsed is never treated as missing.
  `records.state` tells damaged, arriving and unreadable apart; while any work
  file cannot be read, `works.sync` makes no new works.
- A new work's id comes from its first PDF's hash (`works.new_id`), so two Macs
  make the same record. Two works that list one PDF are joined
  (`works._join_twins`), the older one staying.
- `versions` on a work ties an annotated PDF to the version that was read, so a
  new index finds it. Without it, the opening text does (`scan._recognise`).
- Every rename, move and copy goes through `rename.relocate`, which writes the
  journal first, and every new file through `storage.write_file`, `copy_file` or
  `move_file`, which never leave half a file.

## Collections

The code and the files say "collection" for what the page, the command and the
docs call a project. A work's collections are two lists, merged wherever they are shown:

- **explicit**, `user.collections` in the work file: what you put it in. Kept
  apart from `tags` (the model's fields and topics) and `user.tags` (free tags,
  from Zotero).
- **from folders**: each PDF's context (`contexts.py`) stands for a collection
  of the same name, `collection.implicit()` (`Research/bets` → `bets`
  when `Research` is watched). They cannot be removed except by moving the file.

`index.refresh_derived` writes the merged list, per work, into
`files.collections` (an added column, so no rebuild), and the `#name` /
`collection:` / `project:` filters read it (`course:` still works too); a
parent matches its parts. A page or CLI change updates the column at once
(`index.update_collections`), without a scan. `collections.json` (the
registry) holds only details: folder, shared, `bib_file`, order, look. A name
can have members without an entry. Until December 2026 a collection was a
project or a course with a term; `collection.load` reads a course as a project.

`library.bib` runs in the watching process only (one per Mac): the watcher
pokes it after every pass (the first one, at start, fills the index), the page after any edit, and it
compares a fingerprint of the work files once a minute for changes from the
command line or another Mac. The `file` field is JabRef's `:path:PDF` with a
path relative to the .bib; the PDF is the copy in the library
folder when there is one.

The same thread keeps the projects' own `.bib` files that ask for it
(`livebib.py`), also when one of them changed (a `git pull`). What refs wrote in
each is in `live-bib.json`, next to the index: digests of each entry's last
texts. An entry whose text is not one of them was edited, and is left alone.

### The library folder, the other folders, stored paths

`cfg.watched` is what is indexed: `library`, `other_folders` and the folders of shared
collections (read from `collections.json` when the settings load; the server
reloads them when the registry changes them).
`index.search` puts the library folder's copy first in every result's locations.

The index and the records name a file by its path from `cfg.base`, the folder that
holds the library folder, or as `~/...` or in full when it is elsewhere. Always go
through `cfg.absolute` and `cfg.relative`. `state_dir` and `base_folder` are written
to the settings file only when they are not the usual ones: for a library whose
records are beside the library folder instead of in it (older ones), so that
nothing has to move. `config._new_names` reads the settings of that time.

Per file the index also keeps `marks_by` (everyone's marks by author) and
`marks_latest`; files counted before those columns existed are counted again
once. Raise `highlights.VERSION` when quotes are read differently: every marked
PDF is then read again at the next scan.

### PDF packages

PDFium (`pypdfium2`) reads and pypdf writes, both under permissive licences like
refs' own. PyMuPDF, used before, is AGPL: do not bring it back, in the tests
either. PDFium allows one thread at a time, so open PDFs only with `pdf.open`,
and do nothing slow inside its `with` block. A PDF its publisher protected is
read but never written to: marks from Zotero then stay in the paper's record,
and a pull is refused. `tests/pdfs.py` makes PDFs for the tests.

## Calibration

Several numbers were set on the author's library and may want revisiting on
others: the similarity cut-offs for semantic search and for asking
(`index.py`, `ask.py`, with the small model), the read-status thresholds
(`reading.py`), the private-folder name patterns (`onboarding.py`), and the
abbreviations a search expands (`query.py`, only when the fields are economics, `subjects.economics`).

## The bookmarklet

Publishers turn refs' own requests away (OUP answers 403) or answer with a
paywall page, while the browser is signed in and on the library's network. So
the bookmarklet does the reading in the page: the `citation_*` meta tags, and
`fetch` of `citation_pdf_url` with your cookies (same site only; a PDF that
redirects to another site, as OUP's does, is refused by the browser). It
opens `/capture` and hands the result over with `postMessage` once that window
says it is ready. Only when the window does not answer (a blocked popup, or a
site that cuts the link) does the page send the PDF to refs itself, and then
Chrome first asks to allow local network access. `/api/capture` starts `refs add` at once only with the key
built into the bookmarklet (`capture.token`, one per Mac, next to the index):
any website can open the window, none can read your bookmarks. Without the key,
or without a message (a site whose Cross-Origin-Opener-Policy cuts the link),
the window falls back to adding the address after Enter. With a library proxy
set, a paywall answer sends the page's tab through it.

The built-in browser pane of the Claude app cannot open popups, so it only
exercises that fallback; the handover itself is tested by calling the capture
page's `fromBookmarklet` with a message (tests/test_capture.py covers the API).
