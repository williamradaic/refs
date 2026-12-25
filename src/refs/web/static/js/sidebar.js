// The sidebar: its sections, and moving, pinning, hiding and folding what is in them.

import { $, esc, get, post, say, termRank } from "./api.js";
import { renderNewCollection } from "./collections.js";
import { ICONS, MARKS } from "./icons.js";
import { drawKeys } from "./keys.js";
import { search } from "./list.js";
import { projectIcon, repaintLooks } from "./projects.js";
import { drawSidebarPage } from "./sidebar_page.js";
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
export const SORTS = { custom: "in my order", term: "by term", az: "A to Z", newest: "newest first",
  recent: "by last addition", size: "by number of papers" };
export const SORT_CHOICES = { pinned: ["custom", "az", "newest", "recent", "size"],
  project: ["custom", "az", "newest", "recent", "size"], course: ["term", "az", "newest", "recent", "size"] };
export const SIDE_DEFAULT = { sort: { pinned: "custom", project: "custom", course: "term" },
  folded: {}, hidden: [], empty: {}, quiet: true, past: false, v: 2 };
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
// Save and redraw (the sidebar, and the sidebar page if it is open).
export function saveSide() {
  try { localStorage.setItem("refs-sidebar", JSON.stringify(state.side)); } catch {}
  drawSidebar();
  if (state.view === "sidebar" && !state.collection && !state.context && !state.tag) drawSidebarPage();
}

// The comparison for a sort mode. `field` holds "my order": `order` for
// projects, `pinned` for pins. Unknown dates and places go last.
export function sorter(mode, field = "order") {
  const az = (a, b) => a.name.localeCompare(b.name);
  const desc = (key) => (a, b) => (b[key] ?? -Infinity) - (a[key] ?? -Infinity) || az(a, b);
  return {
    custom: (a, b) => (a[field] ?? Infinity) - (b[field] ?? Infinity) || az(a, b),
    term: (a, b) => termRank(b.term) - termRank(a.term) || az(a, b),
    newest: desc("created_at"), recent: desc("used_at"),
    size: (a, b) => b.works - a.works || az(a, b),
  }[mode] ?? az;
}

