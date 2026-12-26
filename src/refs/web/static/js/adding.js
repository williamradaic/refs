// Adding papers: the window for a link or an identifier, PDFs dropped on the
// page, links pasted into it, and what refs says while it works on them.

import { esc, get, post } from "./api.js";
import { uploadAppendices } from "./appendices.js";
import { APP } from "./brand.js";
import { dialogOpen } from "./dialog.js";
import { button, cancelButton, chooser, openForm } from "./forms.js";
import { openPaper } from "./go.js";
import { BUSY, findMatches, matchesHtml, matchesNote } from "./identifying.js";
import { openImport, openImportFile } from "./importer.js";
import { search } from "./list.js";
import { say, sayBad, sayBusy } from "./messages.js";
import { projectName, projectRows, projects } from "./pickers.js";
import { projectIcon } from "./projects.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { count, sentence, short } from "./words.js";

// --- choosing projects inside a form: chips, with a list while you type ------------------------

export function projectChips(names = []) {
  return `<div class="field text chips">${names.map(chip).join("")}<input autocomplete="off" spellcheck="false"
    aria-label="Projects" placeholder="${names.length ? "" : "a project, optional"}"></div>
    <div class="choices small" hidden></div>`;
}
const chip = (name) => `<span class="tagchip" data-name="${esc(name)}">${projectIcon(name)}${esc(name)}<button
  type="button" aria-label="Take ${esc(name)} out" data-out>×</button></span>`;

// Wires the field in `dialog`; returns a function that gives the chosen names,
// a name typed but not yet turned into a chip included.
export function wireChips(it, { one = false } = {}) {
  const box = it.find(".chips"), input = box.querySelector("input"), list = box.nextElementSibling;
  let known = [];
  projects().then((all) => { known = all; if (!list.hidden) choices.draw(); }).catch(() => {});
  const names = () => [...box.querySelectorAll(".tagchip")].map((c) => c.dataset.name);
  const take = (name) => {
    if (one) for (const old of box.querySelectorAll(".tagchip")) old.remove();
    if (name && !names().includes(name)) input.insertAdjacentHTML("beforebegin", chip(name));
    input.value = ""; input.placeholder = "";
    list.hidden = true;
    input.focus();
  };
  const choices = chooser({ input, box: list, onPick: take, empty: "A name has letters, digits and dashes.",
    rows: (typed) => projectRows(known, typed, { except: names() }).slice(0, 6) });
  input.addEventListener("input", () => { list.hidden = !input.value.trim(); });
  input.addEventListener("blur", () => { list.hidden = true; });
  input.addEventListener("keydown", (event) => {
    if (["Enter", "Tab", ","].includes(event.key) && input.value.trim() && choices.value()) {
      event.preventDefault();                       // the chip first; a second Enter sends the form
      take(choices.value());
    } else if (event.key === "ArrowDown") {
      list.hidden = false;
    } else if (event.key === "Backspace" && !input.value) {
      names().length && box.querySelector(".tagchip:last-of-type")?.remove();
    } else if (event.key === "Escape" && !list.hidden) {
      event.preventDefault(); list.hidden = true;   // closes the list, not the window
    }
  });
  box.addEventListener("click", (event) => {
    if (event.target.closest("[data-out]")) event.target.closest(".tagchip").remove();
    input.focus();
  });
  return () => [...new Set([...names(), projectName(input.value)].filter(Boolean))];
}

// --- the window ---------------------------------------------------------------------------------

// `thing` fills the field in: a link pasted into the page, or one to correct.
export function openAddPaper({ thing = "", collections = null, queue = false } = {}) {
  const into = collections ?? (state.collection ? [state.collection] : []);
  let chosen = null;
  const it = openForm({
    title: "Add a paper", width: 480, className: "add",
    body: `<input class="field mono" name="thing" value="${esc(thing)}" autofocus autocomplete="off" spellcheck="false"
        aria-label="What to add" placeholder="A title, link, DOI, arXiv id or ISBN">
      <div class="stack"><span>Put it in</span><div>${projectChips(into)}</div></div>
      <label class="check"><input type="checkbox" name="queue"${queue ? " checked" : ""}> Put it on the queue</label>
      <p class="hint">You can also drop PDFs anywhere on the window, or paste a link into it.</p>
      <input type="file" accept=".pdf,application/pdf" multiple hidden>`,
    lead: button("Choose PDFs…", { attrs: "data-files" }) + button("Import a list…", { attrs: "data-list" }),
    foot: cancelButton + button("Add", { main: true, key: "⏎" }),
    onSubmit: ({ form }) => {
      const text = form.elements.thing.value.trim();
      if (!text) { it.fail("Type a title, or paste a link, a DOI, an arXiv id or an ISBN."); return; }
      const options = { queue: form.elements.queue.checked, collections: chosen() };
      if (!looksAddable(text)) { it.close(text); pickMatch(text, options); return; }
      it.close(text);
      addThing(text, options);
    },
  });
  chosen = wireChips(it);
  it.find("input[name=thing]").select();
  const files = it.find("input[type=file]");
  it.find("[data-files]").addEventListener("click", () => files.click());
  it.find("[data-list]").addEventListener("click", () => { const [first] = chosen(); it.close(); openImport(first ?? ""); });
  files.addEventListener("change", () => {
    const options = { queue: it.form.elements.queue.checked, collections: chosen() }, picked = [...files.files];
    it.close();
    addFiles(picked, options);
  });
  return it.closed;
}

