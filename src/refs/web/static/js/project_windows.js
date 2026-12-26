// The window that makes a project, or changes one, and the window that chooses
// which ones the sidebar shows.

import { esc, get, post, say, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { APP } from "./brand.js";
import { keptBib } from "./cite.js";
import { openDialog } from "./dialog.js";
import { search } from "./list.js";
import { showCollection } from "./menus.js";
import { closePicker, drawLook, lookOf, openPicker, projectIcon } from "./projects.js";
import { byPlace, foldsFollow, hideCollections, loadSidebar, pinCollections } from "./sidebar.js";
import { state } from "./state.js";

const all = () => Object.values(state.collectionInfo ?? {});
const find = (name) => state.collectionInfo?.[name];
const sentence = (text) => { const t = String(text); return t[0].toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? "" : "."); };

// A name as refs stores it, "Two Sided" as "two-sided": clean_name() in collection.py.
const storedName = (text) => text.trim().replace(/^#+/, "").split("/")
  .map((part) => part.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "")).join("/");

// --- a new project, or the details of one ----------------------------------------------------------

const field = (name, label, { value = "", hint = "", help = "", choose = "", lead = "", locked = false } = {}) =>
  `<div class="pfield"><label for="pf-${name}">${label}</label>
    <div class="pfieldrow">${lead}<input class="field" id="pf-${name}" name="${name}" type="text" value="${esc(value ?? "")}" placeholder="${esc(hint)}"
      autocomplete="off" spellcheck="false"${help ? ` aria-describedby="ph-${name}"` : ""}${locked ? " readonly" : ""}>${
      choose ? `<button type="button" class="btn" data-choose="${name}" data-kind="${choose}">Choose…</button>` : ""}</div>
    ${help ? `<p class="small dim" id="ph-${name}">${help}</p>` : ""}</div>`;

