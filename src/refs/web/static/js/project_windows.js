// The window that makes a project or course, or changes one, and the window that chooses
// which ones the sidebar shows.

import { esc, get, post, say, termRank } from "./api.js";
import { APP } from "./brand.js";
import { openDialog } from "./dialog.js";
import { search } from "./list.js";
import { showCollection } from "./menus.js";
import { closePicker, drawLook, lookOf, openPicker, projectIcon } from "./projects.js";
import { byPlace, hideCollections, loadSidebar, pinCollections, topName } from "./sidebar.js";
import { state } from "./state.js";

const all = () => Object.values(state.collectionInfo ?? {});
const find = (name) => state.collectionInfo?.[name];
const sentence = (text) => { const t = String(text); return t[0].toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? "" : "."); };

// A name as refs stores it, "Two Sided" as "two-sided": clean_name() in collection.py.
const storedName = (text) => text.trim().replace(/^#+/, "").split("/")
  .map((part) => part.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "")).join("/");

// --- a new project or course, or the details of one ----------------------------------------------

const field = (name, label, { value = "", hint = "", help = "", choose = "", lead = "", locked = false } = {}) =>
  `<div class="pfield"><label for="pf-${name}">${label}</label>
    <div class="pfieldrow">${lead}<input class="field" id="pf-${name}" name="${name}" type="text" value="${esc(value ?? "")}" placeholder="${esc(hint)}"
      autocomplete="off" spellcheck="false"${help ? ` aria-describedby="ph-${name}"` : ""}${locked ? " readonly" : ""}>${
      choose ? `<button type="button" class="btn" data-choose="${name}" data-kind="${choose}">Choose…</button>` : ""}</div>
    ${help ? `<p class="small dim" id="ph-${name}">${help}</p>` : ""}</div>`;

