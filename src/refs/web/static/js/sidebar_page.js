// The page that sets what the sidebar shows.

import { $, esc, say, termRank } from "./api.js";
import { listToken } from "./list.js";
import { showCollection } from "./menus.js";
import {
  KEEP_SECTIONS, SIDE_DEFAULT, SORTS, SORT_CHOICES, byPlace, foldSection, hideCollections, hideSection,
  loadSidebar, pinCollections, saveSide, sectionTops, sorter, topName,
} from "./sidebar.js";
import { state } from "./state.js";

// --- the sidebar page ("sidebar", under refs) -----------------------------------------------
// Every course and project in one table, to pin and hide many at once (and
// bulk: empty ones, past terms' courses), and every section's options: shown,
// folded, sort, what it lists.

export async function showSidebarPage(token) {
  state.items = [];
  await loadSidebar();                     // fresh counts and dates
  if (token !== listToken) return;
  drawSidebarPage();
}

const shortDate = (t) => (t ? new Date(t * 1000).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" }) : "");

export function drawSidebarPage() {
  const list = state.sidebar?.collections ?? [];
  const typed = (state.sbFilter ?? "").toLowerCase();
  const kindOf = (c) => state.collectionInfo[topName(c.name)]?.kind ?? c.kind;
  // Projects in the sidebar's order, then courses newest term first; parts under their parent.
  const tops = [...sectionTops("project", list), ...[...sectionTops("course", list)].sort(sorter("term"))];
  const rows = tops.flatMap((t) => [t, ...list.filter((c) => c.name.startsWith(t.name + "/")).sort(byPlace)])
    .filter((c) => !typed || c.name.includes(typed));
  const newest = list.filter((c) => c.kind === "course" && c.term).map((c) => c.term).sort((a, b) => termRank(b) - termRank(a))[0];
  const past = list.filter((c) => !c.name.includes("/") && c.kind === "course" && !c.hidden && c.term && c.term !== newest);
  const empty = list.filter((c) => !c.hidden && !c.works);
  $("count").textContent = `${list.length} collections`;
  let html = `<div class="bar">
    <input class="sbfilter" data-sb-filter="1" value="${esc(state.sbFilter ?? "")}" placeholder="filter" spellcheck="false" autocomplete="off">
    <button class="act" data-sb-bulk="empty" ${empty.length ? "" : "disabled"}>hide the ${empty.length} empty</button>
    <button class="act" data-sb-bulk="past" ${past.length ? "" : "disabled"}
      title="every course of a term before ${esc(newest ?? "the newest")}">hide past terms' courses (${past.length})</button>
    <button class="act" data-sb-bulk="show" ${list.some((c) => c.hidden) ? "" : "disabled"}>show all</button>
  </div>
  <div class="sbrow sbhead"><span>pin</span><span>hide</span><span>name</span><span>kind</span><span class="right">papers</span>
    <span>made</span><span>last added to</span></div>`;
  if (!rows.length) html += `<div class="empty">no collection${typed ? ` matches ${esc(typed)}` : " yet"}.</div>`;
  for (const c of rows) {
    const depth = c.name.split("/").length - 1;
    html += `<div class="sbrow${c.hidden ? " hid" : ""}">
      <span><input type="checkbox" data-sb-pin="${esc(c.name)}"${c.pinned ? " checked" : ""} title="pin to the top of the sidebar"></span>
      <span><input type="checkbox" data-sb-hide="${esc(c.name)}"${c.hidden ? " checked" : ""} title="hide from the sidebar"></span>
      <span class="name" style="padding-left:${2 * depth}ch"><span class="tag" data-coll-show="${esc(c.name)}">${esc(depth ? c.name.split("/").pop() : c.name)}</span></span>
      <span class="dim">${esc(kindOf(c) === "course" ? (state.collectionInfo[topName(c.name)]?.term ?? "course") : "project")}</span>
      <span class="right">${c.works}</span>
      <span class="dim">${esc(shortDate(c.created_at))}</span><span class="dim">${esc(shortDate(c.used_at))}</span></div>`;
  }
  $("list").innerHTML = html;
  drawSidebarOptions();
}

// The right pane: each section's options.
function drawSidebarOptions() {
  const tick = (attrs, on, label, off = false) => `<label class="tickline"><input type="checkbox" ${attrs}${on ? " checked" : ""}${
    off ? " disabled" : ""}> ${label}</label>`;
  let html = `<h1>Sidebar</h1>
    <p class="where">Pins and hidden collections are saved with your collections, so they follow you to
    your other Macs. How each section looks is kept in this browser. A hidden collection keeps its papers
    and is still found by <code>#name</code>. Right-click a section's heading for the same options.</p>
    <div class="label">Sections</div>`;
  for (const { key, title } of state.sideSections ?? []) {
    const choices = SORT_CHOICES[key];
    html += `<div class="sbsec"><b>${esc(title)}</b>
      ${tick(`data-side-shown="${esc(key)}"`, !state.side.hidden.includes(key), "shown", KEEP_SECTIONS.has(key))}
      ${tick(`data-side-fold="${esc(key)}"`, state.side.folded[key], "folded")}
      ${choices ? `<label class="tickline">sort <select data-side-sort="${esc(key)}">${choices.map((m) =>
        `<option value="${m}"${state.side.sort[key] === m ? " selected" : ""}>${esc(SORTS[m])}</option>`).join("")}</select></label>` : ""}
      ${key === "project" || key === "course" ? tick(`data-side-empty="${key}"`, state.side.empty[key], "hide empty ones") : ""}
      ${key === "review" ? tick(`data-side-quiet="1"`, state.side.quiet, "only what needs a decision") : ""}</div>`;
  }
  html += `<div class="acts" style="margin-top:10px"><button class="act" data-side-reset="1">reset sections to the defaults</button></div>`;
  $("detail").innerHTML = html;
}

// The table: pin and hide boxes, the filter, the bulk buttons.
$("list").addEventListener("change", (event) => {
  const el = event.target;
  if (el.dataset?.sbPin) pinCollections([el.dataset.sbPin], el.checked);
  else if (el.dataset?.sbHide) hideCollections([el.dataset.sbHide], el.checked);
});
$("list").addEventListener("input", (event) => {
  if (!event.target.dataset?.sbFilter) return;
  state.sbFilter = event.target.value;
  drawSidebarPage();
  const box = $("list").querySelector(".sbfilter");
  box.focus(); box.setSelectionRange(box.value.length, box.value.length);
});
$("list").addEventListener("click", (event) => {
  const bulk = event.target.closest?.("[data-sb-bulk]")?.dataset.sbBulk;
  const name = event.target.closest?.("[data-coll-show]")?.dataset.collShow;
  if (name && state.view === "sidebar") { showCollection(name); return; }
  if (!bulk) return;
  const list = state.sidebar?.collections ?? [];
  if (bulk === "show") { hideCollections(list.filter((c) => c.hidden).map((c) => c.name), false); return; }
  const newest = list.filter((c) => c.kind === "course" && c.term).map((c) => c.term).sort((a, b) => termRank(b) - termRank(a))[0];
  const names = bulk === "empty" ? list.filter((c) => !c.hidden && !c.works).map((c) => c.name)
    : list.filter((c) => !c.name.includes("/") && c.kind === "course" && !c.hidden && c.term && c.term !== newest).map((c) => c.name);
  hideCollections(names);
});
// The sections' options.
$("detail").addEventListener("change", (event) => {
  const d = event.target.dataset ?? {};
  if (d.sideShown) hideSection(d.sideShown, !event.target.checked);
  else if (d.sideFold) foldSection(d.sideFold, event.target.checked);
  else if (d.sideSort) { state.side.sort[d.sideSort] = event.target.value; saveSide(); }
  else if (d.sideEmpty) { state.side.empty[d.sideEmpty] = event.target.checked; saveSide(); }
  else if (d.sideQuiet) { state.side.quiet = event.target.checked; saveSide(); }
});
$("detail").addEventListener("click", (event) => {
  if (!event.target.closest?.("[data-side-reset]")) return;
  state.side = structuredClone(SIDE_DEFAULT);
  saveSide();
  say("sidebar sections back to the defaults (pins and hidden collections stay)");
});
