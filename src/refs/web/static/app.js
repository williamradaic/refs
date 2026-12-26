// refs: starts the page. Plain browser ES modules, no build step; what each does is in docs/interface.md.

import { followFolders } from "./js/activity.js";
import { openAddPaper, wireAdding } from "./js/adding.js";
import { $ } from "./js/api.js";
import { applyLayout } from "./js/columns.js";
import { search } from "./js/list.js";
import { placeWordmark } from "./js/logo.js";
import { useFilter, wireMenus } from "./js/menus.js";
import { maybeOnboard } from "./js/onboarding.js";
import { wirePanels } from "./js/panels.js";
import { takeOverOldChoices } from "./js/prefs.js";
import { decodeHash } from "./js/router.js";
import { openSettings } from "./js/settings.js";
import { wireShortcuts } from "./js/shortcuts.js";
import { loadSidebar, markSidebar } from "./js/sidebar.js";
import { state } from "./js/state.js";
import { modCtx } from "./js/views.js";
import "./js/batch.js";
import "./js/detail.js";
import "./js/cite.js";
import "./js/appendices.js";
import "./js/notes.js";
import "./js/record.js";
import "./js/actions.js";
import "./js/triage.js";
import "./js/downloads.js";
import "./js/inbox.js";
import "./js/searchbar.js";
import "./js/collections.js";
import "./js/keys.js";

placeWordmark(23);
wireAdding();
wireMenus();
wirePanels();
wireShortcuts({ useFilter });

// --- start & URL hash routing ------------------------------------------------------------

function applyHashRoute(hash = location.hash) {
  const route = decodeHash(hash);
  if (!route) return null;
  state.collection = route.collection;
  state.collectionFilter = route.collectionFilter || "all";
  state.tag = route.tag;
  state.context = route.context;
  // Settings is a window over the page, not a view: older links still open it.
  const asked = { settings: null, sidebar: "show" };
  state.view = route.view in asked ? "all" : route.view || "all";
  if (route.view in asked) openSettings(asked[route.view]);
  state.query = route.query || "";
  $("q").value = state.query;
  return route.workId;
}

window.addEventListener("hashchange", () => {
  const wid = applyHashRoute();
  markSidebar();
  search(wid);
});

// --- start --------------------------------------------------------------------------------

takeOverOldChoices();
// Links into the app: /?q=blp opens with that search, /?add=<link> opens the
// window to add a paper with the link filled in (Enter confirms). Used by the Raycast quicklinks.
const params = new URLSearchParams(location.search);
if (params.get("q")) {
  state.query = params.get("q").trim();
  $("q").value = state.query;
}
const initialWork = applyHashRoute();
applyLayout();
const sidebarLoaded = loadSidebar();
// The headings of a project's list come from its parts, which the sidebar brings.
if (state.collection) sidebarLoaded.catch(() => {}).then(() => search(initialWork));
else search(initialWork);
maybeOnboard(modCtx);

followFolders();
if (params.get("add")) openAddPaper({ thing: params.get("add").trim() });
$("addbutton").addEventListener("click", () => openAddPaper());