// openProject({ kind, name }) makes one ("bets/" starts a part of bets);
// openProject({ name, edit: true }) changes one. Resolves to its name once
// saved, or null.
export async function openProject({ kind = "project", name = "", edit = false } = {}) {
  const old = edit ? find(name) : null;
  if (edit && !old) return null;
  if (old) kind = old.kind;
  const parent = name.includes("/") ? topName(name) : null;      // a part: its look is its project's
  if (parent) kind = find(parent)?.kind ?? kind;
  const what = parent ? "part" : kind;
  // Its look: what it has, or what the server would give it. `picked` holds your choices.
  let look = parent ? lookOf(parent) : old ? { ...old } : await get(`/api/collections/default-look?kind=${kind}`);
  const picked = {};
  const shownLook = () => ({ ...look, kind, ...Object.fromEntries(Object.entries(picked).filter(([, v]) => v)),
    icon_chosen: picked.icon === undefined ? old?.icon_chosen : Boolean(picked.icon),
    color_chosen: picked.color === undefined ? old?.color_chosen : Boolean(picked.color) });

  const lead = parent ? `<span class="lookstill">${drawLook(look)}</span>`
    : `<button type="button" class="btn lookbutton" data-look aria-label="Icon and color" title="Icon and color">${drawLook(look)}</button>`;
  const example = kind === "course" ? "220a" : "platform-fees";
  const place = kind === "course" ? `phd/coursework/2026-fall/${example}/readings` : `phd/research/${example}/readings`;
  const kinds = edit && !parent ? `<div class="pfield"><span id="pf-kind">Kind</span><div class="seg" role="group" aria-labelledby="pf-kind">${
    ["project", "course"].map((k) => `<button type="button" data-kind-is="${k}" aria-pressed="${k === kind}">${
      k === "project" ? "Project" : "Course"}</button>`).join("")}</div></div>` : "";
  const nameHelp = old?.implicit ? "It has the name of its folder. To rename it, rename the folder."
    : edit ? "Its papers follow a new name." : parent ? "" : `A / makes a part, as in ${example}/lit.`;
  const body = `${field("name", "Name", { value: name, hint: example, lead, help: nameHelp, locked: old?.implicit })}
    ${kinds}
    <div data-term-field${kind === "course" ? "" : " hidden"}>${field("term", "Term, optional", { value: old?.term, hint: "2026-fall" })}</div>
    ${field("folder", "Folder, optional", { value: old?.folder, hint: place, choose: "folder" })}
    <div data-with-folder${old?.folder ? "" : " hidden"}>
      <label class="check"><input type="checkbox" name="make_folder"> <span>Make this folder if it is not there</span></label>
      <label class="check"><input type="checkbox" name="shared"${old?.shared ? " checked" : ""}> <span>The folder is shared with coauthors</span></label>
    </div>
    ${field("bib_file", ".bib file, optional", { value: old?.bib_file, hint: `~/research/${example}/refs.bib`, choose: "bib",
      help: `${APP} learns your citation keys there. It adds to it only when you ask.` })}
    <p class="bad" role="alert" data-bad hidden></p>`;

  return new Promise((done) => {
    let saved = null, asked = 0;
    const root = openDialog({
      title: edit ? `Edit ${name}` : `New ${what}`, body, width: 440,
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
      if (parent || (edit && kind === old.kind)) return;
      const mine = ++asked;
      const found = await get(`/api/collections/default-look?kind=${kind}&name=${encodeURIComponent($f("name").value.trim())}`);
      if (mine !== asked) return;
      look = edit ? { ...found, ...(old.icon_chosen ? { icon: old.icon } : {}), ...(old.color_chosen ? { color: old.color } : {}) } : found;
      redraw();
    }
    let wait = null;
    root.addEventListener("input", (event) => {
      bad("");
      if (event.target.name === "name" && !edit) { clearTimeout(wait); wait = setTimeout(suggest, 150); }
      if (event.target.name === "folder") root.querySelector("[data-with-folder]").hidden = !event.target.value.trim();
    });
    root.addEventListener("click", async (event) => {
      const b = event.target.closest("button");
      if (!b) return;
      if (b.dataset.save !== undefined) save();
      else if (b.dataset.look !== undefined) {
        openPicker(b, name, { look: shownLook, set: (change) => {
          Object.assign(picked, change);
          if (change.color === "") look = { icon: "graduation-cap", color: "gray" };      // only a course can
          redraw();
        } });
      } else if (b.dataset.kindIs) {
        kind = b.dataset.kindIs;
        for (const k of root.querySelectorAll("[data-kind-is]")) k.setAttribute("aria-pressed", String(k === b));
        root.querySelector("[data-term-field]").hidden = kind !== "course";
        suggest();
      } else if (b.dataset.choose) {
        const answer = await post("/api/settings/folder", { kind: b.dataset.kind,
          prompt: b.dataset.kind === "bib" ? "The .bib file" : "Its folder" });
        if (answer.error || answer.detail) bad(answer.error ?? answer.detail);
        if (answer.path) {
          const input = $f(b.dataset.choose);
          input.value = answer.path;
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
      const body = { name: edit ? name : called, kind, term: kind === "course" ? value("term") : "",
        folder: edit ? folder : folder || null, bib_file: value("bib_file"),
        make_folder: Boolean(folder) && $f("make_folder").checked, shared: Boolean(folder) && $f("shared").checked };
      if (!parent && !called.includes("/")) Object.assign(body, picked);
      const answer = await post("/api/collections/new", body);
      if (answer.detail) { bad(sentence(answer.detail)); return false; }
      saved = answer.name;
      if (edit && clean !== name) {
        const moved = await post("/api/collections/rename", { old: name, new: clean });
        if (moved.detail) { loadSidebar(); bad(sentence(moved.detail)); return false; }
        saved = moved.name;
      }
      const unwatched = answer.entry.folder && !answer.watched ? ` ${APP} does not watch its folder.` : "";
      say(`${edit ? "Saved" : "Made"} ${saved}.${unwatched}`, 8000);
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
const termName = (term) => { const [year, season] = String(term).split("-"); return season ? `${season[0].toUpperCase()}${season.slice(1)} ${year}` : term; };

// Every project and course, to show, hide or pin many at once. Each change
// is made, and saved, as you make it.
export function openChooser() {
  let typed = "";
  const root = openDialog({
    title: "Projects and courses in the sidebar", width: 620,
    body: `<div class="choosebar"><input type="search" class="field text choosefind" placeholder="Filter" aria-label="Filter" autocomplete="off" spellcheck="false">
        <span class="choosebulk"></span></div>
      <div class="choosebox"></div>
      <p class="small dim">A hidden project or course keeps its papers, and search still finds it. Pinned ones are listed first.</p>`,
    foot: `<span class="space"></span><button type="button" class="btn main" data-close>Done <kbd>esc</kbd></button>`,
  });
  root.addEventListener("keydown", (event) => event.stopPropagation());        // the page's own keys
  const box = root.querySelector(".choosebox");

  function groups() {
    const tops = all().filter((c) => !c.name.includes("/"));
    const courses = tops.filter((c) => c.kind === "course");
    const terms = [...new Set(courses.map((c) => c.term ?? ""))].sort((a, b) => termRank(b) - termRank(a));
    return [["Projects", tops.filter((c) => c.kind !== "course").sort(byPlace)],
      ...terms.map((t) => [t ? `Courses, ${termName(t)}` : "Courses", courses.filter((c) => (c.term ?? "") === t).sort(byPlace)])]
      .map(([title, list]) => [title, list.flatMap((c) => [c, ...all().filter((p) => p.name.startsWith(c.name + "/")).sort(byPlace)])
        .filter((c) => c.name.includes(typed))]).filter(([, list]) => list.length);
  }
  const past = () => {
    const courses = all().filter((c) => c.kind === "course" && c.term && !c.name.includes("/"));
    const newest = Math.max(...courses.map((c) => termRank(c.term)));
    return courses.filter((c) => termRank(c.term) < newest && !c.hidden);
  };
  const empty = () => all().filter((c) => !c.works && !c.hidden && !c.name.includes("/"));

  function redraw() {
    const kept = document.activeElement?.dataset?.at, top = box.scrollTop;
    const hidden = all().filter((c) => c.hidden).length;
    const bulk = (key, n, label) => n ? `<button type="button" class="btn" data-bulk="${key}">${label}</button>` : "";
    root.querySelector(".choosebulk").innerHTML = bulk("empty", empty().length, `Hide ${empty().length} empty`)
      + bulk("past", past().length, `Hide ${past().length} from past terms`) + bulk("all", hidden, `Show all`);
    box.innerHTML = groups().map(([title, list], g) => `<table class="choose">
      <thead><tr><th><input type="checkbox" data-group="${g}" data-at="g${g}" aria-label="Show all of ${esc(title)}"${
        list.every((c) => !c.hidden) ? " checked" : ""}></th><th scope="col">${esc(title)}</th><th scope="col" class="num">Papers</th>
        <th scope="col">Last added</th><th scope="col"><span class="sr-only">Pinned</span></th></tr></thead>
      <tbody>${list.map((c) => {
        const depth = c.name.split("/").length - 1, id = `choose-${c.name}`;
        return `<tr class="${c.hidden ? "off" : ""}"><td><input type="checkbox" id="${esc(id)}" data-show="${esc(c.name)}" data-at="s${esc(c.name)}"${
          c.hidden ? "" : " checked"}></td>
          <td><label for="${esc(id)}" style="padding-left: ${depth * 22}px">${depth ? "" : projectIcon(c.name)}<span>${
            esc(depth ? c.name.split("/").slice(1).join("/") : c.name)}</span></label></td>
          <td class="num">${c.works}</td><td>${esc(day(c.used_at))}</td>
          <td><button type="button" class="pin" data-pin="${esc(c.name)}" data-at="p${esc(c.name)}" aria-pressed="${Boolean(c.pinned)}"
            aria-label="Pin ${esc(c.name)} to the top">${c.pinned ? "Pinned" : "Pin"}</button></td></tr>`;
      }).join("")}</tbody></table>`).join("") || `<p class="small dim">${typed ? `Nothing is called ${esc(typed)}.` : "No projects or courses yet."}</p>`;
    groups().forEach(([, list], g) => {
      const shown = list.filter((c) => !c.hidden).length;
      box.querySelector(`[data-group="${g}"]`).indeterminate = shown > 0 && shown < list.length;
    });
    box.scrollTop = top;
    if (kept) [...box.querySelectorAll("[data-at]")].find((el) => el.dataset.at === kept)?.focus({ preventScroll: true });
  }
  // Shown at once; the server is told one change after another.
  let line = Promise.resolve();
  function hide(names, hidden) {
    for (const n of names) find(n).hidden = hidden;
    redraw();
    line = line.then(() => hideCollections(names, hidden));
  }
  root.addEventListener("input", (event) => {
    if (event.target.matches(".choosefind")) { typed = event.target.value.trim().toLowerCase(); redraw(); }
  });
  root.addEventListener("change", (event) => {
    const el = event.target;
    if (el.dataset.show) hide([el.dataset.show], !el.checked);
    else if (el.dataset.group) hide(groups()[el.dataset.group][1].filter((c) => Boolean(c.hidden) === el.checked).map((c) => c.name), !el.checked);
  });
  root.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (b?.dataset.pin) {
      const name = b.dataset.pin, on = !find(name).pinned;
      line = line.then(() => { const done = pinCollections([name], on); redraw(); return done; });
    }
    else if (b?.dataset.bulk === "all") hide(all().filter((c) => c.hidden).map((c) => c.name), false);
    else if (b?.dataset.bulk) hide((b.dataset.bulk === "past" ? past() : empty()).map((c) => c.name), true);
  });
  redraw();
  root.querySelector(".choosefind").focus();
  return root;
}
