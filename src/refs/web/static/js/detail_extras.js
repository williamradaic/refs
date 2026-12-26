// Parts of the details panel: reading status, queue, reading log, tags, highlights,
// appendices, and the windows that log a reading or find another paper.

import { esc, fileHref, get, post, say, sayBad } from "./api.js";
import { openDialog } from "./dialog.js";
import { ICONS, MARKS } from "./icons.js";
import { state } from "./state.js";
import { undoableChange } from "./undo.js";

// From nothing to all of it, so the marks fill up along the way.
export const READ_ORDER = ["unread", "skimmed", "reading", "read"];

// The line above the title: the paper's mark in the list, in words, and what is known about it.
// The button opens a menu (POPUPS.reading in menus.js).
export function readingHtml(item, work) {
  const status = item.read_status ?? "unread", shown = item.queued ? "queued" : status;
  const name = shown[0].toUpperCase() + shown.slice(1);
  return `<div class="readline"><button class="readbtn" data-popup="reading" aria-haspopup="menu" aria-expanded="false" aria-label="Reading status: ${name}"
    title="Change the reading status (r)">${MARKS[shown]}${name}${ICONS.down}</button><span class="dim">${esc(readingFact(item, work, status))}</span></div>`;
}
function readingFact(item, work, status) {
  if (item.queued) return status === "unread" ? "" : status;
  const marks = work.read_auto;
  if (marks?.status === status) return `your marks on ${marks.pages} page${marks.pages === 1 ? "" : "s"}`;
  return ["skimmed", "read"].includes(status) && item.read_at ? `on ${shortLog(item.read_at.slice(0, 10))}` : "";
}

// On the queue: why, and whether it comes first.
export function queueHtml(item) {
  if (!item.queued) return "";
  return `<section><h3 class="heading">Queued${item.queue_for ? ` for ${esc(item.queue_for)}` : ""}</h3>
    <input id="qnote" class="field text" value="${esc(item.queue_note ?? "")}" aria-label="Why it is on the queue" placeholder="Why did I queue this?" autocomplete="off">
    <p class="links"><label class="check"><input type="checkbox" data-qpin="1"${item.queue_priority === "next" ? " checked" : ""}> Up next</label>
      <button class="link" data-act="queue">Take off the queue</button></p></section>`;
}

export function readingLogHtml(work) {
  const lines = [...(work.user?.reads ?? [])].reverse().slice(0, 6).map((r) => [r.at,
    [r.status, r.context && `for ${r.context}`].filter(Boolean).join(" ") + (r.note ? `. ${r.note}` : "")]);
  if (work.read_auto) lines.unshift(["Marks", `on ${work.read_auto.pages} of ${work.read_auto.of} pages`]);
  return `<section><h3 class="heading">Reading log<button class="icon-btn plus" data-reread-open="1" aria-label="Log a reading" title="Log a reading">${ICONS.plus}</button></h3>${
    lines.length ? `<dl class="facts">${lines.map(([when, what]) => `<dt class="mono">${esc(shortLog(when))}</dt><dd>${esc(what)}</dd>`).join("")}</dl>`
      : `<p class="dim">No readings yet.</p>`}</section>`;
}
const shortLog = (at) => (String(at).startsWith(String(new Date().getFullYear())) ? at.slice(5) : String(at));

// Your tags and refs' own; × (on hover) takes one off, + adds one of yours.
export function tagsHtml(work, item) {
  const yours = work?.user?.tags ?? item.user_tags ?? [];
  const auto = (work ? work.tags ?? [] : item.tags ?? []).filter((t) => !yours.includes(t));
  const chip = (t, off, title) => `<span class="chip"><button class="tagchip" data-tag="${esc(t)}">${esc(t.replace(/\s+/g, "-"))}</button>${
    work ? `<button class="x" ${off}="${esc(t)}" aria-label="${title} ${esc(t)}" title="${title}">×</button>` : ""}</span>`;
  const hidden = work?.user?.hidden_tags?.length ?? 0;
  return `<div class="chips">${yours.map((t) => chip(t, "data-utag-del", "Remove your tag")).join("")}${
    auto.map((t) => chip(t, "data-atag-hide", "Hide this tag")).join("")}${
    work ? `<button class="tagchip add" data-tag-add="1" aria-label="Add a tag" title="Add a tag">${ICONS.plus}</button>
      <input id="utag-in" class="field" placeholder="your tag" aria-label="A tag of yours" autocomplete="off" spellcheck="false" hidden>` : ""}${
    hidden ? `<button class="link" data-atag-restore="1">${hidden} hidden</button>` : ""}</div>`;
}

