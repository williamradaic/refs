// The search bar, and the name at the top left that takes you home.

import { $ } from "./api.js";
import { ICONS } from "./icons.js";
import { search } from "./list.js";
import { markSidebar } from "./sidebar.js";
import { state } from "./state.js";

$("prompt").innerHTML = ICONS.search;

// The window changed its size (panels.js): a small one has no room for the examples.
const examples = $("q").placeholder;
document.addEventListener("refs:panels", () => {
  $("q").placeholder = document.documentElement.dataset.window === "small" ? "Search" : examples;
});

let typing;
$("q").addEventListener("input", () => {
  state.query = $("q").value.trim();
  clearTimeout(typing);
  typing = setTimeout(search, 120);        // wait for a pause in typing
});

$("q").addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if ($("q").value) clearSearch();
    $("q").blur();
  } else if (event.key === "Enter") {
    clearTimeout(typing);
    $("q").blur();
    if (state.query) search(null, "auto");
  } else if (event.key === "ArrowDown") {
    event.preventDefault();
    $("q").blur();
  }
});

export function clearSearch() {
  clearTimeout(typing);
  $("q").value = "";
  state.query = "";
  search();
}

export function searchFor(query) {
  $("q").value = state.query = query;
  search();
}

// Back to all papers, with the search box emptied (the row selection for a batch
// stays). A ⌘-click still opens a new tab.
$("brand").addEventListener("click", (event) => {
  if (event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  Object.assign(state, { collection: null, collectionFilter: "all", context: null, tag: null, view: "all" });
  clearSearch();
  markSidebar();
});