// A title or an ISBN can mean several works: the registries' matches, and you pick.
function pickMatch(words, options) {
  let answer = null, seq = 0;
  const it = openForm({
    title: "Which one?", width: 560, className: "identify",
    body: `<div class="inline"><input class="field" name="words" value="${esc(words)}" autocomplete="off" spellcheck="false" aria-label="Title or ISBN">
        ${button("Search", { attrs: "data-search" })}</div><div class="found" aria-live="polite">${BUSY}</div>`,
    foot: cancelButton + button("Add", { main: true, key: "⏎" }),
    onSubmit: () => {
      const typed = it.form.elements.words.value.trim();
      if (typed && typed !== words) { look(typed); return; }
      const picked = it.form.querySelector("input[name=match]:checked");
      if (!picked) { it.fail(answer?.matches?.length ? "Pick one of them." : "Search for another title first."); return; }
      const match = answer.matches[Number(picked.value)];
      it.close(true);
      if (match.doi) addThing(match.doi, { ...options, name: match.title }); else addRecord(match, options);
    },
  });
  async function look(typed) {
    const mine = ++seq;
    words = typed; answer = null;
    it.find(".found").innerHTML = BUSY;
    const found = await findMatches({ words: typed });
    if (mine !== seq || !it.el.isConnected) return;
    answer = found;
    it.find(".found").innerHTML = matchesNote(found) + (found.matches?.length ? matchesHtml(found.matches) : "");
  }
  it.find("[data-search]").addEventListener("click", () => look(it.form.elements.words.value.trim() || words));
  it.form.elements.words.focus();                  // (the window this one follows gives the focus back late)
  look(words);
}

// A record without a DOI has no address to add it by: it goes in as it is.
async function addRecord(match, { queue = false, collections = [] } = {}) {
  const items = [{ status: match.work_id ? "existing" : "new_stub", work_id: match.work_id, title: match.title, record: match.record }];
  for (const name of collections.length ? collections : [null]) {
    const answer = await post("/api/import/commit", { items, collection_name: name, queue, download_oa: false }).catch(() => ({ detail: `${APP} is not answering` }));
    if (answer.detail) { sayBad(`Could not add ${short(match.title)}. ${sentence(answer.detail)}`); return; }
  }
  say(`Added ${short(match.title)}. No free PDF was found; add one when you have it.`, 12000, { tone: "warn" });
  loadSidebar();
  search();
}

export function addThing(thing, { queue = false, collections = [], name = thing } = {}) {
  sayBusy(`Adding ${short(name)}. Looking for its PDF …`);
  return follow(post("/api/add", { thing, queue, collections }), `${short(name)}. Looking for its PDF`, { collections,
    failed: (why) => sayBad(`Could not add ${short(name)}. ${why}`,
      [{ label: "Edit the link", run: () => openAddPaper({ thing, queue, collections }) }]),
  });
}

// One at a time, so that what is said stays readable. Returns how many went in.
export async function addFiles(files, { queue = false, collections = [] } = {}) {
  let added = 0;
  const failures = [];
  for (const [n, file] of files.entries()) {
    const label = `${file.name}${files.length > 1 ? `, ${n + 1} of ${files.length}` : ""}`;
    sayBusy(`Adding ${label} …`);
    const to = `${collections.length ? `&to=${encodeURIComponent(collections.join(","))}` : ""}${queue ? "&queue=true" : ""}`;
    const upload = fetch(`/api/upload?name=${encodeURIComponent(file.name)}${to}`, {
      method: "POST", headers: { "X-Refs": "1", "Content-Type": "application/pdf" }, body: file,
    }).then((response) => response.json());
    const ok = await follow(upload, label, { collections,
      failed: (why) => { failures.push(`${file.name}: ${why}`); sayBad(`Could not add ${file.name}. ${why}`); } });
    if (ok) added += 1;
  }
  if (files.length > 1) {
    const into = collections.length ? ` to ${collections.join(", ")}` : "";
    say(`Added ${added} of ${count(files.length, "PDF")}${into}.${failures.length ? ` ${failures[0]}` : ""}`, 12000,
        { tone: failures.length ? "warn" : "ok" });
  }
  return added;
}

// --- following what the server does ----------------------------------------------------------------

