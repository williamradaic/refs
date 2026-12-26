// The details panel: one paper, in four tabs.

import { $, clock, esc, fileHref, get, proxyUrl, shortDay } from "./api.js";
import { APP } from "./brand.js";
import { appendBibTarget, citeTitle, preferredCitekey } from "./cite.js";
import { collectionsHtml } from "./collections.js";
import { searchWords } from "./columns.js";
import { appendicesHtml, highlightsHtml, passagesHtml, queueHtml, readingHtml, readingLogHtml, tagsHtml } from "./detail_extras.js";
import { noteConflict, noteHtml, noteSaved } from "./notes.js";
import { noticeText, state } from "./state.js";
import { drawTriagePanel, triageChoicesHtml, triageHeadHtml } from "./triage.js";

// --- detail ------------------------------------------------------------------------

state.detailToken = 0;
let detailAbort = null;
export let detailDone = Promise.resolve();   // the detail pane's latest draw (menu actions wait for it)
export function renderDetail() { return (detailDone = drawDetail()); }

// The detail pane's open tab (1 overview, 2 note, 3 highlights, 4 record),
// kept from paper to paper and across reloads.

export let detailTab = (() => {
  try { return Number(localStorage.getItem("refs-detail-tab")) || 1; }
  catch { return 1; }
})();
export function showTab(n) {
  const panes = $("detail").querySelectorAll(".dpanel");
  if (![...panes].some((p) => Number(p.dataset.panel) === n)) return false;
  detailTab = n;
  try { localStorage.setItem("refs-detail-tab", String(n)); } catch {}
  for (const p of panes) p.classList.toggle("on", Number(p.dataset.panel) === n);
  for (const b of $("detail").querySelectorAll(".dtabs [data-tab]")) {
    const at = Number(b.dataset.tab) === n;
    b.setAttribute("aria-selected", String(at));
  }
  return true;
}
// n: the note tab, with the cursor in the note.
export function focusNote() {
  showTab(2);
  $("note")?.focus();
}
$("detail").addEventListener("click", (event) => {
  const el = event.target.closest("[data-tab]");
  if (el) { event.preventDefault(); showTab(Number(el.dataset.tab)); }
});

