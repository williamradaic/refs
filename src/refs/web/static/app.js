// refs: starts the page. Plain browser ES modules, no build step; what each does is in docs/interface.md.

import { followFolders } from "./js/activity.js";
import { openAddPaper, wireAdding } from "./js/adding.js";
import { $ } from "./js/api.js";
import { applyLayout } from "./js/columns.js";
import { ICONS } from "./js/icons.js";
import { search } from "./js/list.js";
import { maybeOnboard } from "./js/onboarding.js";
import { decodeHash } from "./js/router.js";
import { wireSettingsEvents } from "./js/settings.js";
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
import "./js/sidebar_page.js";
import "./js/menus.js";
import "./js/menubar.js";
import "./js/keys.js";

wireSettingsEvents(modCtx);
wireAdding();

// --- start & URL hash routing ------------------------------------------------------------

function applyHashRoute(hash = location.hash) {
  const route = decodeHash(hash);
  if (!route) return null;
  state.collection = route.collection;
  state.collectionFilter = route.collectionFilter || "all";
  state.tag = route.tag;
  state.context = route.context;
  state.view = route.view || "all";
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

try {
  const saved = localStorage.getItem("refs-theme");
  if (saved) document.documentElement.dataset.mode = saved;
} catch {}
// Links into the app: /?q=blp opens with that search, /?add=<link> opens the
// window to add a paper with the link filled in (Enter confirms). Used by the Raycast quicklinks.
const params = new URLSearchParams(location.search);
if (params.get("q")) {
  state.query = params.get("q").trim();
  $("q").value = state.query;
}
$("toggle-side").innerHTML = ICONS.side(true);
$("toggle-detail").innerHTML = ICONS.detail(true);
$("narrow-menu").innerHTML = ICONS.lines;
const initialWork = applyHashRoute();
applyLayout();
loadSidebar();
search(initialWork);
maybeOnboard(modCtx);

followFolders();
if (params.get("add")) openAddPaper({ thing: params.get("add").trim() });
$("addbutton").addEventListener("click", () => openAddPaper());
