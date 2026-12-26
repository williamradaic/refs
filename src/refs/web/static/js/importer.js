// Importing a list: a .bib or RIS file, DOIs and links, or a syllabus. One window, two
// steps: what you paste, then what refs found for each entry, before anything is added.

import { esc, post } from "./api.js";
import { projectChips, follow, wireChips } from "./adding.js";
import { NOT_ANSWERING } from "./ask.js";
import { button, cancelButton, openForm } from "./forms.js";
import { goTo } from "./go.js";
import { say } from "./messages.js";
import { state } from "./state.js";
import { aiFree, aiPerPdf } from "./activity.js";
import { APP } from "./brand.js";
import { count, sentence } from "./words.js";

// Kept while the page is open, so a window closed by mistake loses nothing.
const list = { text: "", into: "", queue: false, free: false, pdfs: true, copy: true, found: null, picked: new Set() };

export function openImport(project = "") {
  if (project) list.into = project;
  const it = openForm({ title: "Import a list", width: 640, className: "import", onSubmit: () => it.next() });
  paste(it);
  return it.closed;
}

// Not every program writes UTF-8: older exports are in the Windows character set.
export async function fileText(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const utf16 = { "255,254": "utf-16le", "254,255": "utf-16be" }[bytes.slice(0, 2).join()];
  if (utf16) return new TextDecoder(utf16).decode(bytes);
  try { return new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { return new TextDecoder("windows-1252").decode(bytes); }
}

// A .bib or .ris file dropped on the page: the window with its text in it.
export async function openImportFile(file, project = "") {
  return openImportText(await fileText(file), project);
}
export function openImportText(text, project = "") {
  list.text = text;
  return openImport(project);
}

// --- step 1: the list ------------------------------------------------------------------

function paste(it) {
  it.fill({
    title: "Import a list", width: 640,
    body: `<p>Paste a .bib or RIS file, one DOI or link per line, or a syllabus. ${APP} checks it against your library first.</p>
      <textarea class="field" name="text" rows="9" autofocus spellcheck="false" aria-label="The list"></textarea>
      <div class="pair"><div class="stack"><span>Into</span><div>${projectChips(list.into ? [list.into] : [])}</div></div><div>
        <label class="check"><input type="checkbox" name="pdfs"${list.pdfs ? " checked" : ""}> Get open-access PDFs</label>
        <label class="check"><input type="checkbox" name="queue"${list.queue ? " checked" : ""}> Put them on the queue</label>
        <label class="check"><input type="checkbox" name="free"${list.free ? " checked" : ""}> <span>Read free-form text with the AI
          <span class="dim">for syllabi, ${aiFree() ? "free" : aiPerPdf() * 5 < 0.01 ? "under $0.01" : "a few cents"}</span></span></label>
      </div></div>
      <input type="file" accept=".bib,.ris,.txt,.md" hidden>`,
    lead: button("Open a file…", { attrs: "data-file" }),
    foot: cancelButton + button("Check the list", { main: true, key: "⌘⏎" }),
  });
  const { form } = it, area = form.elements.text, file = it.find("input[type=file]");
  area.value = list.text;
  const into = wireChips(it, { one: true });
  const keep = () => {
    list.text = area.value;
    [list.into = ""] = into();
    for (const name of ["pdfs", "queue", "free"]) list[name] = form.elements[name].checked;
  };
  form.oninput = form.onchange = keep;
  // Enter makes a new line here, so ⌘⏎ goes on.
  area.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); form.requestSubmit(); }
  });
  it.find("[data-file]").addEventListener("click", () => file.click());
  file.addEventListener("change", async () => {
    if (file.files[0]) { area.value = await fileText(file.files[0]); keep(); }
  });
  it.next = async () => {
    keep();
    if (!list.text.trim()) { it.fail("Paste a list first, or open a file."); return; }
    it.busy(true);
    const go = it.find("button[type=submit]");
    go.firstChild.textContent = "Checking …";
    try {
      const found = await post("/api/import/preview", { text: list.text, use_llm: list.free, resolve_online: true });
      if (!it.el.open) return;                              // closed meanwhile
      if (found.detail || !found.items.length) {
        it.fail(found.detail ?? `${APP} found no references in that text.${
          list.free ? "" : " For a syllabus, tick “Read free-form text with the AI”."}`);
      } else {
        list.found = found;
        list.picked = new Set(found.items.filter(usable).map((i) => i.idx));
        it.busy(false);
        check(it);
        return;
      }
    } catch { it.fail(NOT_ANSWERING); }
    go.firstChild.textContent = "Check the list";
    it.busy(false);
  };
}

