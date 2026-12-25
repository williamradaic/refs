// Moving or copying PDFs into a folder.

import { $, esc, get, say } from "./api.js";
import { search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- file to… / copy to… --------------------------------------------------------------------------------

// A filter box over every folder refs knows (where PDFs already are, and the
// folders above them). Type words of the path; ↑/↓ choose, Enter files.
// A new folder: Tab (or "+" on a folder) fills in that folder's path, then
// type the new name after it; the first choice becomes "new folder …".
// `paths` are one or many PDFs; `mode` is "move" (file to…) or "copy" (copy
// to…: the originals stay put).
state.folderList = null;
export let picker = { paths: [], mode: "move", box: null, at: 0, onPick: null };

// `onPick(folder, create)`: what choosing a folder does, when it is not filing
// library PDFs (the downloads view takes files in from outside the library).
export async function openPicker(paths, mode = "move", box = null, onPick = null) {
  box ??= [...$("detail").querySelectorAll(".picker")].find((el) => el.dataset.for === paths[0]);
  if (!box) return;
  picker = { paths, mode, box, at: 0, onPick };
  // The box takes the keyboard at once, before the folder list has loaded:
  // otherwise quick typing would land on the page's single-key shortcuts.
  const what = paths.length > 1 ? `${paths.length} PDFs` : "";
  const verb = mode === "copy" ? `copy ${what} into` : `file ${what} into`;
  box.innerHTML = `<input class="pick" placeholder="${verb}: type to find a folder; Tab, then a name, for a new one" spellcheck="false" autocomplete="off">
    <div class="choices"><div class="where">loading folders …</div></div>`;
  const input = box.querySelector("input");
  input.focus();
  state.folderList ??= (await get("/api/folders")).folders;
  input.addEventListener("input", () => { picker.at = 0; drawPicker(); });
  input.addEventListener("keydown", (event) => {
    const choices = [...box.querySelectorAll(".choice")];
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      picker.at = Math.max(0, Math.min(choices.length - 1, picker.at + (event.key === "ArrowDown" ? 1 : -1)));
      drawPicker();
    } else if (event.key === "Tab" && choices[picker.at] && choices[picker.at].dataset.create !== "1") {
      event.preventDefault();
      pickerInside(choices[picker.at].dataset.folder);
    } else if (event.key === "Enter" && choices[picker.at]) {
      const choice = choices[picker.at];
      pickerChoose(choice.dataset.folder, choice.dataset.create === "1");
    }
  });
  drawPicker();
  input.focus();
}

export function pickerChoose(folder, create) {
  if (picker.onPick) picker.onPick(folder, create);
  else fileTo(picker.paths, folder, picker.mode, create);
}

// Fill the box with a folder's path and a slash: what follows is a new folder's name.
export function pickerInside(folder) {
  const input = picker.box.querySelector("input");
  input.value = folder + "/";
  input.focus();
  picker.at = 0;
  drawPicker();
}

function drawPicker() {
  const box = picker.box, input = box.querySelector("input");
  const typed = input.value.trim();
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = state.folderList.filter((f) => words.every((w) => f.toLowerCase().includes(w))).slice(0, 14);
  // A path with a slash that is not a folder yet can be created (the server
  // checks it: inside the scanned folders, not a managed one).
  const asPath = typed.replace(/\/+$/, "");
  const known = new Set(state.folderList);
  const offerNew = typed.includes("/") && !/\s/.test(asPath) && asPath && !known.has(asPath)
    && !asPath.split("/").some((part) => !part || part.startsWith("."));
  // A first folder every choice shares ("phd/") says nothing: leave it out.
  const first = state.folderList[0]?.split("/")[0];
  const shared = first && state.folderList.every((f) => f.startsWith(first + "/")) ? first.length + 1 : 0;
  const rows = [];
  if (offerNew) {
    rows.push(`<div class="choice new" data-folder="${esc(asPath)}" data-create="1">+ new folder ${esc(asPath)}</div>`);
  }
  for (const f of hits) {
    rows.push(`<div class="choice" data-folder="${esc(f)}"><span>${esc(f.slice(shared))}</span>` +
      `<button class="act inside" data-inside="1" title="a new folder inside this one (Tab)">+</button></div>`);
  }
  picker.at = Math.min(picker.at, Math.max(0, rows.length - 1));
  box.querySelector(".choices").innerHTML = rows.map((r, n) =>
    n === picker.at ? r.replace('class="choice', 'class="choice at') : r).join("")
    || `<div class="where">no folder matches${typed.includes("/") ? "" : " (for a new one: Tab on a folder, or type a path with /)"}</div>`;
}

async function fileTo(paths, folder, mode = "move", create = false) {
  const copying = mode === "copy";
  const response = await fetch("/api/file-many", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ paths, folder, mode, create }) });
  const result = await response.json();
  if (!response.ok) { say(result.detail ?? (copying ? "could not copy" : "could not move")); return; }
  state.folderList = null;                          // a new folder, or the new location, may add one
  const done = result.done, refused = result.refused;
  if (!done.length) { say(`nothing ${copying ? "copied" : "filed"}: ${refused[0]?.why ?? "?"}`, 9000); return; }
  // Marked papers that moved now live at their new path (a later copy to… needs it).
  if (!copying) {
    const moved = new Map(done.map((d) => [d.from, d.to]));
    for (const item of state.marked.values()) {
      for (const loc of item.locations) if (moved.has(loc.path)) loc.path = moved.get(loc.path);
    }
  }
  state.lastFiled = done.length;
  const what = done.length === 1 ? done[0].to.split("/").pop() : `${done.length} PDFs`;
  const left = refused.length ? `; ${refused.length} left where they were (${refused[0].why})` : "";
  say(`${copying ? "copied" : "filed"} ${what} into ${result.folder}${left}. u: undo`
      + (copying ? " (trashes the copies)" : ""), 12000);
  picker.box?.replaceChildren();
  loadSidebar();
  search(state.items[state.selected]?.id ?? null);
}
