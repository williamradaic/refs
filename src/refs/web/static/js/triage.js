// Triage: records to review, files to rename, papers stored twice.

import { rereadPdfs } from "./actions.js";
import { $, esc, get, post, say, sayBad, shortDay } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { APP } from "./brand.js";
import { screen } from "./empty.js";
import { showTab } from "./detail.js";
import { authorsShort, barHtml, listToken, search, select } from "./list.js";
import { changeWork, showEditor } from "./record.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { lastUndo, undoable } from "./undo.js";

// Renames and filings, the last ones first.
export async function undoFiles(count) {
  const result = await post("/api/undo", { count });
  if (result.restored === undefined) { sayBad(result.detail ?? result.error ?? "The files could not be put back."); return; }
  if (result.problem) say(`Undone: ${result.restored} of ${count}. ${result.problem}`, 15000, { tone: "warn" });
  else say(`Undone: ${result.restored} of ${count}.`);
  loadSidebar(); search();
}

// --- the list -------------------------------------------------------------------------------
// Records that need review, papers stored twice and files to rename are all
// proposals refs makes and you decide on. They share one list (grouped by
// kind; "everything" or one kind) and one panel: the highlighted proposal,
// what refs found, and the choices, numbered. ⏎ or 1 takes the first choice,
// 2 and 3 the others, s skips, x ticks, A does every ticked one, u undoes the
// last renames. A record to review keeps the paper's usual tabs under its
// choices.

const TRIAGE_KINDS = { review: "Needs review", copies: "Copies", rename: "Renames" };
export const triageRows = () => (TRIAGE_VIEWS.has(state.view) ? state.items : []);
export const TRIAGE_VIEWS = new Set(["triage", "review", "renames", "copies"]);
const EMPTY = {
  all: { title: "Nothing to decide", text: "Records to check, extra copies and files to rename show up here." },
  review: { title: "Every record checks out", text: `One that ${APP} is not sure of shows up here.` },
  copies: { title: "No extra copies", text: "Papers stored more than once show up here." },
  rename: { title: "Every file is well named", text: "Files that could use a better name show up here." },
};
const triageTicks = new Set();          // row keys ticked for "accept ticked"
const triKey = (r) => `${r.tkind}:${r.path ?? r.work_id ?? r.id}`;
const fileOf = (path) => path.split("/").pop();
const folderOf = (path) => path.slice(0, path.lastIndexOf("/"));
const who = (r) => [r.authors?.length && authorsShort(r.authors), `(${r.year ?? "n.d."})`].filter(Boolean).join(" ");
const count = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const NUMBERS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"];

// refs' advice on a set of copies (keep.py), in a few words.
function copiesInShort(item) {
  const advice = item.advice;
  if (!advice?.copies?.length) return "no advice";
  const others = advice.copies.filter((c) => c.path !== advice.keep), n = (action) => others.filter((c) => c.action === action).length;
  return [`keep ${1 + n("keep")}`, n("trash") && `trash ${n("trash")}`, n("trash?") && `maybe trash ${n("trash?")}`,
    n("merge") && `bring marks over from ${n("merge")}`].filter(Boolean).join(", ");
}

export async function showTriage(token, only) {
  const want = (kind) => !only || only === kind;
  const [review, renames, copies] = await Promise.all([
    want("review") ? get(`/api/search?q=&view=review&ask=off`) : null,
    want("rename") ? get("/api/renames") : null,
    want("copies") ? get("/api/copies") : null,
  ]);
  if (token !== listToken) return;
  // Copies that need a look first, then the ones where nothing is lost.
  const rank = { merge: 0, optional: 1, keep: 2, safe: 3 };
  const rows = [
    ...(review?.items ?? []).map((i) => ({ ...i, tkind: "review", sub: i.title ?? fileOf(i.locations[0]?.path ?? "Untitled"),
      prop: `${i.venue_label ?? i.abbr ?? "no journal"}, check the record` })),
    ...(copies?.items ?? []).sort((a, b) => (rank[a.advice?.verdict] ?? 9) - (rank[b.advice?.verdict] ?? 9))
      .map((c) => ({ ...c, tkind: "copies", sub: c.title ?? fileOf(c.locations[0].path), prop: copiesInShort(c) })),
    ...(renames?.proposals ?? []).map((r) => ({ ...r, id: r.path, locations: [{ path: r.path }], tkind: "rename",
      sub: fileOf(r.path), prop: r.new_name })),
  ];
  const present = new Set(rows.map(triKey));
  for (const key of [...triageTicks]) if (!present.has(key)) triageTicks.delete(key);
  state.items = rows;
  // After a decision the same queue comes back: stay at that place in it. A
  // queue just opened starts at the top.
  const again = state.triage?.view === state.view;
  state.triage = { view: state.view, only, protected: renames?.protected ?? 0, kept: copies?.kept ?? [] };
  drawTriageList();
  if (!rows.length) { $("detail").innerHTML = ""; return; }
  select(again ? Math.min(state.selected, rows.length - 1) : 0, false);
}