// --- step 2: what was found --------------------------------------------------------------

const usable = (entry) => entry.status !== "unresolved";
const FOUND = { existing: [`In ${APP}`, "dim"], new_oa: ["Open PDF", "ok"], new_stub: ["No free PDF", "warn"], unresolved: ["Not found", "bad"] };

// The PDFs an entry names that are on this Mac, unless its paper has one already.
const mine = (entry) => list.found.pdfs?.found[entry.idx];

function row(entry) {
  const [word, tone] = list.copy && mine(entry) ? ["Your PDF", "ok"] : FOUND[entry.status] ?? [entry.status, "dim"];
  const names = entry.authors ?? [], who = names.length > 2 ? `${names[0]} et al.` : names.join(", ");
  const notes = [entry.note, entry.checked === false && "no registry has it, so its details stay as your file gives them",
    mine(entry)?.join("\n"), entry.topic && `goes into ${list.into ? `${list.into}/` : ""}${entry.topic}`, entry.citekey && `key: ${entry.citekey}`].filter(Boolean).join("; ");
  return `<label class="entry${usable(entry) ? "" : " off"}" title="${esc([entry.title, notes].filter(Boolean).join("\n"))}">
    <input type="checkbox" value="${entry.idx}"${usable(entry) ? "" : " disabled"}${list.picked.has(entry.idx) ? " checked" : ""}>
    <span class="t">${esc(entry.title || entry.source_url || "Untitled")}${entry.note || entry.checked === false ? ` <span class="warn" aria-label="${esc(notes)}">*</span>` : ""}</span>
    <span class="dim">${esc(who)}</span><span class="dim mono">${esc(entry.year ?? "")}</span><span class="${esc(tone)}">${esc(word)}</span></label>`;
}

// What is known of the PDFs the file names, with a way to say where they are.
function pdfLine() {
  const { found = {}, missing = 0 } = list.found.pdfs ?? {}, there = Object.keys(found).length;
  if (!there && !missing) return "";
  const lost = !missing ? "" : `${there ? `${count(missing, "more entry", "more entries")} ${missing === 1 ? "names" : "name"} a PDF that is` : `The PDFs it names are`} not where your file says.`;
  return `<div class="mypdfs">${there ? `<label class="check"><input type="checkbox" name="copy"${list.copy ? " checked" : ""}>
      Copy the PDFs of ${count(there, "paper")} from this Mac into your library</label>` : ""}${
    lost ? `<div>${lost} <button type="button" class="link" data-where>Choose their folder…</button></div>` : ""}</div>`;
}

async function chooseTheirFolder(it) {
  const answer = await post("/api/settings/folder", { kind: "local", prompt: "Folder with the PDFs of your list:" });
  if (!it.el.open || (!answer.path && !answer.detail && !answer.error)) return;     // closed, or cancelled
  const items = list.found.items.filter((i) => i.files).map(({ idx, files, status, work_id }) => ({ idx, files, status, work_id }));
  const pdfs = answer.path ? await post("/api/import/locate", { items, folder: answer.path }) : answer;
  if (!it.el.open) return;
  if (!pdfs.found) { it.fail(sentence(pdfs.detail ?? pdfs.error)); return; }
  const before = Object.keys(list.found.pdfs.found).length;
  // What was found before stays found, wherever you look next.
  const found = { ...list.found.pdfs.found, ...pdfs.found };
  const more = Object.keys(found).length - before;
  list.found.pdfs = { found, missing: list.found.pdfs.missing - more };
  check(it);
  if (!more) it.fail("None of the missing PDFs are in that folder.");
}

