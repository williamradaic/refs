# The interface

The page is plain ES modules and CSS in `src/refs/web/static/`: no build step, nothing loaded from the network. This says where things are and which shared pieces to use.

## Colors and type: `css/tokens.css`

`<html data-theme="paper-orange | paper-blue | bondi | harbor" data-mode="auto | light | dark">`. Each theme is one block of variables, and every color is `light-dark(light, dark)`; the mode only sets `color-scheme`. So any element can carry its own `data-theme` and `data-mode` (the theme cards in settings do), and new colors should be written with `light-dark()` too. No file but this one names a theme or a plain color.

| Variable | For |
|---|---|
| `--ground` | the window behind the panels |
| `--panel`, `--line` | a panel (list, details, dialog) and the lines in it |
| `--fg`, `--dim` | text, and secondary text. Both can be read at 12px |
| `--side` | the chosen row in a sidebar |
| `--sel`, `--selfg` | the chosen row in the list |
| `--soft` | hover, and the background of chips |
| `--well`, `--inset` | grooves: search box, segmented control, progress track |
| `--edge` | borders of controls |
| `--key`, `--keyhot`, `--key1`, `--key2`, `--keyhi`, `--keylo` | buttons (use `.btn`) |
| `--ink`, `--inkedge`, `--onink` | the theme's color: main button, progress, focused field. Not for text |
| `--bad`, `--ok`, `--warn` | text of an error, a good result, a caution |
| `--dangerbg`, `--dangerfg` | a button that removes something |
| `--mbg`, `--mhi`, `--mlo`, `--msep`, `--mhot`, `--mhotfg`, `--mbad`, `--mbadfg` | menus: surface, its top and bottom line, separators, the item under the pointer |
| `--panelsh`, `--popsh` | shadows of a panel, and of what floats |
| `--sans`, `--mono` | `--sans` for the interface, `--mono` for data: names, numbers, keys, paths |
| `--w-label`, `--w-strong`, `--w-mono`, `--w-mono-label` | How heavy type is: labels and titles, headings and what is selected, data, small data labels. Use these, not a number, so the whole interface can be made lighter or heavier in one place |

Small text needs a contrast of 4.5:1 with what is behind it (aim for 7:1), icons 3:1. Color never says something alone.

Spacing is 4, 8, 12, 16 or 24px. Rows are 24px, buttons 26px, fields 28px. Shadows stay as faint as the ones here. Icons only where they help find something.

## Shared controls: `css/controls.css`

`.btn` (`.main`, one per screen; `.danger`), `.btn-split`, `.btn-group`, `.icon-btn`, `.link`, `.seg`, `.tabs`, `.check`, `.field` (`.text` for prose, `.chips`), `.tagchip`, `kbd`, `.heading`, `.mono`, `.dim`, `.card`, `.progress` (`.busy`, `.still`), `.pop` (menus and popovers). Each has its markup in a comment there.

`js/dialog.js`: `openDialog({ title, body, foot, width, label, className, onClose })` returns a native `<dialog>`; escape, a click outside and `[data-close]` buttons close it. `dialogOpen()` says whether one is open.

`js/forms.js`: `openForm({ title, … })`, a dialog that is filled in (fields, chips, a list to pick from, an error under the field). `js/ask.js`: `ask({ title, body, ok, danger })` resolves to yes or no, `askText()` to a line of text. Use these, never the browser's `confirm`, `prompt` or `alert`; a test looks for them. The questions before something is removed, renamed or read again are all in `js/questions.js`.

`js/messages.js`: `say("Copied the key.")` for what just happened, `sayBad(answer.detail)` for what went wrong, `sayBusy()` while something runs, `notice()` for what waits until it is dealt with. Something that can be undone gives `say` the actions of `undoable(what, run)` (`js/undo.js`; `undoableChange` for a change to a paper, with the token the server answered with), so that the button, `u`, `⌘Z` and the Edit menu all undo it. Whole sentences, with a capital and a full stop; projects without `#`. Give `say` an Undo when there is one.

`js/empty.js`: `screen({ title, text, buttons, says })` for a place with nothing in it.

`js/icons.js`: the reading marks (`MARKS`) and the few other icons (`ICONS`).

Buttons and menu items start with a capital (“Copy citation”), and end with … when they ask something before acting. Escape everything that comes from a paper with `esc()`.

## The app's name, logo and helper

The window calls the app Lampion, a name on trial; everything technical (the command, the package, settings, files, `X-Refs`, `refs.localhost`, ids and events in the page) is still `refs`. In sentences use `APP` and `HELPER.name` from `js/brand.js`, never the names themselves; a test looks for them. To change the name or the art again:

| What | Where |
|---|---|
| The name | `js/brand.js`; `brand.py`, for notifications and what the server says to the page; `<title>` in the three HTML files. A test compares them |
| The helper's name and words | `js/brand.js` |
| The wordmark | `js/logo.js`. `placeWordmark()` puts it in every `[data-wordmark]` |
| The icon | `icons/app-light.svg` and `app-dark.svg` (About), `favicon.svg` (the drawing for 16px) |
| The helper's drawing | `js/helper.js`: `draw()`, with the same five moods |

The `refs` command shares many of the server's messages, so those say no name at all ("the file is left alone"), and `brand.APP` is only for what the page or a notification says.

The wordmark's flame and the helper take the theme's color (`--ink`, with `--onink` for the face). The icon keeps its orange, and has a light and a dark drawing. The helper shows only in setup, on empty screens and during long reads, never over something you are doing, and `data-helper="off"` hides it, so never let it be the only one to say something.

## Menus, keys and hidden panels

`js/menu.js` draws every menu: `openMenu({ x, y, title, items })`, or `toggleMenu(button, { items })` for one under a button. An item is `{ label, key, run }`, with `sub` for a submenu, `on` for a checkmark, `off` for one that cannot be chosen (give the reason), `danger` and `stay`. What is in the menus is `js/menus.js`. A button with `data-popup="name"` opens the menu of that name in `POPUPS`.

A new key goes in `js/keys.js` and in `SHORTCUTS` in `js/shortcuts.js`; a test compares the two.

`js/panels.js` keeps `data-window` (`wide`, `medium` up to 1040px, `small` up to 760px), `data-side` and `data-detail` (`shown`, `hidden`, `over`) on `<html>`, and `css/panels.css` follows them. The details may be hidden, so call `revealDetails()` before putting the keyboard or a form there.

## Saved searches

A saved search is only text: `searchHere()` in `js/searches.js` turns what is open (a project, a tag, a reading status) into filters after what was typed, and `openSaved()` types it over all papers. Anything that takes the page to another part of the library calls `leaveSaved()` first, so that a saved search's words do not narrow it. The numbers come after the sidebar, from `/api/searches/counts`.

## Files

`js/state.js` holds what the page knows now, shared by every module. `app.js` only starts the page. `views.js` has `modCtx`, a small object for modules that should not import the whole page.

| Part | Files |
|---|---|
| Window, sidebar, list, details | `sidebar.js`, `list.js`, `columns.js`, `detail.js`, `detail_extras.js`, `notes.js`, `record.js`, `cite.js`, `collections.js`, `searchbar.js`, `searches.js`, `appendices.js`, `batch.js`, `keys.js`, `workspace.js`, `undo.js`, `tags.js`, `tag_rows.js`, `css/window.css`, `sidebar.css`, `list.css`, `detail.css` |
| Triage, Downloads, From coauthors, Import a folder | `triage.js`, `downloads.js`, `inbox.js`, `folder_import.js`, `updates.js`, `css/triage.css` |
| Menus, shortcuts, hidden sidebars, narrow windows | `menu.js`, `menus.js`, `shortcuts.js`, `panels.js`, `css/menus.css`, `shortcuts.css`, `panels.css` |
| Settings | `settings.js`, `prefs.js`, `css/settings.css` |
| Project colors and icons, their windows | `projects.js`, `project_windows.js`, `project-icons.js`, `css/projects.css` |
| Setup, dialogs, messages, the helper | `brand.js`, `logo.js`, `helper.js`, `forms.js`, `ask.js`, `questions.js`, `adding.js`, `importer.js`, `pickers.js`, `activity.js`, `access.js`, `messages.js`, `empty.js`, `about.js`, `onboarding.js`, `words.js`, `css/dialogs.css` |
| Bookmarklet pages | `bookmarklet.html`, `capture.html`, `css/pages.css` |

**Settings.** `openSettings("ai")` opens the window at a section (the ids are `SECTIONS` in `settings.py`) or at a setting's key. What shows how things look (`theme`, `mode`, `helper`, `cite_style`) is in config.toml like every other setting; the server writes it on `<html>` as `data-*`, so read it with `pref("mode")` and change it with `setPref("mode", "dark")` from `prefs.js`, which also announces it (`refs-pref` on `document`). A new setting is a `Field` in `settings.py`; the window draws it by its kind.

Style sheets load in the order of `index.html`: tokens, controls, then one per part.

To work on the page away from a Mac, see [development.md](development.md).
