// Detail pane enhancements: 4-state reading strip + reading log, queue intent + up-next,
// personal & model tags, PDF highlights panel, backlinks from other notes, merge & remove.

import { $, esc, get, post, say } from "./api.js";

export const READ_ORDER = ["unread", "reading", "skimmed", "read"];
const READ_GLYPHS = { unread: "○", reading: "◐", skimmed: "◔", read: "●" };

export function readingStripHtml(item, work) {
  if (!work) return "";
  const cur = item.read_status ?? "unread";
  const pills = READ_ORDER.map((st) =>
    `<button class="pill${cur === st ? " on" : ""}" data-setread="${st}" title="set status: ${st}">${READ_GLYPHS[st]} ${st}</button>`
  ).join("");
  const auto = work.read_auto;
  const detected = item.read_source === "detected" && auto
    ? ` <span class="badge">· markup on ${auto.pages}/${auto.of}p</span>` : "";

  const reads = [...(work.user?.reads ?? [])].reverse();
  const history = reads.length
    ? `<div class="readlog">${reads.slice(0, 6).map((r) => {
        const ctx = r.context ? ` <span class="tag" data-coll-show="${esc(r.context)}">#${esc(r.context)}</span>` : "";
        const note = r.note ? ` — ${esc(r.note)}` : "";
        return `<div><span class="badge">${esc(r.at)}</span> ${esc(r.status)}${ctx}${note}</div>`;
      }).join("")}</div>` : "";

  const queued = Boolean(item.queued);
  const isNext = item.queue_priority === "next";
  const qNote = item.queue_note ?? "";
  const qFor = item.queue_for ? `<span class="badge">#${esc(item.queue_for)}</span>` : "";
  const queueBox = queued
    ? `<div class="qbar">
        <button class="act" data-act="queue" title="take off queue (q)">▸ queued</button>
        <button class="act${isNext ? " qpin-on" : ""}" data-qpin="1" title="pin to 'up next' at the top of the queue">${isNext ? "★ up next" : "☆ up next"}</button>
        ${qFor}
        <input id="qnote" class="qnote" value="${esc(qNote)}" placeholder="why did I queue this? (Enter to save)" autocomplete="off">
      </div>`
    : `<div class="qbar">
        <button class="act" data-act="queue" title="put on reading queue (q; Q to add a reason)">+ queue</button>
        <button class="act" data-reread-open="1">+ log read</button>
      </div>`;

  return `<div class="rdstrip">
    <div class="rdpills">${pills}${detected}${queued ? ` <button class="act" data-reread-open="1" style="margin-left:auto">+ log read</button>` : ""}</div>
    ${queueBox}
    <div id="reread-form"></div>
    ${history}
  </div>`;
}

export function tagsSectionHtml(work, item) {
  const userTags = work?.user?.tags ?? item.user_tags ?? [];
  const autoTags = work ? (work.tags ?? []) : (item.tags ?? []);
  const hiddenCount = work?.user?.hidden_tags?.length ?? 0;

  let html = `<div class="label">Tags</div><div class="chips" style="margin-bottom:4px">`;
  for (const t of userTags) {
    html += `<span class="chip utag"><span class="tag" data-tag="${esc(t)}">${esc(t)}</span>` +
      `<button class="act" data-utag-del="${esc(t)}" title="remove personal tag">×</button></span>`;
  }
  for (const t of autoTags) {
    html += `<span class="chip atag"><span class="tag" data-tag="${esc(t)}">${esc(t)}</span>` +
      (work ? `<button class="act" data-atag-hide="${esc(t)}" title="hide auto tag">×</button>` : "") +
      `</span>`;
  }
  if (!userTags.length && !autoTags.length) html += `<span class="where">none</span>`;
  html += `</div>`;
  if (work) {
    html += `<div class="adder" style="margin-top:2px">
      <input id="utag-in" placeholder="+ personal tag (Enter)" autocomplete="off" spellcheck="false" style="flex:0 1 24ch">
      ${hiddenCount ? `<button class="act" data-atag-restore="1">restore ${hiddenCount} hidden</button>` : ""}
    </div>`;
  }
  return html;
}

export function backlinksHtml(backlinks) {
  if (!backlinks?.length) return "";
  return `<div class="backlinks"><span class="badge">referenced in:</span> ` +
    backlinks.map((b) => (b.uri ? `<a class="tag" href="${esc(b.uri)}" title="${esc(b.file)}">[[${esc(b.title)}]]</a>`
      : `<button class="act" data-note-open="${esc(b.open)}" title="open ${esc(b.file)}">${esc(b.title)}</button>`)).join(" · ") +
    `</div>`;
}

// A paper's appendices, under its files, with the box that adds one. The rows
// are files (.loc), so they have the files' right-click menu.
export function appendicesHtml(extras) {
  const rows = extras.map((x) => {
    const bits = [x.pages && `${x.pages} page${x.pages === 1 ? "" : "s"}`,
      x.marks && `your marks on ${x.marked_pages} page${x.marked_pages === 1 ? "" : "s"}`].filter(Boolean).join(" · ");
    return `<div class="loc" data-path="${esc(x.path)}">
      <div>${esc(x.label)}${bits ? ` <span class="badge">· ${esc(bits)}</span>` : ""}</div>
      <div class="path" title="${esc(x.path)}">${esc(x.path.split("/").pop())}</div>
      <div class="acts">
        <a class="act" href="/file?path=${encodeURIComponent(x.path)}" target="_blank">open</a>
        <button class="act" data-open="${esc(x.path)}">preview.app</button>
        <button class="act" data-reveal="${esc(x.path)}">finder</button>
        <button class="act" data-appendix-off="${esc(x.path)}" title="file it as any other PDF">not an appendix</button>
      </div><div class="picker" data-for="${esc(x.path)}"></div></div>`;
  }).join("");
  return `<div id="appendices"><div class="label">Appendices
      <button class="act" data-appendix-add="1" style="margin-left:auto;text-transform:none;letter-spacing:0">+ add</button></div>
    ${rows || `<p class="where">none</p>`}
    <div id="appendix-form" hidden>
      <div class="adder"><input id="appendix-link" placeholder="link to its PDF (Enter)" autocomplete="off" spellcheck="false" style="flex:1 1 24ch">
        <button class="act" data-appendix-choose="1">choose a file…</button></div>
      <p class="where">or drop the PDF here</p>
      <input id="appendix-file" type="file" accept="application/pdf,.pdf" multiple hidden>
    </div></div>`;
}