async function drawDetail() {
  detailAbort?.abort();
  detailAbort = null;
  const item = state.items[state.selected];
  if (!item) { $("detail").innerHTML = `<p class="dim none">Select a paper to see its details.</p>`; return; }
  if (item.tkind === "rename" || item.tkind === "copies") { ++state.detailToken; drawTriagePanel(item); return; }
  const token = ++state.detailToken;        // ignore a slow answer for a row we already left

  // Full metadata (first names, volume, pages, BibTeX, highlights, backlinks) exists only for works.
  let work = null, bibtex = "", citations = null, noteData = null, copies = [], hlItems = [], backlinks = [], extras = [], parent = null, paperNotices = [], noticesSeen = true;
  const controller = new AbortController();
  detailAbort = controller;
  const inside = searchWords() && item.locations?.length
    ? get(`/api/passages?id=${encodeURIComponent(item.id)}&q=${encodeURIComponent(state.query)}`, controller.signal).catch(() => null) : null;
  if (item.work_id) {
    let data;
    try {
      data = await get(`/api/work/${item.work_id}`, controller.signal);
    } catch (error) {
      if (error?.name === "AbortError") return;
      throw error;
    }
    if (token !== state.detailToken) return;
    work = data.work; bibtex = data.bibtex; citations = data.citations; noteData = data.note;
    copies = data.copies ?? []; hlItems = data.highlights ?? []; backlinks = data.backlinks ?? [];
    extras = data.appendices ?? []; parent = data.appendix_of;
    paperNotices = data.notices ?? []; noticesSeen = data.notices_seen ?? true;
  }
  const passages = await inside;
  if (token !== state.detailToken) return;
  const copyAt = Object.fromEntries(copies.map((c) => [c.path, c]));
  const meta = work?.meta ?? {};
  const authors = meta.authors?.length
    ? meta.authors.map((a) => [a.given, a.family].filter(Boolean).join(" ")).join(", ")
    : (item.authors ?? []).join(", ");
  const issue = [meta.volume, meta.issue && `(${meta.issue})`].filter(Boolean).join("");
  const where = [item.venue, item.year, issue].filter(Boolean).join(", ");
  const status = item.status ?? "not identified";
  let whyNot = null;                        // why nothing could tell what this PDF is
  if (!item.status && item.locations[0]) {
    whyNot = (await get(`/api/unidentified?path=${encodeURIComponent(item.locations[0].path)}`, controller.signal).catch(() => null))?.why;
    if (token !== state.detailToken) return;
  }

  // The panel is a fixed top (your reading, what the paper is, open and copy) and four tabs
  // below it: 1 overview, 2 note, 3 highlights, 4 record. All four are drawn at once and only
  // the chosen one is shown, so switching is instant and every box keeps its place.
  const firstPath = item.locations[0]?.path;
  const title = item.title ?? firstPath?.split("/").pop() ?? "Untitled";
  let head = item.tkind === "review" ? "" : noticeHtml(paperNotices[0], noticesSeen);
  if (work) head += readingHtml(item, work);
  head += `<h1${item.title ? "" : ` class="file"`}>${esc(title)}</h1>`;
  if (authors) head += `<p>${esc(authors)}</p>`;
  if (where) head += `<p class="dim">${esc(where)}</p>`;
  const proxied = !firstPath && state.proxy && (work?.user?.source_url || (meta.doi ? `https://doi.org/${meta.doi}` : ""));
  const deciding = item.tkind === "review";       // ⏎ and the main button take the first choice then
  const open = firstPath ? `<a class="btn${deciding ? "" : " main"}" href="${fileHref(item.passage?.path ?? firstPath, item.passage?.page)}" target="_blank">${
    item.passage ? `Open at p. ${item.passage.page}` : "Open PDF"}${deciding ? "" : " <kbd>⏎</kbd>"}</a>`
    : proxied ? `<a class="btn" href="${esc(proxyUrl(state.proxy, proxied))}" target="_blank" rel="noreferrer">Get it at the library</a>`
    : `<span class="dim nopdf">No PDF yet</span>`;
  const copying = [citations && `<button data-act="cite" title="${citeTitle()}">Citation</button>`,
    bibtex && `<button data-act="bibtex" title="Copy the BibTeX entry (b)">BibTeX</button>`,
    item.citekey && `<button data-act="citekey" title="Copy ${esc(preferredCitekey(item).key)} (y)">Key</button>`].filter(Boolean).join("");
  head += `<div class="openline">${open}${copying ? `<span class="space"></span><span class="dim" id="copylabel">Copy</span>
    <div class="btn-group" role="group" aria-labelledby="copylabel">${copying}</div>` : ""}</div>`;
  if (status === "needs-review" && item.tkind !== "review") {
    head += `<div class="callout bad"><p><strong>Check this record.</strong> The PDF and the best registry match disagree.</p>
      <button class="btn" data-tab="4">See the record</button></div>`;
  }
  if (parent) {
    head += `<div class="callout"><p>This looks like the appendix of ${esc(parent.title)}.</p>
      <button class="btn" data-appendix-to="${esc(parent.id)}" data-name="@${esc(parent.citekey)}">File it there</button></div>`;
  }

  const section = (name, body, more = "") => (body ? `<section><h3 class="heading">${name}${more}</h3>${body}</section>` : "");
  const tab = { 1: "", 2: "", 3: "", 4: "" };
  const day = (iso) => esc(iso ?? "");
  const files = item.locations.length > 1 || (firstPath && copyAt[firstPath] && copyAt[firstPath].where !== "library")
    ? item.locations.map((loc) => fileRow(loc, copyAt[loc.path], item.locations.length > 1)).join("") : "";

  // 1 overview: why it was found, where it belongs, what it is about, and the record in short.
  let html = section("Why it matches", item.why ? `<p>${esc(item.why)}</p>` : "");
  html += passagesHtml(passages);
  const places = (work ? row("In", collectionsHtml(item)) : "") + (work || item.tags?.length ? row("Tags", tagsHtml(work, item)) : "");
  if (places) html += `<dl class="facts">${places}</dl><div class="picker" id="collpicker"></div>`;
  html += section("About", (work?.description ?? item.description) ? `<p>${esc(work?.description ?? item.description)}</p>` : "");
  const body = noteData?.body?.trim();
  if (work && noteData?.available) {
    html += section("Note", body ? `<button class="notepeek" data-tab="2" title="Open the note (2)">${esc(body.length > 420 ? body.slice(0, 400).trimEnd() + "…" : body)}</button>`
      : `<p class="dim">None yet. Press <kbd>n</kbd> to write one.</p>`);
  }
  html += section("From Zotero", work?.user?.notes ? `<p class="pre">${esc(work.user.notes)}</p>` : "");
  if (work) html += queueHtml(item) + readingLogHtml(work);
  if (!item.status && firstPath) {
    html += `<div class="callout"><p><strong>Not identified.</strong> ${whyNot ? `${esc(sentence(whyNot))}.`
      : `${APP} has not looked at this PDF yet, and knows it only by its file name.`}</p>
      <div class="buttons"><button class="btn" data-identify-as="${esc(firstPath)}">Say what it is…</button>
      <button class="btn" data-identify="${esc(firstPath)}">${whyNot ? "Try again" : "Identify it now"}</button></div></div>`;
  } else if (!work && firstPath) {
    html += `<div class="callout"><p>${status === "classified" ? `${APP} read this PDF and took it for something other than a paper.`
      : `${APP} read this PDF and could not tell which paper it is.`}</p>
      <div class="buttons"><button class="btn" data-identify-as="${esc(firstPath)}">Say what it is…</button></div></div>`;
  }
  const unchecked = meta.status === "imported" ? "imported, not checked by a registry" : "";
  const source = unchecked || (meta.source === "pdf" ? "read from the PDF" : meta.source ?? "");
  const said = [status === "classified" ? "not a paper" : status.replace(/-/g, " "), source].filter(Boolean).join(", ");
  const doi = meta.doi ? `<a href="https://doi.org/${esc(meta.doi)}" target="_blank" rel="noreferrer">${esc(meta.doi)}</a>` : "";
  const oneFile = firstPath && !files
    ? `<button class="filename loc" data-path="${esc(firstPath)}" data-reveal="${esc(firstPath)}" title="${esc(firstPath)}. Click to show it in Finder">${esc(firstPath.split("/").pop())}</button>` : "";
  const brief = row("Citekey", esc(item.citekey ?? "")) + row("DOI", doi) + row("Status", esc(said)) + row("Added", day(item.added))
    + row("File", oneFile) + (work && !extras.length ? row("Appendix", `<button class="link" data-appendix-add="1">Add…</button>`) : "");
  html += section("Record", `<dl class="facts">${brief}</dl>`);
  html += `<div class="picker" data-for="${esc(firstPath ?? "")}"></div>`;
  html += section("Files", files);
  if (!item.locations.length) html += `<p class="dim">Save its PDF into ${esc(state.library)} and ${APP} attaches it to this record.</p>`;
  if (work) html += appendicesHtml(extras);
  tab[1] = html;

  // 2 note and 3 highlights.
  if (work && noteData) tab[2] = noteHtml(work, noteData, backlinks);
  if (work) tab[3] = highlightsHtml(hlItems, noteData?.available)
    || `<p class="dim">No highlights or comments in ${item.locations.length ? "the PDF" : "a PDF"} yet. Mark it in Preview or any reader, and they show here.</p>`;

  // 4 record: everything refs holds about it, the ways to change it, and its BibTeX.
  const at = (iso, t) => day(iso) + (t != null && iso ? ` <span class="dim">${clock(t)}</span>` : "");
  html = row("Citekey", esc(item.citekey ?? ""));
  for (const [key, file] of Object.entries(work?.bib_keys ?? {})) {
    html += row("Also", `${esc(key)} <span class="dim">in ${esc(file.replace(/^~\//, ""))}</span>`);
  }
  html += (work?.aliases ?? []).map((key) => row("Also", esc(key))).join("");
  html += row("DOI", doi) + row("Status", esc(said)) + row("Kind", esc(item.kind === "unknown" ? "" : item.kind ?? "")) + row("Added", at(item.added, item.added_at))
    + row(`In ${APP}`, at(item.in_refs, item.in_refs_at)) + row("Changed", item.modified !== item.added ? at(item.modified, item.modified_at) : "")
    + row("File", oneFile);
  const button = (name, label, title = "") => `<button class="btn" data-act="${name}"${title ? ` title="${title}"` : ""}>${label}</button>`;
  const reread = item.locations.length && (work || item.status)
    ? button("reread", "Read the PDF again", "Reads it with the AI once more and asks the registries again") : "";
  const mine = work?.user?.overrides && Object.keys(work.user.overrides).length;
  const change = work ? `<div class="buttons">${button("edit", "Edit…")}${
    ["needs-review", "extracted", "imported"].includes(status === "no-file" ? meta.status : status) ? button("confirm", "Accept as it is") : ""}${
    reread}${mine ? button("revert", "Undo my edits") : ""}</div>
    <p class="links"><button class="link" data-act="copy-link">Copy link</button><button class="link" data-act="merge">Merge a duplicate…</button>${
      item.locations.length ? `<button class="link" data-act="appendix-of">Appendix of…</button>` : ""}<button class="link" data-act="remove">Remove…</button></p>`
    : reread ? `<div class="buttons">${reread}</div>` : "";
  tab[4] = section("Record", `<dl class="facts">${html}</dl>${change}`);
  tab[4] += section("Notices", paperNotices.map((n) => `<p>${esc(sentence(noticeText(n)))}${n.doi
    ? `, <a href="https://doi.org/${esc(n.doi)}" target="_blank" rel="noreferrer">${esc(n.doi)}</a>` : ""}</p>`).join(""));
  if (bibtex) {
    const target = appendBibTarget(item);
    tab[4] += section("BibTeX", `<pre class="bib">${esc(bibtex)}</pre>${target
      ? `<div class="buttons"><button class="btn" data-append-bib="${esc(target.name)}">Add to ${esc(target.bib_file.split("/").pop())}</button></div>` : ""}`);
  }
  tab[4] += section("Former file names", (work?.user?.former_names ?? []).map((n) => `<p class="mono">${esc(n)}</p>`).join(""));

  const labels = { 1: "Overview", 2: "Note", 3: "Highlights", 4: "Record" };
  const usable = [1, 2, 3, 4].filter((n) => tab[n]);
  const on = usable.includes(detailTab) ? detailTab : 1;
  html = `<div class="dtabs tabs" role="tablist">${usable.map((n) =>
    `<button role="tab" data-tab="${n}" aria-selected="${n === on}" title="${n}">${labels[n]}${n === 3 && hlItems.length
      ? ` <span class="dim">${hlItems.length}</span>` : ""}</button>`).join("")}</div>`
    + usable.map((n) => `<section class="dpanel${n === on ? " on" : ""}" data-panel="${n}" role="tabpanel">${tab[n]}</section>`).join("");
  // In triage, a record to review shows its choices above everything else.
  html = (item.tkind === "review" ? triageHeadHtml(item) : "") + head + (item.tkind === "review" ? triageChoicesHtml(item) : "") + html;
  $("detail").innerHTML = html;
  $("detail").dataset.bibtex = bibtex;
  state.currentCitations = citations && { work: work.id, ...citations };
  state.currentWork = work;
  state.currentExtras = extras;
  if (work && noteData) {
    noteSaved[work.id] = { version: noteData.version, body: noteData.body };
    noteConflict.delete(work.id);    // freshly read: saves can go ahead again
  }
}

