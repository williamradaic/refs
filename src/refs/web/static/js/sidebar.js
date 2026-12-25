// The sidebar: its sections, and moving, pinning, hiding and folding what is in them.

import { $, esc, get, post, say, sayBad } from "./api.js";
import { APP } from "./brand.js";
import { ICONS, MARKS } from "./icons.js";
import { drawKeys } from "./keys.js";
import { search } from "./list.js";
import { openProject, projectIcon, repaintLooks } from "./projects.js";
import { openSettings } from "./settings.js";
import { state } from "./state.js";

// --- sidebar -------------------------------------------------------------------

let sidebarAgain = null;
export async function loadSidebar() {
  state.sidebar = await get("/api/sidebar");
  // macOS is asking whether refs may read Downloads: look again until it is answered.
  clearTimeout(sidebarAgain);
  if (state.sidebar.presets.downloads === "waiting") sidebarAgain = setTimeout(loadSidebar, 5000);
  drawSidebar();
  repaintLooks();
}

// --- sidebar preferences ---------------------------------------------------------------
// How each section looks, in this browser (like the column layout): its sort,
// folded or not, hidden or not, and whether empty collections show. Pins and
// hidden collections are different: they belong to the collections and are
// saved with them (collections.json), so they follow you to your other Macs.
export const SORTS = { custom: "in my order", az: "A to Z", newest: "newest first",
  recent: "by last addition", size: "by number of papers" };
export const SORT_CHOICES = { pinned: ["custom", "az", "newest", "recent", "size"],
  project: ["custom", "az", "newest", "recent", "size"] };
const SIDE_DEFAULT = { sort: { pinned: "custom", project: "custom" }, folded: {}, hidden: [], empty: {}, quiet: true, v: 2 };
// Sections that cannot be hidden: the way to everything else, and to settings.
export const KEEP_SECTIONS = new Set(["library", "refs"]);

function loadSide() {
  try {
    const saved = JSON.parse(localStorage.getItem("refs-sidebar"));
    // Before version 2 the Review section listed empty queues by default; a
    // sidebar saved then takes on the new default once.
    if (saved) return { ...structuredClone(SIDE_DEFAULT), ...saved, sort: { ...SIDE_DEFAULT.sort, ...saved.sort },
      ...((saved.v ?? 1) < 2 ? { quiet: true, v: 2 } : {}) };
  } catch {}
  return structuredClone(SIDE_DEFAULT);
}
state.side = loadSide();
// Save and redraw.
export function saveSide() {
  try { localStorage.setItem("refs-sidebar", JSON.stringify(state.side)); } catch {}
  drawSidebar();
}

// The comparison for a sort mode. `field` holds "my order": `order` for
// projects, `pinned` for pins. Unknown dates and places go last.
function sorter(mode, field = "order") {
  const az = (a, b) => a.name.localeCompare(b.name);
  const desc = (key) => (a, b) => (b[key] ?? -Infinity) - (a[key] ?? -Infinity) || az(a, b);
  return {
    custom: (a, b) => (a[field] ?? Infinity) - (b[field] ?? Infinity) || az(a, b),
    newest: desc("created_at"), recent: desc("used_at"),
    size: (a, b) => b.works - a.works || az(a, b),
  }[mode] ?? az;
}

