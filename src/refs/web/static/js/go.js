// Going somewhere from a button: a project, a view, or one paper.

import { search } from "./list.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";

// goTo({ collection: "219a" }) or goTo({ view: "settings" }), with the search emptied.
export async function goTo({ collection = null, view = "all" }, keep = null) {
  Object.assign(state, { collection, view, collectionFilter: "all", context: null, tag: null, query: "" });
  document.getElementById("q").value = "";
  await loadSidebar();
  markSidebar();
  search(keep);
}

export const openPaper = (workId) => goTo({}, workId);
