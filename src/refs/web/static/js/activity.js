// Following the folder watcher: the chip at the top right, the thin line above the
// window, the folder activity panel, and what has to be said when reading waits for you.

import { blockedHtml } from "./access.js";
import { $, clock, copyText, esc, get, post } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { APP } from "./brand.js";
import { helper } from "./helper.js";
import { renderList, search } from "./list.js";
import { notice, say, sayBad } from "./messages.js";
import { openSettings } from "./settings.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { REVIEW_VIEWS } from "./views.js";
import { count, fileName } from "./words.js";

export let watchStatus = null;    // the last /api/changes answer (null: refs is not answering)
let aiInUse = null;               // the AI service in use: {name, company, model, per_pdf} (providers.py)
export const aiName = () => aiInUse?.name ?? "the AI";
export const aiPerPdf = () => aiInUse?.per_pdf ?? 0.001;
export const aiFree = () => Boolean(aiInUse?.local);        // it runs on this Mac
export const aiCost = () => (aiFree() ? "free" : aiPerPdf() < 0.0001 ? "under $0.0001" : `about $${Number(aiPerPdf().toPrecision(1))}`);

// --- how far it is -------------------------------------------------------------------

// A read this long is worth a coffee: the helper keeps you company.
const LONG = 10;
const COUNTED = ["scanning", "zotero", "reading"];
const STAGE_NAMES = {
  scanning: () => "Looking through your folders", zotero: () => "Bringing in your Zotero library",
  indexing: () => "Updating the search index", identifiers: () => "Looking up printed identifiers",
  reading: () => `Reading with ${aiName()}`, filing: () => "Filing and renaming",
};
export const stageName = (status) => {
  const stage = status.progress.stage;
  return (STAGE_NAMES[stage === "reading" && status.reader === "identifiers" ? "identifiers" : stage] ?? (() => stage))();
};
export const longRead = (p) => Boolean(p) && ["reading", "zotero"].includes(p.stage) && p.total >= LONG;