const NEW_KINDS = { project: true, course: true };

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
  for (const [view, label] of [["unread", "Unread"], ["queue", "Queued"], ["reading", "Reading"], ["skimmed", "Skimmed"], ["read", "Read"]]) {
    if (p[view] != null) html += nav(label, p[view], `data-view="${view}"`, { icon: MARKS[view === "queue" ? "queued" : view] });
  }
  if (p.wanted || state.view === "wanted") html += nav("No PDF yet", p.wanted, `data-view="wanted"`);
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
  html += review("inbox", "Inbox", p.inbox);
  if (p.unprocessed) html += nav("Not identified", p.unprocessed, `data-view="unprocessed"`);
  add("review", "Triage", html || `<div class="nav more"><span>Nothing to decide</span></div>`);

  // Collections (collection.py): projects, then courses.
  add("project", "Projects", collectionSection("project", data.collections ?? []));
  add("course", "Courses", collectionSection("course", data.collections ?? []));

  // Folders that are not collections (the quick-add folder; anything the
  // layout does not read as a course or project) arrive as keys like
  // "referee/econometrica", each with its area and term. The layout
  // (contexts.py) says which areas get a heading of their own, in order;
  // within an area that has terms, group by term, newest first.
  const areas = {};
  for (const { key, count, area, term, collection } of data.contexts) {
    if (collection) continue;                      // listed above, as a collection
    const name = area ?? key.split("/")[0];
    const rest = key.split("/").slice(1);          // the key below the area
    (areas[name] ??= []).push({ key, rest, count, term });
  }
  const listed = ["dump", ...data.areas];
  for (const area of listed) {
    if (!areas[area] || area === "dump") continue;
    html = "";
    let term = null;
    const termed = areas[area].some((c) => c.term);
    // Contexts without a term first (by name), then terms newest first; the
    // sort is stable, so a term's courses keep their alphabetical order.
    const entries = termed
      ? areas[area].sort((a, b) => termRank(b.term) - termRank(a.term))
      : areas[area];
    const latest = termed ? newestTerm(entries) : null;
    const older = entries.filter((c) => latest !== null && c.term && c.term !== latest);
    const sectionKey = `area:${area}`;
    for (const { key, rest, count, term: t } of entries) {
      if (latest !== null && t && t !== latest && !state.showOlder[sectionKey] && state.context !== key) continue;
      const grouped = Boolean(t) && rest.length > 1;
      if (grouped && t !== term) {
        term = t;
        html += `<div class="group">${esc(term)}</div>`;
      }
      const label = rest[rest.length - 1] ?? area;
      html += nav(label, count, `data-context="${esc(key)}"`, { sub: grouped });
    }
    if (older.length && !state.side.past) html += olderLine(sectionKey, new Set(older.map((c) => c.term)).size,
      older.reduce((n, c) => n + (c.count ?? 0), 0));
    add(sectionKey, area, html);
  }
  const shown = new Set(listed);
  html = "";
  for (const area of Object.keys(areas).filter((a) => !shown.has(a))) {
    for (const { key, count } of areas[area]) html += nav(key, count, `data-context="${esc(key)}"`);
  }
  add("other", "Other", html);
  add("fields", "Fields", data.fields.map(([tag, count]) => nav(tag, count, `data-tag="${esc(tag)}"`)).join(""));
  html = nav("Sidebar…", "", `data-view="sidebar"`) + nav("Settings…", ",", `data-view="settings"`);
  add("refs", "refs", html);

  // Each section: a heading (click folds it, right-click has its options),
  // then its entries. A section with nothing in it is left out.
  state.sideSections = sections.filter(([, , body]) => body).map(([key, title]) => ({ key, title }));
  $("side").innerHTML = sections.map(([key, title, body]) => {
    if (!body || state.side.hidden.includes(key)) return "";
    const folded = Boolean(state.side.folded[key]);
    const sort = SORT_CHOICES[key] && state.side.sort[key] !== SORT_CHOICES[key][0] ? `Sorted ${SORTS[state.side.sort[key]]}. ` : "";
    const plus = NEW_KINDS[key] ? `<button class="icon-btn plus" data-newcoll="${key}" aria-label="New ${key}" title="New ${key}">${ICONS.plus}</button>` : "";
    return `<div class="label fold${folded ? " folded" : ""}" data-section="${esc(key)}"
      title="${sort}Click to fold or unfold, right-click for more"><h2 class="heading">${esc(title)}</h2>${
      folded ? `<i class="tw">${ICONS.right}</i>` : ""}${plus}</div>` + (folded ? "" : body);
  }).join("");
  markSidebar();
}

// Pinned: shortcuts to any course, project or part, at the top. Each is
// still listed in its own section too.
function pinnedNav(list) {
  return list.filter((c) => c.pinned).sort(sorter(state.side.sort.pinned, "pinned")).map((c) =>
    `<div class="nav${c.hidden ? " hid" : ""}" data-collection="${esc(c.name)}" data-drag="pinned" draggable="true"
      title="#${esc(c.name)}, pinned. Drag to move, right-click for more"><i class="ni">${projectIcon(c.name)}</i><span>${esc(c.name)}</span>` +
    `<span class="n">${c.works}</span></div>`).join("");
}

// A collection section (collection.py). Projects: your order by default (drag
// one, or "move up" in its menu), else the section's sort; courses: by term,
// newest first, else the sort. Each is followed by its parts in their
// reading-list order. Hidden ones (and, if asked, empty ones) are left out,
// behind a "N hidden" line at the end that shows them, dimmed.
export const topName = (name) => name.split("/")[0];
state.showHidden = { project: false, course: false };   // the "N hidden" lines, unfolded
state.showOlder = {};      // section key -> true when its "N older terms" line is unfolded
// The newest term among some entries (null if none has one). Courses and
// folders of older terms fold behind one line, so the sidebar shows this term.
const newestTerm = (entries) => entries.map((e) => e.term).filter(Boolean)
  .reduce((best, t) => (best === null || termRank(t) > termRank(best) ? t : best), null);
