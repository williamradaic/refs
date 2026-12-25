// The search bar, and adding papers by typing, pasting or dropping.

import { $, get, post, say } from "./api.js";
import { uploadAppendices } from "./appendices.js";
import { collectionOrder } from "./collections.js";
import { ICONS } from "./icons.js";
import { openImportFile } from "./importer.js";
import { search } from "./list.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { modCtx } from "./views.js";

// --- search bar, including "add" mode -------------------------------------------------

export function setAdding(on) {
  state.adding = on;
  $("prompt").innerHTML = on ? "+" : ICONS.search;
  $("qkey").hidden = on;
  $("q").value = on ? "" : state.query;
  setPlaceholder();
  if (on) $("q").focus();
}

function setPlaceholder() {
  $("q").placeholder = state.adding
    ? "add a paper: a URL, DOI, arXiv id or NBER number, then Enter; #220a puts it in a course (Tab completes)"
    : document.documentElement.dataset.window === "small" ? "Search" : "#220a   author:smith   tag:theory   year:2019";
}
document.addEventListener("refs:panels", setPlaceholder);       // the window changed its size

$("addbutton").addEventListener("click", () => setAdding(true));

let typing;
$("q").addEventListener("input", () => {
  if (state.adding) return;
  state.query = $("q").value.trim();
  clearTimeout(typing);
  typing = setTimeout(search, 120);        // wait for a pause in typing
});

$("q").addEventListener("keydown", async (event) => {
  if (event.key === "Escape") {
    if (state.adding) setAdding(false);
    else if ($("q").value) { $("q").value = ""; state.query = ""; search(); }
    $("q").blur();
  }
  if (event.key === "Enter") {
    if (!state.adding) {
      clearTimeout(typing);
      $("q").blur();
      if (state.query) search(null, "auto");
      return;
    }
    // #names are collections to put the paper in; the rest is what to add.
    const words = $("q").value.trim().split(/\s+/).filter(Boolean);
    const collections = words.filter((w) => w.length > 1 && w.startsWith("#")).map((w) => w.slice(1));
    const thing = words.filter((w) => !w.startsWith("#")).join(" ");
    if (!thing) return;
    const queue = event.shiftKey;
    setAdding(false); $("q").blur();
    say(`adding ${thing}${queue ? " to the queue" : ""}${collections.length ? " into #" + collections.join(" #") : ""} …`, 0);
    follow(post("/api/add", { thing, queue, collections }), thing);
  }
  // Tab after "#22" completes a collection: this term's courses first.
  if (event.key === "Tab" && state.adding) {
    const value = $("q").value, fragment = value.match(/#([^\s#]*)$/)?.[1];
    if (fragment == null) return;
    event.preventDefault();
    state.collectionList ??= (await get("/api/collections")).collections;
    const hits = collectionOrder(state.collectionList).filter((c) => c.name.startsWith(fragment.toLowerCase()));
    if (!hits.length) { say(`no collection starts with ${fragment}; a new name makes one`); return; }
    $("q").value = value.slice(0, value.length - fragment.length) + hits[0].name + " ";
    if (hits.length > 1) say(`also: ${hits.slice(1, 6).map((c) => "#" + c.name).join(" ")}`);
  }
  if (event.key === "ArrowDown") { event.preventDefault(); $("q").blur(); }
});

// --- following an "add" job -----------------------------------------------------------

// Adding / re-reading runs in the background on the server. Show elapsed time while it
// runs, the outcome when it ends, and say so plainly if contact is lost.
export async function follow(start, label, { verb = "adding", keepId = null } = {}) {
  try {
    const begun = await start;
    if (begun.message) { say(begun.message.split("\n")[0], 9000); return; }   // e.g. already in the library
    if (!begun.job) { say(begun.detail ?? "could not start", 9000); return; }
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const job = await get(`/api/job/${begun.job}`);
      if (job.state === "running") {
        say(`${verb} ${label} … ${job.message ? `${job.message} · ` : ""}${job.seconds}s`, 0);
        continue;
      }
      say((job.state === "failed" ? "failed: " : "") + (job.message.split("\n")[0] || job.state), 12000);
      break;
    }
  } catch {
    say(verb === "adding"
      ? `lost contact with refs while adding ${label}. The file, if saved, is in ${state.dump}.`
      : `lost contact with refs while ${verb} ${label}.`, 0);
  }
  loadSidebar(); search(keepId);
}

// --- adding by drop or paste ---------------------------------------------------------

// The brand, top left: back to all papers, with the search box emptied (the
// row selection for a batch stays). A ⌘-click still opens a new tab.
function goHome() {
  clearTimeout(typing);
  state.query = ""; state.collection = null; state.context = null; state.tag = null; state.view = "all";
  setAdding(false);
  markSidebar();
  search();
}
$("brand").addEventListener("click", (event) => {
  if (event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  goHome();
});

// A link, DOI, arXiv id or NBER number pasted anywhere (outside a text field)
// opens the add bar with it filled in; Enter confirms.
const LOOKS_ADDABLE = /^(https?:\/\/\S+|10\.\d{4,9}\/\S+|(arxiv:)?\d{4}\.\d{4,5}(v\d+)?|w\d{4,5})$/i;
document.addEventListener("paste", (event) => {
  if (event.target.matches?.("input, textarea, select")) return;
  const text = (event.clipboardData?.getData("text") ?? "").trim();
  if (!LOOKS_ADDABLE.test(text)) return;
  event.preventDefault();
  setAdding(true);
  $("q").value = text;
  say("press Enter to add it");
});

// Dragging files over the window (as opposed to dragging a column header).
const draggingFiles = (event) => [...(event.dataTransfer?.types ?? [])].includes("Files");
window.addEventListener("dragover", (event) => {
  if (!draggingFiles(event)) return;
  event.preventDefault();
  document.body.classList.add("dropping");
});
window.addEventListener("dragleave", (event) => {
  if (!event.relatedTarget) document.body.classList.remove("dropping");
});
window.addEventListener("drop", async (event) => {
  if (!draggingFiles(event)) return;
  event.preventDefault();
  document.body.classList.remove("dropping");
  const dropped = [...event.dataTransfer.files];
  const files = dropped.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
  const list = dropped.find((f) => /\.(bib|ris)$/i.test(f.name));
  if (!files.length && list) { openImportFile(list, state.collection ?? "", modCtx); return; }
  if (!files.length) { say("only PDF, .bib and .ris files can be added"); return; }
  if (event.target.closest?.("#appendices") && state.currentWork) { uploadAppendices(files, state.currentWork.id); return; }
  for (const file of files) {
    say(`adding ${file.name} …`, 0);
    const into = state.collection ? `&to=${encodeURIComponent(state.collection)}` : "";
    const upload = fetch(`/api/upload?name=${encodeURIComponent(file.name)}${into}`, {
      method: "POST", headers: { "X-Refs": "1", "Content-Type": "application/pdf" }, body: file,
    }).then((response) => response.json());
    await follow(upload, file.name);       // one at a time, so progress stays readable
  }
});