// A sentence as the server sends it: plain, matched, plain, ...
export const partsHtml = (parts) => parts.map((part, n) => (n % 2 ? `<mark>${esc(part)}</mark>` : esc(part))).join("");

// Where the searched words are inside the PDF: a click opens it at that page.
export function passagesHtml(found) {
  if (!found?.passages?.length) return "";
  const more = found.pages - found.passages.length;
  return `<section><h3 class="heading">Inside the PDF</h3><div class="passages">${found.passages.map((p) =>
    `<a class="passage" href="${fileHref(p.path, p.page)}" target="_blank" title="Open the PDF at this page"><span class="mono dim">p.${p.page}</span><span>${
      p.appendix ? `<span class="dim">${esc(p.appendix)}: </span>` : ""}${partsHtml(p.parts)}</span></a>`).join("")}</div>${
    more > 0 ? `<p class="dim">And on ${more.toLocaleString()} more ${more === 1 ? "page" : "pages"}.</p>` : ""}</section>`;
}

// Other notes that link to this paper's.
export function backlinksHtml(backlinks) {
  if (!backlinks?.length) return "";
  return `<section><h3 class="heading">Referenced in</h3><p class="mono">${
    backlinks.map((b) => (b.uri ? `<a class="link" href="${esc(b.uri)}" title="${esc(b.file)}">[[${esc(b.title)}]]</a>`
      : `<button class="link" data-note-open="${esc(b.open)}" title="Open ${esc(b.file)}">${esc(b.title)}</button>`)).join(" · ")}</p></section>`;
}

// A paper's appendices, with the box that adds one. The rows are files (.loc), so they have
// the files' right-click menu.
export function appendicesHtml(extras) {
  const rows = extras.map((x) => {
    const bits = [x.pages && `${x.pages} page${x.pages === 1 ? "" : "s"}`,
      x.marks && `your marks on ${x.marked_pages} page${x.marked_pages === 1 ? "" : "s"}`].filter(Boolean).join(" · ");
    return `<div class="loc filecard" data-path="${esc(x.path)}"><p>${esc(x.label)}${bits ? ` <span class="dim">· ${esc(bits)}</span>` : ""}</p>
      <p class="mono dim" title="${esc(x.path)}">${esc(x.path.split("/").pop())}</p>
      <p class="links"><a class="link" href="/file?path=${encodeURIComponent(x.path)}" target="_blank">Open</a><button class="link" data-open="${
        esc(x.path)}">Preview</button><button class="link" data-reveal="${esc(x.path)}">Finder</button><button class="link" data-appendix-off="${
        esc(x.path)}" title="File it as any other PDF">Not an appendix</button></p>
      <div class="picker" data-for="${esc(x.path)}"></div></div>`;
  }).join("");
  return `<section id="appendices"${extras.length ? "" : ` class="none"`}>${extras.length ? `<h3 class="heading">Appendices<button class="icon-btn plus"
      data-appendix-add="1" aria-label="Add an appendix" title="Add an appendix">${ICONS.plus}</button></h3>${rows}` : ""}
    <div id="appendix-form" hidden>
      <p>Add an appendix: paste a link to its PDF, choose a file, or drop one here.</p>
      <div class="inline"><input id="appendix-link" class="field" placeholder="https://…" aria-label="Link to the appendix's PDF" autocomplete="off" spellcheck="false">
        <button class="btn" data-appendix-choose="1">Choose…</button></div>
      <input id="appendix-file" type="file" accept="application/pdf,.pdf" multiple hidden>
    </div></section>`;
}

export function highlightsHtml(items, noteAvailable) {
  if (!items?.length) return "";
  let part;
  const rows = items.map((h) => {
    const heading = h.appendix !== part ? `<h3 class="heading">${esc(h.appendix)}</h3>` : "";
    part = h.appendix;
    // A mark is a quote, a comment, or a quote with a comment under it.
    return `${heading}<div class="hl"><span class="mono dim">p.${h.page}</span><i style="background:${esc(h.color || "var(--edge)")}"></i><div>${
      h.quote ? `<p>“${esc(h.quote)}”</p>` : ""}${h.comment ? `<p${h.quote ? ` class="dim"` : ""}>${esc(h.comment)}</p>` : ""}</div></div>`;
  }).join("");
  return `<div class="hlhead"><span class="dim">${items.length}, from the PDF</span>${
    noteAvailable ? `<button class="btn" data-hl-pull="1">Pull into note</button>` : ""}</div><div class="hls">${rows}</div>`;
}

