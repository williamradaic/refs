// Following the folder watcher: status, activity, notices.

import { blockedHtml } from "./access.js";
import { $, clock, esc, get, post, say } from "./api.js";
import { search } from "./list.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- following the folder watcher -----------------------------------------------------

// The server follows Dropbox (a PDF saved into papers-dump in Finder is read
// and renamed on its own). Every few seconds, ask whether anything changed and
// reload the list if so, keeping the selected row. Not while you are typing
// or editing, so the list never shifts under you; it catches up afterwards.
let seenGeneration = null;
let noticeDismissed = null;       // the size of the held batch you said "not now" to

// A large batch of new PDFs waits for your OK; the monthly limit can stop
// reading (budget.py). Both are said in the footer until dealt with.
function renderNotice(status) {
  const held = status.held;
  let html = "";
  if (held && noticeDismissed !== held.pdfs) {
    const cost = held.dollars < 0.01 ? "under $0.01" : `about $${held.dollars.toFixed(2)}`;
    html = `${held.pdfs.toLocaleString()} new PDFs to read (${cost}):
      <button class="act" data-notice="read">read them</button>
      <button class="act" data-notice="later" data-pdfs="${held.pdfs}">not now</button>`;
  } else if (status.blocked?.length) {
    html = `refs cannot read ${status.blocked.length === 1 ? "a folder" : `${status.blocked.length} folders`}.
      <button class="act" data-notice="blocked">how to fix it</button>`;
  } else if (status.limit_reached) {
    html = `this month's reading limit is reached; new PDFs wait.
      <button class="act" data-notice="settings">raise it</button>`;
  } else if (status.openalex?.limited_until) {
    html = `OpenAlex's daily limit is used up until ${esc(clock(status.openalex.limited_until))};
      papers Crossref does not settle are looked up again after that.
      ${status.openalex.key === "missing" ? `<button class="act" data-notice="settings">add a free key</button>` : ""}`;
  }
  $("notice").innerHTML = html;
}

// --- the watcher's status: header chip, progress bar, details panel ----------------------

export let watchStatus = null;           // the last /api/changes answer (null: no answer)
let aiInUse = null;               // the AI service in use: {name, company, model, per_pdf} (providers.py)
export const aiName = () => aiInUse?.name ?? "the AI";
export const aiPerPdf = () => aiInUse?.per_pdf ?? 0.001;
export const aiCost = () => (aiPerPdf() < 0.0001 ? "under $0.0001" : `about $${Number(aiPerPdf().toPrecision(1))}`);

