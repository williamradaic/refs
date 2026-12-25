// The keyboard, and the keys named in the footer.

import { act } from "./actions.js";
import { setAdding } from "./add.js";
import { $, esc, post, say } from "./api.js";
import { batchAct, clearMarks, markRow, paintMarks } from "./batch.js";
import { copyCitations } from "./cite.js";
import { openCollectionPicker } from "./collections.js";
import { detailDone, focusNote, showTab } from "./detail.js";
import { dialogOpen } from "./dialog.js";
import { openPicker } from "./folders.js";
import { search, select } from "./list.js";
import { isDark, openBar } from "./menubar.js";
import { rowMenuFromKeys } from "./menus.js";
import { saveNote } from "./notes.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { TRIAGE_VIEWS, triageKey, undoBatch } from "./triage.js";
import { REVIEW_VIEWS } from "./views.js";
import { toggleWatchPanel } from "./watch.js";

// --- the bottom line's keys ---------------------------------------------------------------
// The footer lists the keys that work where you are, not one fixed set: the
// list's everyday keys, the batch keys while rows are ticked, the note's while
// you write, and the few global ones on the review and settings pages. Every
// key here is one the handler below already knows.
const KEYSETS = {
  list:  [["j k", "move"], ["⏎", "open"], ["q", "queue"], ["r", "status"], ["n", "note"], ["c b y", "copy"], ["1–4", "tabs"],
          [".", "menu"], ["[ ]", "sidebars"], ["?", "all keys"]],
  ticked: [["x", "tick"], ["⌘A", "tick all"], ["F", "move to"], ["C", "copy to"], ["#", "add to"], ["c", "cite"], ["esc", "clear"], [".", "menu"]],
  note:  [["esc", "save and leave"], ["⌘S", "save"]],
  triage: [["j k", "move"], ["⏎", "accept"], ["1–3", "choose"], ["s", "skip"], ["x", "tick"], ["A", "accept ticked"],
           ["u", "undo"], ["e", "edit"], ["?", "all keys"]],
  page:  [["/", "search"], ["a", "add"], [",", "settings"], ["w", "activity"], ["[ ]", "sidebars"], ["?", "all keys"]],
};
export function drawKeys() {
  const el = $("keys");
  if (!el) return;
  const set = document.activeElement?.id === "note" ? "note"
    : TRIAGE_VIEWS.has(state.view) && !state.context && !state.tag && !state.collection ? "triage"
    : REVIEW_VIEWS[state.view] && !state.context && !state.tag && !state.collection ? "page"
    : state.marked.size ? "ticked" : "list";
  if (el.dataset.set === set) return;
  el.dataset.set = set;
  el.innerHTML = KEYSETS[set].map(([keys, what]) =>
    `<span>${keys.split(" ").map((k) => `<kbd>${esc(k)}</kbd>`).join("")} ${esc(what)}</span>`).join("");
}
document.addEventListener("focusin", (event) => { if (event.target.id === "note") drawKeys(); });
document.addEventListener("focusout", (event) => { if (event.target.id === "note") setTimeout(drawKeys); });

// --- keyboard ---------------------------------------------------------------------------

const HELP = `keys

  j / k  or  ↓ / ↑     move
  g / G                top / bottom
  /                    search          esc   clear
  .  or  ⇧F10          this paper's menu (or the selection's): everything you can do with it
  F10                  the menu bar (←/→ between menus, ↑/↓ and ⏎ inside one)
  right-click          a menu for whatever is under the pointer: a paper, a course or project,
                       a term, a column header, a file, a tag
  enter  or  o         open the pdf in a new tab
  A                    open its appendix
  p                    open in Preview
  f                    show in Finder
  F                    file to… (move the PDF into a course or project folder)
  C                    copy to… (same, but the original stays where it is)
                       in the box: ↑/↓ choose, Tab then a name = new folder
  u                    undo the last file to… / copy to…
  #                    add to a collection (a course or project; a new name makes one)
                       × on a collection takes the paper out (dotted ones come from its folder)

selecting many

  x                    select / unselect this row (and move down)
  ⌘-click  ⇧-click     add one row / a range
  ⌘A                   select every row in the list
  esc                  clear the selection
  F  C  #              file / copy / collect the whole selection (buttons: queue all, mark read)
  y                    copy citekey (prefers the active project's .bib key)
  b                    copy BibTeX
  c                    copy the finished citation (or the selection's), to paste into Word,
                       Google Docs or an email; APA, Chicago or AER: the style last chosen
                       in the paper's menu or on its record tab
  r                    cycle reading status (unread → reading → skimmed → read)
  q / Q                toggle queue / queue with a 1-line reason
  n                    write a note (a Markdown file; esc leaves the box)
  1 2 3 4              the paper's tabs: overview, note, highlights, record
  a                    add a paper (URL, DOI, arXiv id, NBER number); shift+Enter also queues it
  m                    show course material too
  R                    rescan Dropbox
  w                    the folder watcher: what it is reading now, and what it did
  ,                    settings (folders, notes, AI, API key)
  t                    light / dark

sidebar

  drag a project       move it among the projects (a pin among the pins); the section
                       switches to "my order"
  click a heading      fold or unfold the section
  right-click          a heading: sort, hide empty ones, fold, hide the section;
                       a course or project: pin, hide, move, rename, edit, delete;
                       a term: hide its courses. "N hidden" shows the hidden ones
  sidebar (under refs) every collection, to pin or hide many at once; every section's options

review (sidebar)

  renames              tick files, then "rename selected"; undo is offered after
  copies               the same PDF in several places: trash a copy or keep all

bookmarklet            open /bookmarklet and drag "+ refs" to the bookmarks bar

search filters

  #220a   #219a/public-economics   (a collection; a parent includes its parts)
  author:smith   year:2019   course:101   project:thesis
  tag:theory    kind:book   status:needs-review   topic:demand
  read:read     read:skimmed   read:reading   read:unread   queued:yes
  has:appendix  (papers with an online appendix)
  has:retraction   has:correction   (listed by Crossref, checked every week)

  with words typed, the list is ranked by match (a column click sorts instead):
  =  matched your words    ≈  found by meaning    ✦  the AI's pick, its reason under the title

reading

  your highlights and notes in a PDF count: marks on 30% of its pages (at
  least 5) make it read (●), marks on 2 or more pages make it reading (◐).
  What you set with r (unread → reading → skimmed ◔ → read) always wins.
  ▸ = on the queue (★ = pinned to Up next).`;