export function span(seconds) {
  if (seconds < 1) return "under 1 s";
  seconds = Math.round(seconds);
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min${seconds % 60 ? ` ${seconds % 60} s` : ""}`;
  return `${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`;
}

// How far the stage has come, and a guess at how long the rest takes: the average time
// per file so far, times the files left (after 2 files, so a slow first one does not skew it).
export function stageNumbers(p, now = Date.now() / 1000) {
  const counted = p.total > 0 && COUNTED.includes(p.stage);
  const took = p.since ? Math.max(0, now - p.since) : 0;
  return { share: counted ? Math.min(1, p.done / p.total) : null, took,
           left: counted && p.done >= 2 ? (took / p.done) * (p.total - p.done) : null };
}

// --- the chip and the line ---------------------------------------------------------------

function drawChip() {
  const s = watchStatus, p = s?.progress, chip = $("watch"), bar = $("watchbar");
  const blocked = s?.blocked?.length ?? 0;
  const refused = blocked && !s.blocked.every((b) => b.by === "waiting");
  const [text, title, bad] = !s ? ["no answer", `${APP} is not answering`, true]
    : !s.watching ? ["not watching", `This ${APP} does not follow your folders: it was started with --no-watch, or another one already does`]
    : p ? [`${p.stage}${stageNumbers(p).share === null ? " …" : ` ${p.done}/${p.total}`}`, p.file ? fileName(p.file) : stageName(s)]
    : blocked && s.blocked.every((b) => b.by === "missing") ? ["folder not found", "A folder of your library is not there", true]
    : refused ? [`${count(blocked, "folder")} blocked`, "macOS is not letting it be read", true]
    : blocked ? ["waiting for macOS", "macOS is asking whether a folder may be read"]
    : s.pending ? ["changes seen", "Waiting for the folders to settle before reading them"]
    : ["watching", `Following ${(s.watched ?? []).join(", ")}`];
  chip.textContent = text;
  chip.title = `${title}\nFolder activity (w)`;
  chip.classList.toggle("bad", Boolean(bad));
  chip.setAttribute("aria-expanded", String(!$("watchpanel").hidden));
  bar.hidden = !p;
  if (p) {
    const { share } = stageNumbers(p);
    bar.classList.toggle("unknown", share === null);
    bar.firstElementChild.style.width = `${Math.round((share ?? 1) * 100)}%`;
  }
}

// --- the panel ----------------------------------------------------------------------------

const OUTCOME = { read: "ok", review: "warn", failed: "bad", skipped: "dim", scan: "dim" };

// Only what changed is drawn again, so that nothing that moves starts over each second.
function put(part, html) {
  const el = $("watchpanel").querySelector(`[data-part="${part}"]`);
  if (el.dataset.html === html) return;
  el.dataset.html = html;
  el.innerHTML = html;
  el.hidden = !html;
}

function recentRow(e) {
  const folder = e.path?.includes("/") ? e.path.slice(0, e.path.lastIndexOf("/")) : "";
  const more = e.issues?.length ? e.issues.join("; ") : e.renamed_from ? `renamed from ${fileName(e.renamed_from)}` : folder;
  const text = e.outcome === "scan" ? e.text.replace(/^folders: /, "") : e.text.replace(/^\[[\w-]+\]\s*/, "");
  return `<li title="${esc(e.path ?? "")}"><time class="mono dim">${clock(e.at)}</time><span class="mono ${OUTCOME[e.outcome] ?? "dim"}">${
    esc(e.outcome === "scan" ? "folders" : e.outcome)}</span><span>${esc(text)}${more ? `<span class="dim sub">${esc(more)}</span>` : ""}</span></li>`;
}

function drawPanel() {
  const panel = $("watchpanel"), s = watchStatus, p = s?.progress;
  if (panel.hidden) return;
  if (!panel.firstElementChild) {
    panel.innerHTML = `<div data-part="helper"></div><div data-part="blocked"></div>
      <div class="now"><div data-part="now"></div><div class="progress" role="progressbar" aria-label="Progress"><span></span></div>
        <div data-part="file"></div></div>
      <div data-part="recent"></div><div data-part="foot" class="foot"></div>`;
  }
  put("helper", longRead(p) ? helper("reading", { size: 0.72 }) : "");
  put("blocked", blockedHtml(s?.blocked, s?.program, { library: s?.library }));
  const bar = panel.querySelector(".progress");
  bar.hidden = !p;
  if (p) {
    const { share, took, left } = stageNumbers(p, s.now);
    put("now", `<strong>${esc(stageName(s))}</strong>${share === null ? "" : `<span class="mono dim">${
      p.done.toLocaleString("en-US")} of ${p.total.toLocaleString("en-US")}</span>`}`);
    bar.classList.toggle("busy", share === null);
    bar.firstElementChild.style.width = `${Math.round((share ?? 1) * 100)}%`;
    bar.setAttribute("aria-valuemax", "100");
    share === null ? bar.removeAttribute("aria-valuenow") : bar.setAttribute("aria-valuenow", Math.round(share * 100));
    put("file", `${p.file ? `<span class="cut" title="${esc(p.file)}">${esc(fileName(p.file))}</span>` : ""}
      <span>${span(took)} so far${left === null ? "" : `, about ${span(left)} left`}</span>`);
  } else {
    put("now", !s ? `<strong class="bad">${APP} is not answering</strong>` : !s.watching ? "<strong>Not watching your folders</strong>"
      : s.pending ? "<strong>Changes seen</strong>" : "<strong>Up to date</strong>");
    put("file", !s ? `<span>If this stays, run <code>refs service restart</code> in Terminal.</span>`
      : !s.watching ? `<span>This ${APP} was started with --no-watch, or another one (the login service) already follows them. Press <kbd>R</kbd> to look by hand.</span>`
      : s.pending ? "<span>Reading starts once the folders are quiet for a few seconds.</span>"
      : s.last_pass ? `<span>Last looked at ${esc(s.last_pass.slice(11, 16))}${
        s.last_pass_seconds != null ? `, in ${span(s.last_pass_seconds)}` : ""}</span>` : "");
  }
  put("recent", !s?.watching ? "" : `<h3 class="heading">Recent</h3>${s.recent?.length
    ? `<ul>${s.recent.map(recentRow).join("")}</ul>` : `<p class="dim">Nothing yet since ${APP} started.</p>`}`);
  const folders = s?.watched ?? [], named = folders.length > 1 ? `${folders.slice(0, -1).join(", ")} and ${folders.at(-1)}` : folders[0];
  put("foot", !s?.watching || !named ? "" : `Watching ${esc(named)}. ${{ all: "Every new PDF is read.",
    library: `New PDFs in ${esc(state.library)} are read.`, none: "Nothing is read on its own." }[s.auto_process] ?? ""}`);
}

export function toggleActivity(open = $("watchpanel").hidden) {
  $("watchpanel").hidden = !open;
  drawChip();
  if (!open) return;
  drawPanel();
  checkChanges();
}
$("watch").addEventListener("click", (event) => { event.stopPropagation(); toggleActivity(); });
$("watchpanel").addEventListener("click", (event) => event.stopPropagation());

// --- what waits for you ---------------------------------------------------------------------

let later = null;                 // the size of the held batch you said "Not now" to

// The box that says how to fix a blocked folder is already on the screen.
const explained = () => [...document.querySelectorAll(".blocked")].some((box) => box.offsetParent);

// Many new PDFs wait for your OK, and the monthly limit can stop reading (budget.py).
function drawNotice(s) {
  const { held, openalex } = s;
  if (held && later !== held.pdfs) {
    const cost = aiFree() ? "free, but it can keep this Mac busy for hours" : held.dollars < 0.01 ? "under $0.01" : `about $${held.dollars.toFixed(2)}`;
    notice(`${count(held.pdfs, "new PDF")} to read, ${cost}.`, { actions: [
      { label: "Read them", run: async () => {
        const answer = await post("/api/read/approve").catch(() => ({ detail: NOT_ANSWERING }));
        if (answer.detail) sayBad(answer.detail); else say(`Reading ${count(held.pdfs, "PDF")} in the background …`, 8000);
        checkChanges();
      } },
      { label: "Not now", run: () => { later = held.pdfs; } }] });
  } else if (s.blocked?.length && !s.blocked.every((b) => b.by === "waiting") && !explained()) {
    notice(`${APP} cannot read ${s.blocked.length === 1 ? s.blocked[0].path || "your library folder" : `${s.blocked.length} folders`}.`,
           { tone: "bad", actions: [{ label: "How to fix it", run: () => toggleActivity(true) }] });
  } else if (s.safety?.length) {
    // Records that were damaged, or that two Macs changed at once (safety.py).
    const last = s.safety.at(-1), more = s.safety.length - 1;
    notice(last.text + (more ? ` (And ${count(more, "earlier message")} of this kind.)` : ""),
           { tone: ["damaged", "gone"].includes(last.kind) ? "bad" : "warn",
             actions: [{ label: "OK", run: () => { s.safety = []; post("/api/safety/seen"); } }] });
  } else if (s.limit_reached) {
    notice("This month’s reading limit is used up. New PDFs wait until next month.", { tone: "warn", actions: [{ label: "Change the limit", run: () => openSettings("ai") }] });
  } else if (openalex?.limited_until) {
    notice(`OpenAlex’s daily limit is used up. Papers Crossref does not settle are looked up again at ${clock(openalex.limited_until)}.`,
           { tone: "warn", actions: openalex.key === "missing" ? [{ label: "Add a free key", run: () => openSettings("sources") }] : [] });
  } else notice();
}

// --- when refs does not answer ----------------------------------------------------------------

let answered = Date.now() / 1000, missed = 0;
// Said over the list after the second miss: one alone may be a restart.
export const offlineHtml = () => (missed < 2 ? "" : `<div class="offline" role="alert"><i aria-hidden="true"></i>
  <p><strong>${APP} is not answering.</strong> The list is from ${clock(answered)}, and changes will not be saved.
    If this stays, run <code>refs service restart</code> in Terminal.</p>
  <button type="button" class="btn" data-offline="copy">Copy command</button><button type="button" class="btn" data-offline="retry">Try again</button></div>`);
document.addEventListener("click", (event) => {
  const what = event.target.closest?.("[data-offline]")?.dataset.offline;
  if (what === "copy") copyText("refs service restart", "Copied. Paste it in Terminal.");
  if (what === "retry") checkChanges();
});

// --- asking --------------------------------------------------------------------------------------

// The server follows your folders (a PDF saved there in Finder is read and renamed on its
// own). Every few seconds, ask whether anything changed and reload the list if so, keeping
// the selected row; not while you type, so the list never shifts under you.
let seen = null, changesToken = 0;
const inReview = () => Boolean(REVIEW_VIEWS[state.view] && !state.context && !state.tag && !state.collection);
export async function checkChanges() {
  if (document.hidden) return;
  const token = ++changesToken;
  let status;
  try { status = await get("/api/changes"); }
  catch {
    if (token !== changesToken) return;
    watchStatus = null;
    missed += 1;
    if (missed === 2) { notice(); if (!inReview()) renderList(); }
    drawChip(); drawPanel();
    return;
  }
  if (token !== changesToken) return;
  const back = missed >= 2, wasBlocked = JSON.stringify(watchStatus?.blocked ?? []);
  missed = 0;
  answered = Date.now() / 1000;
  watchStatus = status;
  if (status.ai) aiInUse = status.ai;
  drawNotice(status); drawChip(); drawPanel();
  const moved = seen !== null && status.generation !== seen;
  if (seen === null) seen = status.generation;
  if (back || moved) {
    if (document.activeElement?.matches?.("input, textarea, select")) { if (back && !inReview()) renderList(); return; }
    seen = status.generation;
    if (moved && status.message) say(status.message, 8000);
    loadSidebar();
    search(state.items[state.selected]?.id ?? null);
  } else if (wasBlocked !== JSON.stringify(status.blocked ?? [])) {
    if (!inReview()) renderList();
    drawNotice(status);                    // the list may say it now
  }
}

$("list").addEventListener("click", async (event) => {
  const what = event.target.closest("[data-unid]")?.dataset.unid;
  if (what === "key") openSettings("ai");
  else if (what === "all") {
    try {
      await post("/api/identify/all");
      say("Identifying PDFs in the background. The list fills in when it is done.", 9000);
      checkChanges();
    } catch { sayBad(NOT_ANSWERING); }
  }
});

// Every 5 s; every second while something runs or the panel is open.
export function followFolders() {
  (async function again() {
    await checkChanges();
    const busy = watchStatus?.progress || watchStatus?.pending || !$("watchpanel").hidden;
    setTimeout(again, busy ? 1000 : 5000);
  })();
  document.addEventListener("visibilitychange", checkChanges);
}
