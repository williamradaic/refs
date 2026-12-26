# refs

A local-first, research-first reference manager for macOS that sits on top of the folders you already sync — Dropbox, iCloud Drive, Google Drive, OneDrive, or any local directory.

`refs` gives you one clean library folder for your PDFs, flexible projects (including shared coauthor folders), registry-verified metadata, hybrid keyword + local semantic + LLM search, Markdown notes in any folder (Obsidian included), searchable PDF highlights, LaTeX/BibTeX workflows, and native support for coding agents (Claude Code, Codex).

- **Your files stay yours**: plain PDFs on disk, human-readable JSON records synced alongside them, a rebuildable local index, and a live `library.bib` export. Zero lock-in.
- **Research-first workspaces**: every project gets its own workspace with reading progress, status filters, BibTeX append, batch import, and shared coauthor folder sync.
- **Keyboard-driven local web UI** at `http://refs.localhost:8377`, paired with a fast CLI (`--json` ready).

![The refs library: sidebar with projects and review queues, the list of papers with their reading marks, journals and projects, and the details of the selected one](docs/screenshots/library.png)

> **A name on trial.** The app's window now calls itself **Lampion**, with its own logo. Only what you see there has changed: the command, the package, this repository, the settings and your files are still `refs`.

`refs` runs on macOS. It was built by an economist for economists — its working-paper workflows and search abbreviations reflect economics — though any academic PDF library works, and the fields and methods it tags papers with [are yours to choose](#fields-and-methods).

---

## Why `refs`?

Academic reference management usually forces an uncomfortable trade-off:

- **Traditional reference managers** (Zotero, Mendeley, Paperpile) trap PDFs inside opaque internal databases or fight with the tools you actually use: Dropbox/iCloud sync, Preview or iPad PDF annotation, Obsidian vaults, shared coauthor folders, and hand-maintained Overleaf `.bib` files.
- **Plain folders** give you full ownership and easy access across devices, but break down as soon as a paper belongs to two projects, filenames stay cryptic (`1-s2.0-S0014292123001234-main.pdf`), you lose track of what you read or highlighted, or you remember an idea (*"that IO paper on ice cream"*) rather than an author's name.

On top of that, everyday academic workflows have quirks that most managers ignore:
- Papers enter your library as NBER working papers, arXiv preprints, SSRN postings, or job market papers and get published in a journal years later.
- Publishers block automated PDF downloaders while your browser is already signed in through your university library proxy.
- Coauthors drop and annotate PDFs in shared Dropbox folders.
- `~/Downloads` and old folders mix real papers with slides, problem sets, and receipts.
- Coding agents (Claude Code, Codex) increasingly help with literature reviews and LaTeX writing, and need trustworthy, structured access to *your* library and project citation keys.

`refs` is built around those realities.

---

## Design & Architecture Philosophy

### 1. One canonical library, many projects (research-first)
Every paper you care about lives **once** in your library folder (`papers-dump`, unless you choose another) under a tidy canonical filename (`surname-year-short-title.pdf`). Projects are lightweight (with nested parts such as `thesis/tax-salience`): a paper you are writing, a course, a reading group, not competing folders. A paper can belong to any number of projects without duplicating files.

Folders still play two explicit roles where they actually help:
- **Shared coauthor folders**: Marking a project as *shared* automatically keeps recorded copies in that Dropbox folder for your coauthors, watches for papers they add, and tracks annotations across copies.
- **Other folders**: If you also keep papers elsewhere on your Mac, `refs` can list them from where they are. Each folder directly inside one is a project (see [Folders](#folders)).

Everything else stays out until you bring it in. `~/Downloads`, and any folder you pick with *File → Import a folder…*, are searched on your Mac for PDFs that look like papers, and you tick the ones to take.

`refs` is for papers, books and chapters. Any other PDF in your folders stays where it is and out of the list; *Not papers* in the sidebar shows what was set aside. Support for coursework materials is [on the roadmap](docs/roadmap.md).

### 2. Zero lock-in: plain files, portable state, rebuildable cache
`refs` separates durable user state from disposable indexes:

| Layer | Location | Role |
|---|---|---|
| **Your PDFs** | Your library folder (Dropbox, iCloud, etc.) | Plain files you can open in Preview, annotate on an iPad, or browse in Finder. |
| **Synced records** | `<library>/.refs/` | Small, versioned JSON files per work (`works/`), read records, `collections.json`, undo journal, annotation backups, and a continuously updated `library.bib`. Syncs across Macs: changes made on two Macs at once are combined, and older versions never overwrite newer schemas. |
| **Daily copies** | `~/Library/Application Support/refs/copies/` | A copy of the records, made once a day on this Mac: the last 7 days, then one a week for 8 weeks (`refs backups`). |
| **Reading notes** | Any folder you choose, such as one in an Obsidian vault (`<citekey>.md`) | Standard Markdown with YAML front matter. |
| **Local index** | `~/Library/Application Support/refs/index.db` | Fast SQLite FTS5 index, semantic vectors, cached highlights, and reading ledger — purely a rebuildable cache. |

If you stop using `refs` tomorrow, every PDF has a clean filename, every note is a plain Markdown file, and `library.bib` carries your full library with JabRef/Zotero-compatible `file` and `keywords` (projects) fields.

### 3. Content-addressed files vs. intellectual works
`refs` distinguishes a **file** (identified by its SHA-256 content hash and disk inode) from a **work** (one intellectual paper with a permanent, immutable citekey).
- Move, rename, or highlight a PDF — even offline or on an iPad — and `refs` reconciles it by inode or hash without losing its metadata, projects, notes, or reading history.
- Multiple copies (e.g., your library copy and a shared coauthor copy, or a working paper alongside its published article) attach cleanly to the same work.

### 4. The reliability rule: *the model never authors a bibliographic fact*
LLMs are great at reading messy PDF title pages and summarizing papers, and terrible at hallucinating DOIs or page numbers. `refs` enforces a strict division of labor:
1. **Local extraction** reads the text of the first three pages (or an image of page 1 for scans) and any printed identifiers (DOI, arXiv, NBER, SSRN, JSTOR).
2. **A small AI model** (Claude Haiku unless you choose [another](#choosing-the-ai-service)) transcribes what is printed, classifies the document kind, and writes a short summary and field/method tags. It is deliberately blind to the filename so the filename remains an independent check.
3. **Crossref & OpenAlex** supply the authoritative bibliographic record, accepted only if the title is at least 90% similar and at least half the printed authors match, selecting the right version by year. Without an API key, step 2 is skipped: a paper is identified only by a printed DOI, arXiv or NBER number whose registry record matches the title and an author at the top of the PDF (an arXiv PDF whose title has changed since is matched by its authors, and marked for review if no published record confirms it), and it gets no summary or tags.
4. **Explicit provenance**: Every record says where it comes from (verified, confirmed, extracted, needs review), and one that needs a look is flagged in the list, so you always know how much to trust a citation before putting it in a draft.

### 5. Local-first, fast, and scriptable
The web interface is served strictly on `127.0.0.1` (`http://refs.localhost:8377`) using plain HTML, CSS, and modular ES modules with no frontend build step, full keyboard navigation, and URL hash routing (Back/Forward, reload persistence, and deep links to any work or collection). Everything is equally accessible from the `refs` CLI with `--json` output for scripts and coding agents.

---

## Key Features

### Project workspaces
Open any project from the sidebar to enter its dedicated workspace:

![A project: its name, icon and color, reading progress, filters, Export and Cite all](docs/screenshots/project.png)

- **Progress & quick filters**: See how much you have read at a glance, and narrow the list with one click (*All*, *Queued*, *Unread*, *Read*).
- **Workspace actions**: *Export* (BibTeX, a `.bib` or RIS file, append to its `.bib`, open its folder), *Cite all* in any style, *Add a paper…* and *Import a list…* in its right-click menu, and *Open 5 at the library* (to quickly grab paywalled stubs through your university library proxy).
- **Flexible hierarchy & sidebar**: Nest projects with slashes (`thesis/tax-salience`, automatically included in `thesis`), or drag one project onto another; fold a project to hide its parts. Pin favorites to *Pinned*, drag to reorder projects, sort sections (custom order, A–Z, newest, recently used, or size), fold or hide sections, and act on anything via right-click menus (or `.` on the highlighted paper). Pinning, ordering, and hidden state sync via `collections.json`.

### Capture: 1-click PDF bookmarklet, quick add & resilient batch import
- **1-click PDF bookmarklet** (`/bookmarklet` → drag **+ Lampion** to your bookmarks bar): Works on both open PDFs (native browser PDFs, publisher viewers like Wiley/Econometrica, Chicago/JPE, T&F, AEA, OUP, ScienceDirect, SSRN, arXiv, NBER, signed CDNs, and library-proxy sessions) and article pages. It reads the PDF straight from your browser's own authenticated session/cache and uploads it directly into your library folder — no downloading to `~/Downloads`, no hitting Enter, resilient to COOP/CSP/popup blockers. On a paywalled article page with a **library proxy** configured in settings (e.g., `https://libproxy.example.edu/login?qurl=`), it reopens the page through your proxy. A sticky *into* field remembers your target project during a literature review.
- **Quick add & drag-and-drop**: Press `a` (or run `refs add`) and paste a URL, DOI, arXiv ID, or NBER number; add `#project` (Tab-completed) to file immediately, or press `Shift+Enter` to also queue it. Drag PDFs onto the page (or drop them into your library folder from Finder/iPad/Dropbox) and the watcher picks them up automatically. Paywalled papers are saved without a PDF, marked *No PDF*, that attach automatically once the PDF arrives.
- **Online appendices**: An online appendix or journal supplement (*"Supplement to …"*, *"Online Appendix"*, *"Internet Appendix"*) is filed with its paper, marked `+ App.` in the list, and never counted as a copy, a version, or a paper of its own. `refs` recognises one from its first page and finds the paper it belongs to (saving that paper without a PDF if you do not have it yet). Add one yourself under *Appendix* in the Overview tab (drop, choose, or paste a PDF link) or with `refs add <pdf> --appendix-of <paper>`; open it with `A`; and turn an existing entry into one with *Appendix of…*. Your highlights in it are searchable through the paper.
- **Resilient batch importer** (*Import a list…* in the File menu): Paste or drop a `.bib` or `.ris` file, a list of DOIs/URLs/arXiv/NBER IDs, or a plain-text syllabus reading list (with optional AI parsing for messy syllabi):
  1. **Parse** entries and section/week headings (into parts of the project).
  2. **Preview & reconcile** against your existing library and Crossref/OpenAlex first — papers you already own are matched and simply tagged into the target project (zero duplicates).
  3. **Commit** immediately: entries a registry confirms are `verified`, the others stay as your file has them, marked `imported`. Your file's citation keys are kept (as a second key when the paper is already in `refs`), so existing `\cite` commands keep working. Reliable open-access PDFs (arXiv, NBER, OpenAlex OA, direct PDFs) download in the background, while paywalled papers enter as clean `no pdf` stubs ready for batch proxy capture.
  4. **Keep your PDFs**: when the file names PDFs that are on your Mac (as exports from JabRef, Zotero, Mendeley and BibDesk do), `refs` copies them into the library with their papers, under tidy names. If they have moved, or the file has only part of the path, choose the folder they are in. The originals are not changed, and PDFs in private folders are left out.
- **Downloads** (*Triage → Downloads*): Scans `~/Downloads` on your Mac (for free) to tell papers from receipts, tickets, and slides. Move or copy the ones you tick straight into the library, and safely **trash** `~/Downloads` copies whose exact bytes are already in `refs`.
- **Import a folder** (*File → Import a folder…*): Brings in an old project, a course's files, or another computer's folder, once. `refs` finds the papers in it, however deep, ticks the likely ones, and copies them into the library, into any project you name. The folder itself is not changed and not watched afterwards.

### Hybrid search
Search starts instant and free, escalating to the AI only when needed:

![A search for “behavioral defaults”: the papers found, with the best match first](docs/screenshots/search.png)

| Tier | What it searches | Cost |
|---|---|---|
| **Words (FTS5)** | Prefix-matches every word across title, authors, initials (`blp`), citekeys, project `.bib` keys, filenames, personal & auto tags, summaries, your notes, and **extracted PDF highlights**. In an economics library, abbreviations (`IO`, `PF`, `RDD`, …) expand to their spelled-out fields. | Free |
| **Inside the PDFs** | The text of every page. Papers that have all the words on one page are listed after the others, each with the sentence and its page; `Enter` opens the PDF there, and the details panel lists the other places. Read once per PDF in the background, on your Mac, private folders included, and never sent anywhere. Scans without a text layer cannot be searched. | Free |
| **Meaning (local)** | On-device embedding model matches descriptions against titles, tags, summaries, notes, and highlights — so *"frozen desserts"* finds an ice-cream demand paper. | Free |
| **AI rerank** | Ranks ~40 local candidates and explains *why* each fits. Triggered only when you press Enter on a natural-language description and local results look unsure, or explicitly via `?` / `refs ask`. | ~$0.0005 (capped at \$1/mo) |

Put words in quotes to find them exactly as they stand (`"selective labels"`). Combine free text with structured filters: `#project` (or `project:`), `area:`, `in:`, `kind:`, `year:`, `author:`, `tag:`, `status:`, `read:` (`unread`, `reading`, `skimmed`, `read`), `queued:` (`yes`, `no`), `has:appendix`, `has:retraction`, `has:correction`. Years take ranges: `year:2010-2015`, `year:2010-`, `year:>2015`. A minus leaves something out: `-survey`, `-"field experiment"`, `-author:smith`, `-#thesis` (it looks at a paper's details, not inside its PDF). If a search finds nothing because of a slip of the keyboard, refs suggests what you probably meant.

**Saved searches**: *Save…* over the results keeps a search in the sidebar, under *Searches*, with the number of papers it finds now. The project, tag or reading status that was open is saved with it, as filters. Click one to search again, change it and save it in its place, drag to reorder, and right-click to edit or delete. Saved searches sync with your library, and follow a project that is renamed.

### Reading status, reading log, queue & searchable PDF highlights
- **4-state reading cycle** (`r`): `unread` (`○`) → `skimmed` (`◔`) → `reading` (`◐`) → `read` (`●`). Manual choices always win; otherwise `refs` detects reading progress automatically from your own PDF highlights, underlines, notes, and ink (marks on ≥30% of pages and ≥5 pages → *read*; ≥2 pages → *reading*; books >150 pages cap at *reading*). Configure your annotation author names under Settings (*"find names in my PDFs"*) so an instructor's or coauthor's markup never counts as yours.
- **Reading log**: Record multiple reads or re-reads on any paper with date, depth (`read`, `skimmed`, `reading`), the project it was for, and a 1-line takeaway.
- **Reading queue with intent**: Press `q` to toggle the queue, or `Q` to queue with a 1-line reason (*"why did I queue this?"*). Tie queued papers to a project (`--for`), pin top priorities to **★ up next**, and let papers leave the queue automatically once read.
- **Standalone searchable PDF highlights**: `refs` extracts the actual text you highlighted and the margin comments you wrote (cached per PDF content hash), indexes them into both keyword and semantic search, and displays them with page numbers and highlight colors in the details panel (`refs highlights <query>`).

### Markdown notes, with or without Obsidian
- **Any folder**: Notes are Markdown files in the folder you choose under Settings, for whatever editor you use (*Open file* opens a note in the Mac's editor for `.md` files). In a folder inside an Obsidian vault, notes open in Obsidian instead, and links are found across the whole vault.
- **Stable citekey notes (`n`)**: One Markdown file per work (`<notes folder>/<citekey>.md`), so `[[citekey]]` or `[text](citekey.md)` keeps pointing to the paper. Notes include an `Author (Year)` alias for Obsidian autocomplete.
- **Safe concurrent editing**: Edit notes directly in `refs`; saves check a byte hash of the file first and write atomically via a temporary file so concurrent edits in Obsidian or another editor are never overwritten.
- **Idempotent highlight pull**: Click **Pull into note** (or run `refs highlights <query> --to-note`) to insert or refresh a delimited `<!-- refs:highlights:start --> … <!-- refs:highlights:end -->` Markdown block without touching your own writing.
- **Managed front-matter sync**: Keeps `refs`-managed YAML properties (`title`, `authors`, `year`, `venue`, `doi`, `citekey`, `collections`, `read_status`, `aliases`) up to date while preserving every custom property and comment you add.
- **Backlinks**: The details panel lists every other note that links to the paper, from the whole Obsidian vault or from the notes folder and the folders in it. Click one to open it.

### Shared coauthor folders & annotation sync
- **Shared projects** (`--shared`, shown with `⇄`): Adding a paper copies its PDF into the shared Dropbox folder for coauthors; PDFs a coauthor adds surface under *Triage → From coauthors*, ready to copy into your library; removing a paper from the collection asks before trashing the shared copy. Recorded library + shared copies stay out of the Copies review.
- **Per-copy annotation tracking & pull-merge**: When a work has multiple copies, `refs` shows whose marks each copy holds and when it was last annotated, flagging `⚑` any copy that has annotations your library copy lacks. Click **Bring them into the library copy** (or run `refs marks <query> --pull '#project'`) to copy those highlights and comments into your library copy (preserving author, text, and look, after saving a backup of the previous library PDF in `.refs/`).

### Working-paper upgrades & library maintenance (`Triage`)
- **Working paper → published checker** (*Triage → Published since* / `refs updates --check`): Re-queries Crossref and OpenAlex for your NBER, arXiv, SSRN, and draft papers (bypassing old cached misses) and surfaces verified journal publications. Accepting upgrades venue, year, volume, issue, pages, and DOI while keeping your citekey, collections, reading log, notes, PDF, and original working-paper provenance intact.
- **Retractions & corrections** (*Triage → Retracted* / `refs notices`): Once a week `refs` asks Crossref, which includes the Retraction Watch database, whether any paper in your library has been retracted, corrected, or put under an expression of concern, however long ago you added it. Such papers are flagged in the list and on their record with a link to the notice (`has:retraction` and `has:correction` find them), copying a flagged paper's citation or BibTeX says so, and a new retraction sends a notification. Retractions and expressions of concern wait in Triage until you *Mark as seen*; the flag stays. Papers without a DOI, and arXiv preprints, cannot be checked.
- **Needs review, PDF re-read, merge & tags**: Fix metadata or fetch by DOI, re-read a single paper or a multi-selected batch with the AI and fresh registry lookups while preserving all user state, merge duplicate works (combining files, collections, and notes under the target citekey), add personal tags, and hide noisy auto-tags (restorable anytime).
- **Copies & renames**: *Copies* spots identical files, marked-up vs. clean copies, and working papers next to published versions, recommending which copy to keep (weighing your marks first, then version, location, and name) with one-click cleanup for safe sets. *Renames* proposes tidy canonical filenames (`surname-year-short-title.pdf`) with an undo journal (`u` / `refs rename --undo`).

### BibTeX, LaTeX & project `.bib` interoperability
- **Clean biblatex/biber output**: UTF-8 entries with automatic acronym and mixed-case bracing (`{US}`, `{GDP}`, `{OLS}`, `{COVID-19}`, `{R\&D}`) so sentence-casing styles never mangle titles. Conference papers, theses and reports get their own entry types, and organisations as authors are braced so BibTeX does not split their names.
- **Finished citations**: press `c` to copy a reference in APA, Chicago (author-date, bibliography or footnote), AER, MLA, Vancouver or IEEE style, italics included, and paste it into Word, Google Docs or an email. It works on a selection or a whole project too (as an alphabetical list), and as `refs cite blp --style aer`. The style it copies is set in *Settings → Notes and citations*. Titles are put into the style's capitals by rule, so give an unusual name a look. Vancouver and IEEE lists come without numbers, which depend on where you first cite each paper, and a Chicago footnote without the page you cite.
- **Project `.bib` awareness**: Point `refs` at your project `.bib` files (read-only, per project or in settings) and it learns the citation keys those projects already use — so `refs find o2006optimal` finds `odonoghue2006optimal`, and pressing `y` inside a project copies that project's key.
- **Duplicate-free append**: `refs bib '#bets' --append` (or *Export → Append to .bib* in a project) appends entries to a `.bib` file while skipping any paper already present under *any* key (matched by key, DOI, or title).
- **Project `.bib` files that stay up to date**: turn on *Keep it up to date* for a project's `.bib` (in its details, or in *Export*), wherever the file is: a git repository, an Overleaf clone, Dropbox. New papers in the project are added at the end, and an entry `refs` wrote follows its paper's record (a preprint that was published, a corrected year), always under the same key. Entries you wrote or edited are never changed, a paper taken out of the project keeps its entry, and `refs` never commits or pushes.
- **RIS in and out**: The batch importer also reads RIS files, the format journal sites, databases and other reference managers export, by the same rules as `.bib` files. *Save RIS file…* in the menu of a paper (under *Copy as*), a selection or a collection (or `refs ris '#bets' --out bets.ris`; `--library` for everything) makes one for EndNote, Mendeley or Zotero. It holds references only, not PDFs, notes or tags.
- **Live `library.bib`**: Continuously maintained in `.refs/library.bib` with relative `file` paths and `keywords` for JabRef and Zotero portability.

### Coding agents (Claude Code & Codex)
Run `refs skill install` to install the bundled agent skill (`src/refs/skill/SKILL.md`). Coding agents learn to search your library first (`refs find --json`), inspect projects and reading status, resolve `\cite{key}` references from `.tex` files, fetch verified BibTeX, queue or save papers, and leave confidential (`never_sent_to_ai`) folders and destructive file actions untouched.

### Chat apps (Claude Desktop & ChatGPT)
*Settings → Chat apps* connects the desktop app of Claude or ChatGPT to your library, so you can ask it things like "which of my papers use bunching at kinks, and what do they find?". It searches your papers, reads their text page by page, finds where a paper says something, and makes references from the checked records. It only looks: it cannot add, change or delete anything.

- **Claude**: *Add to Claude…* (or `refs mcp claude`) opens Claude, which asks whether to install it.
- **ChatGPT**, and Codex, which shares its settings: *Connect* (or `refs mcp chatgpt`), then quit it and open it again.
- **Any other app** that runs local [MCP](https://modelcontextprotocol.io) servers: *Copy the settings* (or `refs mcp config`).

What the chat app looks up goes to its company as part of your chat, the text of papers included. A paper with a PDF in a folder marked *never sent to the AI* is left out completely, and your notes and highlights are too unless you allow them there. It works on this Mac, not in claude.ai or chatgpt.com in a browser. The first time, macOS may ask whether the chat app may read the folder your library is in.

---

## Record Status Reference

The Record tab says how far to trust a paper's bibliographic details. The list flags the ones to check, and can show a mark for every paper (*View → Columns → Record status*):

| Mark | Status | Meaning |
|---|---|---|
| `■` | verified | A Crossref or OpenAlex record agrees with what is printed in the PDF |
| `▣` | confirmed | You accepted, edited, or upgraded the record |
| `◧` | extracted | No registry record; the AI's transcription of the opening pages (drafts, JMPs) |
| `!` | needs review | Something did not match cleanly; look under *Triage → Needs review* |
| `·` | classified | Not a paper, book or chapter. Not listed; search `kind:other` to see these |
| `·` | confidential | In a `never sent to the AI` folder; read from printed identifiers only |
| `◆` | imported | From Zotero or a `.bib` or `.ris` file, and not checked against a registry |
| `□` | no file | Metadata stub saved without a PDF yet |

---

## Install & First Run

You need [uv](https://docs.astral.sh/uv/) (`brew install uv`). An API key for [Anthropic](https://console.anthropic.com/settings/keys), [OpenAI](https://platform.openai.com/api-keys), [Google](https://aistudio.google.com/apikey) or [OpenRouter](https://openrouter.ai/settings/keys) is optional but recommended: with one, the AI reads every PDF and writes a summary and tags; without one, `refs` identifies the PDFs that print a DOI, arXiv or NBER number and lists the rest by file name. Obsidian is optional too.

```sh
uv tool install git+https://github.com/williamradaic/refs
refs service install
```

`refs service install` installs a macOS login agent that runs `refs` in the background (starting at login) and opens `http://refs.localhost:8377`. To update later:

```sh
uv tool upgrade refs
refs service restart
```

### Onboarding wizard
On first run, the page asks one question at a time (or run `refs init` in the terminal):
1. **What you use today**: Zotero, another app that exports a `.bib` or RIS file, or nothing.
   - **Zotero**: `refs` offers to bring in its references, collections (as projects), tags, notes, citation keys, PDFs, and the highlights and comments made in Zotero's own reader. PDFs that are only in Zotero can be copied into your library folder, with your highlights drawn into the copies as ordinary annotations. PDFs already in your folders are not altered; `refs` lists their highlights with the paper. This is offered during setup only, and Zotero itself is never changed. Later, export a `.bib` file from Zotero and use *Import a list…*.
   - **A `.bib` or RIS file**: choose it, and when setup is done you see what is in it before anything is added.
2. **Library folder**: Where the papers you add are saved and tidily named. `refs` offers a new folder, `papers-dump`, in your Dropbox, iCloud Drive, Google Drive, OneDrive, Box or Documents, or you choose one you have.
3. **Other folders** (optional): If you keep papers in other folders too, tick them in a folder tree with PDF counts, or add one from anywhere on your Mac. `refs` lists those papers from where they are. If macOS does not let `refs` read a folder, the page says which one and how to allow it.
4. **Private folders**: Exclude personal paperwork completely (`visa`, `taxes`, …) or mark confidential folders (`referee`, …) to index locally without ever sending text to an AI service.
5. **Notes**: The folder for your notes: one in your Obsidian vault if you have one, otherwise a new folder in the library, or any other. Or leave notes off.
6. **Identifying your papers**: Optionally choose an AI service and store its API key (in the macOS Keychain), and choose whether to identify all existing PDFs now (with a cost estimate), only new papers added from now on, or none.

PDFs that are not identified yet are listed by file name at the end of **All papers**, with a button to identify them. Open one to see why, and choose *Say what it is…* to pick the right record from a search, or to type its details. A search only suggests: without an API key, `refs` files a PDF by itself only when a DOI, arXiv or NBER number printed in it is registered under the title and authors at the top of its first page. When several fit, it asks you.

![Without an API key: identified papers first, then the PDFs refs knows only by file name](docs/screenshots/first-run-library.png)

Everything can be changed later under **Settings** (`,`). Run `refs doctor` anytime to verify every component.

### Everyday keyboard shortcuts

| Key | Action | Key | Action |
|---|---|---|---|
| `j` / `k` | Move down / up (`g` / `G` top / bottom) | `r` | Cycle reading status (`unread → skimmed → reading → read`) |
| `/` | Focus search (`Esc` clears) | `q` / `Q` | Toggle queue / queue with a 1-line reason |
| `⏎` / `o` | Open PDF in browser tab (`p` Preview, `f` Finder, `A` its appendix) | `n` | Edit reading note |
| `a` | Add a paper: a link, DOI, title, ISBN, PubMed number (`Shift+Enter` also queues) | `y` / `b` / `c` | Copy citekey (project key first) / BibTeX / finished citation |
| `#` / `T` | Add paper or selection to a project / tag it | `x` / `⌘A` | Multi-select rows (selection persists across searches) |
| `u` / `⌘Z` | Undo what you did last: reading status, queue, tags, edits, projects, renames, papers taken from coauthors | `.` | Context menu for paper or selection |
| `[` / `]` | Hide or show the library sidebar / the details | `F10` | The menu bar, from the keyboard |
| `,` / `w` / `R` | Settings / watcher status / rescan | `?` | Every shortcut and search filter (`t` toggles light/dark) |

![A project in dark mode (`t`)](docs/screenshots/dark.png)

There are four color themes, each with a light and a dark version: Paper orange, Paper blue, Bondi and Harbor (*Settings → Appearance*). Each project has an icon and a color you choose; a project inside another shares its look until you give it its own.

![Bondi in dark mode](docs/screenshots/bondi-dark.png)

**Tips**: `/?q=<search>` opens directly to a search; `/?add=<link>` opens the window to add a paper, with the link filled in; URL hashes (`#c=bets&w=...`) support browser Back/Forward and deep links. In Chrome, *⋮ → Cast, Save and Share → Install page as app* gives `refs` its own standalone window. Raycast users can import [extras/raycast-quicklinks.json](extras/raycast-quicklinks.json).

---

## Choosing the AI service

Under *settings → AI service* you pick whose model reads your papers and ranks unsure searches, each on your own key:

| Service | Model unless you name another | About, per PDF |
| --- | --- | --- |
| Claude (Anthropic) | `claude-haiku-5-5` | $0.001 |
| OpenAI | `gpt-6-luna` | $0.001 |
| Gemini (Google) | `gemini-3.5-flash-lite` | $0.004 |
| OpenRouter | `thinkingmachines/inkling-2-mini` (open weights) | $0.0005 |
| On this Mac (LM Studio, Ollama) | none: you pick one you have | free |

- **A model on this Mac**: no key, no cost, and what `refs` asks it stays on your Mac. Get [LM Studio](https://lmstudio.ai/download), download a model in it (Qwen3.5 4B is a start) and turn on its server (*Developer → Start server*; its settings can start the server at login). Then choose *On this Mac* and the model. [Ollama](https://ollama.com/download) works the same way, and so does any other server that accepts OpenAI's chat completions, if you give its address. `refs` loads the model with room for three pages, and LM Studio gets the memory back after five idle minutes. While the server is closed, new PDFs wait and are tried again every ten minutes. It is slower than a service, and small models make more mistakes; the check against Crossref and OpenAlex is the same. Models that Ollama runs on its own servers are not offered.
- **Another model**: type its name. It must accept a JSON schema, and images if you have scanned PDFs. When `refs` does not know a model's price, it counts it at the service's highest, so the monthly limits stop too early rather than too late; OpenRouter reports what each call really cost.
- **Privacy**: on Google's free tier, Google may use what it is sent to improve its products (not with billing on). `refs` asks OpenRouter to use only hosts that do not collect data.
- **Effort**: how hard the model thinks, set apart for reading and searching (both `low`). `refs compare` reads a sample of your verified papers at each level, scores them against the registries' records, and shows cost and time. It asks before spending and changes nothing in the library. `refs compare --model anthropic openai --effort low` compares services instead.

## Settings, Folders, Costs & Privacy

### Settings
Settings live in `~/.config/refs/config.toml` and can be edited in the **settings** window (`,`) or by hand (comments are preserved). Every change is validated before saving and applies immediately. *AI service* and *Search* also show what refs has spent this month.

#### Appearance
Four palettes (`theme = "paper-orange"`, `"paper-blue"`, `"bondi"` or `"harbor"`), each with a light and a dark version. `mode = "auto"` follows the Mac; `"light"` and `"dark"` stay put, and `t` switches between the two. `cite_style` (`apa`, `chicago`, `chicago-bibliography`, `chicago-footnote`, `aer`, `mla`, `vancouver` or `ieee`) is what `c` copies.

#### Folders
`library` is your library folder: the papers you add go there, and `refs` gives the PDFs in it tidy names. `other_folders` is an optional list of folders anywhere on your Mac whose papers are listed from where they are:

```toml
library = "~/Dropbox/papers-dump"
other_folders = ["~/Dropbox/Research", "~/projects/oil/papers"]
```

Each folder directly inside any of these is a project, named after it: with `Research` listed, the PDFs in `Research/bets/` are in `bets`. To group folders by something else, such as a term, list each group: `Classes/2026-fall`, `Classes/2027-spring`. When one of them is inside another, the inner one counts.

If you choose another library folder, nothing is moved: the old one joins the other folders, and `refs`' records stay where they are unless the new folder has its own.

A settings file from an older version, with `dropbox_root`, `roots` and `dump`, is still read. It gets these names the next time you change a folder in the settings.

Two rarely needed lists are only in the file: `ignore_dirs` (names of folders to skip wherever they are, such as `drafts`) and `no_rename` (names of folders in which `refs` never renames a file, such as one another program keeps in sync).

#### Fields and methods
The AI tags each paper with one or two broad fields and up to two methods, chosen from two lists. They start as economics; pick another subject during setup, or edit them under *settings → Fields and methods* (`fields` and `methods` in the file). *Start from* fills in a ready-made pair to start from. New papers follow a change. Papers already read keep their tags until you select them and choose *re-read PDFs*, which costs the same as reading them did.

### Costs & guardrails
- **Reading new PDFs**: Sends only the text of the first three pages (an image of page 1 for scans) to the AI service you chose (or to a model on this Mac), and to no other — roughly **$0.001 per paper** with Claude Haiku, billed to your own API key.
- **AI search reranking**: Sends titles, authors, tags, and summaries of ~40 local candidates — roughly **$0.0005 per query**, cached locally.
- **Spend caps & batch approval**: Automatic reading pauses at a monthly cap (**\$10/month** by default); AI search caps at **\$1/month**. Batches of more than 25 new PDFs wait for your confirmation (with an upfront cost estimate) before spending anything.

### Privacy & safety
- **Never sent to AI**: Filenames, your notes (unless you let a chat app read them), anything in excluded folders, and anything inside folders marked `no_llm` (*never sent to the AI*).
- **Chat apps**: only if you connect one, and only what it looks up. See [Chat apps](#chat-apps-claude-desktop--chatgpt).
- **Registry lookups**: Send the paper's identifiers, or its title with up to three author surnames, the year and the journal, to Crossref, OpenAlex and arXiv. The weekly retraction check sends the DOIs in your library to Crossref. Without an API key, or with a model on this Mac, no page text leaves it. OpenAlex allows about 100 searches a day without a key; a [free key](https://openalex.org/settings/api-key) allows about ten times more (*settings → Paper sources*, or `refs setup-key --openalex`). When a registry is unreachable or its limit is reached, `refs` says so and looks the paper up again later.
- **Credentials & network**: Your API keys are stored in the **macOS Keychain** (never in a config file). The web server binds exclusively to `127.0.0.1`, answers only programs of your own account on this Mac, cannot be shown inside another website, and uses a per-Mac token for the bookmarklet.
- **Non-destructive file handling**: `refs` only renames files automatically in your library folder or when you explicitly approve renames under Review; it never renames files inside Git repositories or managed sync folders (like Overleaf), records every move/copy/rename in an undo journal, and never modifies Zotero. Undo stops at a step it cannot reverse (you renamed the file since, say) and says so.

### Backups
Your PDFs and notes are ordinary files, so whatever backs up your Mac backs them up too; a sync service alone is not a backup, since a deletion syncs as well. Time Machine, or any other backup of the library folder and the notes folder, covers everything `refs` cannot make again: keep `.refs` inside the library in it (it is a hidden folder).

Besides that, `refs` copies its own records (tags, projects, corrections, reading history) once a day to this Mac, outside the library. A record that gets damaged is put back from the newest good copy, and the damaged file is kept in `.refs/damaged`. To go back to an earlier day yourself:

```sh
refs backups                               # which copies there are
refs backups restore 2026-12-20            # put the records back as they were that day
```

On a new Mac, install `refs`, choose the same library folder, and everything is there. The index is rebuilt from the records.

---

## Command Line

```sh
# Setup & health
refs init                                  # interactive first-run setup
refs setup-key                             # store an API key in Keychain (--provider openai, google, openrouter)
refs compare                               # try effort levels on 20 of your papers, scored
refs setup-key --openalex                  # optional free OpenAlex key: more searches a day
refs backups                               # daily copies of tags, projects and other records (now, restore)
refs doctor                                # check setup, folders, index, key, service
refs service status                        # background service (install, restart, uninstall)
refs serve --open                          # run in the foreground instead of background
refs skill install                         # teach Claude Code & Codex to use refs
refs mcp claude                            # let Claude Desktop use the library (or: refs mcp chatgpt)

# Searching & browsing
refs scan                                  # reconcile index with your folders
refs status                                # library summary and totals
refs find blp                              # keyword + local semantic search
refs find '#bets' kind:paper read:unread   # filter by project, kind, reading state, ...
refs ask IO paper on ice cream             # AI rerank (~$0.0005)
refs open blp                              # open best match in default PDF viewer
refs path blp                              # print absolute path of best match

# Capturing, reading & highlights
refs add w32515 --to bets --queue          # add NBER/arXiv/DOI/URL/PDF into project & queue
refs queue                                 # list reading queue (use `refs queue blp --next --note "..."`)
refs wanted                                # papers saved as stubs without a PDF yet
refs highlights blp --to-note              # extract PDF highlights (and pull into its note)
refs updates --check                       # check working papers for published journal versions
refs notices                               # retracted and corrected papers (--check asks Crossref now)

# Projects & shared folders
refs project new bets --folder "Shared with Jane/bets" --shared --bib ~/research/bets/refs.bib
refs project                               # list projects (add, remove, rename, new, delete)
refs project add bets o'donoghue           # add best match (--all for every match)
refs marks blp --pull '#bets'              # pull annotations from a shared copy into library copy

# BibTeX & maintenance
refs bib blp                               # print BibTeX (or `refs bib '#bets'`)
refs cite blp --style aer                  # a finished reference (or apa, mla, vancouver, ieee…)
refs bib '#bets' --append                  # append to the project's .bib (deduplicated)
refs ris '#bets' --out bets.ris            # an RIS file for EndNote, Mendeley or Zotero
refs project new bets --bib ~/research/bets/refs.bib --update-bib   # keep it up to date from now on
refs bib --library                         # regenerate .refs/library.bib now
refs rename in:library                     # propose tidy names (--apply to rename; --undo N to revert)
refs dupes                                 # the same file stored twice
refs process --all                         # identify unread PDFs (--redo / --relookup)
```

Add `--json` to `find`, `ask`, `status`, `project`, `dupes`, `scan`, `queue`, `highlights`, and `updates` for machine-readable output.

---

## Troubleshooting & Removal

- Run `refs doctor` to diagnose settings, folders, index, Keychain key, budget, notes folder, local search model, and background service. Its output never names a paper or prints your API key, so it is safe to share when reporting an issue.
- If `refs` says macOS is not letting it read a folder, open System Settings → Privacy & Security → Full Disk Access, add the program named in the message (also printed by `refs doctor`), then run `refs service restart`. Full Disk Access lets that program read all your files, so take it off the list if you stop using `refs`.
- Background service logs live at `~/Library/Logs/refs.log`.
- To remove `refs` from your Mac:
  ```sh
  refs uninstall               # removes service, index, caches, log, settings, Keychain key
  uv tool uninstall refs       # removes the CLI binary
  ```
  Pass `--keep-settings` or `--keep-key` to preserve those. Your PDFs, notes, and `.refs/` records inside your library folder are always left untouched so a reinstall picks up where you left off.

---

## Development & License

MIT License — see [LICENSE](LICENSE).

- Contributing, code map, and local sandbox servers: [docs/development.md](docs/development.md)
