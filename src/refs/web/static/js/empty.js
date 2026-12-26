// What a list with nothing in it says: why, and what to do about it. The helper is there
// only for an empty library or project, and when a search finds nothing.

import { openAddPaper } from "./adding.js";
import { aiName, offlineHtml, watchStatus } from "./activity.js";
import { blockedHtml } from "./access.js";
import { $, esc } from "./api.js";
import { APP } from "./brand.js";
import { goTo } from "./go.js";
import { chooseImportFolder } from "./folder_import.js";
import { helper } from "./helper.js";
import { openImport } from "./importer.js";
import { say } from "./messages.js";
import { meant, search } from "./list.js";
import { clearSearch, searchFor } from "./searchbar.js";
import { markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { sentence } from "./words.js";

const button = (what, label, main = false) => `<button type="button" class="btn${main ? " main" : ""}" data-empty="${what}">${label}</button>`;

export function screen({ title, text = "", buttons = "", says = "", drop = false }) {
  return `<div class="empty-screen${drop ? " drop" : ""}"><div>${says ? helper(says) : ""}<h2>${esc(title)}</h2>${
    text ? `<p class="dim">${text}</p>` : ""}${buttons ? `<div class="buttons">${buttons}</div>` : ""}</div></div>`;
}

const VIEWS = {
  queue: ["Your queue is empty", "Press <kbd>q</kbd> on a paper to put it here."],
  unread: ["Nothing unread", "New papers start here."],
  reading: ["Nothing half-read", "A paper moves here when you start marking its PDF, or when you press <kbd>r</kbd>."],
  skimmed: ["Nothing skimmed", "Press <kbd>r</kbd> on a paper to change its reading mark."],
  read: ["Nothing read yet", "Press <kbd>r</kbd> on a paper to change its reading mark."],
  wanted: ["Every paper has its PDF", ""],
  notices: ["No retracted papers", "Crossref is asked about yours every week."],
  aside: ["Nothing was set aside", "A PDF that was read and is no paper, such as a form or a receipt, is listed here instead of with your papers."],
  unprocessed: ["Every PDF is identified", ""],
};

export function emptyHtml() {
  const { collection, collectionFilter, context, tag, query, view, asked, library } = state;
  const narrowed = collection || context || tag || view !== "all";
  if (query && state.searchError) {
    return screen({ title: "This search did not work", text: esc(sentence(state.searchError)), buttons: button("clear", "Clear the search") });
  }
  if (query && state.better) {
    return screen({ says: "nothing", title: "Nothing matches", text: "No paper has these words as you typed them.",
      buttons: button("better", `Did you mean ${esc(meant())}?`, true) + button("clear", "Clear the search") });
  }
  if (query) {
    return screen({ says: "nothing", title: "Nothing matches",
      text: `No paper ${narrowed ? "here " : ""}has these words, not even inside its PDF, and none is close in meaning.${asked ? ` ${esc(aiName())} looked too.` : ""}`,
      buttons: (narrowed ? button("everywhere", "Search all papers") : button("clear", "Clear the search")) + button("add", "Add a paper…") });
  }
  if (collection && collectionFilter !== "all") {
    return screen({ title: `Nothing here is ${{ wanted: "missing its PDF" }[collectionFilter] ?? collectionFilter}`, buttons: button("whole", `Show all of ${esc(collection)}`) });
  }
  if (collection) {
    return screen({ drop: true, says: "empty", title: "No papers here yet",
      text: "Drop PDFs, a .bib or a .ris file on this page, or pick papers you already have.",
      buttons: button("add", "Add paper…", true) + button("pick", "Pick from the library") });
  }
  if (view === "all" && !context && !tag) {
    if (watchStatus?.blocked?.length) return "";          // the box above the list says why
    return screen({ drop: true, says: "empty", title: "No papers yet",
      text: `Drop PDFs here, add one by its link or DOI, or save PDFs into <span class="mono">${esc(library)}</span>. ${APP} names them and fills in the details.`,
      buttons: button("add", "Add a paper… <kbd>a</kbd>", true) + button("import", "Import a list…") + button("import-folder", "Import a folder…") });
  }
  const [title, text] = (!context && !tag && VIEWS[view]) || ["No papers here", ""];
  return screen({ title, text });
}

// Over the list, whatever it holds: refs is not answering, or a folder cannot be read.
export function listAlerts() {
  const main = state.view === "all" && !state.collection && !state.context && !state.tag && !state.query;
  return offlineHtml() + (main ? blockedHtml(watchStatus?.blocked, watchStatus?.program, { library: watchStatus?.library }) : "");
}

$("list").addEventListener("click", (event) => {
  const what = event.target.closest("[data-empty]")?.dataset.empty;
  if (what === "add") openAddPaper();
  else if (what === "import") openImport(state.collection ?? "");
  else if (what === "import-folder") chooseImportFolder();
  else if (what === "clear") clearSearch();
  else if (what === "better") searchFor(state.better.query);
  else if (what === "whole") { state.collectionFilter = "all"; search(); }
  else if (what === "everywhere") {
    Object.assign(state, { collection: null, collectionFilter: "all", context: null, tag: null, view: "all" });
    markSidebar();
    search(null, "auto");
  } else if (what === "pick") {
    const name = state.collection;
    goTo({}).then(() => say(`Select papers with ⌘-click or x, then press # to add them to ${name}.`, 15000, { tone: "dim" }));
  }
});
