// The keyboard, and the keys named in the footer.

import { act } from "./actions.js";
import { toggleActivity } from "./activity.js";
import { openAddPaper } from "./adding.js";
import { $, copyBibtex, esc, post, say, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { batchAct, clearMarks, markRow, paintMarks } from "./batch.js";
import { copyCitations, retractedNote } from "./cite.js";
import { detailDone, focusNote, showTab } from "./detail.js";
import { dialogOpen } from "./dialog.js";
import { search, select } from "./list.js";
import { copyKeys, openBar, openPaperMenu, selectedKeys, selectedWorks } from "./menus.js";
import { saveNote } from "./notes.js";
import { closeOver, pickedPaper, revealDetails, togglePanel } from "./panels.js";
import { openAddTo } from "./pickers.js";
import { toggleMode } from "./prefs.js";
import { clearSearch } from "./searchbar.js";
import { openSettings } from "./settings.js";
import { openShortcuts, shortcutsOpen } from "./shortcuts.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { openTag } from "./tags.js";
import { TRIAGE_VIEWS, triageKey } from "./triage.js";
import { undo } from "./undo.js";
import { REVIEW_VIEWS } from "./views.js";
import { count } from "./words.js";

// --- the bottom line's keys ---------------------------------------------------------------
// The footer lists the keys that work where you are, not one fixed set: the
// list's everyday keys, the selection's while there is one, the note's while
// you write, and the few global ones on the review and settings pages. Every
// key here is one the handler below already knows.
const KEYSETS = {
  list:  [["j k", "move"], ["⏎", "open"], ["q", "queue"], ["r", "status"], ["n", "note"], ["c b y", "copy"], ["1–4", "tabs"],
          [".", "menu"], ["[ ]", "sidebars"], ["?", "all keys"]],
  marked: [["x", "select"], ["⌘A", "all"], ["#", "add to"], ["T", "tag"], ["c b y", "copy"], ["esc", "clear"],
           [".", "menu"], ["?", "all keys"]],
  note:  [["esc", "save and leave"], ["⌘S", "save"]],
  triage: [["j k", "move"], ["⏎", "accept"], ["1–3", "choose"], ["s", "skip"], ["x", "tick"], ["A", "accept ticked"],
           ["u", "undo"], ["e", "edit"], ["?", "all keys"]],
  page:  [["/", "search"], ["a", "add"], [",", "settings"], ["w", "activity"], ["[ ]", "sidebars"], ["?", "all keys"]],
};
// In a small window there is room for these alone.
const FEW = new Set(["⏎", ".", "esc", "?"]);
export function drawKeys() {
  const el = $("keys");
  if (!el) return;
  const set = document.activeElement?.id === "note" ? "note"
    : TRIAGE_VIEWS.has(state.view) && !state.context && !state.tag && !state.collection ? "triage"
    : REVIEW_VIEWS[state.view] && !state.context && !state.tag && !state.collection ? "page"
    : state.marked.size ? "marked" : "list";
  if (el.dataset.set === set) return;
  el.dataset.set = set;
  el.innerHTML = KEYSETS[set].map(([keys, what]) =>
    `<span${FEW.has(keys) ? "" : ` class="more"`}>${keys.split(" ").map((k) => `<kbd>${esc(k)}</kbd>`).join("")} ${esc(what)}</span>`).join("");
}
document.addEventListener("focusin", (event) => { if (event.target.id === "note") drawKeys(); });
document.addEventListener("focusout", (event) => { if (event.target.id === "note") setTimeout(drawKeys); });

// --- keyboard ---------------------------------------------------------------------------

document.addEventListener("keydown", async (event) => {
  if (dialogOpen()) {                        // a window over the page has the keyboard
    if (event.key === "?" && shortcutsOpen() && !event.target.matches?.("input, textarea")) { event.preventDefault(); dialogOpen().close(); }
    return;
  }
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
  if ((event.metaKey || event.ctrlKey) && event.key === "z" && !event.altKey) { event.preventDefault(); undo(); return; }
  const key = event.key;
  // [ and ] need Alt on some keyboards (German, Portuguese, …).
  if ((key === "[" || key === "]") && !event.metaKey) { event.preventDefault(); togglePanel(key === "[" ? "side" : "detail"); return; }
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const moves = { j: 1, ArrowDown: 1, k: -1, ArrowUp: -1 };
  if (key in moves) { event.preventDefault(); select(state.selected + moves[key]); }
  else if (key === "g") select(0);
  else if (key === "G") select(state.items.length - 1);
  else if (key === "/") { event.preventDefault(); $("q").focus(); $("q").select(); }
  else if (key === "a") { event.preventDefault(); openAddPaper(); }
  else if (key === "Enter" || key === "o") { if (!pickedPaper()) act("open"); }
  else if (key === "." || (key === "F10" && event.shiftKey)) { event.preventDefault(); openPaperMenu(); }
  else if (key === "F10") { event.preventDefault(); openBar("File", true); }
  else if (key === "A") act("appendix");
  else if (key === "p") act("preview");
  else if (key === "f") act("reveal");
  else if (key === "#") {
    event.preventDefault();
    if (state.marked.size) { batchAct("collect"); return; }
    const id = state.items[state.selected]?.work_id;
    if (id) openAddTo([id]);
  }
  else if (key === "T") {
    event.preventDefault();
    if (state.marked.size) { batchAct("tag"); return; }
    const id = state.items[state.selected]?.work_id;
    if (id) openTag([id]);
  }
  else if (key === "x" && state.items.length) {
    markRow(state.selected);
    select(state.selected + 1);              // also redraws the detail pane
    paintMarks();
  }
  else if (key === "u") undo();
  else if (key === "Escape" && closeOver()) event.preventDefault();
  else if (key === "Escape" && !$("watchpanel").hidden) toggleActivity(false);
  else if (key === "Escape" && state.marked.size) clearMarks();
  else if (key === "Escape" && state.query) clearSearch();
  else if (key === "y") {
    if (!state.marked.size) act("citekey");
    else { const keys = selectedKeys(); if (keys.length) copyKeys(keys); }
  }
  else if (key === "b") {
    if (!state.marked.size) act("bibtex");
    else { const ids = selectedWorks(); if (ids.length) copyBibtex(ids, retractedNote(ids)); }
  }
  else if (key === "c") {
    const ids = selectedWorks();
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
    if (box) { revealDetails(); box.focus(); box.select(); }
  }
  else if (key === "n" && $("note")) { event.preventDefault(); revealDetails(); focusNote(); }
  else if (/^[1-4]$/.test(key) && $("detail").querySelector(".dtabs")) { revealDetails(); showTab(Number(key)); }
  else if (key === "R") {
    say("Checking the folders …", 0);
    let result;
    try { result = await post("/api/scan"); }
    catch { sayBad(NOT_ANSWERING); return; }
    if (result.detail) { sayBad(result.detail); return; }
    say(`Checked ${count(result.seen, "PDF")}: ${result.changes ? count(result.changes, "change") : "nothing new"}.`);
    loadSidebar(); search();
  }
  else if (key === "t") toggleMode();
  else if (key === "?") { event.preventDefault(); openShortcuts(); }
  else if (key === "w") toggleActivity();
  else if (key === ",") {
    event.preventDefault();
    openSettings();
  }
});
