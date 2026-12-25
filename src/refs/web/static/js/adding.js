// Adding papers: the window for a link or an identifier, PDFs dropped on the
// page, links pasted into it, and what refs says while it works on them.

import { $, esc, get, post } from "./api.js";
import { button, cancelButton, chooser, dialogOpen, openDialog } from "./dialog.js";
import { openImport, openImportFile } from "./importer.js";
import { say, sayBad, sayBusy } from "./messages.js";
import { count, fileName, page, show } from "./page.js";
import { projectName, projectRows, projects } from "./pickers.js";

// --- choosing projects inside a form: chips, with a list while you type ------------------------

export function projectChips(names = []) {
  return `<div class="chipbox field">${names.map(chip).join("")}<input autocomplete="off" spellcheck="false"
    aria-label="Projects and courses" placeholder="${names.length ? "" : "a project or course, optional"}"></div>
    <div class="choices small" hidden></div>`;
}
const chip = (name) => `<span class="chip" data-name="${esc(name)}"><span class="icon">${page.projectIcon(name) ?? ""}</span>${esc(name)}<button
  type="button" aria-label="Take ${esc(name)} out" data-out>×</button></span>`;

// Wires the field in `dialog`; returns a function that gives the chosen names,
// a name typed but not yet turned into a chip included.
export function wireChips(dialog, { one = false } = {}) {
  const box = dialog.find(".chipbox"), input = box.querySelector("input"), list = box.nextElementSibling;
  let known = [];
  projects().then((all) => { known = all; if (!list.hidden) choices.draw(); }).catch(() => {});
  const names = () => [...box.querySelectorAll(".chip")].map((c) => c.dataset.name);
  const take = (name) => {
    if (one) for (const old of box.querySelectorAll(".chip")) old.remove();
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
      names().length && box.querySelector(".chip:last-of-type")?.remove();
    } else if (event.key === "Escape" && !list.hidden) {
      event.preventDefault(); list.hidden = true;   // closes the list, not the window
    }
  });
  box.addEventListener("click", (event) => {
    if (event.target.closest("[data-out]")) event.target.closest(".chip").remove();
    input.focus();
  });
  return () => [...new Set([...names(), projectName(input.value)].filter(Boolean))];
}

// --- the window ---------------------------------------------------------------------------------

// `thing` fills the field in: a link pasted into the page, or one to correct.
export function openAddPaper({ thing = "", collections = null, queue = false } = {}) {
  const into = collections ?? (page.state.collection ? [page.state.collection] : []);
  let chosen = null;
  const dialog = openDialog({
    title: "Add a paper", width: 480, name: "add",
    body: `<input class="field mono" name="thing" value="${esc(thing)}" autofocus autocomplete="off" spellcheck="false"
        aria-label="What to add" placeholder="A link, DOI, arXiv id or NBER number">
      <div class="row"><span class="label">Put it in</span><div class="grow">${projectChips(into)}</div></div>
      <label class="check"><input type="checkbox" name="queue"${queue ? " checked" : ""}> Put it on the queue</label>
      <p class="hint">You can also drop PDFs anywhere on the window, or paste a link into it.</p>
      <input type="file" accept=".pdf,application/pdf" multiple hidden>`,
    lead: button("Choose PDFs…", { attrs: "data-files" }) + button("Import a list…", { attrs: "data-list" }),
    foot: cancelButton() + button("Add", { main: true, key: "⏎" }),
    onSubmit: (form, it) => {
      const text = form.elements.thing.value.trim();
      if (!text) { it.fail("Paste a link, or type a DOI, an arXiv id or an NBER number."); return; }
      const options = { queue: form.elements.queue.checked, collections: chosen() };
      it.close(text);
      addThing(text, options);
    },
  });
  chosen = wireChips(dialog);
  dialog.find("input[name=thing]").select();
  const files = dialog.find("input[type=file]");
  dialog.find("[data-files]").addEventListener("click", () => files.click());
  dialog.find("[data-list]").addEventListener("click", () => { const [first] = chosen(); dialog.close(); openImport(first ?? ""); });
  files.addEventListener("change", () => {
    const options = { queue: dialog.form.elements.queue.checked, collections: chosen() }, picked = [...files.files];
    dialog.close();
    addFiles(picked, options);
  });
  return dialog.closed;
}

export function addThing(thing, { queue = false, collections = [] } = {}) {
  sayBusy(`Adding ${short(thing)}. Looking for its PDF …`);
  return follow(post("/api/add", { thing, queue, collections }), {
    doing: `Adding ${short(thing)}. Looking for its PDF`, collections,
    failed: (why) => sayBad(`Could not add ${short(thing)}. ${why}`,
      [{ label: "Edit the link", run: () => openAddPaper({ thing, queue, collections }) }]),
  });
}

