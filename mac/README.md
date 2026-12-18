# refs for macOS

A native Mac app for refs: the same library, keys and workflows as the page at
`http://refs.localhost:8377`, in an AppKit window instead of a browser tab.

The app is a front end on the refs **engine** (the Python package in `../src`).
The engine keeps the library and still serves the command line, the agent
skill, the folder watcher and the bookmarklet; the app talks to it over the
same local JSON API the page uses. Nothing is duplicated, so the two can never
disagree, and the page keeps working next to the app.

## Build and run

Needs macOS 14 or later and the Command Line Tools (`xcode-select --install`).
Xcode is not required, and there are no dependencies outside the macOS SDK.

```sh
mac/scripts/build-app.sh             # builds mac/build/refs.app (about 2 MB)
```

```sh
mac/scripts/build-app.sh --install   # also copies it to /Applications
```

```sh
open mac/build/refs.app
```

The app connects to the engine on port 8377, which the login service
(`refs service install`) keeps running. If nothing answers there, it starts
`refs serve` itself and stops it again when you quit.

## What it covers

Every screen of the page is native:

| Screen | What it does |
|---|---|
| Sidebar | library views, pins, triage counts, projects, courses, folders, fields; fold, sort, hide, pin, rename, delete from the right-click menus; drag a project among the projects, a pin among the pins |
| The list | every column (reorder, resize, hide, sort), reading-list headings, ranked search with the "how it matched" column, ticking rows |
| Search and add bars | `/`, `a`, `#collection` with Tab |
| A collection's workspace | progress, filter pills, add, import, append to .bib, copy BibTeX, open folder, proxy |
| Detail pane | reading status, queue and reasons, reading log, the four tabs, collections, tags, files, record, BibTeX |
| Reading notes | saved to Obsidian with the same conflict check |
| Triage | needs review, renames and copies in one layout (`⏎`, `1`–`3`, `s`, `x`, `A`, `u`, `e`); published updates; "not identified" as a plain list |
| Downloads and inbox | tick, take into the library or a folder, trash what refs already has |
| Batch import | paste or load a `.bib`, DOIs, URLs or a syllabus; preview and match; import |
| Settings | every setting of `config.toml`, the API key, "find names in my PDFs" |
| The sidebar page | pin or hide many collections at once; each section's options |
| Pickers and forms | add to collection (`#`), file to / copy to (`F`, `C`), merge; edit the record, fetch by DOI, log a reading, new or edited collection |
| The folder watcher | its chip and panel, and the notices about held batches |
| A PDF viewer | `⏎`: find in the PDF, zoom, papers as tabs |

Every single-key shortcut of the page works the same (`?` lists them). The
menu bar holds the same menus as the page's (File, Edit, View, Paper, Go,
Triage), each entry with its key.

Two things stay the page's: the first-run set-up (it runs once, and opens in a
window of the app when refs was never set up), and the bookmarklet page, which
belongs in the browser.

### What the app adds

- `⏎` opens the PDF in the app's own viewer instead of a browser tab. `p` still
  opens Preview, which is where you mark a paper up: the engine reads those
  marks back into your reading status, as before.
- Drag a row out of the list to drop its PDF into Finder, Mail or a chat.
- Drop PDFs on the window or on the Dock icon to add them.
- The Dock icon shows how many papers are on the reading queue.
- `refs://search?q=…` and `refs://add?thing=…` open the app on a search or
  with the add bar filled in (for Raycast and scripts).
- A view you have already opened is painted from memory at once, then checked
  against the engine.

### Known gaps

- The viewer does not annotate. Mark papers up in Preview (`p`).
- Text fields inside the pages (a setting's value, "and put them in") are
  asked for in the box that takes the keyboard, not typed in place.

## How it is built

Plain AppKit, built by SwiftPM. No SwiftUI: its macros ship only with Xcode,
and a dense, keyboard-driven table is what AppKit's own table view is for.

| File | Job |
|---|---|
| `main.swift` | start-up, `refs://` links, files dropped on the Dock |
| `Engine.swift` | the engine's API: requests, the typed search answer, starting `refs serve` when no engine answers |
| `Model.swift` | a list row (`Item`), a collection, small helpers |
| `Library.swift` | the app's state and actions: the counterpart of the page's `app.js` |
| `MainWindow.swift` | the window: top bar (search, count, watcher), three panes, bottom line |
| `Sidebar.swift` | the sidebar's rows and preferences |
| `ListView.swift` | the list: columns, cells, headings, the workspace bar |
| `Detail.swift`, `Tabs.swift` | the detail pane, its tabs, the note editor, what each click does |
| `Rich.swift` | styled text with clickable actions (the page's blue text buttons), pills, key hints, check boxes, rules |
| `Pages.swift` | what a page is, and the view the pages share (a bar of actions, then rows) |
| `Triage.swift` | needs review, renames and copies |
| `Intake.swift` | Downloads, the inbox, published updates |
| `Importer.swift` | batch import |
| `SettingsPage.swift` | settings, and the sidebar page |
| `Palette.swift` | the box that takes the keyboard: pickers and one-line questions |
| `Forms.swift` | form sheets, the new-collection form, the help panel |
| `Menus.swift` | every menu's entries (shared by the menu bar, right-click and `.`) |
| `Keys.swift` | the single-key shortcuts, and the menu bar |
| `PDFWindow.swift` | the PDF viewer |
| `WebWindow.swift` | the page in a window, for the first-run set-up |
| `Watcher.swift` | following the folder watcher |
| `Theme.swift` | colours, type, light and dark |
| `Debug.swift` | a script runner for testing without a person at the keyboard |

### Why it is fast

- The engine answers a search in 5 to 35 ms, so the app's job is to add as
  little as possible on top. Rows are decoded into typed fields off the main
  thread; an unchanged answer is recognised by a digest and never decoded or
  redrawn.
- The list is a native table: only the rows in view exist. Each cell is a
  plain view that draws one line of text, and a row and its cells share one
  layer.
- A sidebar view you have seen is shown from memory while the engine is
  asked again.
- Nothing is polled while the app is in the background.

Measured on a 644-paper library (M-series Mac, window at 1440×860): the full
list is on screen about 75 ms after the app asks for it (most of that is the
engine's answer); a typed search redraws in about 7 ms on top of the engine's
answer; a view shown before repaints in 6 to 22 ms. The app's memory footprint is about 90 MB, and its bundle is 2 MB.

## Trying changes without touching your library

Point the app at another engine with `REFS_URL`, such as the sandbox servers of
`.claude/launch.json` (see `docs/development.md`):

```sh
REFS_URL=http://127.0.0.1:8381 mac/build/refs.app/Contents/MacOS/refs
```

`REFS_SCRIPT` runs steps once the library has loaded, which is how the app is
tested without a person at it (and without screen-recording permission):
`press:` sends real key presses through the app's event queue, `shot:` saves
the window as a PNG, `state` prints what is shown. `Debug.swift` lists the
steps.

```sh
REFS_URL=http://127.0.0.1:8381 REFS_SCRIPT="wait:800;press:j;press:r;state;shot:/tmp/refs.png;quit" swift run --package-path mac
```