// openProject({ name }) makes one ("bets/" starts a part of bets);
// openProject({ name, edit: true }) changes one. Resolves to its name once
// saved, or null.
export async function openProject({ name = "", edit = false } = {}) {
  const old = edit ? find(name) : null;
  if (edit && !old) return null;
  const parent = name.includes("/") ? name.slice(0, name.lastIndexOf("/")) : null;       // a part, and what it is in
  // Its look: what it has, or what the server would give it. `picked` holds your choices.
  // For a part that is what its project has.
  let look = parent ? { ...lookOf(parent) } : old ? { ...old } : await get("/api/collections/default-look");
  const picked = {};
  const shownLook = () => Object.fromEntries(["icon", "color"].flatMap((key) => {
    const own = picked[key] ?? (old?.[`${key}_chosen`] ? old[key] : "");
    return [[key, own || look[key]], [`${key}_chosen`, Boolean(own)]];
  }));

  const lead = `<button type="button" class="btn lookbutton" data-look aria-label="Icon and color" title="Icon and color">${drawLook(shownLook())}</button>`;
  const example = "platform-fees", place = `Research/${example}/readings`;
  const nameHelp = old?.implicit ? "It has the name of its folder. To rename it, rename the folder."
    : edit ? "Its papers follow a new name." : parent ? "" : `A / makes a part, as in ${example}/lit.`;
  const body = `${field("name", "Name", { value: name, hint: example, lead, help: nameHelp, locked: old?.implicit })}
    ${field("folder", "Folder, optional", { value: old?.folder, hint: place, choose: "folder" })}
    <div data-with-folder${old?.folder ? "" : " hidden"}>
      <label class="check"><input type="checkbox" name="make_folder"> <span>Make this folder if it is not there</span></label>
      <label class="check"><input type="checkbox" name="shared"${old?.shared ? " checked" : ""}> <span>The folder is shared with coauthors</span></label>
    </div>
    ${field("bib_file", ".bib file, optional", { value: old?.bib_file, hint: `~/research/${example}/refs.bib`, choose: "bib",
      help: `${APP} learns your citation keys there.` })}
    <div data-with-bib${old?.bib_file ? "" : " hidden"}>
      <label class="check"><input type="checkbox" name="bib_live"${old?.bib_live ? " checked" : ""} aria-describedby="ph-bib_live"> <span>Keep it up to date</span></label>
      <p class="small dim" id="ph-bib_live">New papers are added, and entries ${APP} wrote follow their record. What you wrote or edited is never changed.</p>
      ${old?.bib_problem ? `<p class="small bad">${esc(`Not up to date: ${old.bib_problem}.`)}</p>` : ""}
    </div>
    <p class="bad" role="alert" data-bad hidden></p>`;

  return new Promise((done) => {
    let saved = null, asked = 0;
    const root = openDialog({
      title: edit ? `Edit ${name}` : `New ${parent ? "part" : "project"}`, body, width: 440,
      foot: `<span class="space"></span><button type="button" class="btn" data-close>Cancel <kbd>esc</kbd></button>
        <button type="button" class="btn main" data-save>${edit ? "Save" : "Create"} <kbd>⏎</kbd></button>`,
      onClose: () => { closePicker(); done(saved); },
    });
    root.addEventListener("keydown", (event) => {
      event.stopPropagation();                      // the page's own keys
      if (event.key === "Enter" && event.target.matches("input")) { event.preventDefault(); save(); }
    });
    const $f = (n) => root.querySelector(`[name="${n}"]`);
    const bad = (text) => { const p = root.querySelector("[data-bad]"); p.textContent = text; p.hidden = !text; };
    const redraw = () => { const b = root.querySelector("[data-look]"); if (b) b.innerHTML = drawLook(shownLook()); };
    // The icon a name suggests, as you type it.
    async function suggest() {
      if (edit) return;
      const mine = ++asked;
      const found = await get(`/api/collections/default-look?name=${encodeURIComponent($f("name").value.trim())}`);
      if (mine !== asked) return;
      look = found;
      redraw();
    }
    let wait = null;
    root.addEventListener("input", (event) => {
      bad("");
      if (event.target.name === "name") { clearTimeout(wait); wait = setTimeout(suggest, 150); }
      if (event.target.name === "bib_file") root.querySelector("[data-with-bib]").hidden = !event.target.value.trim();
      if (event.target.name === "folder") root.querySelector("[data-with-folder]").hidden = !event.target.value.trim();
    });
    root.addEventListener("click", async (event) => {
      const b = event.target.closest("button");
      if (!b) return;
      if (b.dataset.save !== undefined) save();
      else if (b.dataset.look !== undefined) {
        openPicker(b, edit ? name : storedName($f("name").value), { look: shownLook, set: (change) => {
          Object.assign(picked, change);
          redraw();
        } });
      } else if (b.dataset.choose) {
        const answer = await post("/api/settings/folder", { kind: b.dataset.kind,
          prompt: b.dataset.kind === "bib" ? "The .bib file" : "Its folder" });
        if (answer.error || answer.detail) bad(answer.error ?? answer.detail);
        if (answer.path) {
          const input = $f(b.dataset.choose);
          input.value = answer.short;
          input.dispatchEvent(new Event("input", { bubbles: true }));
        }
      }
    });
    if (!old?.implicit) { $f("name").focus(); $f("name").setSelectionRange(edit ? 0 : name.length, name.length); }

    let busy = false;
    async function save() {
      if (busy) return;
      busy = true;
      try { if (await send()) root.close("saved"); } finally { busy = false; }
    }
    async function send() {
      const value = (n) => $f(n).value.trim();
      const called = value("name");
      if (!called || called.endsWith("/")) { bad("Give it a name."); $f("name").focus(); return false; }
      // Said before anything is saved: the details go first, then the name.
      const clean = storedName(called);
      if ((!edit || clean !== name) && find(clean)) { bad(`${clean} exists already.`); $f("name").focus(); return false; }
      const folder = value("folder");
      const body = { name: edit ? name : called,
        folder: edit ? folder : folder || null, bib_file: value("bib_file"),
        bib_live: Boolean(value("bib_file")) && $f("bib_live").checked,
        make_folder: Boolean(folder) && $f("make_folder").checked, shared: Boolean(folder) && $f("shared").checked };
      Object.assign(body, picked);
      const answer = await post("/api/collections/new", body);
      if (answer.detail) { bad(sentence(answer.detail)); return false; }
      saved = answer.name;
      if (edit && clean !== name) {
        const moved = await post("/api/collections/rename", { old: name, new: clean });
        if (moved.detail) { loadSidebar(); bad(sentence(moved.detail)); return false; }
        saved = moved.name;
        foldsFollow(name, saved);
      }
      const unwatched = answer.entry.folder && !answer.watched ? ` ${APP} does not watch its folder.` : "";
      const kept = answer.bib && (answer.bib.problem || answer.bib.added.length || answer.bib.updated.length || answer.bib.clashes.length)
        ? ` ${keptBib(answer.bib, answer.entry.bib_file)}` : "";
      say(`${edit ? "Saved" : "Made"} ${saved}.${unwatched}${kept}`, 8000);
      state.collectionList = null;
      const here = state.collection;               // is this one, or a part of it, in the list now?
      if (edit && here && (here === name || here.startsWith(name + "/"))) state.collection = saved + here.slice(name.length);
      await loadSidebar();
      if (edit) search(state.items[state.selected]?.id ?? null);
      else showCollection(saved);
      return true;
    }
  });
}

// --- which ones the sidebar shows --------------------------------------------------------------------

const day = (t) => (t ? new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }) : "");

