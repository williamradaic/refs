// The details panel: one paper, in four tabs.

import { $, clock, esc, get, proxyUrl, shortDay } from "./api.js";
import { renderBatch } from "./batch.js";
import { CITE_STYLES, appendBibTarget, citeStyle, preferredCitekey } from "./cite.js";
import { collectionsHtml } from "./collections.js";
import { appendicesHtml, highlightsHtml, readingStripHtml, tagsSectionHtml } from "./detail_extras.js";
import { noteConflict, noteHtml, noteSaved } from "./notes.js";
import { GLYPH, noticeText, state } from "./state.js";
import { drawTriagePanel, triageChoicesHtml } from "./triage.js";

// --- detail ------------------------------------------------------------------------

state.detailToken = 0;
let detailAbort = null;
export let detailDone = Promise.resolve();   // the detail pane's latest draw (menu actions wait for it)
export function renderDetail() { return (detailDone = drawDetail()); }

// The detail pane's open tab (1 overview, 2 note, 3 highlights, 4 record),
// kept from paper to paper and across reloads.

export let detailTab = Number(localStorage.getItem("refs-detail-tab")) || 1;
export function showTab(n) {
  const panes = $("detail").querySelectorAll(".dpanel");
  if (![...panes].some((p) => Number(p.dataset.panel) === n)) return false;
  detailTab = n;
  try { localStorage.setItem("refs-detail-tab", String(n)); } catch {}
  for (const p of panes) p.classList.toggle("on", Number(p.dataset.panel) === n);
  for (const b of $("detail").querySelectorAll(".dtab")) {
    const at = Number(b.dataset.tab) === n;
    b.classList.toggle("on", at);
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
  if (state.marked.size) { ++state.detailToken; renderBatch(); return; }
  const item = state.items[state.selected];
  if (!item) { $("detail").innerHTML = ""; return; }
  if (item.tkind === "rename" || item.tkind === "copies") { ++state.detailToken; drawTriagePanel(item); return; }
  const token = ++state.detailToken;        // ignore a slow answer for a row we already left

  // Full metadata (first names, volume, pages, BibTeX, highlights, backlinks) exists only for works.
  let work = null, bibtex = "", citations = null, noteData = null, copies = [], hlItems = [], backlinks = [], extras = [], parent = null, paperNotices = [], noticesSeen = true;
  if (item.work_id) {
    const controller = new AbortController();
    detailAbort = controller;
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
  const copyAt = Object.fromEntries(copies.map((c) => [c.path, c]));
  const meta = work?.meta ?? {};
  const authors = meta.authors?.length
    ? meta.authors.map((a) => [a.given, a.family].filter(Boolean).join(" ")).join(", ")
    : (item.authors ?? []).join(", ");
  const issue = [meta.volume, meta.issue && `(${meta.issue})`].filter(Boolean).join("");
  const where = [item.venue, item.year, issue, meta.pages].filter(Boolean).join(" · ");
  const status = item.status ?? "classified";

  // The pane is a fixed header (what the paper is, its keys, your reading) and
  // four tabs below it: 1 overview, 2 note, 3 highlights, 4 record. All four
  // are drawn at once and only the chosen one is shown, so switching is
  // instant and every box and button keeps its place in the page.
  let head = item.why ? `<p class="why">✦ ${esc(item.why)}</p>` : "";
  head += `<h1>${esc(item.title ?? "untitled")}</h1>`;
  if (authors) head += `<p class="who">${esc(authors)}</p>`;
  if (where) head += `<p class="where">${esc(where)}</p>`;
  const firstPath = item.locations[0]?.path;
  const keyBits = [];
  if (item.citekey) keyBits.push(`<button class="act plain" data-act="citekey" title="copy the citekey">${
    esc(preferredCitekey(item).key)}</button><kbd>y</kbd>`);
  if (bibtex) keyBits.push(`<button class="act" data-act="bibtex">bibtex</button><kbd>b</kbd>`);
  if (citations) keyBits.push(`<button class="act" data-act="cite" title="copy the finished reference, to paste into Word, Google Docs or an email (other styles: the record tab)">cite <span data-cite-name>${
    CITE_STYLES[citeStyle]}</span></button><kbd>c</kbd>`);
  keyBits.push(firstPath
    ? `<a class="act" href="/file?path=${encodeURIComponent(firstPath)}" target="_blank">pdf</a><kbd>⏎</kbd>`
    : `<span class="faint">no pdf</span>`);
  if (extras.length) keyBits.push(`<a class="act" href="/file?path=${encodeURIComponent(extras[0].path)}" target="_blank" title="${
    esc(extras.map((x) => x.label).join(", "))}">appendix</a><kbd>A</kbd>`);
  head += `<p class="keyline">${keyBits.map((b) => `<span>${b}</span>`).join("")}</p>`;
  if (work) head += readingStripHtml(item, work);
  // A record that wants a decision says so above the tabs, whichever is open.
  if (status === "needs-review") {
    head += `<div class="banner bad">! needs review · the PDF's metadata and the best registry match disagree
      <button class="act" data-tab="4">see the record <kbd>4</kbd></button></div>`;
  }
  // Retracted or corrected: the worst kind here, all of them in the record tab.
  const worst = paperNotices[0];
  if (worst) {
    const link = worst.doi ? `<a class="act" href="https://doi.org/${esc(worst.doi)}" target="_blank" rel="noreferrer">read the notice</a>` : "";
    head += `<div class="banner${worst.kind === "corrected" ? "" : " bad"}">${worst.kind === "corrected" ? "" : "! "}${
      esc(noticeText(worst))} · listed by Crossref ${link}${noticesSeen ? ""
        : ` · <button class="act" data-act="notices-seen" title="takes it out of Triage; the paper stays flagged">mark as seen</button>`}</div>`;
  }
  if (parent) {
    head += `<div class="banner">this looks like the appendix of ${esc(parent.title)} (@${esc(parent.citekey)})
      <button class="act" data-appendix-to="${esc(parent.id)}" data-name="@${esc(parent.citekey)}">file it there</button></div>`;
  }

  const tab = { 1: "", 2: "", 3: "", 4: "" };
  let html = "";            // the section being built; filed into a tab as it ends

  // 1 overview: where it belongs, what it is about, its files, and one line of record.
  if (item.work_id) html += collectionsHtml(item);
  html += tagsSectionHtml(work, item);
  const about = work?.description ?? item.description;
  if (about) html += `<div class="label">About</div><p>${esc(about)}</p>`;
  if (work?.user?.notes) html += `<div class="label">From Zotero</div><p class="notes">${esc(work.user.notes)}</p>`;

  // 2 note and 3 highlights.
  if (work && noteData) tab[2] = noteHtml(work, noteData, backlinks);
  if (work) tab[3] = highlightsHtml(work, hlItems, noteData?.available)
    || `<p class="where">No highlights or comments in ${item.locations.length ? "the PDF" : "a PDF"} yet.</p>`;

  // Files: compact single-copy library row; full multi-copy breakdown when shared/duplicated.
  if (!item.status && item.locations.length) {
    html += `<p class="where" style="margin-top:8px">This PDF is on disk but has not been read yet.</p>
      <div class="acts"><button class="act" data-identify="${esc(item.locations[0].path)}">identify it now</button></div>`;
  }
  html += `<div class="label">Files</div>`;
  if (!item.locations.length) {
    html += `<p class="where">no pdf yet. Save it into ${esc(state.dump)} and it attaches itself.</p>`;
    const page = work?.user?.source_url || (meta.doi ? `https://doi.org/${meta.doi}` : "");
    if (state.proxy && page) {
      const via = proxyUrl(state.proxy, page);
      html += `<div class="acts"><a class="act" href="${esc(via)}" target="_blank" rel="noreferrer">through the library</a></div>`;
    }
  } else if (item.locations.length === 1 && copyAt[item.locations[0].path]?.where === "library") {
    const loc = item.locations[0];
    html += `<div class="loc filebar" data-path="${esc(loc.path)}">
      <a class="act" href="/file?path=${encodeURIComponent(loc.path)}" target="_blank">open</a>
      <button class="act" data-open="${esc(loc.path)}">preview.app</button>
      <button class="act" data-reveal="${esc(loc.path)}">finder</button>
      <span class="path" title="${esc(loc.path)}">${esc(loc.path.split("/").pop())}</span>
      <div class="picker" data-for="${esc(loc.path)}" style="flex-basis:100%"></div>
    </div>`;
  } else {
    for (const loc of item.locations) {
      const copy = copyAt[loc.path];
      const place = copy?.where === "library" ? "library copy"
        : copy?.shared ? `#${copy.shared} copy · shared with coauthors`
        : [loc.context, loc.topic ?? loc.section].filter(Boolean).join(" · ");
      html += `<div class="loc" data-path="${esc(loc.path)}"><div>${esc(place)}</div>
        <div class="path">${esc(loc.path.split("/").pop())}</div>${marksLine(copy, item.locations.length > 1)}
        <div class="acts">
          <a class="act" href="/file?path=${encodeURIComponent(loc.path)}" target="_blank">open</a>
          <button class="act" data-open="${esc(loc.path)}">preview.app</button>
          <button class="act" data-reveal="${esc(loc.path)}">finder</button>
        </div><div class="picker" data-for="${esc(loc.path)}"></div></div>`;
    }
  }

  if (work) html += appendicesHtml(extras);

  // The overview ends with the record in one line: its status and source, when
  // it came in, and the way to the rest.
  const unchecked = meta.status === "imported" ? "imported, not checked by a registry" : "";
  const source = unchecked || (meta.source ? (meta.source === "pdf" ? "read from the pdf" : `via ${meta.source}`) : "");
  const quiet = status === "verified" || status === "confirmed";
  html += `<p class="recline"><span class="st ${status}">${quiet ? "" : `${GLYPH[status] ?? "·"} `}</span>${
    esc([status, source, item.added && `added ${item.added}`].filter(Boolean).join(" · "))}
    · <button class="act" data-tab="4">full record <kbd>4</kbd></button></p>`;
  tab[1] = html;

  // 4 record: metadata and lifecycle actions (edit, confirm, copy link, merge, remove), then BibTeX.
  html = `<div class="label">Record</div><dl class="meta">`;
  html += `<dt>status</dt><dd><span class="st ${status}">${GLYPH[status] ?? "·"}</span> ${esc(status)}${
    meta.source ? ` <span class="badge">· ${esc(unchecked || (meta.source === "pdf" ? "read from the pdf" : "from " + meta.source))}</span>` : ""}</dd>`;
  if (item.citekey) html += `<dt>citekey</dt><dd>${esc(item.citekey)}</dd>`;
  for (const [key, file] of Object.entries(work?.bib_keys ?? {})) {
    html += `<dt>also</dt><dd>${esc(key)} <span class="badge">· ${esc(file.replace(/^(~|Dropbox)\//, ""))}</span></dd>`;
  }
  for (const key of work?.aliases ?? []) html += `<dt>also</dt><dd>${esc(key)}</dd>`;
  if (meta.doi) html += `<dt>doi</dt><dd><a href="https://doi.org/${esc(meta.doi)}" target="_blank" rel="noreferrer">${esc(meta.doi)}</a></dd>`;
  for (const n of paperNotices) {
    html += `<dt>notice</dt><dd>${esc(noticeText(n))}${n.doi
      ? ` <span class="badge">·</span> <a href="https://doi.org/${esc(n.doi)}" target="_blank" rel="noreferrer">${esc(n.doi)}</a>` : ""}</dd>`;
  }
  html += `<dt>kind</dt><dd>${esc(item.kind)}</dd>`;
  const when = (day, at) => esc(day) + (at != null ? ` <span class="badge">${clock(at)}</span>` : "");
  if (item.added) html += `<dt>added</dt><dd>${when(item.added, item.added_at)}</dd>`;
  if (item.in_refs) html += `<dt>in refs</dt><dd>${when(item.in_refs, item.in_refs_at)}</dd>`;
  if (item.modified) html += `<dt>modified</dt><dd>${when(item.modified, item.modified_at)}</dd>`;
  html += `</dl>`;
  if (work) {
    html += `<div class="acts" style="margin-top:6px">
      <button class="act" data-act="edit">edit</button>
      ${item.locations.length
        ? `<button class="act" data-act="reread" title="Re-scan the PDF with the AI and refresh registry metadata">re-read pdf</button>` : ""}
      ${["needs-review", "extracted", "imported"].includes(status === "no-file" ? meta.status : status)
        ? `<button class="act" data-act="confirm">accept as is</button>` : ""}
      ${work.user?.overrides && Object.keys(work.user.overrides).length
        ? `<button class="act" data-act="revert">undo my edits</button>` : ""}
      <button class="act" data-act="copy-link">copy link</button>
      <button class="act" data-act="merge">merge into…</button>
      ${item.locations.length ? `<button class="act" data-act="appendix-of" title="this is not a paper of its own: file it with the paper it belongs to">appendix of…</button>` : ""}
      <button class="act danger-act" data-act="remove">remove…</button>
    </div><div id="editor"></div><div id="mergepicker"></div><div id="appendixpicker"></div>`;
  } else if (item.status && item.locations.length) {
    html += `<div class="acts" style="margin-top:6px">
      <button class="act" data-act="reread" title="Re-scan the PDF with the AI and refresh registry metadata">re-read pdf</button>
    </div>`;
  }

  if (work?.user?.former_names?.length) {
    html += `<div class="label">Former file names</div>` +
      work.user.former_names.map((n) => `<div class="path">${esc(n)}</div>`).join("");
  }
  if (citations) {
    html += `<div class="label">Citation</div>
      <div class="acts cite-styles" role="group" aria-label="citation style">${Object.entries(CITE_STYLES).map(([style, label]) =>
        `<button class="act${style === citeStyle ? " on" : ""}" data-cite-style="${style}" aria-pressed="${style === citeStyle}">${label}</button>`).join("")}</div>
      <div id="citation" class="citation">${citations[citeStyle].html}</div>
      <div class="acts" style="margin-top:6px"><button class="act" data-act="cite">copy citation</button></div>`;
  }
  if (bibtex) {
    const bibTarget = appendBibTarget(item);
    const pref = preferredCitekey(item);
    html += `<div class="label">BibTeX</div><pre class="bib">${esc(bibtex)}</pre>`;
    html += `<div class="acts" style="margin-top:6px">
      <button class="act" data-act="citekey">copy ${esc(pref.key)}</button>
      <button class="act" data-act="bibtex">copy bibtex</button>
      ${bibTarget ? `<button class="act" data-append-bib="${esc(bibTarget.name)}">append to #${esc(bibTarget.name)} .bib</button>` : ""}
    </div>`;
  }
  tab[4] = html;

  // The tab bar: each label with its key and, where it helps, a count.
  const hasNote = Boolean(noteData?.body?.trim());
  const labels = {
    1: "overview",
    2: `note${hasNote ? ` <span class="n has">✎</span>` : ""}`,
    3: `highlights${hlItems.length ? ` <span class="n has">${hlItems.length}</span>` : ""}`,
    4: `record${status === "needs-review" ? ` <span class="n bad">!</span>` : ""}`,
  };
  const usable = [1, 2, 3, 4].filter((n) => tab[n]);
  const on = usable.includes(detailTab) ? detailTab : 1;
  html = head + (work ? "" : `<div id="appendixpicker"></div>`) + `<nav class="dtabs" role="tablist">${usable.map((n) =>
    `<button class="dtab${n === on ? " on" : ""}" role="tab" data-tab="${n}" aria-selected="${n === on}"><span class="k">${n}</span> ${labels[n]}</button>`).join("")}</nav>`;
  html += usable.map((n) => `<section class="dpanel${n === on ? " on" : ""}" data-panel="${n}" role="tabpanel">${tab[n]}</section>`).join("");
  // In triage, a record to review shows its choices above everything else.
  if (item.tkind === "review") html = `<div class="tripanel"><p class="where">needs review · ${
    state.items.filter((x) => x.tkind === "review").indexOf(item) + 1} of ${
    state.items.filter((x) => x.tkind === "review").length}</p>${triageChoicesHtml(item)}</div>` + html;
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

// One copy's marks: yours, then others' by name, and the newest mark's date.
function marksLine(copy, several) {
  if (!copy || !several) return "";
  const parts = [];
  if (copy.your_pages) parts.push(`your marks on ${copy.your_pages} page${copy.your_pages === 1 ? "" : "s"}`);
  for (const [name, n] of Object.entries(copy.others ?? {})) parts.push(`${n} by ${name || "no name"}`);
  if (!parts.length) parts.push("no marks");
  if (copy.latest) parts.push(`last ${shortDay(copy.latest)}`);
  let line = `<div class="marks${copy.flag ? " flagged" : ""}">${esc(parts.join(" · "))}`;
  if (copy.flag) line += ` <span title="${esc(copy.flag)}">⚑ ${esc(copy.flag)}</span>
    <button class="act" data-pull="${esc(copy.path)}">bring them into the library copy</button>`;
  return line + `</div>`;
}