// Draw the sidebar from the last answer (state.sidebar). Hiding, pinning or
// moving changes that answer in place and redraws at once; the server is
// told meanwhile.
export function drawSidebar() {
  const data = state.sidebar;
  if (!data) return;
  state.dump = data.dump || state.dump;
  // Each collection's details, for the reading-list headings (groupOf) and the menus.
  state.collectionInfo = Object.fromEntries((data.collections ?? []).map((c) => [c.name, c]));
  state.proxy = data.proxy ?? "";     // the library proxy (settings), "" = none
  // A row: an icon where one helps, its name, how many papers.
  const nav = (label, count, attrs, { sub = false, icon = "" } = {}) =>
    `<div class="nav${sub ? " sub" : ""}" tabindex="-1" ${attrs}>${icon ? `<i class="ni">${icon}</i>` : ""}<span>${
      esc(label)}</span><span class="n">${count}</span></div>`;
  const sections = [];                 // [key, title, body], in order
  const add = (key, title, body) => sections.push([key, title, body]);

  const p = data.presets;
  let html = nav("All papers", p.all, `data-view="all"`);
  for (const [view, label] of [["unread", "Unread"], ["queue", "Queued"], ["skimmed", "Skimmed"], ["reading", "Reading"], ["read", "Read"]]) {
    if (p[view] != null) html += nav(label, p[view], `data-view="${view}"`, { icon: MARKS[view === "queue" ? "queued" : view] });
  }
  if (p.wanted || state.view === "wanted") html += nav("No PDF yet", p.wanted, `data-view="wanted"`);
  if (p.aside || state.view === "aside") html += nav("Not papers", p.aside, `data-view="aside" title="PDFs that were read, are not papers, and are left out of the lists"`);
  add("library", "Library", html);

  add("pinned", "Pinned", pinnedNav(data.collections ?? []));

  // Things that want a decision from you. "Only what needs you" (the
  // section's menu) leaves out the ones at 0, except the one you are on.
  const review = (view, label, count) => (count == null || (state.side.quiet && !count && state.view !== view)) ? ""
    : nav(label, count, `data-view="${view}"`);
  const kinds = [p.review, p.renames, p.copies].filter(Boolean);
  html = kinds.length > 1 || state.view === "triage" ? nav("Everything", kinds.reduce((n, k) => n + k, 0), `data-view="triage"`) : "";
  html += review("review", "Needs review", p.review);
  html += review("notices", "Retracted", p.notices ?? 0);
  html += review("updates", "Published since", p.updates ?? 0);
  html += review("renames", "Renames", p.renames);
  html += review("copies", "Copies", p.copies);
  html += p.downloads === "waiting"
    ? nav("Downloads", "…", `data-view="downloads" title="Waiting for macOS to open this folder"`)
    : review("downloads", "Downloads", p.downloads);
  html += review("inbox", "From coauthors", p.inbox);
  if (p.unprocessed) html += nav("Not identified", p.unprocessed, `data-view="unprocessed"`);
  add("review", "Triage", html || `<div class="nav more"><span>Nothing to decide</span></div>`);

  add("project", "Projects", projectSection(data.collections ?? []));

  // PDFs loose in a watched folder, in no project's folder. The quick-add
  // folder is the library itself, so it is not listed.
  html = data.contexts.filter((c) => !c.collection && c.key !== "dump")
    .map(({ key, count }) => nav(key, count, `data-context="${esc(key)}"`)).join("");
  add("other", "Loose files", html);
  add("fields", "Fields", data.fields.map(([tag, count]) => nav(tag, count, `data-tag="${esc(tag)}"`)).join(""));
  html = nav("Sidebar…", "", `data-view="sidebar"`) + nav("Settings…", ",", `data-view="settings"`);
  add("refs", APP, html);

  // Each section: a heading (click folds it, right-click has its options),
  // then its entries. A section with nothing in it is left out.
  state.sideSections = sections.filter(([, , body]) => body).map(([key, title]) => ({ key, title }));
  $("side").innerHTML = sections.map(([key, title, body]) => {
    if (!body || state.side.hidden.includes(key)) return "";
    const folded = Boolean(state.side.folded[key]);
    const sort = SORT_CHOICES[key] && state.side.sort[key] !== SORT_CHOICES[key][0] ? `Sorted ${SORTS[state.side.sort[key]]}. ` : "";
    const plus = key === "project" ? `<button class="icon-btn plus" data-newcoll="1" aria-label="New project" title="New project">${ICONS.plus}</button>` : "";
    return `<div class="label fold${folded ? " folded" : ""}" data-section="${esc(key)}"
      title="${sort}Click to fold or unfold, right-click for more"><h2 class="heading">${esc(title)}</h2>${
      folded ? `<i class="tw">${ICONS.right}</i>` : ""}${plus}</div>` + (folded ? "" : body);
  }).join("");
  markSidebar();
}

// Pinned: shortcuts to any project or part, at the top. Each is
// still listed in its own section too.
function pinnedNav(list) {
  return list.filter((c) => c.pinned).sort(sorter(state.side.sort.pinned, "pinned")).map((c) =>
    `<div class="nav${c.hidden ? " hid" : ""}" data-collection="${esc(c.name)}" data-drag="pinned" draggable="true"
      title="#${esc(c.name)}, pinned. Drag to move, right-click for more"><i class="ni">${projectIcon(c.name)}</i><span>${esc(c.name)}</span>` +
    `<span class="n">${c.works}</span></div>`).join("");
}

// Projects (collection.py): your order by default (drag one, or "move up" in
// its menu), else the section's sort. Each is followed by its parts in their
// reading-list order. Hidden ones (and, if asked, empty ones) are left out,
// behind a "N hidden" line at the end that shows them, dimmed.
export const topName = (name) => name.split("/")[0];
state.showHidden = false;            // the "N hidden" line, unfolded

// The top-level projects, in the order shown (hidden ones too).
export const sectionTops = (list = state.sidebar?.collections ?? []) =>
  list.filter((c) => !c.name.includes("/")).sort(sorter(state.side.sort.project, "order"));
