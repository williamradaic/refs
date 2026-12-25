// Triage: records to review, files to rename, papers stored twice.

import { rereadPdfs } from "./actions.js";
import { $, esc, get, post, say, shortDay } from "./api.js";
import { showTab } from "./detail.js";
import { authorsShort, listToken, search, select } from "./list.js";
import { changeWork, showEditor } from "./record.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- review: proposed renames ----------------------------------------------------------

// Each file whose name differs from the house convention (outside protected
// folders such as canvas-sync, overleaf and Git repositories). Nothing is
// renamed until you tick it and press "rename selected".
export async function undoBatch(count) {
  const result = await post("/api/undo", { count });
  state.lastBatch = 0;
  state.lastFiled = 0;
  say(`undone: ${result.restored} of ${count}`);
  loadSidebar(); search();
}

// --- review: identical copies -------------------------------------------------------------

// The same PDF in more than one place. Often on purpose (a reading for a course
// and for a project); otherwise trash the extra copy. The last copy cannot be trashed.
// Sets marked "keep all" are listed at the bottom, folded, where they can be un-kept.
// A set of copies with refs' recommendation (keep.py): which copy to keep (★)
// and, for each other one, trash (nothing is lost), trash? (another version
// you may still want), merge (has marks the kept copy lacks) or keep.
const COPY_ACTION = { "": "★ keep", keep: "keep", trash: "trash", "trash?": "trash?", merge: "merge" };
function copyMarks(copy) {
  const parts = [`${copy.pages} p.`];
  if (copy.your_pages) parts.push(`your marks on ${copy.your_pages} p.`);
  for (const [name, n] of Object.entries(copy.others ?? {})) parts.push(`${n} by ${name || "no name"}`);
  if (copy.latest) parts.push(`last ${shortDay(copy.latest)}`);
  return parts.join(" · ");
}
function copySet(item, kept) {
  const name = item.title ?? item.locations[0].path.split("/").pop();
  const who = item.authors?.length ? `${authorsShort(item.authors)} (${item.year ?? "n.d."}) ` : "";
  const advice = item.advice;
  const doable = advice && ["safe", "optional"].includes(advice.verdict);
  const buttons = kept ? `<button class="act" data-unkeep="${esc(item.hash)}">un-keep</button>`
    : (doable ? `<button class="act" data-apply-copies="${esc(item.work_id)}" title="trash what it says, then tidy the name">do it</button>` : "")
      + `<button class="act" data-keep="${esc(item.hash)}">keep all</button>`;
  let html = `<div class="copyset ${advice ? "v-" + advice.verdict : ""}"><div class="topic"><span>${esc(who + name)}</span>${buttons}</div>`;
  if (advice?.summary) {
    html += `<div class="advice">${esc(advice.summary)}${advice.rename_to
      ? ` Then the kept copy takes the name <span class="path">${esc(advice.rename_to)}</span>.` : ""}</div>`;
  }
  const copies = advice?.copies?.length ? advice.copies : item.locations.map((loc) => ({ path: loc.path }));
  for (const copy of copies) {
    const action = advice ? (copy.path === advice.keep ? "" : copy.action) : null;
    const folder = copy.path.slice(0, copy.path.lastIndexOf("/"));
    html += `<div class="copy">
      ${action != null ? `<span class="do do-${(action || "kept").replace("?", "q")}">${esc(COPY_ACTION[action] ?? action)}</span>` : ""}
      <span class="what"><span class="path">${esc(copy.path.split("/").pop())}</span>
        <span class="where">${esc(folder)}${copy.pages != null ? " · " + esc(copyMarks(copy)) : ""}</span>
        ${copy.why && action ? `<span class="why">${esc(copy.why)}</span>` : ""}</span>
      <span class="acts">
        ${action === "merge" ? `<button class="act" data-merge="${esc(copy.path)}" data-into="${esc(advice.keep)}"
            data-work="${esc(item.work_id)}">bring its marks over</button>` : ""}
        <a class="act" href="/file?path=${encodeURIComponent(copy.path)}" target="_blank">open</a>
        <button class="act" data-reveal="${esc(copy.path)}">finder</button>
        ${kept ? "" : `<button class="act" data-trash="${esc(copy.path)}">trash</button>`}</span></div>`;
  }
  return html + `</div>`;
}

// --- triage: one layout for every queue ---------------------------------------------------
// Records that need review, files to rename and papers stored twice are all
// proposals refs makes and you decide on. They share one list (grouped by
// kind; "everything" or one kind) and one panel: the highlighted proposal,
// what refs found, and the choices, numbered. ⏎ or 1 takes the first choice,
// 2 and 3 the others, s skips, x ticks, A does every ticked one, u undoes the
// last renames. A record to review keeps the paper's usual tabs under its
// choices.

const TRIAGE_KINDS = { copies: "copies", review: "needs review", rename: "renames" };
export const triageRows = () => (TRIAGE_VIEWS.has(state.view) ? state.items : []);
export const TRIAGE_VIEWS = new Set(["triage", "review", "renames", "copies"]);
const triageTicks = new Set();          // row keys ticked for "accept ticked"
const triKey = (r) => `${r.tkind}:${r.path ?? r.work_id ?? r.id}`;
const who = (i) => `${i.authors?.length ? `${authorsShort(i.authors)} ` : ""}(${i.year ?? "n.d."}) ${i.title ?? ""}`;