const sentence = (text) => text[0].toUpperCase() + text.slice(1);
// A line of a list of facts; nothing when there is nothing to say.
const row = (name, value) => (value ? `<dt>${name}</dt><dd>${value}</dd>` : "");

// Retracted, doubted or corrected: over everything else.
function noticeHtml(notice, seen) {
  if (!notice) return "";
  const grave = notice.kind !== "corrected";
  const names = { retracted: "Retracted", concern: "Expression of concern", corrected: "Corrected" };
  const what = { retracted: "This paper was retracted", concern: "The journal has doubts about this paper", corrected: "This paper has a correction" };
  return `<div class="callout${grave ? " bad" : ""}" role="note"><p class="name">${names[notice.kind]}</p>
    <p>${what[notice.kind]}${notice.date ? `, ${esc(notice.date)}` : ""}. Listed by Crossref.</p>
    <div class="buttons">${notice.doi ? `<a class="btn" href="https://doi.org/${esc(notice.doi)}" target="_blank" rel="noreferrer">Read the notice</a>` : ""}${
      seen ? "" : `<button class="btn" data-act="notices-seen" title="Takes it out of Triage. The paper stays marked">Mark as seen</button>`}</div></div>`;
}

// One of several PDFs of the paper: where it is, its marks, and what to do with it.
function fileRow(loc, copy, several) {
  const place = copy?.where === "library" ? "Library copy" : copy?.shared ? `${copy.shared}, shared with coauthors`
    : loc.context ?? "";
  return `<div class="loc filecard" data-path="${esc(loc.path)}"><p class="mono">${esc(loc.path.split("/").pop())}</p>
    <p class="dim">${[esc(place), several ? marksText(copy) : ""].filter(Boolean).join(" · ")}</p>
    ${several && copy?.flag ? `<p class="warn">${esc(sentence(copy.flag))}. <button class="link" data-pull="${esc(copy.path)}">Bring them into the library copy</button></p>` : ""}
    <p class="links"><a class="link" href="/file?path=${encodeURIComponent(loc.path)}" target="_blank">Open</a><button class="link" data-open="${
      esc(loc.path)}">Preview</button><button class="link" data-reveal="${esc(loc.path)}">Finder</button></p>
    <div class="picker" data-for="${esc(loc.path)}"></div></div>`;
}

// A copy's marks: yours, then others' by name, and the newest mark's date.
function marksText(copy) {
  if (!copy) return "";
  const parts = [];
  if (copy.your_pages) parts.push(`your marks on ${copy.your_pages} page${copy.your_pages === 1 ? "" : "s"}`);
  for (const [name, n] of Object.entries(copy.others ?? {})) parts.push(`${n} by ${name || "no name"}`);
  if (!parts.length) return "no marks";
  if (copy.latest) parts.push(`last ${shortDay(copy.latest)}`);
  return esc(parts.join(" · "));
}