// The line that unfolds older terms: "▸ 3 older terms (14)".
const olderLine = (key, terms, works) => `<div class="nav more" data-show-older="${esc(key)}" title="courses and folders of earlier terms">` +
  `<i class="ni">${state.showOlder[key] ? ICONS.down : ICONS.right}</i><span>${terms} older term${terms === 1 ? "" : "s"}</span><span class="n">${works}</span></div>`;

// The top-level collections of a section, in the order shown (hidden ones too).
export function sectionTops(kind, list = state.sidebar?.collections ?? []) {
  return list.filter((c) => !c.name.includes("/") && (kind === "course") === (c.kind === "course"))
    .sort(sorter(state.side.sort[kind], "order"));
}
// The names in a draggable group (projects, or pins), in the order shown.
export function groupOrder(group) {
  return group === "pinned"
    ? (state.sidebar?.collections ?? []).filter((c) => c.pinned).sort(sorter(state.side.sort.pinned, "pinned")).map((c) => c.name)
    : sectionTops("project").map((c) => c.name);
}
// Left out of a section unless its "N hidden" line is unfolded.
export const tucked = (c, kind) => c.hidden || (state.side.empty[kind] && !c.works)
  || (state.side.past && kind === "course" && c.term && c.term !== currentTerm());
// The newest term of the courses you have not hidden.
const currentTerm = () => newestTerm((state.sidebar?.collections ?? []).filter((c) => c.kind === "course" && !c.hidden));

function collectionSection(kind, list) {
  const parts = {};                                   // parent name -> its parts
  for (const c of list) if (c.name.includes("/")) (parts[c.name.slice(0, c.name.lastIndexOf("/"))] ??= []).push(c);
  const open = state.showHidden[kind];
  // A course's parts (its topics) are listed only while you are on that course;
  // a project's always are.
  const partsShown = (c) => kind !== "course" || topName(c.name) === topName(state.collection ?? "");
  const withParts = (c) => [c, ...(partsShown(c) ? parts[c.name] ?? [] : []).sort(byPlace)
    .filter((p) => open || !tucked(p, kind)).flatMap(withParts)];
  const tops = sectionTops(kind, list);
  const entry = (c, top) => {
    const depth = c.name.split("/").length - 1;
    const label = c.name.split("/").pop();
    const away = tucked(top, kind) || tucked(c, kind);
    const about = [c.kind, c.term, c.shared ? "shared with coauthors" : "", c.implicit ? "from its folder" : "",
                   c.folder ? `folder ${c.folder}` : "", c.pinned ? "pinned" : "", away ? "hidden" : ""].filter(Boolean).join(" · ");
    // A top-level project can be dragged to another place among the projects.
    const drag = c === top && kind === "project" ? ` draggable="true" data-drag="project"` : "";
    const hint = drag ? ". Drag to move, right-click for more" : ". Right-click for more";
    return `<div class="nav${away ? " hid" : ""}" data-collection="${esc(c.name)}"${drag} title="#${esc(c.name)}: ${esc(about)}${hint}"
      ${depth ? `style="padding-left:${8 + 22 * depth}px"` : ""}>${depth ? "" : `<i class="ni">${projectIcon(c.name)}</i>`}<span>${esc(label)}</span><span class="n">${c.works}</span></div>`;
  };
  let html = "", term;
  const away = list.filter((c) => (kind === "course") === (state.collectionInfo[topName(c.name)]?.kind === "course")
    && (tucked(c, kind) || tucked(state.collectionInfo[topName(c.name)] ?? c, kind))).length;
  // By term, only the newest term's courses (and those with no term) are open;
  // the earlier ones wait behind one line at the end.
  const byTerm = kind === "course" && state.side.sort.course === "term";
  const latest = byTerm ? newestTerm(tops.filter((c) => open || !tucked(c, kind))) : null;
  const isOlder = (c) => latest !== null && c.term && c.term !== latest;
  const older = tops.filter((c) => isOlder(c) && (open || !tucked(c, kind)));
  for (const top of tops) {
    if (tucked(top, kind) && !open) continue;
    // An older course stays in view while it is the one you are on.
    if (isOlder(top) && !state.showOlder.course && topName(state.collection ?? "") !== top.name) continue;
    // Courses by term: a heading per term (right-click it to hide the term's courses).
    if (kind === "course" && state.side.sort.course === "term" && (top.term ?? null) !== term) {
      term = top.term ?? null;
      html += `<div class="group" data-term="${esc(term ?? "")}">${esc(term ?? "no term")}</div>`;
    }
    for (const c of withParts(top)) html += entry(c, top);
  }
  if (older.length) html += olderLine("course", new Set(older.map((c) => c.term)).size,
    older.reduce((n, c) => n + (c.works ?? 0), 0));
  if (away) html += `<div class="nav more" data-show-hidden="${kind}" title="hidden collections${
    state.side.empty[kind] ? " and empty ones" : ""}${kind === "course" && state.side.past ? " and past terms" : ""}: click to show them">` +
    `<i class="ni">${open ? ICONS.down : ICONS.right}</i><span>${away} hidden</span></div>`;
  // A section with nothing in it yet offers its first one.
  return html || `<div class="nav more" data-newcoll="${kind}"><i class="ni">${ICONS.plus}</i><span>New ${kind}…</span></div>`;
}
export const byPlace = (a, b) => (a.order ?? Infinity) - (b.order ?? Infinity) || a.name.localeCompare(b.name);