function check(it) {
  const { items, counts: c, trouble, unasked } = list.found, fresh = c.new_oa + c.new_stub;
  const parts = [c.existing && `${c.existing} ${c.existing === 1 ? "is" : "are"} already in ${APP}`,
    fresh && `${fresh} ${fresh === 1 ? "is" : "are"} new`, c.unresolved && `${c.unresolved} ${c.unresolved === 1 ? "was" : "were"} not found`].filter(Boolean);
  const listed = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0];
  const starred = items.some((i) => i.note || i.checked === false);
  it.fill({
    title: "Import a list", width: 720,
    body: `<p>${count(items.length, "entry", "entries")}: ${listed}.</p>
      ${trouble?.length ? `<p class="warn">${count(unasked, "entry", "entries")} could not be looked up: ${esc(trouble.join("; "))}.
        Import them as your file has them, or go back and check the list again later.</p>` : ""}
      ${pdfLine()}
      <div class="entries">${items.map(row).join("")}</div>
      <p class="dim">${list.into && c.existing ? `Papers already in ${APP} are only added to ${esc(list.into)}. ` : c.existing ? `Papers already in ${APP} stay as they are. ` : ""}${
        c.new_stub ? "Papers without a free PDF are listed under “No PDF yet”. " : ""}${starred ? "Point at a * to see what to check." : ""}</p>`,
    lead: button("Back", { attrs: "data-back" }) + button("Choose none", { attrs: "data-all" }),
    foot: cancelButton + button("Import", { main: true, key: "⏎" }),
  });
  it.find("[name=copy]")?.addEventListener("change", ({ target }) => {
    list.copy = target.checked;
    it.find(".entries").innerHTML = items.map(row).join("");
  });
  it.find("[data-where]")?.addEventListener("click", () => chooseTheirFolder(it).catch(() => it.fail(NOT_ANSWERING)));
  const go = it.find("button[type=submit]"), all = it.find("[data-all]");
  const label = () => {
    go.firstChild.textContent = `Import ${list.picked.size || ""}`.trim();
    go.disabled = !list.picked.size;
    all.textContent = list.picked.size ? "Choose none" : "Choose all";
  };
  label();
  go.focus();
  it.find(".entries").addEventListener("change", ({ target }) => {
    list.picked[target.checked ? "add" : "delete"](Number(target.value));
    label();
  });
  all.addEventListener("click", () => {
    list.picked = new Set(list.picked.size ? [] : items.filter(usable).map((i) => i.idx));
    for (const box of it.el.querySelectorAll(".entries input:not(:disabled)")) box.checked = list.picked.has(Number(box.value));
    label();
  });
  it.find("[data-back]").addEventListener("click", () => paste(it));
  it.next = () => commit(it, items.filter((i) => list.picked.has(i.idx))
    .map((i) => (list.copy && mine(i) ? { ...i, found: mine(i) } : i)));
}

async function commit(it, chosen) {
  if (!chosen.length) return;
  it.busy(true);
  const into = list.into;
  let answer;
  try {
    answer = await post("/api/import/commit", { items: chosen, collection_name: into || null, queue: list.queue, download_oa: list.pdfs });
  } catch { answer = { detail: NOT_ANSWERING }; }
  it.busy(false);
  if (answer.detail) { it.fail(answer.detail); return; }
  Object.assign(list, { text: "", into: "", found: null, picked: new Set() });
  it.close(true);
  state.collectionList = null;
  const { created, tagged, oa_queued: pdfs, copying } = answer;
  const said = [created && `Added ${count(created, "new paper")}${into ? ` to ${into}` : ""}.`,
    tagged && (into ? `${count(tagged, "paper")} already in ${APP} ${tagged === 1 ? "is" : "are"} in ${into} now.` : `${count(tagged, "paper")} ${tagged === 1 ? "was" : "were"} already in ${APP}.`),
    copying && `Copying the PDFs of ${count(copying, "paper")} …`, pdfs && `Getting ${count(pdfs, "open PDF")} …`].filter(Boolean).join(" ") || "Nothing new to import.";
  await goTo(into ? { collection: into } : {});
  say(said, 10000);
  if (answer.job) follow(Promise.resolve({ job: answer.job }), copying ? "your PDFs" : "open-access PDFs", { verb: "getting" });
}