// A window that logs a reading: when, how closely, for what.
export function openReadingLog(work, item) {
  const today = new Date().toLocaleDateString("en-CA");
  const el = openDialog({ title: "Log a reading", width: 420, body: `<form class="form" id="rereadform">
      <label for="rr-at">Date</label><input class="field" id="rr-at" name="at" type="date" value="${today}">
      <label for="rr-status">How</label><select class="field" id="rr-status" name="status"><option value="read">Read</option>
        <option value="skimmed">Skimmed</option><option value="reading">Reading</option></select>
      <label for="rr-context">For</label><input class="field" id="rr-context" name="context" value="${esc(state.collection ?? "")}" placeholder="project" spellcheck="false">
      <label for="rr-note">Takeaway</label><input class="field text" id="rr-note" name="note" placeholder="one line" autofocus></form>`,
    foot: `<span class="space"></span><button class="btn" data-close="">Cancel</button><button class="btn main" form="rereadform">Log it</button>` });
  el.querySelector("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const f = Object.fromEntries([...new FormData(event.target)].map(([k, v]) => [k, String(v).trim() || null]));
    const done = await post(`/api/work/${work.id}/reads`, f);
    if (done.detail) { sayBad(done.detail); return; }
    Object.assign(item, done);
    el.close("done");
    say("Logged the reading.", 4000, { actions: undoableChange("logging a reading", done.undo) });
    el.dispatchEvent(new CustomEvent("logged"));
  });
  return el;
}

// A window that finds another paper of the library: `pick(work_id, hit)` gets the chosen one.
function findPaper({ title, about, skipId, pick }) {
  let found = [], at = 0, timer = null, searchSeq = 0, abort = null;
  const el = openDialog({ title, width: 520, body: `<p class="dim">${about}</p>
      <input class="field" placeholder="Search for the paper" aria-label="Search for the paper" autocomplete="off" spellcheck="false" autofocus>
      <div class="hits" role="listbox"></div>`,
    foot: `<span class="space"></span><button class="btn" data-close="">Cancel</button>`,
    onClose: () => { clearTimeout(timer); abort?.abort(); } });
  const input = el.querySelector("input"), hits = el.querySelector(".hits");
  const draw = () => {
    hits.innerHTML = found.map((h, n) => `<button class="hit" role="option" aria-selected="${n === at}" data-n="${n}"><span>${esc(h.title || h.citekey)}</span>
      <span class="dim">${esc([h.authors?.[0], h.year].filter(Boolean).join(" "))}</span></button>`).join("")
      || (input.value.trim() ? `<p class="dim">No paper found.</p>` : "");
  };
  const choose = (n) => { if (found[n]) { el.close("picked"); pick(found[n].work_id, found[n]); } };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const seq = ++searchSeq;
    timer = setTimeout(async () => {
      abort?.abort();
      const q = input.value.trim();
      if (!q) { found = []; at = 0; draw(); return; }
      const controller = new AbortController();
      abort = controller;
      let data;
      try { data = await get(`/api/search?q=${encodeURIComponent(q)}&view=all&ask=off`, controller.signal); }
      catch { return; }
      if (seq !== searchSeq || !el.open) return;
      found = (data.items ?? []).filter((i) => i.work_id && i.work_id !== skipId).slice(0, 8);
      at = 0;
      draw();
    }, 150);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      at = Math.max(0, Math.min(found.length - 1, at + (event.key === "ArrowDown" ? 1 : -1)));
      draw();
    } else if (event.key === "Enter") { event.preventDefault(); choose(at); }
  });
  hits.addEventListener("click", (event) => choose(Number(event.target.closest("[data-n]")?.dataset.n ?? -1)));
  return el;
}

// "Appendix of…": find the paper it belongs to. For a paper of its own (`workId`) or for a PDF
// that is not one (`path`).
export function openAppendixPicker({ workId = null, path = null }, attach) {
  findPaper({ title: "Which paper is this the appendix of?", skipId: workId,
    about: workId ? "It stops being a paper of its own. Its projects and tags move there." : "The PDF is filed with that paper.",
    pick: (id) => attach(id, path ? { path } : { other_id: workId }) });
}

export function openMergePicker(work, merge) {
  findPaper({ title: "Merge a duplicate into this paper", skipId: work.id,
    about: `Its files, projects, tags and reading log move to ${esc(work.citekey)}, and its citekey keeps working.`, pick: merge });
}

export async function saveQueueNote(workId, note, what = null) {
  const res = await post(`/api/work/${workId}/queue`, { on: null, note });
  if (res.detail) { sayBad(res.detail); return null; }
  say(note.trim() ? "Saved why it is queued." : "Cleared why it is queued.", 4000, {
    actions: undoableChange(what ?? "changing why it is on the queue", res.undo),
  });
  return res;
}