const STAGES = {
  scanning: "scanning folders", zotero: "bringing in your Zotero library", indexing: "updating the search index",
  reading: "reading with the AI", identifiers: "looking up printed identifiers", filing: "filing and renaming",
};
const OUTCOME = {   // glyph and word for each entry of the activity list
  read: ["■", "read"], review: ["◧", "review"], failed: ["✗", "failed"],
  skipped: ["·", "skipped"], scan: ["~", "folders"],
};
const fileName = (path) => path?.split("/").pop() ?? "";
function span(seconds) {
  if (seconds < 1) return "under 1 s";
  seconds = Math.round(seconds);
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${seconds % 60 ? `${seconds % 60} s` : ""}`.trim();
  return `${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`;
}

// How far the stage has come, and a guess at how long the rest takes: the
// average time per file so far, times the files left (after 2 files, so the
// first slow one does not skew it).
function stageNumbers(p, now) {
  const counted = p.total > 0 && ["scanning", "zotero", "reading"].includes(p.stage);
  const share = counted ? Math.min(1, p.done / p.total) : null;
  const took = p.since ? now - p.since : 0;
  const left = counted && p.done >= 2 ? (took / p.done) * (p.total - p.done) : null;
  return { share, took, left };
}

function renderWatch(status) {
  watchStatus = status;
  if (status?.ai) aiInUse = status.ai;
  const chip = $("watch"), bar = $("watchbar");
  const p = status?.progress;
  chip.classList.toggle("busy", Boolean(p));
  chip.classList.toggle("off", !status?.watching);
  bar.hidden = !p;
  if (!status) {
    chip.innerHTML = `<span class="dot">○</span> no answer`;
    chip.title = "the refs server does not answer";
  } else if (!status.watching) {
    chip.innerHTML = `<span class="dot">○</span> not watching`;
    chip.title = "this refs does not follow your folders (--no-watch, or another refs already does)";
  } else if (p) {
    const count = p.total && ["scanning", "zotero", "reading"].includes(p.stage) ? ` ${p.done}/${p.total}` : " …";
    chip.innerHTML = `<span class="dot">◐</span> ${esc(p.stage)}${count}`;
    chip.title = (p.file ? `${fileName(p.file)}\n` : "") + "click for details (w)";
    const { share } = stageNumbers(p, status.now ?? Date.now() / 1000);
    bar.classList.toggle("unknown", share === null);
    bar.firstElementChild.style.width = `${Math.round((share ?? 0) * 100)}%`;
  } else if (status.pending) {
    chip.innerHTML = `<span class="dot">◌</span> changes seen`;
    chip.title = "waiting for the folders to settle, then a pass runs";
  } else {
    chip.innerHTML = `<span class="dot">●</span> watching`;
    chip.title = `following ${(status.roots ?? []).join(", ")}` +
      (status.last_pass ? `; last pass ${status.last_pass.slice(11, 16)}` : "") + "\nclick for details (w)";
  }
  if (!$("watchpanel").hidden) renderWatchPanel();
}

function renderWatchPanel() {
  const s = watchStatus, panel = $("watchpanel");
  if (!s) { panel.innerHTML = `<div>The refs server does not answer.</div>`; return; }
  if (!s.watching) {
    panel.innerHTML = `<div class="label">Watcher</div><div>Not watching. This refs was started
      with --no-watch, or another refs (the login service) already follows your folders.
      R rescans by hand.</div>`;
    return;
  }
  const reads = { all: "reads every new PDF", dump: `reads new PDFs in ${esc(state.dump)}`,
                  none: "reads nothing on its own" }[s.auto_process] ?? "";
  let html = blockedHtml(s.blocked, s.program) + `<div class="label">Watcher</div>
    <div>following ${esc((s.roots ?? []).join(", "))}; ${reads}</div>`;
  const p = s.progress;
  if (p) {
    const { share, took, left } = stageNumbers(p, s.now ?? Date.now() / 1000);
    const count = share !== null ? `: ${p.done.toLocaleString()} of ${p.total.toLocaleString()}` : " …";
    const timing = [`${span(took)} so far`, left !== null && `about ${span(left)} left`].filter(Boolean).join(", ");
    html += `<div class="label">Now</div>
      <div>${esc(STAGES[p.stage === "reading" && s.reader === "identifiers" ? "identifiers" : p.stage] ?? p.stage)}${count} <span class="path">· ${timing}</span></div>
      <div class="ob-bar"><span style="width:${Math.round((share ?? 1) * 100)}%"></span></div>`;
    if (p.file) html += `<div class="now">${esc(fileName(p.file))}</div><div class="path">${esc(p.file)}</div>`;
    if (s.pass_started) html += `<div class="path">this pass began at ${clock(s.pass_started)}</div>`;
  } else if (s.pending) {
    html += `<div class="label">Now</div><div>changes seen; a pass starts once the folders are quiet for a few seconds</div>`;
  } else {
    html += `<div class="label">Now</div><div>idle${s.last_pass
      ? `; last pass at ${esc(s.last_pass.slice(11, 16))}${s.last_pass_seconds != null ? `, took ${span(s.last_pass_seconds)}` : ""}`
      : ""}</div>`;
  }
  html += `<div class="label">Recent</div>`;
  if (!s.recent?.length) {
    html += `<div class="path">nothing yet since refs started</div>`;
  } else {
    html += `<div class="wlog">` + s.recent.map((e) => {
      const [glyph, word] = OUTCOME[e.outcome] ?? ["·", e.outcome];
      const renamed = e.renamed_from ? `<div class="sub">renamed from ${esc(fileName(e.renamed_from))}</div>` : "";
      const issues = e.issues?.length ? `<div class="sub">! ${esc(e.issues.join("; "))}</div>` : "";
      const where = e.path ? `<div class="sub">${esc(e.path)}</div>` : "";
      return `<span class="t">${clock(e.at)}</span><span class="${e.outcome}">${glyph} ${word}</span>
        <span title="${esc(e.path ?? "")}">${esc(e.text)}${where}${renamed}${issues}</span>`;
    }).join("") + `</div>`;
  }
  panel.innerHTML = html;
}

export function toggleWatchPanel(open = $("watchpanel").hidden) {
  $("watchpanel").hidden = !open;
  if (open) { renderWatchPanel(); checkChanges(); }
}
document.addEventListener("click", () => toggleWatchPanel(false));
$("watch").addEventListener("click", (event) => { event.stopPropagation(); toggleWatchPanel(); });
$("watchpanel").addEventListener("click", (event) => event.stopPropagation());

$("notice").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-notice]");
  if (!button) return;
  if (button.dataset.notice === "read") {
    await post("/api/read/approve");
    $("notice").innerHTML = "";
    say("reading the new PDFs in the background …", 8000);
  } else if (button.dataset.notice === "later") {
    noticeDismissed = Number(button.dataset.pdfs);
    $("notice").innerHTML = "";
  } else if (button.dataset.notice === "blocked") {
    event.stopPropagation(); toggleWatchPanel(true);
  } else if (button.dataset.notice === "settings") {
    state.context = null; state.tag = null; state.collection = null; state.view = "settings";
    markSidebar(); search();
  }
});

async function checkChanges() {
  if (document.hidden) return;
  let status;
  try { status = await get("/api/changes"); } catch { renderWatch(null); return; }
  renderNotice(status);
  renderWatch(status);
  if (seenGeneration === null) { seenGeneration = status.generation; return; }
  if (status.generation === seenGeneration) return;
  if (document.activeElement?.matches?.("input, textarea, select")) return;
  seenGeneration = status.generation;
  if (status.message) say(status.message, 8000);
  loadSidebar();
  search(state.items[state.selected]?.id ?? null);
}
$("list").addEventListener("click", async (event) => {
  const what = event.target.closest("[data-unid]")?.dataset.unid;
  if (what === "key") {
    state.context = null; state.tag = null; state.collection = null; state.view = "settings";
    markSidebar(); search();
  } else if (what === "all") {
    await post("/api/identify/all");
    say("identifying PDFs in the background; the list fills in when it is done", 9000);
    checkChanges();
  }
});
// Every 5 s; every second while a pass runs or the watcher panel is open.
(async function followWatcher() {
  await checkChanges();
  const busy = watchStatus?.progress || watchStatus?.pending || !$("watchpanel").hidden;
  setTimeout(followWatcher, busy ? 1000 : 5000);
})();
document.addEventListener("visibilitychange", checkChanges);
