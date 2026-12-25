// refs: starts the page. Plain browser ES modules, no build step; what each does is in docs/interface.md.

import { setAdding } from "./js/add.js";
import { $, say } from "./js/api.js";
import { applyLayout } from "./js/columns.js";
import { ICONS } from "./js/icons.js";
import { wireImportEvents } from "./js/importer.js";
import { search } from "./js/list.js";
import { maybeOnboard } from "./js/onboarding.js";
import { decodeHash } from "./js/router.js";
import { takeOverOldChoices } from "./js/prefs.js";
import { openSettings } from "./js/settings.js";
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
import "./js/folders.js";
import "./js/collections.js";
import "./js/sidebar_page.js";
import "./js/menus.js";
import "./js/menubar.js";
import "./js/keys.js";
import "./js/watch.js";

wireImportEvents(modCtx);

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
// add bar with the link filled in (Enter confirms). Used by the Raycast quicklinks.
const params = new URLSearchParams(location.search);
if (params.get("q")) {
  state.query = params.get("q").trim();
  $("q").value = state.query;
}
setAdding(false);
$("toggle-side").innerHTML = ICONS.side(true);
$("toggle-detail").innerHTML = ICONS.detail(true);
$("narrow-menu").innerHTML = ICONS.lines;
const initialWork = applyHashRoute();
applyLayout();
loadSidebar();
search(initialWork);
maybeOnboard(modCtx);

if (params.get("add")) {
  setAdding(true);
  $("q").value = params.get("add").trim();
  say("press Enter to add it");
}
