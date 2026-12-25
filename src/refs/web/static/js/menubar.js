// The menu bar.

import { $ } from "./api.js";
import { clearMarks } from "./batch.js";
import { renderColumnMenu } from "./columns.js";
import { detailTab, showTab } from "./detail.js";
import { search } from "./list.js";
import { SEP, barClosed, batchMenu, ctx, openMenu, rowMenu } from "./menus.js";
import { markSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- the menu bar ---------------------------------------------------------------------------
// Every action has one home here, and the home shows its key. An item that
// has a key runs by pressing it (pressKey), so a menu and its key can never
// do different things; Paper is the same menu as right-click and ".".

const pressKey = (key, extra = {}) => document.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, ...extra }));
// Dark is on when the background is not the light one (whether the theme came
// from the system or from t).
export const isDark = () => {
  const mode = document.documentElement.dataset.mode;
  return mode === "dark" || (mode !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
};
const ticked = (on, label) => `${on ? "☑" : "☐"} ${label}`;
// A sidebar view (Go, Triage), as a click on its sidebar entry would choose it.
const goView = (view) => () => {
  Object.assign(state, { context: null, tag: null, collection: null, collectionFilter: "all", view });
  markSidebar(); search();
};
const viewItem = (view, label, count) => ({
  label: `${state.view === view && !state.collection && !state.context && !state.tag ? "•" : " "} ${label}${
    count != null ? `  (${count})` : ""}`, run: goView(view) });

export const BAR = {
  File: () => [
    { label: "Add a paper…", key: "a", run: () => pressKey("a") },
    { label: "Batch import…", run: goView("import") },
    SEP,
    { label: "Scan the folders now", key: "R", run: () => pressKey("R") },
    { label: "Folder watcher", key: "w", run: () => pressKey("w") },
    SEP,
    { label: "Bookmarklet…", run: () => window.open("/bookmarklet", "_blank") },
    { label: "Settings…", key: ",", run: () => pressKey(",") },
  ],
  Edit: () => [
    { label: "Search", key: "/", run: () => pressKey("/") },
    SEP,
    { label: "Tick this row", key: "x", off: !state.items.length, run: () => pressKey("x") },
    { label: "Tick every row", key: "⌘A", off: !state.items.length, run: () => pressKey("a", { metaKey: true }) },
    { label: "Clear the ticks", key: "esc", off: !state.marked.size, run: clearMarks },
    SEP,
    { label: "Undo the last filing", key: "u", off: !state.lastFiled && "nothing to undo", run: () => pressKey("u") },
  ],
  View: () => {
    const tabs = Boolean($("detail").querySelector(".dtabs"));
    return [
      { label: "Columns…", run: () => { renderColumnMenu(); $("colmenu").hidden = false; } },
      { label: ticked(state.scope === "all", "Show course material"), key: "m", run: () => pressKey("m") },
      SEP,
      ...["overview", "note", "highlights", "record"].map((name, n) => ({
        label: `${tabs && detailTab === n + 1 ? "•" : " "} Detail: ${name}`, key: String(n + 1), off: !tabs,
        run: () => showTab(n + 1) })),
      SEP,
      { label: ticked(isDark(), "Dark theme"), key: "t", run: () => pressKey("t") },
      { label: "Sidebar sections…", run: goView("sidebar") },
    ];
  },
  Paper: () => {
    const row = $("list").querySelector(".row.sel");
    const menu = state.marked.size ? batchMenu() : row ? rowMenu(row) : null;
    return menu ? { title: menu.title, items: menu.items } : [{ label: "no paper is highlighted", off: true }];
  },
  Go: () => {
    const p = state.sidebar?.presets ?? {};
    return [
      viewItem("all", "All papers", p.all), viewItem("queue", "Queue", p.queue),
      viewItem("unread", "Unread", p.unread), viewItem("reading", "Reading", p.reading),
      p.skimmed != null && viewItem("skimmed", "Skimmed", p.skimmed), viewItem("read", "Read", p.read),
      viewItem("wanted", "No pdf yet", p.wanted),
      SEP,
      { label: "First row", key: "g", off: !state.items.length, run: () => pressKey("g") },
      { label: "Last row", key: "G", off: !state.items.length, run: () => pressKey("G") },
    ];
  },
  Triage: () => {
    const p = state.sidebar?.presets ?? {};
    return [
      viewItem("triage", "Everything", (p.review ?? 0) + (p.renames ?? 0) + (p.copies ?? 0)), SEP,
      viewItem("review", "Needs review", p.review),
      viewItem("notices", "Retracted", p.notices ?? 0), viewItem("updates", "Published since", p.updates ?? 0),
      viewItem("renames", "Renames", p.renames), viewItem("copies", "Copies", p.copies),
      viewItem("downloads", "Downloads", p.downloads), viewItem("inbox", "Inbox", p.inbox),
      p.unprocessed ? viewItem("unprocessed", "Not identified", p.unprocessed) : null,
    ];
  },
  Help: () => [
    { label: "Keys and search filters", key: "?", run: () => pressKey("?") },
    { label: "Bookmarklet…", run: () => window.open("/bookmarklet", "_blank") },
  ],
};

// Open one of the bar's menus under its title.
export function openBar(name, keyboard = false) {
  const button = $("menubar").querySelector(`[data-menu="${name}"]`);
  const made = BAR[name]();
  const { title = null, items } = Array.isArray(made) ? { items: made } : made;
  const box = button.getBoundingClientRect();
  if (openMenu(box.left, box.bottom + 2, title, items, button, keyboard)) ctx.bar = name;
}
$("menubar").addEventListener("click", (event) => {
  const name = event.target.closest(".mb")?.dataset.menu;
  if (!name) return;
  event.stopPropagation();
  // The mousedown that began this click closed the menu if it was open: leave it closed.
  if (barClosed.name === name && performance.now() - barClosed.at < 400) return;
  openBar(name);
});
// With a menu open, pointing at another title opens that one instead.
$("menubar").addEventListener("mouseover", (event) => {
  const name = event.target.closest(".mb")?.dataset.menu;
  if (name && ctx.bar && ctx.bar !== name) openBar(name);
});