export function highlightsHtml(work, items, noteAvailable) {
  if (!items?.length) return "";
  let section;
  const rows = items.map((h) => {
    const heading = h.appendix !== section ? `<div class="where">${esc(h.appendix)}</div>` : "";
    section = h.appendix;
    const dot = h.color ? `<span class="hldot" style="background:${esc(h.color)}"></span>` : "";
    const quote = h.quote ? `<span class="hlq">“${esc(h.quote)}”</span>` : "";
    const comment = h.comment ? `<div class="hlc">${esc(h.comment)}</div>` : "";
    return `${heading}<div class="hlrow"><span class="hlp">p.${h.page}</span>${dot}<div class="hlbody">${quote}${comment}</div></div>`;
  }).join("");
  return `<div class="label">Highlights <span class="badge">(${items.length})</span>
      ${noteAvailable ? `<button class="act" data-hl-pull="1" style="margin-left:auto;text-transform:none;letter-spacing:0">pull into note</button>` : ""}
    </div>
    <details class="hlbox"${items.length <= 5 ? " open" : ""}>
      <summary class="where">show ${items.length} ${items.length === 1 ? "highlight" : "highlights"} &amp; comments</summary>
      <div class="hllist">${rows}</div>
    </details>`;
}

export function showRereadForm(defaultContext = "") {
  const box = $("reread-form");
  if (!box) return;
  if (box.innerHTML) { box.innerHTML = ""; return; }
  const today = new Date().toISOString().slice(0, 10);
  box.innerHTML = `<form class="edit" id="rereadform">
    <label><span>date</span><input name="at" type="date" value="${today}"></label>
    <label><span>depth</span><select name="status">
      <option value="read" selected>read</option>
      <option value="skimmed">skimmed</option>
      <option value="reading">reading</option>
    </select></label>
    <label><span>for</span><input name="context" value="${esc(defaultContext)}" placeholder="project or course (optional)" spellcheck="false"></label>
    <label><span>note</span><input name="note" placeholder="1-line takeaway (optional)"></label>
    <div class="acts"><button class="act" type="submit">log</button>
      <button class="act" type="button" data-reread-cancel="1">cancel</button></div>
  </form>`;
  box.querySelector('input[name="note"]')?.focus();
}

// Search for a paper as you type; `draw` turns each hit into a line.
function paperPicker(input, hits, skipId, draw) {
  let timer = null;
  input.focus();
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = input.value.trim();
      if (!q) { hits.innerHTML = ""; return; }
      const data = await get(`/api/search?q=${encodeURIComponent(q)}&view=all&scope=library&ask=off`);
      const found = (data.items ?? []).filter((i) => i.work_id && i.work_id !== skipId).slice(0, 8);
      hits.innerHTML = found.length ? found.map(draw).join("") : `<div class="where">no matching works</div>`;
    }, 150);
  });
}

// "this is an appendix of…": find the paper it belongs to. For a paper of its
// own (`workId`) or for a PDF that is not one (`path`).
export function openAppendixPicker({ workId = null, path = null }) {
  const box = $("appendixpicker");
  if (!box) return;
  if (box.innerHTML) { box.innerHTML = ""; return; }
  box.innerHTML = `<div class="picker" style="margin-top:6px">
    <div class="where">Which paper is this the appendix of?${workId ? " It stops being a paper of its own; its collections and tags move there." : ""}</div>
    <input class="pick" id="appendix-q" placeholder="search for the paper…" autocomplete="off" spellcheck="false"${path ? ` data-path="${esc(path)}"` : ""}>
    <div id="appendix-hits"></div>
  </div>`;
  paperPicker($("appendix-q"), $("appendix-hits"), workId, (h) =>
    `<div class="opt" data-appendix-pick="${esc(h.work_id)}">${hitLine(h)}</div>`);
}

const hitLine = (h) => `<span>${esc(h.title || h.citekey)}</span>
  <span class="badge">${esc((h.authors?.[0] ?? "") + " " + (h.year ?? ""))} · @${esc(h.citekey)}</span>`;

export function openMergePicker(workId) {
  const box = $("mergepicker");
  if (!box) return;
  if (box.innerHTML) { box.innerHTML = ""; return; }
  box.innerHTML = `<div class="picker" style="margin-top:6px">
    <div class="where">Merge another duplicate work INTO this one (files, collections, notes combine; this citekey stays):</div>
    <input class="pick" id="merge-q" placeholder="search the duplicate paper to absorb…" autocomplete="off" spellcheck="false">
    <div id="merge-hits"></div>
  </div>`;
  paperPicker($("merge-q"), $("merge-hits"), workId, (h) =>
    `<div class="opt" data-merge-drop="${esc(h.work_id)}">${hitLine(h)}</div>`);
}

export async function saveQueueNote(workId, note) {
  const res = await post(`/api/work/${workId}/queue`, { on: null, note });
  if (res.detail) { say(res.detail, 8000); return null; }
  say(note.trim() ? "saved queue note" : "cleared queue note");
  return res;
}
