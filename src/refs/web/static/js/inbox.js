// Triage: papers coauthors added to a shared folder, which the library lacks (inbox.py).
// Each row says the project it goes in. Taking one in copies it into the library, named
// like the library's other files; the coauthors keep theirs.

import { follow } from "./adding.js";
import { $, esc, get, post, say, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { screen } from "./empty.js";
import { chosenProjects, pickRow, pickTopic, takeButton, tickAll } from "./downloads.js";
import { authorsShort, barHtml, listToken, search } from "./list.js";
import { projectChip } from "./projects.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { undoFiles } from "./triage.js";
import { undoable } from "./undo.js";
import { count } from "./words.js";
import { aiCost } from "./activity.js";
import { APP } from "./brand.js";

export async function showInbox(token) {
  const data = await get("/api/inbox");
  if (token !== listToken) return;
  state.items = [];
  state.inbox = data;
  const waiting = data.items.filter((i) => !i.in_library);
  const shown = state.inboxHad ? data.items : waiting;
  const takeable = new Set(waiting.map((i) => i.path));
  for (const path of [...state.picked]) if (!takeable.has(path)) state.picked.delete(path);
  $("count").textContent = `${waiting.length} from coauthors`;
  const nav = $("side").querySelector('.nav[data-view="inbox"] .n');
  if (nav) nav.textContent = waiting.length;
  const had = data.items.length - waiting.length;
  let html = `<div class="listtop">${barHtml("<h1>From coauthors</h1>", `${waiting.length} to file`,
    (had ? `<button class="btn" data-inbox-had="1">${state.inboxHad ? "Hide" : "Show"} ${had} already in the library</button>` : "")
    + tickAll(waiting.length) + takeButton(`data-inbox="take"`))}</div>`;
  if (!shown.length) {
    html += screen(Object.keys(data.shared).length
      ? { title: "Nothing new from coauthors", text: "Papers they add to a shared folder show up here." }
      : { title: "No shared folders yet", text: "In a project’s details, choose its folder and say that it is shared with coauthors. Papers they add to it show up here." });
  }
  const byFolder = new Map();
  for (const item of shown) {
    let group = byFolder.get(item.folder);
    if (!group) byFolder.set(item.folder, group = []);
    group.push(item);
  }
  for (const [folder, group] of byFolder) {
    html += pickTopic(folder, group.length,
      `<button class="link" data-pick-folder="${esc(folder)}">Tick all</button>`, "folder");
    for (const item of group) {
      const about = item.title ? `${authorsShort(item.authors)}${item.year ? ` (${item.year})` : ""} ${item.title}` : item.name;
      html += pickRow({ key: item.path, can: takeable.has(item.path), kind: item.kind, name: about, title: item.name,
        why: item.in_library ? "already in the library" : "", end: `<span class="to">${projectChip(item.collection)}</span>` });
    }
  }
  $("list").innerHTML = html;
  drawInboxDetail();
}

function drawInboxDetail() {
  $("detail").innerHTML = `<div class="takein"><h1>Take in from coauthors</h1>
    <p>Papers in folders you share with coauthors that your library lacks. Each goes into the project on its row.</p>
    <section><h2 class="heading">Also put them in</h2>
      <input class="field" name="inboxinto" aria-label="More projects to put them in" value="${esc(state.inboxInto ?? "")}"
        placeholder="Projects: #bets" spellcheck="false" autocomplete="off"></section>
    <p class="dim">A PDF is copied into the library and named like the others, so the coauthors keep theirs. One that ${APP}
      never read is read first (${aiCost()}). <kbd>u</kbd> undoes.</p></div>`;
  $("detail").querySelector("input[name=inboxinto]").addEventListener("input", (event) => {
    state.inboxInto = event.target.value;
  });
}

export async function takeInbox() {
  const paths = [...state.picked].filter((path) => state.inbox?.items.some((i) => i.path === path));
  if (!paths.length) { say("Tick the papers to take in first."); return; }
  say(`Taking ${paths.length} into the library …`, 0);
  let answer;
  try { answer = await post("/api/inbox/take", { paths, extra: chosenProjects(state.inboxInto) }); }
  catch { sayBad(NOT_ANSWERING); return; }
  if (answer.detail) { sayBad(answer.detail); return; }
  state.picked.clear();
  const n = answer.taken.length, parts = [];
  if (answer.taken.length) parts.push(`Took ${answer.taken.length} into the library`);
  if (answer.refused.length) parts.push(`${answer.refused.length} not taken (${answer.refused[0].why})`);
  say(parts.join("; ") + (answer.jobs.length ? "; reading the new ones" : "") + ".", 12000,
    { actions: n ? undoable(`taking ${count(n, "paper")} into the library`, () => undoFiles(n)) : [] });
  loadSidebar(); search();
  for (const job of answer.jobs) await follow(Promise.resolve({ job }), "the new PDFs");
}
