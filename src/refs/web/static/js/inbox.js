// Triage: papers outside the library folder that it lacks.

import { follow } from "./adding.js";
import { $, esc, get, post, say, sayBad } from "./api.js";
import { screen } from "./empty.js";
import { pickRow, pickTopic, takeButton, tickAll } from "./downloads.js";
import { authorsShort, barHtml, listToken, search } from "./list.js";
import { projectChip } from "./projects.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { aiCost } from "./activity.js";
import { APP } from "./brand.js";

// --- the inbox (inbox.py) ----------------------------------------------------------------
// Papers outside the library folder that it lacks: in inbox folders (course
// folders, a course site's sync folder; listed, not indexed) and in shared
// folders (a coauthor's addition). Each row says the collection it would go
// in; ticked rows are taken into the library (moved, or copied from shared and
// managed folders), named like the library's other files.

export async function showInbox(token) {
  const data = await get("/api/inbox");
  if (token !== listToken) return;
  state.items = [];
  state.inbox = data;
  const waiting = data.items.filter((i) => !i.in_library);
  const shown = state.inboxHad ? data.items : waiting;
  const takeable = new Set(waiting.map((i) => i.path));
  for (const path of [...state.picked]) if (!takeable.has(path)) state.picked.delete(path);
  $("count").textContent = data.unseen ? `Looking at ${data.unseen} more PDFs…` : `${waiting.length} in the inbox`;
  const nav = $("side").querySelector('.nav[data-view="inbox"] .n');
  if (nav) nav.textContent = waiting.length;
  const had = data.items.length - waiting.length;
  let html = `<div class="listtop">${barHtml("<h1>Inbox</h1>", `${waiting.length} to file`,
    (had ? `<button class="btn" data-inbox-had="1">${state.inboxHad ? "Hide" : "Show"} ${had} already in the library</button>` : "")
    + tickAll(waiting.length) + takeButton(`data-inbox="take"`))}</div>`;
  if (!shown.length) {
    html += screen(data.inboxes.length ? { title: "The inbox is empty", text: "Papers in your inbox folders that the library lacks show up here." }
      : { title: "No inbox folders yet", text: `${APP} can look for papers in course folders, or where a course site syncs to.`,
        buttons: `<button class="btn" data-open-settings="folders">Choose folders…</button>` });
  }
  let folder = null;
  for (const item of shown) {
    if (item.folder !== folder) {
      folder = item.folder;
      html += pickTopic(folder, shown.filter((i) => i.folder === folder).length,
        `<button class="link" data-pick-folder="${esc(folder)}">Tick all</button>`, "folder");
    }
    const about = item.title ? `${authorsShort(item.authors)}${item.year ? ` (${item.year})` : ""} ${item.title}` : item.name;
    html += pickRow({ key: item.path, can: takeable.has(item.path), kind: item.kind, name: about, title: item.name,
      why: item.in_library ? "already in the library" : item.why,
      end: `<span class="to">${item.in_library ? "" : item.suggested ? projectChip(item.suggested) : "library"}</span>` });
  }
  $("list").innerHTML = html;
  drawInboxDetail();
}

function drawInboxDetail() {
  const { inboxes } = state.inbox;
  $("detail").innerHTML = `<div class="takein"><h1>Take in from the inbox</h1>
    <p>Papers the library lacks, in ${inboxes.length ? "your inbox folders" : "no inbox folders yet"} and in folders shared with
      coauthors. Each goes into the project or course on its row.</p>
    ${inboxes.length ? `<section><h2 class="heading">Inbox folders</h2>${inboxes.map((f) => `<p class="mono">${esc(f)}</p>`).join("")}</section>` : ""}
    <section><h2 class="heading">Also put them in</h2>
      <input class="field" name="inboxinto" aria-label="More projects or courses to put them in" value="${esc(state.inboxInto ?? "")}"
        placeholder="Projects or courses: #bets" spellcheck="false" autocomplete="off"></section>
    <p class="dim">A PDF is moved into the library and named like the others. From a folder shared with coauthors, or kept by
      another tool, it is copied, so the original stays. One that ${APP} never read is read first (${aiCost()}).
      <kbd>u</kbd> undoes.</p></div>`;
  $("detail").querySelector("input[name=inboxinto]").addEventListener("input", (event) => {
    state.inboxInto = event.target.value;
  });
}

export async function takeInbox() {
  const byPath = Object.fromEntries((state.inbox?.items ?? []).map((i) => [i.path, i]));
  const choices = [...state.picked].filter((p) => byPath[p])
    .map((path) => ({ path, collections: byPath[path].suggested ? [byPath[path].suggested] : [] }));
  if (!choices.length) { say("Tick the papers to take in first."); return; }
  const extra = (state.inboxInto ?? "").split(/[\s,]+/).map((w) => w.replace(/^#/, "")).filter(Boolean);
  say(`Taking ${choices.length} into the library …`, 0);
  const answer = await post("/api/inbox/take", { choices, extra });
  if (answer.detail) { sayBad(answer.detail); return; }
  state.picked.clear();
  state.lastFiled = answer.taken.length;           // u undoes them (the journal)
  const parts = [];
  if (answer.taken.length) parts.push(`Took ${answer.taken.length} into the library`);
  if (answer.refused.length) parts.push(`${answer.refused.length} not taken (${answer.refused[0].why})`);
  say(parts.join("; ") + (answer.jobs.length ? "; reading the new ones" : "") + ". Press u to undo.", 12000);
  loadSidebar(); search();
  for (const job of answer.jobs) await follow(Promise.resolve({ job }), "the new PDFs");
}