export async function showTriage(token, only) {
  const want = (kind) => !only || only === kind;
  const [review, renames, copies] = await Promise.all([
    want("review") ? get(`/api/search?q=&view=review&scope=${state.scope}&ask=off`) : null,
    want("rename") ? get("/api/renames") : null,
    want("copies") ? get("/api/copies") : null,
  ]);
  if (token !== listToken) return;
  // Copies that need a look first, then the ones where nothing is lost.
  const rank = { merge: 0, optional: 1, keep: 2, safe: 3 };
  const rows = [
    ...(copies?.items ?? []).sort((a, b) => (rank[a.advice?.verdict] ?? 9) - (rank[b.advice?.verdict] ?? 9))
      .map((c) => ({ ...c, tkind: "copies", sub: who(c),
        prop: c.advice?.verdict === "safe" ? "trash the extra copy: nothing is lost"
          : c.advice?.verdict === "merge" ? "bring marks over, then trash"
          : c.advice?.verdict === "optional" ? "keep the published version; another may go"
          : "keep all? refs has no advice" })),
    ...(review?.items ?? []).map((i) => ({ ...i, tkind: "review", sub: who(i),
      prop: `${i.venue_label ?? i.abbr ?? "no journal"} · check the record` })),
    ...(renames?.proposals ?? []).map((r) => ({ ...r, id: r.path, locations: [{ path: r.path }], tkind: "rename",
      sub: r.path.split("/").pop(), prop: `→ ${r.new_name}` })),
  ];
  for (const key of [...triageTicks]) if (!rows.some((r) => triKey(r) === key)) triageTicks.delete(key);
  state.items = rows;
  // After a decision the same queue comes back: stay at that place in it. A
  // queue just opened starts at the top.
  const again = state.triage?.view === state.view;
  state.triage = { view: state.view, only, protected: renames?.protected ?? 0, kept: copies?.kept ?? [], safe: (copies?.items ?? [])
    .filter((c) => c.advice?.verdict === "safe").length };
  $("count").textContent = `${rows.length} proposal${rows.length === 1 ? "" : "s"}`;
  drawTriageList();
  select(again ? Math.min(state.selected, Math.max(0, rows.length - 1)) : 0, false);
}

function drawTriageList() {
  const rows = state.items, t = state.triage;
  const renames = rows.filter((r) => r.tkind === "rename").length;
  let html = `<div class="bar">
    <button class="act" data-tri-accept="1">accept ticked (${triageTicks.size}) <kbd>A</kbd></button>
    ${renames ? `<button class="act" data-tri-rename-all="1">rename all ${renames}</button>` : ""}
    ${t.safe ? `<button class="act" data-apply-safe="1" title="the sets where nothing is lost">clear the ${t.safe} safe copy sets</button>` : ""}
    ${state.lastBatch ? `<button class="act" data-undo="${state.lastBatch}">undo the last ${state.lastBatch} <kbd>u</kbd></button>` : ""}
  </div>`;
  if (!rows.length) html += `<div class="empty">nothing to decide${t.only ? ` in ${TRIAGE_KINDS[t.only]}` : ""}.</div>`;
  let kind = null;
  rows.forEach((r, i) => {
    if (r.tkind !== kind) {
      kind = r.tkind;
      const n = rows.filter((x) => x.tkind === kind).length;
      html += `<div class="topic trihead"><span>${TRIAGE_KINDS[kind]} · ${n}</span></div>`;
    }
    html += `<div class="row tri${i === state.selected ? " sel" : ""}" data-i="${i}">
      <span class="tick">${triageTicks.has(triKey(r)) ? "✓" : ""}</span>
      <span class="kind k-${r.tkind}">${esc(TRIAGE_KINDS[r.tkind])}</span>
      <span class="sub" title="${esc(r.sub)}">${esc(r.sub)}</span>
      <span class="prop" title="${esc(r.prop)}">${esc(r.prop)}</span></div>`;
  });
  if (t.kept.length && (!t.only || t.only === "copies")) {
    html += `<details class="kept"><summary class="topic">copies kept on purpose (${t.kept.length})</summary>
      ${t.kept.map((item) => copySet(item, true)).join("")}</details>`;
  }
  $("list").innerHTML = html;
}

// The choices for a proposal: [label, run]. The first is what ⏎ does.
function triageOptions(r) {
  if (r.tkind === "copies") {
    const doable = ["safe", "optional"].includes(r.advice?.verdict);
    return [
      doable && ["do what refs suggests: trash the others, tidy the name", () => triageCopies([r])],
      ["keep every copy, on purpose", async () => { await post("/api/copies/keep", { hash: r.hash }); say("kept on purpose"); }],
    ].filter(Boolean);
  }
  if (r.tkind === "rename") return [["rename it", () => triageRename([r])]];
  const path = r.locations?.[0]?.path;
  return [
    ["accept the record as it is", () => changeWork("confirm", {}, "accepted as is")],
    path && ["re-read the PDF", () => rereadPdfs({ workIds: [r.work_id], label: r.citekey ?? path.split("/").pop(), keepId: r.id })],
  ].filter(Boolean);
}