// Every project, to show, hide or pin many at once. Each change
// is made, and saved, as you make it.
export function openChooser() {
  let typed = "";
  const root = openDialog({
    title: "Projects in the sidebar", width: 620,
    body: `<div class="choosebar"><input type="search" class="field text choosefind" placeholder="Filter" aria-label="Filter" autocomplete="off" spellcheck="false">
        <span class="choosebulk"></span></div>
      <div class="choosebox"></div>
      <p class="small dim">A hidden project keeps its papers, and search still finds it. Pinned ones are listed first.</p>`,
    foot: `<span class="space"></span><button type="button" class="btn main" data-close>Done <kbd>esc</kbd></button>`,
  });
  root.addEventListener("keydown", (event) => event.stopPropagation());        // the page's own keys
  const box = root.querySelector(".choosebox");

  // Each project followed by its parts, but for those the filter leaves out.
  const rows = () => all().filter((c) => !c.name.includes("/")).sort(byPlace)
    .flatMap((c) => [c, ...all().filter((p) => p.name.startsWith(c.name + "/")).sort(byPlace)]).filter((c) => c.name.includes(typed));
  const empty = () => all().filter((c) => !c.works && !c.hidden && !c.name.includes("/"));

  function redraw() {
    const kept = document.activeElement?.dataset?.at, top = box.scrollTop;
    const hidden = all().filter((c) => c.hidden).length;
    const bulk = (key, n, label) => n ? `<button type="button" class="btn" data-bulk="${key}">${label}</button>` : "";
    root.querySelector(".choosebulk").innerHTML = bulk("empty", empty().length, `Hide ${empty().length} empty`)
      + bulk("all", hidden, `Show all`);
    const list = rows(), shown = list.filter((c) => !c.hidden).length;
    box.innerHTML = list.length ? `<table class="choose">
      <thead><tr><th><input type="checkbox" data-group="1" data-at="g" aria-label="Show all of them"${
        shown === list.length ? " checked" : ""}></th><th scope="col">Project</th><th scope="col" class="num">Papers</th>
        <th scope="col">Last added</th><th scope="col"><span class="sr-only">Pinned</span></th></tr></thead>
      <tbody>${list.map((c) => {
        const depth = c.name.split("/").length - 1, id = `choose-${c.name}`;
        return `<tr class="${c.hidden ? "off" : ""}"><td><input type="checkbox" id="${esc(id)}" data-show="${esc(c.name)}" data-at="s${esc(c.name)}"${
          c.hidden ? "" : " checked"}></td>
          <td><label for="${esc(id)}" style="padding-left: ${depth * 22}px">${projectIcon(c.name)}<span>${
            esc(depth ? c.name.split("/").slice(1).join("/") : c.name)}</span></label></td>
          <td class="num">${c.works}</td><td>${esc(day(c.used_at))}</td>
          <td><button type="button" class="pin" data-pin="${esc(c.name)}" data-at="p${esc(c.name)}" aria-pressed="${Boolean(c.pinned)}"
            aria-label="Pin ${esc(c.name)} to the top">${c.pinned ? "Pinned" : "Pin"}</button></td></tr>`;
      }).join("")}</tbody></table>` : `<p class="small dim">${typed ? `Nothing is called ${esc(typed)}.` : "No projects yet."}</p>`;
    const every = box.querySelector("[data-group]");
    if (every) every.indeterminate = shown > 0 && shown < list.length;
    box.scrollTop = top;
    if (kept) [...box.querySelectorAll("[data-at]")].find((el) => el.dataset.at === kept)?.focus({ preventScroll: true });
  }
  // Shown at once; the server is told one change after another.
  let line = Promise.resolve();
  function hide(names, hidden) {
    const prev = new Map(names.map((n) => [n, find(n)?.hidden]));
    for (const n of names) if (find(n)) find(n).hidden = hidden;
    redraw();
    line = line.then(async () => {
      await hideCollections(names, hidden);
      if (root.open) redraw();
    }).catch(() => {
      for (const [n, was] of prev) if (find(n)) find(n).hidden = was;
      if (root.open) redraw();
      sayBad(NOT_ANSWERING);
    });
  }
  root.addEventListener("input", (event) => {
    if (event.target.matches(".choosefind")) { typed = event.target.value.trim().toLowerCase(); redraw(); }
  });
  root.addEventListener("change", (event) => {
    const el = event.target;
    if (el.dataset.show) hide([el.dataset.show], !el.checked);
    else if (el.dataset.group) hide(rows().filter((c) => Boolean(c.hidden) === el.checked).map((c) => c.name), !el.checked);
  });
  root.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (b?.dataset.pin) {
      const name = b.dataset.pin, entry = find(name);
      if (!entry) return;
      const was = entry.pinned, on = !was;
      line = line.then(async () => {
        const done = pinCollections([name], on);
        redraw();
        await done;
        if (root.open) redraw();
      }).catch(() => {
        if (find(name)) find(name).pinned = was;
        if (root.open) redraw();
        sayBad(NOT_ANSWERING);
      });
    }
    else if (b?.dataset.bulk === "all") hide(all().filter((c) => c.hidden).map((c) => c.name), false);
    else if (b?.dataset.bulk) hide(empty().map((c) => c.name), true);
  });
  redraw();
  root.querySelector(".choosefind").focus();
  return root;
}