document.addEventListener("keydown", async (event) => {
  if ($("help").open) { $("help").close(); return; }
  if (dialogOpen()) return;                  // a dialog has the keyboard
  if ($("onboard")) return;                  // first-run screens: no shortcuts
  if (event.target.id === "note") {
    if (event.key === "Escape") event.target.blur();          // blurring saves
    else if ((event.metaKey || event.ctrlKey) && (event.key === "s" || event.key === "Enter")) {
      event.preventDefault(); saveNote();
    }
    return;
  }
  if (event.target.matches?.("input, textarea, select")) {
    if (event.key === "Escape" && event.target !== $("q")) {
      event.target.closest(".picker")?.replaceChildren();
    }
    return;                                   // typing in a field: no shortcuts
  }
  if (triageKey(event)) { event.preventDefault(); return; }
  if ((event.metaKey || event.ctrlKey) && event.key === "a" && state.items.length) {
    event.preventDefault();                   // select every row, not the page's text
    state.items.forEach((_, i) => markRow(i, true));
    paintMarks();
    return;
  }
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const key = event.key;
  const moves = { j: 1, ArrowDown: 1, k: -1, ArrowUp: -1 };
  if (key in moves) { event.preventDefault(); select(state.selected + moves[key]); }
  else if (key === "g") select(0);
  else if (key === "G") select(state.items.length - 1);
  else if (key === "/") { event.preventDefault(); setAdding(false); $("q").focus(); $("q").select(); }
  else if (key === "a") { event.preventDefault(); setAdding(true); }
  else if (key === "Enter" || key === "o") act("open");
  else if (key === "." || (key === "F10" && event.shiftKey)) { event.preventDefault(); rowMenuFromKeys(); }
  else if (key === "F10") { event.preventDefault(); openBar("File", true); }
  else if (key === "A") act("appendix");
  else if (key === "p") act("preview");
  else if (key === "f") act("reveal");
  else if (key === "F" || key === "C") {
    event.preventDefault();
    if (state.marked.size) { batchAct(key === "C" ? "copy" : "move"); return; }
    const p = state.items[state.selected]?.locations[0]?.path;
    if (p) openPicker([p], key === "C" ? "copy" : "move");
  }
  else if (key === "#") {
    event.preventDefault();
    if (state.marked.size) { batchAct("collect"); return; }
    const id = state.items[state.selected]?.work_id;
    if (id) openCollectionPicker([id], $("collpicker"));
  }
  else if (key === "x" && state.items.length) {
    markRow(state.selected);
    select(state.selected + 1);              // also redraws the detail pane
    paintMarks();
  }
  else if (key === "u" && state.lastFiled) undoBatch(state.lastFiled);
  else if (key === "Escape" && state.marked.size) clearMarks();
  else if (key === "Escape" && state.query) { state.query = ""; setAdding(false); search(); }
  else if (key === "y") act("citekey");
  else if (key === "b") act("bibtex");
  else if (key === "c") {
    const ids = [...state.marked.values()].map((i) => i.work_id).filter(Boolean);
    if (!state.marked.size) act("cite");
    else if (ids.length) copyCitations({ work_ids: ids });
  }
  else if (key === "r") act("read");
  else if (key === "q") act("queue");
  else if (key === "Q") {
    event.preventDefault();
    const item = state.items[state.selected];
    if (!item?.work_id) return;
    if (!item.queued) await act("queue");
    await detailDone;
    const box = $("qnote");
    if (box) { box.focus(); box.select(); }
  }
  else if (key === "n" && $("note")) { event.preventDefault(); focusNote(); }
  else if (/^[1-4]$/.test(key) && $("detail").querySelector(".dtabs")) showTab(Number(key));
  else if (key === "m") {
    state.scope = state.scope === "all" ? "library" : "all";
    say(state.scope === "all" ? "showing course material too" : "papers only");
    search();
  }
  else if (key === "R") {
    say("scanning …", 0);
    const result = await post("/api/scan");
    say(`scanned ${result.seen} pdfs, ${result.changes} changes`);
    loadSidebar(); search();
  }
  else if (key === "t") {
    document.documentElement.dataset.mode = isDark() ? "light" : "dark";
    try { localStorage.setItem("refs-theme", document.documentElement.dataset.mode); } catch {}
  }
  else if (key === "?") { $("helptext").textContent = HELP; $("help").showModal(); }
  else if (key === "w") toggleWatchPanel();
  else if (key === "Escape" && !$("watchpanel").hidden) toggleWatchPanel(false);
  else if (key === ",") {
    state.context = null; state.tag = null; state.collection = null; state.view = "settings";
    markSidebar(); search();
  }
});