// The panel for a copies or rename proposal (a record to review gets the
// paper's own detail, with its choices on top: triageChoicesHtml).
export const triageHeadHtml = (r) => "";
export function triageChoicesHtml(r) {
  const options = triageOptions(r);
  return `<div class="trichoices"><div class="label">Choose</div>${options.map(([label], n) =>
    `<button class="tri-opt${n === 0 ? " first" : ""}" data-tri-option="${n + 1}"><kbd>${n + 1}</kbd> ${esc(label)}${
      n === 0 ? ` <kbd>⏎</kbd>` : ""}</button>`).join("")}
    ${r.tkind === "review" ? `<button class="tri-opt" data-act="edit"><kbd>e</kbd> edit the fields</button>` : ""}
    <p class="where">${r.tkind === "copies" ? "Trash means the macOS Trash: you can drag it back."
      : r.tkind === "rename" ? "Files stay in their folders; old names stay searchable. u undoes the last renames."
      : "Citekey, notes, collections and file stay put whichever you pick."} <kbd>s</kbd> skips to the next.</p></div>`;
}
export function drawTriagePanel(r) {
  const n = state.items.filter((x) => x.tkind === r.tkind).indexOf(r) + 1;
  const total = state.items.filter((x) => x.tkind === r.tkind).length;
  let html = `<div class="tripanel"><p class="where">${esc(TRIAGE_KINDS[r.tkind])} · ${n} of ${total}</p>`;
  if (r.tkind === "rename") {
    html += `<h1>${esc(r.title ?? r.sub)}</h1><p class="who">${esc(`${r.authors?.length ? authorsShort(r.authors) + " " : ""}(${r.year ?? "n.d."})`)}</p>
      <div class="label">What refs found</div>
      <dl class="meta"><dt>now</dt><dd class="path">${esc(r.sub)}</dd><dt>becomes</dt><dd class="path">${esc(r.new_name)}</dd>
      <dt>folder</dt><dd>${esc(r.folder)}</dd></dl>`;
    if (state.triage.protected) html += `<p class="where">${state.triage.protected} more files sit in folders refs never renames.</p>`;
  } else {
    html += `<h1>${esc(r.title ?? r.sub)}</h1><p class="who">${esc(`${r.authors?.length ? authorsShort(r.authors) + " " : ""}(${r.year ?? "n.d."})`)}</p>
      <div class="label">What refs found</div>${copySet(r, false)}`;
  }
  $("detail").innerHTML = html + triageChoicesHtml(r) + `</div>`;
  $("detail").dataset.bibtex = "";
}

export async function triageChoose(n) {
  const r = state.items[state.selected];
  const option = r && triageOptions(r)[n - 1];
  if (!option) return;
  await option[1]();
  loadSidebar(); search();
}
export async function triageRename(rows) {
  if (!rows.length) return;
  say(`renaming ${rows.length} …`, 0);
  const result = await post("/api/renames/apply", { paths: rows.map((r) => r.path) });
  state.lastBatch = result.done ?? 0;
  rows.forEach((r) => triageTicks.delete(triKey(r)));
  say(`renamed ${result.done} file${result.done === 1 ? "" : "s"} · u undoes`);
  loadSidebar(); search();
}
async function triageCopies(rows) {
  const answer = await post("/api/copies/apply", { work_ids: rows.map((r) => r.work_id), optional: true });
  if (answer.detail) { say(answer.detail, 9000); return; }
  rows.forEach((r) => triageTicks.delete(triKey(r)));
  say(`moved ${answer.trashed.length} ${answer.trashed.length === 1 ? "copy" : "copies"} to the Trash` +
    (answer.refused.length ? `; ${answer.refused.length} refused (${answer.refused[0].why})` : ""), 9000);
}
export async function triageAcceptTicked() {
  const rows = state.items.filter((r) => triageTicks.has(triKey(r)));
  if (!rows.length) { say("tick proposals with x first"); return; }
  const copies = rows.filter((r) => r.tkind === "copies");
  if (copies.length) await triageCopies(copies);
  await triageRename(rows.filter((r) => r.tkind === "rename"));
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
  if (key === "s") { select(state.selected + 1); return true; }
  if (key === "x") {
    if (r.tkind === "review") { say("a record to review wants a look: choose with 1–2 or e"); return true; }
    const k = triKey(r);
    triageTicks.has(k) ? triageTicks.delete(k) : triageTicks.add(k);
    drawTriageList(); select(state.selected + 1); return true;
  }
  if (key === "A") { triageAcceptTicked(); return true; }
  if (key === "u" && state.lastBatch) { undoBatch(state.lastBatch); return true; }
  if (key === "e" && r.tkind === "review") { showTab(4); showEditor(); return true; }
  if (key === "Escape" && triageTicks.size) { triageTicks.clear(); drawTriageList(); select(state.selected, false); return true; }
  return false;
}
