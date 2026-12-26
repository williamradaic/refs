// Importing a folder, once: the papers in any folder on this Mac (folderimport.py). The
// likely papers start ticked; the ones you leave ticked are copied into the library.

import { follow } from "./adding.js";
import { $, esc, post, say, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { aiCost } from "./activity.js";
import { APP } from "./brand.js";
import { chosenProjects, dlCount, pickRow, pickTopic, takeButton, tickAll } from "./downloads.js";
import { screen } from "./empty.js";
import { barHtml, listToken, search } from "./list.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { count, sentence } from "./words.js";

const isPaper = (i) => i.kind === "paper" || i.kind === "maybe";
const canTake = (i) => !i.in_refs && i.kind !== "incomplete" && i.kind !== "unreadable";
let ticked = new Set();             // the papers that were ticked for you, once each

// File ▸ Import a folder…: the macOS folder dialog, then the list of what is in it.
export async function chooseImportFolder() {
  const answer = await post("/api/settings/folder", { kind: "local", prompt: "Folder with papers to import:" });
  if (answer.error || answer.detail) { sayBad(answer.error ?? answer.detail); return; }
  if (!answer.path) return;
  state.importFolder = answer.path;
  state.importInto = "";
  state.folderOther = false;
  state.picked.clear();
  ticked = new Set();
  Object.assign(state, { view: "folder", collection: null, context: null, tag: null, query: "" });
  $("q").value = "";
  markSidebar();
  search();
}

const chooseButton = (label, main = false) => `<button class="btn${main ? " main" : ""}" data-folder-do="choose">${label}</button>`;

export async function showFolder(token) {
  state.items = [];
  if (!state.importFolder) {
    $("count").textContent = "";
    $("detail").innerHTML = "";
    $("list").innerHTML = `<div class="listtop">${barHtml("<h1>Import a folder</h1>")}</div>` + screen({ title: "Bring in the papers of a folder",
      text: `Choose any folder on this Mac. ${APP} finds the papers in it, however deep, and copies the ones you tick into your library.`,
      buttons: chooseButton("Choose a folder…", true) });
    return;
  }
  const data = await post("/api/folder-import", { folder: state.importFolder });
  if (token !== listToken) return;
  if (data.detail) {
    $("count").textContent = "";
    $("detail").innerHTML = "";
    $("list").innerHTML = `<div class="listtop">${barHtml("<h1>Import a folder</h1>")}</div>`
      + screen({ title: "This folder cannot be imported", text: esc(sentence(data.detail)), buttons: chooseButton("Choose another folder…", true) });
    return;
  }
  state.folderData = data;
  const fresh = data.items.filter((i) => !i.in_refs), had = data.items.length - fresh.length;
  const papers = fresh.filter(isPaper), others = fresh.filter((i) => !isPaper(i));
  const takeable = new Set(fresh.filter(canTake).map((i) => i.path));
  for (const path of [...state.picked]) if (!takeable.has(path)) state.picked.delete(path);
  for (const { path } of papers) if (!ticked.has(path)) { ticked.add(path); state.picked.add(path); }

  $("count").textContent = data.unseen ? `Looking at ${data.unseen.toLocaleString()} more PDFs…`
    : data.more ? `${data.more.toLocaleString()} more PDFs are not listed` : `${data.items.length.toLocaleString()} PDFs in ${data.name}`;
  const shown = state.folderOther ? [...papers, ...others] : papers;
  let html = `<div class="listtop">${barHtml(`<h1>${esc(data.name)}</h1>`, count(papers.length, "paper"),
    (others.length ? `<button class="btn" data-folder-other="1">${state.folderOther ? "Hide" : "Show"} ${others.length} other PDF${others.length === 1 ? "" : "s"}</button>` : "")
    + tickAll(shown.filter(canTake).length) + takeButton(`data-folder-do="take"`))}</div>`;
  if (!shown.length) {
    html += screen(data.unseen ? { title: "Looking for papers", text: "Each PDF is checked on this Mac. Nothing is sent anywhere." }
      : { title: had ? "Everything here is in your library" : "No papers in this folder",
        text: had ? "" : "Nothing in it looks like a paper, a chapter or a book.", buttons: chooseButton("Choose another folder…") });
  }
  const byFolder = new Map();
  for (const item of shown) {
    let here = byFolder.get(item.folder);
    if (!here) byFolder.set(item.folder, here = []);
    here.push(item);
  }
  for (const [folder, here] of byFolder) {
    html += pickTopic(folder === "." ? data.name : folder, here.length,
      `<button class="link" data-pick-folder="${esc(here[0].path.slice(0, here[0].path.lastIndexOf("/")))}">Tick all</button>`, "folder")
      + here.map((i) => pickRow({ key: i.path, can: canTake(i), kind: i.kind, name: i.name, why: i.why })).join("");
  }
  const top = $("list").scrollTop;
  $("list").innerHTML = html;
  $("list").scrollTop = top;
  drawFolderDetail(had);
  dlCount();
  // A large folder comes in parts: the next one, while this list is still the one shown.
  if (data.unseen) setTimeout(() => { if (token === listToken) showFolder(token); }, 200);
}

function drawFolderDetail(had) {
  const data = state.folderData, field = $("detail").querySelector("input[name=folderinto]");
  if (field && field.dataset.folder === data.folder) {              // being typed in, perhaps
    $("detail").querySelector("[data-had]").textContent = hadText(had);
    return;
  }
  $("detail").innerHTML = `<div class="takein"><h1>Import a folder</h1>
    <p>The papers in <span class="mono">${esc(data.where)}</span> and every folder inside it. Each ticked one is copied into
      <span class="mono">${esc(data.library)}</span> and read like any new paper (${aiCost()} a PDF). <span data-had>${hadText(had)}</span></p>
    <section><h2 class="heading">Into</h2>
      <input class="field" name="folderinto" data-folder="${esc(data.folder)}" aria-label="Projects to put them in" value="${esc(state.importInto ?? "")}"
        placeholder="Projects: #bets #thesis" spellcheck="false" autocomplete="off">
      <label class="check"><input type="checkbox" name="folderqueue"${state.importQueue ? " checked" : ""}><span>Put them on the queue</span></label></section>
    <section class="buttons">${chooseButton("Choose another folder…")}</section>
    <p class="dim">This happens once: ${APP} changes nothing in the folder and does not watch it. Private folders inside it are left out.
      “Paper” and “maybe” come from what is printed in the PDF, checked on this Mac.</p></div>`;
  $("detail").querySelector("input[name=folderinto]").addEventListener("input", (event) => { state.importInto = event.target.value; });
  $("detail").querySelector("input[name=folderqueue]").addEventListener("change", (event) => { state.importQueue = event.target.checked; });
}
const hadText = (n) => (n ? `${count(n, "PDF")} in it ${n === 1 ? "is" : "are"} in your library already.` : "");

export async function takeFolder() {
  const paths = [...state.picked], { folder, name } = state.folderData ?? {};
  if (!paths.length) { say("Tick the PDFs to import first."); return; }
  say(`Copying ${count(paths.length, "PDF")} …`, 0);
  let answer;
  try {
    answer = await post("/api/folder-import/take", { folder, paths, queue: Boolean(state.importQueue), collections: chosenProjects(state.importInto) });
  } catch { sayBad(NOT_ANSWERING); return; }
  if (answer.detail) { sayBad(answer.detail); return; }
  state.picked.clear();
  const { taken, known, refused, job } = answer, parts = [];
  if (taken.length) parts.push(`Copied ${count(taken.length, "PDF")} from ${name}`);
  if (known) parts.push(`${known} already in ${APP}`);
  if (refused.length) parts.push(`${refused.length} not copied (${refused[0].name}: ${refused[0].why})`);
  search();
  if (!job) { say(sentence(parts.join("; ")) || "Nothing copied.", 12000); loadSidebar(); return; }
  say(`${parts.join("; ")}. Reading …`, 0);
  await follow(Promise.resolve({ job }), taken.length === 1 ? taken[0].split("/").pop() : `${taken.length} PDFs`);
}