// The sets of copies where one can go and nothing is lost.
export const safeCopies = () => triageRows().filter((r) => r.tkind === "copies" && r.advice?.verdict === "safe");

const row = (r, tick, attrs = "", end = `<span class="pr" title="${esc(r.prop)}">${esc(r.prop)}</span>`) =>
  `<div class="row tri" ${attrs}><span class="tick">${tick ? "✓" : ""}</span><span class="kind k-${r.tkind}">${
    r.tkind === "review" ? "needs review" : r.tkind}</span><span class="su" title="${esc(r.sub)}">${esc(r.sub)}</span>${end}</div>`;

function drawTriageList() {
  const renamed = lastUndo()?.renames;
  const rows = state.items, t = state.triage, of = (kind) => rows.filter((r) => r.tkind === kind).length;
  const safe = safeCopies().length, renames = of("rename"), ticked = triageTicks.size;
  $("count").textContent = [ticked && `${ticked} ticked`, renamed && "u undoes"].filter(Boolean).join(" · ") || `${rows.length} to decide`;
  let html = `<div class="listtop">${barHtml(`<h1>${t.only ? TRIAGE_KINDS[t.only] : "Triage"}</h1>`, `${rows.length} to decide`,
    (renamed ? `<button class="btn" data-undo="1">Undo${renamed > 1 ? ` all ${renamed}` : ""} <kbd>u</kbd></button>` : "")
    + (renames ? `<button class="btn" data-tri-rename-all="1">Rename all ${renames}</button>` : "")
    + (safe ? `<button class="btn" data-apply-safe="1" title="Trash the extra copies where nothing is lost">Clear ${count(safe, "safe copy", "safe copies")}</button>` : "")
    + (ticked ? `<button class="btn main" data-tri-accept="1">Accept ${ticked} ticked <kbd>A</kbd></button>` : ""))}</div>`;
  if (!rows.length) html += screen(EMPTY[t.only] ?? EMPTY.all);
  let kind = null;
  rows.forEach((r, i) => {
    if (r.tkind !== kind) html += `<div class="topic">${TRIAGE_KINDS[kind = r.tkind]} · ${of(kind)}</div>`;
    html += row(r, triageTicks.has(triKey(r)), `data-i="${i}"`).replace("row tri", `row tri${i === state.selected ? " sel" : ""}`);
  });
  if (t.kept.length && (!t.only || t.only === "copies")) {
    html += `<details class="kept"><summary class="topic">Kept on purpose · ${t.kept.length}</summary>${t.kept.map((item) =>
      row({ ...item, tkind: "copies", sub: item.title ?? fileOf(item.locations[0].path) }, false, "",
        `<span class="pr">${count(item.locations.length, "copy", "copies")}<button class="link" data-unkeep="${esc(item.hash)}">Review again</button></span>`)).join("")}</details>`;
  }
  $("list").innerHTML = html;
}

const toggleTick = (r) => { const k = triKey(r); triageTicks.has(k) ? triageTicks.delete(k) : triageTicks.add(k); };
// A click at the start of a row ticks it.
$("list").addEventListener("click", (event) => {
  const r = event.target.closest(".row.tri .tick") && state.items[Number(event.target.closest(".row").dataset.i)];
  if (r?.tkind && r.tkind !== "review") { toggleTick(r); drawTriageList(); }
});

// --- the panel ------------------------------------------------------------------------------