// Adding and reading run in the background on the server: say how long it has taken
// while it does, what came of it, and plainly when contact is lost. `start` is a
// promise of { job } or { message }; `label` is what is being added, or read.
// `failed(why)` says a failure another way. Resolves to whether it worked.
export async function follow(start, label, { verb = "adding", keepId = null, collections = [], failed = null } = {}) {
  const doing = `${verb[0].toUpperCase()}${verb.slice(1)} ${label}`;
  const bad = failed ?? ((why) => sayBad(why || `${doing} did not work, and ${APP} does not say why.`));
  let ok = false;
  try {
    const begun = await start;
    if (begun.message) {                                    // already in the library, say
      say(sentence(begun.message), 9000);
      ok = true;
    } else if (!begun.job) {
      bad(sentence(typeof begun.detail === "string" ? begun.detail : "") || `${APP} could not start.`);
      return false;
    } else {
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, 1200));
        const job = await get(`/api/job/${begun.job}`);
        if (job.state === "running") {
          sayBusy(`${doing}${job.message ? ` (${job.message})` : ""}, ${job.seconds} s.`);
          continue;
        }
        ok = job.state === "done";
        if (ok) sayAdded(job, collections); else bad(sentence(job.message));
        break;
      }
    }
  } catch {
    sayBad(`${APP} stopped answering while ${verb} ${label}.${
      verb === "adding" ? ` If the PDF was saved, it is in ${state.library}.` : ""}`);
  }
  loadSidebar();
  search(keepId);
  return ok;
}

function sayAdded(job, collections) {
  const { work } = job;
  if (!work) { say(sentence(job.message) || "Done.", 12000); return; }
  const into = collections.length ? ` to ${collections.join(", ")}` : "";
  const problem = !work.has_pdf ? " No free PDF was found; add one when you have it." : work.review ? ` Check its details: ${APP} is not sure of them.` : "";
  say(`Added ${work.label}${into}.${problem}`, 12000, { tone: problem ? "warn" : "ok",
    actions: [{ label: "Show", run: () => openPaper(work.id) }] });
}

// --- dropped on the window, or pasted into it ------------------------------------------------------

const ADDABLE = /^(https?:\/\/\S+|(doi:\s*)?10\.\d{4,9}\/\S+|(arxiv:\s*)?\d{4}\.\d{4,5}(v\d+)?|w\d{4,5}|pmid:?\s*\d{4,9})$/i;
export const looksAddable = (text) => ADDABLE.test(text.trim());

const hasFiles = (event) => [...(event.dataTransfer?.types ?? [])].includes("Files");

function dropWords(event) {
  const items = [...(event.dataTransfer.items ?? [])].filter((i) => i.kind === "file");
  const pdfs = items.filter((i) => i.type === "application/pdf").length;
  if (event.target.closest?.("#appendices")) {
    return ["Drop to add as an appendix", "The PDF becomes part of the paper you are looking at."];
  }
  // Some browsers do not say what is being dragged until it is dropped.
  const what = pdfs ? count(pdfs, "PDF") : items.length > 1 ? count(items.length, "file") : "it";
  const { collection, library } = state;
  return [`Drop to add ${what}${collection ? ` to ${collection}` : ""}`,
    `${pdfs === 1 ? "It is" : "They are"} saved in ${library || "your library folder"} with ${
      pdfs === 1 ? "a tidy name" : "tidy names"}. A .bib or RIS file opens the import window.`];
}

export function wireAdding() {
  const veil = document.createElement("div");
  veil.id = "drop";
  veil.hidden = true;
  veil.innerHTML = `<div><strong></strong><p></p></div>`;
  document.body.append(veil);
  const hide = () => { veil.hidden = true; };

  window.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    const [title, more] = dropWords(event);
    const strong = veil.querySelector("strong");
    if (veil.hidden || strong.dataset.title !== title) {
      const { collection } = state;
      strong.dataset.title = title;
      strong.innerHTML = collection && title.endsWith(collection)
        ? `${esc(title.slice(0, -collection.length))}${projectIcon(collection, 20)}${esc(collection)}` : esc(title);
      veil.querySelector("p").textContent = more;
    }
    veil.hidden = false;
  });
  window.addEventListener("dragleave", (event) => { if (!event.relatedTarget) hide(); });
  window.addEventListener("drop", async (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    hide();
    const files = [...event.dataTransfer.files], { collection } = state;
    const pdfs = files.filter((f) => /\.pdf$/i.test(f.name));
    const list = files.find((f) => /\.(bib|ris)$/i.test(f.name));
    if (!pdfs.length && !list) { say(`${APP} takes PDFs, and .bib or RIS files.`, 6000, { tone: "warn" }); return; }
    if (pdfs.length && state.currentWork && event.target.closest?.("#appendices")) {
      uploadAppendices(pdfs, state.currentWork.id);
      return;
    }
    if (pdfs.length) await addFiles(pdfs, { collections: collection ? [collection] : [] });
    if (list) openImportFile(list, collection ?? "");
  });

  document.addEventListener("paste", (event) => {
    if (event.target.matches?.("input, textarea, select") || dialogOpen()) return;
    const text = (event.clipboardData?.getData("text") ?? "").trim();
    if (!looksAddable(text)) return;
    event.preventDefault();
    openAddPaper({ thing: text });
  });
}