// The names in a draggable group (projects, or pins), in the order shown.
export function groupOrder(group) {
  return group === "pinned"
    ? (state.sidebar?.collections ?? []).filter((c) => c.pinned).sort(sorter(state.side.sort.pinned, "pinned")).map((c) => c.name)
    : sectionTops().map((c) => c.name);
}
// Left out unless the "N hidden" line is unfolded.
export const tucked = (c) => c.hidden || (state.side.empty.project && !c.works);

function projectSection(list) {
  const parts = {};                                   // parent name -> its parts
  for (const c of list) if (c.name.includes("/")) (parts[c.name.slice(0, c.name.lastIndexOf("/"))] ??= []).push(c);
  const open = state.showHidden;
  const withParts = (c) => [c, ...(parts[c.name] ?? []).sort(byPlace).filter((p) => open || !tucked(p)).flatMap(withParts)];
  const entry = (c, top) => {
    const depth = c.name.split("/").length - 1;
    const label = c.name.split("/").pop();
    const away = tucked(top) || tucked(c);
    const about = [c.shared ? "shared with coauthors" : "", c.implicit ? "from its folder" : "",
                   c.folder ? `folder ${c.folder}` : "", c.pinned ? "pinned" : "", away ? "hidden" : ""].filter(Boolean).join(" · ");
    // A top-level project can be dragged to another place among the projects.
    const drag = c === top ? ` draggable="true" data-drag="project"` : "";
    const hint = drag ? ". Drag to move, right-click for more" : ". Right-click for more";
    return `<div class="nav${away ? " hid" : ""}" data-collection="${esc(c.name)}"${drag} title="#${esc(c.name)}${about && `: ${esc(about)}`}${hint}"
      ${depth ? `style="padding-left:${8 + 22 * depth}px"` : ""}>${depth ? "" : `<i class="ni">${projectIcon(c.name)}</i>`}<span>${esc(label)}</span><span class="n">${c.works}</span></div>`;
  };
  let html = sectionTops(list).filter((top) => open || !tucked(top))
    .flatMap((top) => withParts(top).map((c) => entry(c, top))).join("");
  const away = list.filter((c) => tucked(c) || tucked(state.collectionInfo[topName(c.name)] ?? c)).length;
  if (away) html += `<div class="nav more" data-show-hidden="1" title="hidden projects${
    state.side.empty.project ? " and empty ones" : ""}: click to show them">` +
    `<i class="ni">${open ? ICONS.down : ICONS.right}</i><span>${away} hidden</span></div>`;
  // With no project yet, it offers the first one.
  return html || `<div class="nav more" data-newcoll="1"><i class="ni">${ICONS.plus}</i><span>New project…</span></div>`;
}
export const byPlace = (a, b) => (a.order ?? Infinity) - (b.order ?? Infinity) || a.name.localeCompare(b.name);

export function markSidebar() {
  for (const el of $("side").querySelectorAll(".nav")) {
    const on = el.dataset.collection ? el.dataset.collection === state.collection
      : el.dataset.context ? el.dataset.context === state.context
      : el.dataset.tag ? el.dataset.tag === state.tag
      : !state.context && !state.tag && !state.collection && el.dataset.view === state.view;
    el.classList.toggle("on", on);
  }
  drawKeys();
}

$("side").addEventListener("click", (event) => {
  const plus = event.target.closest("button[data-newcoll]");
  if (plus) { openProject(); return; }
  const heading = event.target.closest(".label[data-section]");
  if (heading) { foldSection(heading.dataset.section); return; }
  const el = event.target.closest(".nav");
  if (!el) return;
  if (el.dataset.view === "settings" || el.dataset.view === "sidebar") {
    openSettings(el.dataset.view === "sidebar" ? "show" : null);
    return;
  }
  if (el.dataset.newcoll) { openProject(); return; }
  if (el.dataset.showHidden) { state.showHidden = !state.showHidden; drawSidebar(); return; }
  state.collection = el.dataset.collection ?? null;
  state.collectionFilter = "all";
  state.context = el.dataset.context ?? null;
  state.tag = el.dataset.tag ?? null;
  state.view = el.dataset.view ?? "all";
  markSidebar();
  search();
});

// --- sidebar: moving, pinning, hiding, folding -------------------------------------------
// Places, pins and hidden collections are saved in the registry
// (collections.json, in the library), so they sync to your other Macs; none
// of it touches a paper or a folder.

let sideDrag = null;                // { name, group } while a project or pin is dragged
const clearDrop = () => $("side").querySelectorAll(".drop-before, .drop-after, .dragged")
  .forEach((el) => el.classList.remove("drop-before", "drop-after", "dragged"));
