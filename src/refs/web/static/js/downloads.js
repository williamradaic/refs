// Triage: PDFs waiting in Downloads.

import { blockedHtml } from "./access.js";
import { follow } from "./adding.js";
import { $, esc, get, say } from "./api.js";
import { openPicker, picker } from "./folders.js";
import { listToken, search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { aiCost } from "./activity.js";

// --- review: PDFs in Downloads ----------------------------------------------------------

// The PDFs directly in ~/Downloads (the setting), newest first. The server sorts
// each into paper / maybe / other from what is printed in it (downloads.py), on
// this Mac and for free; papers and maybes are listed, the rest on request.
// Ticked files are moved (or copied) into the quick-add folder or a folder you
// pick, then read as one job. Files refs already has stay where they are.
const DL_KIND = { paper: "paper", maybe: "maybe", other: "not a paper?", unreadable: "unreadable",
  incomplete: "downloading?" };
const fileSize = (bytes) => bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1e3))} kB` : `${(bytes / 1e6).toFixed(1)} MB`;
const fileDate = (t) => new Date(t * 1000).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" });

export async function showDownloads(token) {
  const data = await get("/api/downloads");
  if (token !== listToken) return;
  state.items = [];
  state.dl = data;
  if (!data.folder) {
    $("count").textContent = "downloads";
    $("list").innerHTML = `<div class="empty">no Downloads folder${data.setting ? ` at ${esc(data.setting)}` : ""}.
      Set one under settings (Library → Downloads folder).</div>`;
    $("detail").innerHTML = "";
    return;
  }
  if (data.blocked?.by === "waiting") {
    $("count").textContent = "downloads";
    $("list").innerHTML = blockedHtml([{ ...data.blocked, path: data.where }], data.program);
    $("detail").innerHTML = "";
    setTimeout(() => { if (token === listToken) showDownloads(token); }, 2000);
    return;
  }
  const papers = (i) => ["paper", "maybe"].includes(i.kind);
  const waiting = data.items.filter((i) => !i.in_refs);
  const shown = data.items.filter((i) => state.dlOthers || papers(i) || i.in_refs);
  const hidden = data.items.length - shown.length;
  const had = data.items.filter((i) => i.in_refs);     // copies refs has: may go to the Trash
  const takeable = new Set(waiting.filter((i) => i.kind !== "incomplete").map((i) => i.name));
  for (const name of [...state.picked]) if (!takeable.has(name)) state.picked.delete(name);
  $("count").textContent = `${waiting.filter(papers).length} papers in Downloads`;
  // The sidebar's count was taken before the server had looked at new files.
  const nav = $("side").querySelector('.nav[data-view="downloads"] .n');
  if (nav) nav.textContent = waiting.filter(papers).length;

  let html = `<div class="bar">
    <button class="act" data-pick="all">select all</button>
    <button class="act" data-pick="none">select none</button>
    <span class="where"><span id="npicked">${state.picked.size}</span> ticked</span>
    <button class="act" data-dl-others="1">${state.dlOthers ? "hide the other PDFs" : `show ${hidden} other PDFs`}</button>
    ${had.length ? `<button class="act" data-dl-trash="*">trash the ${had.length} already in refs</button>` : ""}
  </div>`;
  html += blockedHtml(data.blocked ? [data.blocked] : [], data.program, { retry: false });
  if (!shown.length && !data.blocked) html += `<div class="empty">no PDFs that look like papers in ${esc(data.folder)}.</div>`;
  for (const item of shown) {
    const can = takeable.has(item.name);
    const about = `${fileDate(item.modified)} · ${fileSize(item.size)}${item.pages ? ` · ${item.pages} p.` : ""}`;
    const why = item.in_refs ? `already in refs: ${item.in_refs}` : `${DL_KIND[item.kind] ?? item.kind}: ${item.why}`;
    html += `<label class="prop dl${can ? "" : " off"}"><input type="checkbox" data-path="${esc(item.name)}"${
      state.picked.has(item.name) ? " checked" : ""}${can ? "" : " disabled"}>
      <span class="name" title="${esc(item.name)}">${esc(item.name)}</span>
      <span class="about">${esc(about)}</span>
      <span class="who ${item.kind}" title="${esc(why)}">${esc(why)}</span>${item.in_refs
        ? `<button class="act trash" data-dl-trash="${esc(item.name)}" title="move this copy in Downloads to the Trash">trash</button>` : ""}</label>`;
  }
  if (data.older) html += `<div class="where" style="padding: 4px 2ch">${data.older} older PDFs are not listed.</div>`;
  $("list").innerHTML = html;
  drawDownloadsDetail();
}

function drawDownloadsDetail() {
  const data = state.dl;
  const copy = state.dlMode === "copy";
  $("detail").innerHTML = `<div class="label">Downloads</div>
    <p>PDFs saved in <code>${esc(data.where)}</code>, newest first. Tick the ones to bring into refs.</p>
    <div class="acts" style="margin-top:8px">
      <button class="act" data-dl="dump">take into ${esc(data.dump)} (<span class="dln">${state.picked.size}</span>)</button>
      <button class="act" data-dl="folder">take into folder…</button>
    </div>
    <div class="dlopts">
      <label><input type="radio" name="dlmode" value="move"${copy ? "" : " checked"}> move out of Downloads</label>
      <label><input type="radio" name="dlmode" value="copy"${copy ? " checked" : ""}> copy (the original stays)</label>
      <label><input type="checkbox" name="dlqueue"${state.dlQueue ? " checked" : ""}> also queue them</label>
    </div>
    <div class="adder" style="margin-top:6px"><input name="dlinto" value="${esc(state.dlInto ?? "")}"
      placeholder="and put them in: #220a #bets (optional)" spellcheck="false" autocomplete="off"></div>
    <div class="picker" id="dlpicker"></div>
    <p class="where" style="margin-top:8px">Each one is then read like any new paper (${aiCost()} a PDF).
    A PDF refs already has, byte for byte, is left in Downloads.</p>
    <p class="where" style="margin-top:8px"><b>paper</b> and <b>maybe</b> come from what is printed in
    the PDF (an identifier, an abstract, references, its length), read on this Mac; nothing is sent
    anywhere before you take a file in. Receipts, tickets and statements are under
    <b>show other PDFs</b>.</p>`;
  for (const input of $("detail").querySelectorAll("input[name=dlmode]")) {
    input.addEventListener("change", () => { state.dlMode = input.value; });
  }
  $("detail").querySelector("input[name=dlqueue]").addEventListener("change", (event) => {
    state.dlQueue = event.target.checked;
  });
  $("detail").querySelector("input[name=dlinto]").addEventListener("input", (event) => {
    state.dlInto = event.target.value;
  });
}

export function dlCount() {
  for (const el of $("detail").querySelectorAll(".dln")) el.textContent = state.picked.size;
}

export async function takeDownloads(where) {
  const names = [...state.picked];
  if (!names.length) { say("tick the PDFs to take in first"); return; }
  if (where === "folder") {
    openPicker(names, state.dlMode, $("dlpicker"), (folder, create) => sendDownloads(names, folder, create));
    return;
  }
  sendDownloads(names, null, false);
}

async function sendDownloads(names, folder, create) {
  const copying = state.dlMode === "copy";
  say(`${copying ? "copying" : "moving"} ${names.length} PDFs …`, 0);
  const response = await fetch("/api/downloads/take", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ names, folder, create, mode: state.dlMode, queue: state.dlQueue,
                           collections: (state.dlInto ?? "").split(/[\s,]+/).map((w) => w.replace(/^#/, "")).filter(Boolean) }) });
  const result = await response.json();
  if (!response.ok) { say(result.detail ?? "could not take them in", 9000); return; }
  state.folderList = null;                          // a new folder may have been made
  picker.box?.replaceChildren();
  state.picked.clear();
  const { taken, known, refused } = result;
  const parts = [];
  if (taken.length) parts.push(`${copying ? "copied" : "moved"} ${taken.length} into ${result.folder}`);
  if (known.length) parts.push(`${known.length} already in refs (left in Downloads)`);
  if (refused.length) parts.push(`${refused.length} not taken (${refused[0].name}: ${refused[0].why})`);
  search();                                   // the list without what left
  if (!result.job) { say(parts.join("; ") || "nothing taken in", 12000); loadSidebar(); return; }
  say(parts.join("; ") + "; reading …", 0);
  await follow(Promise.resolve({ job: result.job }), taken.length === 1 ? taken[0].to.split("/").pop()
    : `${taken.length} PDFs`);
}

// Downloads copies of PDFs refs already has, byte for byte (say, after "copy"
// took them in): to the macOS Trash, from where they can be dragged back. The
// server hashes each file again and refuses any that refs does not have.
export async function trashDownloads(which) {
  const names = which === "*" ? state.dl.items.filter((i) => i.in_refs).map((i) => i.name) : [which];
  if (!names.length) return;
  const what = names.length === 1 ? names[0] : `these ${names.length} PDFs`;
  if (!confirm(`Move ${what} from Downloads to the Trash?\n\nrefs has the same file${
    names.length === 1 ? "" : "s"}, so nothing is lost; drag back from the Trash to undo.`)) return;
  const response = await fetch("/api/downloads/trash", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" }, body: JSON.stringify({ names }) });
  const result = await response.json();
  if (!response.ok) { say(result.detail ?? "could not move them to the Trash", 9000); return; }
  const left = result.refused.length ? `; ${result.refused.length} kept (${result.refused[0].name}: ${result.refused[0].why})` : "";
  say(`moved ${result.trashed.length} to the Trash${left}`, 9000);
  search();
}
