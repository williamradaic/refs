// The Keyboard shortcuts window (?), and the Search filters one (Help menu).
// SHORTCUTS is also what the tests check against the key handler, so a key
// that works is a key that is listed.

import { esc } from "./api.js";
import { openDialog } from "./dialog.js";

export const SHORTCUTS = [
  ["Move", [["j k", "down, up"], ["g G", "first, last"], ["/", "search"], ["esc", "clear"]]],
  ["Open", [["⏎", "the PDF"], ["p", "in Preview"], ["f", "in Finder"], ["A", "its appendix"]]],
  ["Read", [["q", "queue"], ["Q", "queue, with a reason"], ["r", "next reading status"], ["n", "write a note"], ["1–4", "the tabs"]]],
  ["Copy", [["c", "citation"], ["b", "BibTeX"], ["y", "key"]]],
  ["Organize", [["#", "add to a project or course"], ["F", "move to folder"], ["C", "copy to folder"],
    ["u", "undo the last move"]]],
  ["Select", [["x", "this paper"], ["⌘A", "every paper"], ["⌘", "with a click: one more"], ["⇧", "with a click: a range"]]],
  ["Window", [["[ ]", "the library, the details"], ["a", "add a paper"], [".", "the paper’s menu"], ["F10", "the menu bar"],
    ["w", "folder activity"], [",", "settings"], ["t", "light or dark"], ["m", "course material"],
    ["R", "check the folders now"], ["?", "this window"]]],
];

// The everyday filters, shown with the keys; then the rest, in their own window.
export const FILTERS = [
  ["#220a", "a project or course"], ["author:smith", "an author"], ["year:2019", "a year"],
  ["tag:theory", "a field or method"], ["read:unread", "a reading status"], ["queued:yes", "on the queue"],
  ["status:needs-review", "to check"], ["has:retraction", "retracted"],
];
export const MORE_FILTERS = [
  ["#219a/public-economics", "one part of it"], ["course:101", "every course with that name"],
  ["project:thesis", "every project with that name"], ["topic:demand", "a topic folder"],
  ["kind:book", "books only"], ["has:appendix", "with an online appendix"], ["has:correction", "corrected since"],
];
const MATCHES = [["=", "it has your words"], ["≈", "it is close in meaning"], ["✦", "the AI’s pick, with its reason"]];

const kbd = (keys) => keys.split(" ").map((k) => `<kbd>${esc(k)}</kbd>`).join("");
const keySection = ([title, rows]) => `<section><h3 class="heading">${esc(title)}</h3><dl class="keylist">${
  rows.map(([keys, what]) => `<dt>${kbd(keys)}</dt><dd>${esc(what)}</dd>`).join("")}</dl></section>`;
// A filter is a button: it goes into the search field, ready to edit.
const filterRows = (rows) => rows.map(([filter, what]) =>
  `<dt><button type="button" class="filter" data-filter="${esc(filter)}" title="put it in the search field">${
    esc(filter)}</button></dt><dd>${esc(what)}</dd>`).join("");
const filterSection = (title, rows) =>
  `<section><h3 class="heading">${esc(title)}</h3><dl class="filterlist">${filterRows(rows)}</dl></section>`;

let show = null;            // what to do with a filter that was clicked

let box = null;             // the window, while one is open
function openWindow(title, body) {
  box?.close();
  box = openDialog({ label: title, width: 880, className: "keywindow", onClose: () => { box = null; }, body:
    `<div class="keyhead"><h2 class="dialog-title" tabindex="-1" autofocus>${esc(title)}</h2><button type="button" class="btn" data-close>Close <kbd>esc</kbd></button></div>${body}` });
  box.addEventListener("click", (event) => {
    const filter = event.target.closest("[data-filter]")?.dataset.filter;
    if (filter) { box.close(); show?.(filter); }
  });
}

export function openShortcuts() {
  openWindow("Keyboard shortcuts",
    `<div class="keycolumns">${SHORTCUTS.map(keySection).join("")}${filterSection("Search filters", FILTERS)}</div>`);
}

export function openFilters() {
  openWindow("Search filters",
    `<p class="keynote">Type them in the search field, alone or with words. Click one to start from it.</p>
    <div class="filtercolumns">${filterSection("Everyday", FILTERS)}<div>${filterSection("More", MORE_FILTERS)}<section>
    <h3 class="heading">How a paper matched</h3><dl class="filterlist">${MATCHES.map(([sign, what]) =>
      `<dt class="sign">${sign}</dt><dd>${esc(what)}</dd>`).join("")}</dl></section></div></div>`);
}

export const shortcutsOpen = () => Boolean(box);

export function wireShortcuts({ useFilter }) { show = useFilter; }
