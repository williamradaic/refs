// Triage: PDFs waiting in Downloads.

import { blockedHtml } from "./access.js";
import { follow } from "./adding.js";
import { $, esc, get, say, sayBad } from "./api.js";
import { APP } from "./brand.js";
import { dayShort } from "./columns.js";
import { screen } from "./empty.js";
import { openFolderPicker } from "./pickers.js";
import { trashFromDownloads } from "./questions.js";
import { barHtml, listToken, search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { aiCost } from "./activity.js";
import { sentence } from "./words.js";

// --- review: PDFs in Downloads ----------------------------------------------------------

// The PDFs directly in ~/Downloads (the setting), newest first. The server sorts
// each into paper / maybe / other from what is printed in it (downloads.py), on
// this Mac and for free; papers and maybes are listed, the rest on request.
// Ticked files are moved (or copied) into the quick-add folder or a folder you
// pick, then read as one job. Files refs already has stay where they are.
const DL_KIND = { paper: "paper", maybe: "maybe", other: "not a paper?", unreadable: "unreadable",
  incomplete: "downloading?" };
const fileSize = (bytes) => bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1e3))} kB` : `${(bytes / 1e6).toFixed(1)} MB`;
const fileDate = (t) => dayShort(new Date(t * 1000).toISOString().slice(0, 10));
const isPaper = (i) => ["paper", "maybe"].includes(i.kind);

// A list of files to tick, for Downloads, shared folders and a folder to import. A file that cannot be taken has no box.
export const pickRow = ({ key, can, kind, name, title = name, why, end = "" }) =>
  `<label class="row pick${can ? "" : " off"}"><span class="tick">${can
    ? `<input type="checkbox" data-path="${esc(key)}"${state.picked.has(key) ? " checked" : ""}>` : ""}</span>
    <span class="kind k-${kind}">${esc(DL_KIND[kind] ?? kind)}</span><span class="su" title="${esc(title)}">${esc(name)}</span>
    <span class="pr" title="${esc(why)}">${esc(why)}</span>${end}</label>`;
// "#bets thesis" as typed in a "Projects:" field: ["bets", "thesis"].
export const chosenProjects = (typed) => (typed ?? "").split(/[\s,]+/).map((w) => w.replace(/^#/, "")).filter(Boolean);
export const pickTopic = (name, n, button = "", kind = "") => `<div class="topic ${kind}">${esc(name)} · ${n}${button}</div>`;
// "Tick all", or "Untick all" when all of them are.
export const tickAll = (n) => !n ? "" : `<button class="btn" data-pick="${state.picked.size < n ? "all" : "none"}">${
  state.picked.size < n ? "Tick all" : "Untick all"}</button>`;
export const takeButton = (attr) => `<button class="btn main" ${attr}${state.picked.size ? "" : " disabled"}>Take in <span class="dln">${state.picked.size || ""}</span></button>`;

export async function showDownloads(token) {
  const data = await get("/api/downloads");
  if (token !== listToken) return;
  state.items = [];
  state.dl = data;
  if (!data.folder || data.blocked?.by === "waiting") {
    $("count").textContent = "";
    $("detail").innerHTML = "";
    $("list").innerHTML = `<div class="listtop">${barHtml("<h1>Downloads</h1>")}</div>` + (data.folder
      ? blockedHtml([{ ...data.blocked, path: data.where }], data.program)
      : screen({ title: "There is no Downloads folder", text: data.setting ? `Nothing is at ${esc(data.setting)}.` : "",
        buttons: `<button class="btn" data-open-settings="folders">Choose it in Settings…</button>` }));
    if (data.folder) setTimeout(() => { if (token === listToken) showDownloads(token); }, 2000);
    return;
  }
  const waiting = data.items.filter((i) => !i.in_refs), had = data.items.filter((i) => i.in_refs);
  const papers = waiting.filter(isPaper), others = waiting.filter((i) => !isPaper(i));
  const takeable = new Set(waiting.filter((i) => i.kind !== "incomplete").map((i) => i.name));
  for (const name of [...state.picked]) if (!takeable.has(name)) state.picked.delete(name);
  $("count").textContent = data.older ? `${data.older} older PDFs are not listed` : `${data.items.length} PDFs in Downloads`;
  // The sidebar's count was taken before the server had looked at new files.
  const nav = $("side").querySelector('.nav[data-view="downloads"] .n');
  if (nav) nav.textContent = papers.length;

  const line = (item, end = "") => pickRow({ key: item.name, can: takeable.has(item.name), kind: item.kind, name: item.name,
    why: item.in_refs ? item.in_refs : item.why,
    end: `<span class="size">${fileSize(item.size)}</span><span class="day">${fileDate(item.modified)}</span>${end}` });
  const shown = state.dlOthers ? [...papers, ...others] : papers, can = shown.filter((i) => takeable.has(i.name)).length;
  let html = `<div class="listtop">${barHtml("<h1>Downloads</h1>", papers.length === 1 ? "1 paper" : `${papers.length} papers`,
    (others.length ? `<button class="btn" data-dl-others="1">${state.dlOthers ? "Hide" : "Show"} ${others.length} other PDF${others.length === 1 ? "" : "s"}</button>` : "")
    + tickAll(can) + takeButton(`data-dl="dump"`))}</div>`;
  html += blockedHtml(data.blocked ? [data.blocked] : [], data.program, { retry: false });
  if (papers.length) html += pickTopic("Papers", papers.length) + papers.map((i) => line(i)).join("");
  else if (!data.blocked) html += screen({ title: "No new papers in Downloads", text: "Papers you download show up here, ready to take in." });
  if (state.dlOthers && others.length) html += pickTopic("Other PDFs", others.length) + others.map((i) => line(i)).join("");
  if (had.length) {
    html += pickTopic(`Already in ${APP}`, had.length, `<button class="link" data-dl-trash="*">Trash ${had.length === 1 ? "it" : `all ${had.length}`}</button>`)
      + had.map((i) => line(i, `<button class="link" data-dl-trash="${esc(i.name)}" title="Move this copy in Downloads to the Trash">Trash</button>`)).join("");
  }
  $("list").innerHTML = html;
  drawDownloadsDetail();
}

function drawDownloadsDetail() {
  const data = state.dl, copy = state.dlMode === "copy";
  $("detail").innerHTML = `<div class="takein"><h1>Take in from Downloads</h1>
    <p>PDFs saved in ${esc(data.where)}, newest first. Tick the ones to bring into ${APP}. Each is then read like any new paper (${aiCost()} a PDF).</p>
    <section><h2 class="heading">Into</h2>
      <dl class="facts"><dt>Folder</dt><dd>${esc(data.dump)} <button class="link" data-dl="folder">Another…</button></dd></dl>
      <input class="field" name="dlinto" aria-label="Projects to put them in" value="${esc(state.dlInto ?? "")}"
        placeholder="Projects: #bets #thesis" spellcheck="false" autocomplete="off"></section>
    <section><h2 class="heading">How</h2>
      <label class="check"><input type="radio" name="dlmode" value="move"${copy ? "" : " checked"}><span>Move them out of Downloads</span></label>
      <label class="check"><input type="radio" name="dlmode" value="copy"${copy ? " checked" : ""}><span>Copy them, and leave the originals</span></label>
      <label class="check"><input type="checkbox" name="dlqueue"${state.dlQueue ? " checked" : ""}><span>Put them on the queue</span></label></section>
    <p class="dim">“Paper” and “maybe” come from what is printed in the PDF: an identifier, an abstract, references, its length.
      That happens on this Mac. Nothing is sent anywhere before you take a file in.</p></div>`;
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

// How many are ticked, on the buttons.
export function dlCount() {
  const n = state.picked.size, all = $("list").querySelectorAll(".pick input").length;
  for (const el of document.querySelectorAll(".dln")) {
    el.textContent = n || "";
    el.closest("button").disabled = !n;
  }
  const tick = $("list").querySelector("[data-pick]");
  if (tick) { tick.dataset.pick = n < all ? "all" : "none"; tick.textContent = n < all ? "Tick all" : "Untick all"; }
}

export async function takeDownloads(where) {
  const names = [...state.picked];
  if (!names.length) { say("Tick the PDFs to take in first."); return; }
  if (where === "folder") {
    const copy = state.dlMode === "copy";
    openFolderPicker({ title: `${copy ? "Copy" : "Move"} ${names.length === 1 ? "this PDF" : `${names.length} PDFs`} to folder`,
      ok: copy ? "Copy" : "Move", hint: copy ? "Downloads keeps its own copy." : `${APP} then reads each one like any new paper.`,
      onPick: ({ folder, create }) => { sendDownloads(names, folder, create); } });
    return;
  }
  sendDownloads(names, null, false);
}

async function sendDownloads(names, folder, create) {
  const copying = state.dlMode === "copy";
  say(`${copying ? "Copying" : "Moving"} ${names.length} PDFs …`, 0);
  const response = await fetch("/api/downloads/take", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ names, folder, create, mode: state.dlMode, queue: state.dlQueue,
                           collections: chosenProjects(state.dlInto) }) });
  const result = await response.json();
  if (!response.ok) { sayBad(result.detail ?? "Could not take them in."); return; }
  state.picked.clear();
  const { taken, known, refused } = result;
  const parts = [];
  if (taken.length) parts.push(`${copying ? "Copied" : "Moved"} ${taken.length} into ${result.folder}`);
  if (known.length) parts.push(`${known.length} already in ${APP} (left in Downloads)`);
  if (refused.length) parts.push(`${refused.length} not taken (${refused[0].name}: ${refused[0].why})`);
  search();                                   // the list without what left
  if (!result.job) { say(sentence(parts.join("; ")) || "Nothing taken in.", 12000); loadSidebar(); return; }
  say(`${parts.join("; ")}. Reading …`, 0);
  await follow(Promise.resolve({ job: result.job }), taken.length === 1 ? taken[0].to.split("/").pop()
    : `${taken.length} PDFs`);
}

// Downloads copies of PDFs refs already has, byte for byte (say, after "copy"
// took them in): to the macOS Trash, from where they can be dragged back. The
// server hashes each file again and refuses any that refs does not have.
export async function trashDownloads(which) {
  const names = which === "*" ? state.dl.items.filter((i) => i.in_refs).map((i) => i.name) : [which];
  if (!names.length) return;
  if (!await trashFromDownloads(names)) return;
  const response = await fetch("/api/downloads/trash", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" }, body: JSON.stringify({ names }) });
  const result = await response.json();
  if (!response.ok) { sayBad(result.detail ?? "Could not move them to the Trash."); return; }
  const left = result.refused.length ? `; ${result.refused.length} kept (${result.refused[0].name}: ${result.refused[0].why})` : "";
  say(`Moved ${result.trashed.length} to the Trash${left}.`, 9000);
  search();
}