// The choices for a proposal: [label, run]. The first is what ⏎ does.
function triageOptions(r) {
  if (r.tkind === "copies") {
    const doable = ["safe", "optional"].includes(r.advice?.verdict), others = r.locations.length - 1;
    return [
      doable && [`Trash the other ${others === 1 ? "copy" : others}, tidy the name`, () => triageCopies([r])],
      ["Keep every copy, on purpose", async () => {
        try { await post("/api/copies/keep", { hash: r.hash }); }
        catch { sayBad(NOT_ANSWERING); return; }
        say("Kept on purpose.");
        loadSidebar(); search();
      }],
    ].filter(Boolean);
  }
  if (r.tkind === "rename") return [["Rename it", () => triageRename([r])]];
  const path = r.locations?.[0]?.path;
  return [
    ["Accept the record as it is", () => changeWork("confirm", {}, "Accepted as is", `accepting the record of ${r.citekey}`, r.work_id)],
    path && ["Read the PDF again", () => rereadPdfs({ workIds: [r.work_id], label: r.citekey ?? fileOf(path), keepId: r.id })],
  ].filter(Boolean);
}

const place = (r) => {
  const same = state.items.filter((x) => x.tkind === r.tkind);
  return `<p class="place">${esc(TRIAGE_KINDS[r.tkind].toLowerCase())} · ${same.indexOf(r) + 1} of ${same.length}</p>`;
};
// A record to review gets the paper's own panel, with these at its top.
export const triageHeadHtml = place;
export function triageChoicesHtml(r) {
  const options = triageOptions(r);
  const choice = (key, label, attrs, main = false) =>
    `<button class="btn${main ? " main" : ""}" ${attrs}><kbd>${key}</kbd>${esc(label)}${main ? `<kbd class="end">⏎</kbd>` : ""}</button>`;
  return `<section class="choices"><h2 class="heading">Choose</h2>${
    options.map(([label], n) => choice(n + 1, label, `data-tri-option="${n + 1}"`, n === 0)).join("")}${
    r.tkind === "review" ? choice("e", "Edit the fields…", `data-act="edit"`) : ""}${choice("s", "Skip to the next", `data-tri-skip="1"`)}
    <p class="dim">${r.tkind === "copies" ? "Trash means the macOS Trash: you can drag them back."
      : r.tkind === "rename" ? "Files stay in their folders, and old names can still be searched."
      : "The citekey, note, projects and file stay as they are, whichever you pick."}</p></section>`;
}

// One copy of a paper: its file, where it is, what is in it, and what refs would do with it.
const COPY_ACTION = { "": ["keep", "ok"], keep: ["keep too", "ok"], trash: ["trash", "bad"], "trash?": ["maybe trash", "warn"], merge: ["bring its marks over", "warn"] };
function copyCard(r, copy) {
  const advice = r.advice, [does, look] = COPY_ACTION[copy.path === advice?.keep ? "" : copy.action] ?? [];
  const about = [folderOf(copy.path), copy.pages != null && `${copy.pages} pages`, copy.your_pages && `your marks on ${count(copy.your_pages, "page")}`,
    ...Object.entries(copy.others ?? {}).map(([name, n]) => `${n} by ${name || "no name"}`), copy.latest && `last ${shortDay(copy.latest)}`].filter(Boolean);
  return `<div class="filecard"><div class="mono">${esc(fileOf(copy.path))}</div>
    <p class="dim">${esc(about.join(" · "))}${does ? ` · <b class="${look}">${does}</b>` : ""}</p>${
    copy.why && copy.path !== advice?.keep ? `<p class="dim">${esc(copy.why)}</p>` : ""}
    <p class="links">${copy.action === "merge" && copy.path !== advice?.keep ? `<button class="link" data-merge="${esc(copy.path)}" data-into="${
      esc(advice.keep)}" data-work="${esc(r.work_id)}">Bring its marks over</button>` : ""}<a class="link" href="/file?path=${
      encodeURIComponent(copy.path)}" target="_blank">Open</a><button class="link" data-reveal="${esc(copy.path)}">Show in Finder</button><button class="link" data-trash="${
      esc(copy.path)}">Trash</button></p></div>`;
}

