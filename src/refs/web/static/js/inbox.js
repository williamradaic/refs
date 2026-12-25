// Triage: papers outside the library folder that it lacks.

import { follow } from "./adding.js";
import { $, esc, get, post, say } from "./api.js";
import { authorsShort, listToken, search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { aiCost } from "./activity.js";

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
  $("count").textContent = `${waiting.length} in the inbox`;
  const nav = $("side").querySelector('.nav[data-view="inbox"] .n');
  if (nav) nav.textContent = waiting.length;
  const had = data.items.length - waiting.length;
  let html = `<div class="bar">
    <button class="act" data-pick="all">select all</button>
    <button class="act" data-pick="none">select none</button>
    <span class="where"><span id="npicked">${state.picked.size}</span> ticked</span>
    ${had ? `<button class="act" data-inbox-had="1">${state.inboxHad ? "hide" : "show"} the ${had} already in the library</button>` : ""}
    ${data.unseen ? `<span class="where">looking at ${data.unseen} more PDFs …</span>` : ""}
  </div>`;
  if (!shown.length) {
    html += `<div class="empty">nothing waiting. ${data.inboxes.length ? "" :
      "Inbox folders (course folders, a course site's sync folder) are set under settings."}</div>`;
  }
  let folder = null;
  for (const item of shown) {
    if (item.folder !== folder) {
      folder = item.folder;
      html += `<div class="topic folder"><span>${esc(folder)}</span>
        <button class="act" data-pick-folder="${esc(folder)}">tick all</button></div>`;
    }
    const can = takeable.has(item.path);
    const who = item.title ? `${authorsShort(item.authors)}${item.year ? ` (${item.year})` : ""} ${item.title}` : item.name;
    const into = item.suggested ? `→ #${item.suggested}` : "→ library";
    const how = item.in_library ? "already in the library" : `${item.mode === "copy" ? "copy" : "move"} · ${item.why}`;
    html += `<label class="prop dl${can ? "" : " off"}"><input type="checkbox" data-path="${esc(item.path)}"${
      state.picked.has(item.path) ? " checked" : ""}${can ? "" : " disabled"}>
      <span class="name" title="${esc(item.name)}">${esc(who)}</span>
      <span class="about">${esc(into)}</span>
      <span class="who ${item.kind}" title="${esc(how)}">${esc(how)}</span></label>`;
  }
  $("list").innerHTML = html;
  drawInboxDetail();
}

function drawInboxDetail() {
  $("detail").innerHTML = `<div class="label">Inbox</div>
    <p>Papers the library lacks, in ${state.inbox.inboxes.length ? `your inbox folders (${esc(state.inbox.inboxes.join(", "))})` : "no inbox folders yet"}
    and in folders shared with coauthors. Each goes into the collection shown after the arrow.</p>
    <div class="acts" style="margin-top:8px">
      <button class="act" data-inbox="take">take into the library (<span class="dln">${state.picked.size}</span>)</button>
    </div>
    <div class="adder" style="margin-top:6px"><input name="inboxinto" value="${esc(state.inboxInto ?? "")}"
      placeholder="and also put them in: #bets (optional)" spellcheck="false" autocomplete="off"></div>
    <p class="where" style="margin-top:8px">A PDF is <b>moved</b> into the library, except from a folder shared with
    coauthors or managed by another tool (a course site's sync folder): those are <b>copied</b>, so the original
    stays. Named like the library's other files when its record is checked. <kbd>u</kbd> undoes.
    A PDF refs never read is read first (${aiCost()}), then filed.</p>`;
  $("detail").querySelector("input[name=inboxinto]").addEventListener("input", (event) => {
    state.inboxInto = event.target.value;
  });
}

export async function takeInbox() {
  const byPath = Object.fromEntries((state.inbox?.items ?? []).map((i) => [i.path, i]));
  const choices = [...state.picked].filter((p) => byPath[p])
    .map((path) => ({ path, collections: byPath[path].suggested ? [byPath[path].suggested] : [] }));
  if (!choices.length) { say("tick the papers to take in first"); return; }
  const extra = (state.inboxInto ?? "").split(/[\s,]+/).map((w) => w.replace(/^#/, "")).filter(Boolean);
  say(`taking ${choices.length} into the library …`, 0);
  const answer = await post("/api/inbox/take", { choices, extra });
  if (answer.detail) { say(answer.detail, 9000); return; }
  state.picked.clear();
  state.lastFiled = answer.taken.length;           // u undoes them (the journal)
  const parts = [];
  if (answer.taken.length) parts.push(`took ${answer.taken.length} into the library`);
  if (answer.refused.length) parts.push(`${answer.refused.length} not taken (${answer.refused[0].why})`);
  say(parts.join("; ") + (answer.jobs.length ? "; reading the new ones …" : "") + ". u: undo", 12000);
  loadSidebar(); search();
  for (const job of answer.jobs) await follow(Promise.resolve({ job }), "the new PDFs");
}