// One at a time, so that what is said stays readable. Returns how many went in.
export async function addFiles(files, { queue = false, collections = [] } = {}) {
  let added = 0;
  const failures = [];
  for (const [n, file] of files.entries()) {
    const doing = `Adding ${file.name}${files.length > 1 ? ` (${n + 1} of ${files.length})` : ""}`;
    sayBusy(`${doing} …`);
    const to = `${collections.length ? `&to=${encodeURIComponent(collections.join(","))}` : ""}${queue ? "&queue=true" : ""}`;
    const upload = fetch(`/api/upload?name=${encodeURIComponent(file.name)}${to}`, {
      method: "POST", headers: { "X-Refs": "1", "Content-Type": "application/pdf" }, body: file,
    }).then((response) => response.json());
    const ok = await follow(upload, { doing, collections,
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

const short = (text) => (text.length > 60 ? `${text.slice(0, 57)}…` : text);

// --- following what the server does ----------------------------------------------------------------

const sentence = (text) => {
  const line = String(text ?? "").split("\n")[0].trim();
  return line ? line[0].toUpperCase() + line.slice(1) + (/[.!?…]$/.test(line) ? "" : ".") : "";
};

// Adding and reading run in the background on the server: say how long it has
// taken while it does, what came of it, and plainly when contact is lost.
// `start` is a promise of { job } or { message }. Resolves to whether it worked.
export async function follow(start, { doing = "Working", collections = [], failed = null, keep = null, lost = "" } = {}) {
  const bad = failed ?? ((why) => sayBad(why || "That did not work, and refs does not say why."));
  let ok = false;
  try {
    const begun = await start;
    if (begun.message) { say(sentence(begun.message), 9000); ok = true; }      // already in the library, say
    else if (!begun.job) { bad(sentence(typeof begun.detail === "string" ? begun.detail : "") || "refs could not start."); return false; }
    else {
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, 1200));
        const job = await get(`/api/job/${begun.job}`);
        if (job.state === "running") {
          sayBusy(`${doing}${job.message ? ` (${job.message})` : ""}, ${job.seconds} s.`);
          continue;
        }
        ok = job.state === "done";
        if (ok) sayAdded(job, collections);
        else bad(sentence(job.message));
        break;
      }
    }
  } catch {
    sayBad(lost || `refs stopped answering.${page.state.dump ? ` If the PDF was saved, it is in ${page.state.dump}.` : ""}`);
  }
  page.loadSidebar();
  page.search(keep);
  return ok;
}

function sayAdded(job, collections) {
  const { work } = job;
  if (!work) { say(sentence(job.message) || "Done.", 12000); return; }
  const into = collections.length ? ` to ${collections.join(", ")}` : "";
  const problem = !work.has_pdf ? " No free PDF was found; add one when you have it." : work.review ? " Check its details: refs is not sure of them." : "";
  say(`Added ${work.label}${into}.${problem}`, 12000, { tone: problem ? "warn" : "ok",
    actions: [{ label: "Show", run: () => page.open?.(work.id) }] });
}

// --- dropped on the window, or pasted into it ------------------------------------------------------

const ADDABLE = /^(https?:\/\/\S+|10\.\d{4,9}\/\S+|(arxiv:)?\d{4}\.\d{4,5}(v\d+)?|w\d{4,5})$/i;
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
  const { collection, dump } = page.state;
  return [`Drop to add ${what}${collection ? ` to ${collection}` : ""}`,
    `${pdfs === 1 ? "It is" : "They are"} saved in ${dump ? fileName(dump) : "your library folder"} with ${
      pdfs === 1 ? "a tidy name" : "tidy names"}. A .bib or RIS file opens the import window.`];
}

// `onAppendices(files)` takes PDFs dropped on a paper's appendices.
export function wireAdding({ onAppendices = null } = {}) {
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
      const { collection } = page.state;
      strong.dataset.title = title;
      strong.innerHTML = collection && title.endsWith(collection)
        ? `${esc(title.slice(0, -collection.length))}<span class="icon">${page.projectIcon(collection, 20) ?? ""}</span>${esc(collection)}` : esc(title);
      veil.querySelector("p").textContent = more;
    }
    veil.hidden = false;
  });
  window.addEventListener("dragleave", (event) => { if (!event.relatedTarget) hide(); });
  window.addEventListener("drop", async (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    hide();
    const files = [...event.dataTransfer.files], { collection } = page.state;
    const pdfs = files.filter((f) => /\.pdf$/i.test(f.name));
    const list = files.find((f) => /\.(bib|ris)$/i.test(f.name));
    if (!pdfs.length && !list) { say("refs takes PDFs, and .bib or RIS files.", 6000, { tone: "warn" }); return; }
    if (pdfs.length && onAppendices && event.target.closest?.("#appendices")) { onAppendices(pdfs); return; }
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