// The panel for copies and for a file to rename.
export function drawTriagePanel(r) {
  let found;
  if (r.tkind === "rename") {
    found = `<dl class="facts"><dt>Now</dt><dd>${esc(r.sub)}</dd><dt>Becomes</dt><dd>${esc(r.new_name)}</dd><dt>Folder</dt><dd>${esc(r.folder)}</dd></dl>`
      + (state.triage?.protected ? `<p class="dim">${count(state.triage.protected, "more file sits", "more files sit")} in folders ${APP} never renames.</p>` : "");
  } else {
    const copies = r.advice?.copies?.length ? r.advice.copies : r.locations;
    found = copies.map((copy) => copyCard(r, copy)).join("") + (r.advice?.rename_to
      ? `<p class="dim">The one kept takes the name <span class="mono">${esc(r.advice.rename_to)}</span>.</p>` : "");
  }
  const n = r.locations.length;
  $("detail").innerHTML = `<div class="tripanel">${place(r)}<h1>${esc(r.title ?? r.sub)}</h1><p>${esc(who(r))}</p>${
    r.tkind === "copies" ? `<p class="dim">${NUMBERS[n] ?? n} copies${r.advice?.summary ? `. ${esc(r.advice.summary)}` : ""}</p>` : ""}
    <section><h2 class="heading">What ${APP} found</h2>${found}</section>${triageChoicesHtml(r)}</div>`;
  $("detail").dataset.bibtex = "";
}

export const triageSkip = () => select(state.selected + 1);
export async function triageChoose(n) {
  const r = state.items[state.selected];
  const option = r && triageOptions(r)[n - 1];
  if (!option) return;
  await option[1]();
}
export async function triageRename(rows, { refresh = true } = {}) {
  if (!rows.length) return;
  say(`Renaming ${rows.length} …`, 0);
  let result;
  try { result = await post("/api/renames/apply", { paths: rows.map((r) => r.path) }); }
  catch { sayBad(NOT_ANSWERING); return; }
  if (result.detail) { sayBad(result.detail); return; }
  const n = result.done ?? 0;
  rows.forEach((r) => triageTicks.delete(triKey(r)));
  say(`Renamed ${count(n, "file")}.`, 9000,
    { actions: n ? undoable(`renaming ${count(n, "file")}`, () => undoFiles(n), { renames: n }) : [] });
  if (refresh) { loadSidebar(); search(); }
}
async function triageCopies(rows, { refresh = true } = {}) {
  let answer;
  try { answer = await post("/api/copies/apply", { work_ids: rows.map((r) => r.work_id), optional: true }); }
  catch { sayBad(NOT_ANSWERING); return; }
  if (answer.detail) { sayBad(answer.detail); return; }
  rows.forEach((r) => triageTicks.delete(triKey(r)));
  say(`Moved ${answer.trashed.length} ${answer.trashed.length === 1 ? "copy" : "copies"} to the Trash` +
    (answer.refused.length ? `; ${answer.refused.length} refused (${answer.refused[0].why})` : "") + ".", 9000);
  if (refresh) { loadSidebar(); search(); }
}
export async function triageAcceptTicked() {
  const rows = state.items.filter((r) => triageTicks.has(triKey(r)));
  if (!rows.length) { say("Tick proposals with x first."); return; }
  const copies = rows.filter((r) => r.tkind === "copies");
  if (copies.length) await triageCopies(copies, { refresh: false });
  await triageRename(rows.filter((r) => r.tkind === "rename"), { refresh: false });
  loadSidebar(); search();
}
// The keys of the triage views; true when the key was theirs.
export function triageKey(event) {
  if (!TRIAGE_VIEWS.has(state.view) || state.context || state.tag || state.collection) return false;
  const r = state.items[state.selected], key = event.key;
  if ((event.metaKey || event.ctrlKey) && key === "a") {
    event.preventDefault();
    state.items.filter((x) => x.tkind !== "review").forEach((x) => triageTicks.add(triKey(x)));
    drawTriageList(); return true;
  }
  if (event.metaKey || event.ctrlKey || event.altKey || !r) return false;
  if (key === "Enter" || /^[1-3]$/.test(key)) { triageChoose(key === "Enter" ? 1 : Number(key)); return true; }
  if (key === "s") { triageSkip(); return true; }
  if (key === "x") {
    if (r.tkind === "review") { say("A record to review wants a look: choose with 1, 2 or e."); return true; }
    toggleTick(r);
    drawTriageList(); select(state.selected + 1); return true;
  }
  if (key === "A") { triageAcceptTicked(); return true; }
  if (key === "e" && r.tkind === "review") { showTab(4); showEditor(); return true; }
  if (key === "Escape" && triageTicks.size) { triageTicks.clear(); drawTriageList(); select(state.selected, false); return true; }
  return false;
}