let sideCourse = null;               // the course whose parts the sidebar lists
export function markSidebar() {
  // Moving to another course (or off one) changes which parts are listed.
  const course = state.collection && state.collectionInfo?.[topName(state.collection)]?.kind === "course"
    ? topName(state.collection) : null;
  if (course !== sideCourse) { sideCourse = course; drawSidebar(); return; }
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
  if (plus) { renderNewCollection(plus.dataset.newcoll); return; }
  const heading = event.target.closest(".label[data-section]");
  if (heading) { foldSection(heading.dataset.section); return; }
  const el = event.target.closest(".nav");
  if (!el) return;
  if (el.dataset.view === "settings" || el.dataset.view === "sidebar") {
    openSettings(el.dataset.view === "sidebar" ? "show" : null);
    return;
  }
  if (el.dataset.newcoll) { renderNewCollection(el.dataset.newcoll); return; }
  if (el.dataset.showHidden) {
    state.showHidden[el.dataset.showHidden] = !state.showHidden[el.dataset.showHidden];
    drawSidebar();
    return;
  }
  if (el.dataset.showOlder) {
    state.showOlder[el.dataset.showOlder] = !state.showOlder[el.dataset.showOlder];
    drawSidebar();
    return;
  }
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
  const shown = groupOrder(group).filter((n) => group === "pinned" || state.showHidden.project
    || !tucked(state.collectionInfo[n] ?? {}, "project"));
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
  if (answer.detail) { say(answer.detail, 8000); loadSidebar(); return; }
  state.collectionList = null;
}

export async function hideCollections(names, hidden = true) {
  if (!names.length) return;
  for (const n of names) if (state.collectionInfo[n]) state.collectionInfo[n].hidden = hidden;
  saveSide();
  const answer = await post("/api/collections/hide", { names, hidden });
  if (answer.detail) { say(answer.detail, 8000); loadSidebar(); return; }
  state.collectionList = null;
  const what = names.length === 1 ? `#${names[0]}` : `${names.length} collections`;
  say(hidden ? `hid ${what} (still found by #name)` : `${what} back in the sidebar`, 8000);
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
  if (answer.detail) { say(answer.detail, 8000); loadSidebar(); return; }
  const what = names.length === 1 ? `#${names[0]}` : `${names.length} collections`;
  say(pinned ? `pinned ${what}` : `unpinned ${what}`);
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
  if (hidden && !quietly) say(`hid ${sectionTitle(key)} (Settings, Sidebar and list, shows it again)`, 8000);
}
export const sectionTitle = (key) => state.sideSections?.find((s) => s.key === key)?.title ?? key;