$("side").addEventListener("dragstart", (event) => {
  const el = event.target.closest?.(".nav[data-drag]");
  if (!el) return;
  sideDrag = { name: el.dataset.collection, group: el.dataset.drag };
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/x-refs-collection", sideDrag.name);   // not "Files": the drop-a-PDF code ignores it
  el.classList.add("dragged");
});
// A drop target: another entry of the same group (a project among projects, a pin among pins).
const dropTarget = (event) => {
  const el = event.target.closest?.(".nav[data-drag]");
  return el && sideDrag && el.dataset.drag === sideDrag.group && el.dataset.collection !== sideDrag.name ? el : null;
};
$("side").addEventListener("dragover", (event) => {
  if (!sideDrag) return;
  $("side").querySelectorAll(".drop-before, .drop-after").forEach((x) => x.classList.remove("drop-before", "drop-after"));
  const el = dropTarget(event);
  if (!el) return;
  event.preventDefault();
  const box = el.getBoundingClientRect();
  el.classList.add(event.clientY < box.top + box.height / 2 ? "drop-before" : "drop-after");
});
$("side").addEventListener("drop", (event) => {
  const el = dropTarget(event);
  if (!el) return;
  event.preventDefault();
  placeIn(sideDrag.group, sideDrag.name, el.dataset.collection, el.classList.contains("drop-after"));
});
$("side").addEventListener("dragend", () => { sideDrag = null; clearDrop(); });

// Put a project (or pin) just before, or after, another one. The section
// switches to "my order", starting from the order it showed.
function placeIn(group, name, target, after = false) {
  if (name === target) return;
  const names = groupOrder(group).filter((n) => n !== name);
  names.splice(names.indexOf(target) + (after ? 1 : 0), 0, name);
  arrangeIn(group, names);
}

// Move one place up or down among those shown, or to the top.
export function stepIn(group, name, how) {
  const shown = groupOrder(group).filter((n) => group === "pinned" || state.showHidden
    || !tucked(state.collectionInfo[n] ?? {}));
  const at = shown.indexOf(name);
  if (how === "top") placeIn(group, name, shown[0]);
  else if (how === "up" && at > 0) placeIn(group, name, shown[at - 1]);
  else if (how === "down" && at < shown.length - 1) placeIn(group, name, shown[at + 1], true);
}

// `names` in this order (1, 2, …): projects (`order`) or pins (`pinned`).
async function arrangeIn(group, names) {
  const field = group === "pinned" ? "pinned" : "order";
  names.forEach((n, at) => { if (state.collectionInfo[n]) state.collectionInfo[n][field] = at + 1; });
  state.side.sort[group] = "custom";
  saveSide();
  const answer = await post("/api/collections/arrange", { names, field });
  if (answer.detail) { sayBad(answer.detail); loadSidebar(); return; }
  state.collectionList = null;
}

export async function hideCollections(names, hidden = true) {
  if (!names.length) return;
  for (const n of names) if (state.collectionInfo[n]) state.collectionInfo[n].hidden = hidden;
  saveSide();
  const answer = await post("/api/collections/hide", { names, hidden });
  if (answer.detail) { sayBad(answer.detail); loadSidebar(); return; }
  state.collectionList = null;
  const what = names.length === 1 ? names[0] : `${names.length} projects`;
  say(hidden ? `Hid ${what}. Searching for #name still finds ${names.length === 1 ? "it" : "them"}.` : `${what} ${names.length === 1 ? "is" : "are"} back in the sidebar.`, 8000);
}

export async function pinCollections(names, pinned = true) {
  if (!names.length) return;
  // New pins go after the others, as the server places them.
  let last = Math.max(0, ...Object.values(state.collectionInfo).map((c) => c.pinned ?? 0));
  for (const n of names) {
    const c = state.collectionInfo[n];
    if (c) c.pinned = pinned ? (c.pinned || ++last) : null;
  }
  saveSide();
  const answer = await post("/api/collections/pin", { names, pinned });
  if (answer.detail) { sayBad(answer.detail); loadSidebar(); return; }
  const what = names.length === 1 ? names[0] : `${names.length} projects`;
  say(`${pinned ? "Pinned" : "Unpinned"} ${what}.`);
}

export function foldSection(key, folded = !state.side.folded[key]) {
  if (folded) state.side.folded[key] = true;
  else delete state.side.folded[key];
  saveSide();
}

export function hideSection(key, hidden = true, quietly = false) {
  if (KEEP_SECTIONS.has(key)) return;
  state.side.hidden = hidden ? [...new Set([...state.side.hidden, key])] : state.side.hidden.filter((k) => k !== key);
  saveSide();
  if (hidden && !quietly) say(`Hid ${sectionTitle(key)}. Settings, under Sidebar and list, shows it again.`, 8000);
}
export const sectionTitle = (key) => state.sideSections?.find((s) => s.key === key)?.title ?? key;
