// Projects and courses on the page: their icon and color, the "In" cell, the
// title over a project's papers, the window that makes or edits one, the icon
// and color picker, and the list that chooses which ones the sidebar shows.
//
// Every collection from the server has an icon and a color (looks.py). The
// colors are classes, pc-<color>, in css/projects.css; the drawings are in
// project-icons.js. Call initProjects(ctx) once; everything else reads the
// collections the sidebar was last drawn from (ctx.state.sidebar).

import { esc, get, post, say, termRank } from "./api.js";
import { openDialog } from "./dialog.js";
import { ICONS } from "./project-icons.js";

const HUES = ["Red", "Orange", "Amber", "Lime", "Green", "Teal", "Cyan", "Blue",
  "Indigo", "Violet", "Purple", "Magenta", "Pink", "Graphite"];
const SHADES = ["light", "", "dark"];
// [["red-light", "Red, light"], ["red", "Red"], …], as COLORS in looks.py.
const COLORS = HUES.flatMap((hue) => SHADES.map((shade) =>
  [hue.toLowerCase() + (shade && `-${shade}`), hue + (shade && `, ${shade}`)]));
const MANY = 4;            // so many icons after the first name, then "+2"

let ctx = { state: {} };
// ctx: { state, loadSidebar(), search(), showCollection(name),
//        hideCollections(names, hidden), pinCollections(names, pinned) }
export function initProjects(context) { ctx = context; }

const all = () => ctx.state.sidebar?.collections ?? [];
const topOf = (name) => name.split("/")[0];
const find = (name) => all().find((c) => c.name === name);
const lookOf = (name) => find(name) ?? find(topOf(name)) ?? { icon: "graduation-cap", color: "gray" };

// --- icons ---------------------------------------------------------------------------------

// Each drawing is in the page once; a list of a thousand papers points at it.
function sprite() {
  if (document.getElementById("project-icons")) return;
  const box = document.createElement("div");
  box.id = "project-icons";
  box.setAttribute("aria-hidden", "true");
  box.innerHTML = `<svg width="0" height="0">${Object.entries(ICONS).map(([name, [, bold, regular]]) =>
    `<symbol id="pi-${name}" viewBox="0 0 256 256"><path d="${bold}"/></symbol>` +
    `<symbol id="pi-${name}-l" viewBox="0 0 256 256"><path d="${regular}"/></symbol>`).join("")}</svg>`;
  document.body.append(box);
}

function draw({ icon, color }, size = 14) {
  sprite();
  return `<svg class="pi pc-${esc(color)}" width="${size}" height="${size}" aria-hidden="true">` +
    `<use href="#pi-${esc(icon)}${size >= 20 ? "-l" : ""}"/></svg>`;
}

// A project's icon in its color, a course's gray cap; a part has its project's.
export const projectIcon = (name, size = 14) => draw(lookOf(name), size);

// What the "In" column says: the first project or course, then an icon for
// each of the others. All the names are on hover. `names` as the server sends
// them: yours first, then the folders'.
export function inCell(names) {
  const tops = [...new Set((names ?? []).map(topOf))];
  if (!tops.length) return "";
  // "bets" is left out of the hover text when "bets/lit" is there: it says so.
  const every = names.filter((n) => !names.some((m) => m.startsWith(n + "/")));
  const [first, ...rest] = tops;
  const more = rest.length > MANY + 1 ? rest.slice(0, MANY) : rest;
  return `<span class="incell" title="${esc(every.join(", "))}">${projectIcon(first)}<span class="inname">${esc(first)}</span>` +
    (rest.length ? `<span class="inmore" role="img" aria-label="also in ${esc(rest.join(", "))}">${more.map((n) => projectIcon(n)).join("")}${
      more.length < rest.length ? `<span>+${rest.length - more.length}</span>` : ""}</span>` : "") + "</span>";
}

// The chip in the details, next to "In". A part has no icon: it follows its
// project's chip, and says only its own name there.
export function projectChip(name, attrs = "") {
  return `<a class="pchip" href="#c=${encodeURIComponent(name)}" title="${esc(name)}" ${attrs}>${projectIcon(name)}${esc(name)}</a>`;
}

// The title over a project's papers: icon, name and progress take its color,
// nothing else does. The icon is a button that opens the picker.
export function projectTitle(name, { read = 0, total = 0 } = {}) {
  const look = lookOf(name), of = `${read} of ${total} read`;
  return `<h1 class="ptitle pc-${esc(look.color)}"><button class="picon" type="button" data-project-look="${esc(topOf(name))}"
      aria-label="Icon and color of ${esc(topOf(name))}" title="Icon and color">${draw(look, 20)}</button><span>${esc(name)}</span></h1>` +
    (total ? `<span class="pprog pc-${esc(look.color)}"><span class="pbar" role="img" aria-label="${of}"><i style="width: ${
      Math.round(100 * read / total)}%"></i></span>${of}</span>` : "");
}

document.addEventListener("click", (event) => {
  const el = event.target.closest?.("[data-project-look]");
  if (el) openPicker(el, el.dataset.projectLook);
});

// --- the picker ------------------------------------------------------------------------------

let picker = null;                     // { box, anchor, close }

// Icon and color of the project or course `name`, under `anchor`. A click on
// one shows and saves it at once. With `use` ({ look, set(look), reset() }),
// it changes that instead: the window for a project that does not exist yet.
export function openPicker(anchor, name, use = null) {
  if (picker?.anchor === anchor) { picker.close(); return; }
  picker?.close();
  const box = document.createElement("div");
  box.className = "picker";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", "Icon and color");
  box.popover = "manual";
  (anchor.closest?.("dialog") ?? document.body).append(box);   // what is outside an open window is inert

  const now = () => use ? use.look() : lookOf(name);
  const chosen = () => { const l = now(); return l.icon_chosen || l.color_chosen; };
  const set = async (change) => { if (use) use.set(change); else await saveLook(name, change); mark(); };
  const cells = COLORS.map(([color, label], i) => `<button type="button" class="swatch pc-${color}" data-color="${color}"
      style="grid-area: ${i % 3 + 1} / ${Math.floor(i / 3) + 1}" title="${label}" aria-label="${label}"><i></i></button>`).join("");
  const icons = Object.entries(ICONS).map(([icon, [label]]) => `<button type="button" class="pickicon" data-icon="${icon}"
      title="${label}" aria-label="${label}">${draw({ icon, color: "now" }, 24)}</button>`).join("");
  box.innerHTML = `<h2 id="pickcolor">Color</h2><div class="swatches" role="group" aria-labelledby="pickcolor">${cells}</div>
    <h2 id="pickicon">Icon</h2><div class="pickicons" role="group" aria-labelledby="pickicon">${icons}</div>
    <div class="pickfoot"><button type="button" class="picklink" data-default>Use the default</button></div>`;

  // Show what is chosen; one button per group is in the tab order, arrows do the rest.
  function mark() {
    const look = now();
    box.querySelector(".pickicons").className = `pickicons pc-${look.color}`;
    for (const [key, value] of [["color", look.color], ["icon", look.icon]]) {
      const group = [...box.querySelectorAll(`[data-${key}]`)];
      const on = group.find((b) => b.dataset[key] === value);
      for (const b of group) {
        b.setAttribute("aria-pressed", String(b === on));
        b.tabIndex = b === (on ?? group[0]) ? 0 : -1;
      }
    }
    box.querySelector("[data-default]").disabled = !chosen();
  }
  box.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (!b) return;
    if (b.dataset.color) set({ color: b.dataset.color });
    else if (b.dataset.icon) set({ icon: b.dataset.icon });
    else set({ icon: "", color: "" });
  });
  box.addEventListener("keydown", (event) => {
    event.stopPropagation();                       // j, k, r … are the list's keys
    if (event.key === "Escape") { event.preventDefault(); close(); anchor.focus(); return; }
    const b = event.target, key = b.dataset.color ? "color" : b.dataset.icon ? "icon" : null;
    // Colors run down (light, regular, dark), icons across.
    const step = key && { ArrowLeft: key === "color" ? -3 : -1, ArrowRight: key === "color" ? 3 : 1,
      ArrowUp: key === "color" ? -1 : -12, ArrowDown: key === "color" ? 1 : 12 }[event.key];
    if (!step) return;
    event.preventDefault();
    const group = [...box.querySelectorAll(`[data-${key}]`)], to = group[group.indexOf(b) + step];
    if (to) { b.tabIndex = -1; to.tabIndex = 0; to.focus(); }
  });
  const outside = (event) => { if (!box.contains(event.target) && !anchor.contains(event.target)) close(); };
  function close() {
    document.removeEventListener("pointerdown", outside, true);
    window.removeEventListener("resize", close);
    box.remove();
    picker = null;
  }
  document.addEventListener("pointerdown", outside, true);
  window.addEventListener("resize", close);
  picker = { box, anchor, close };
  mark();
  box.showPopover();
  // Under the anchor, inside the window.
  const at = anchor.getBoundingClientRect(), { width, height } = box.getBoundingClientRect();
  box.style.left = `${Math.max(8, Math.min(at.left, innerWidth - width - 8))}px`;
  box.style.top = `${at.bottom + 6 + height > innerHeight - 8 ? Math.max(8, at.top - 6 - height) : at.bottom + 6}px`;
  (box.querySelector('[data-color][tabindex="0"]')).focus({ preventScroll: true });
}

// Show the new look everywhere at once, and tell the server.
async function saveLook(name, change) {
  const c = find(name);
  const before = c && { ...c };
  if (c && (change.icon || change.color)) {
    Object.assign(c, change, change.icon ? { icon_chosen: true } : {}, change.color ? { color_chosen: true } : {});
    repaint(name, before);
  }
  const answer = await post("/api/collections/look", { name, ...change });
  if (answer.detail) {
    if (c) { const tried = { ...c }; Object.assign(c, before); repaint(name, tried); }
    say(answer.detail, 8000);
    return;
  }
  if (c) {
    const was = { ...c };
    Object.assign(c, { icon: answer.icon, color: answer.color });
    if (change.icon === "") c.icon_chosen = false;
    if (change.color === "") c.color_chosen = false;
    repaint(name, was);
  }
}

// Redraw what shows this project: its parts look like it, so theirs too.
function repaint(name, was) {
  const c = find(name);
  if (was.icon === c.icon && was.color === c.color) return;
  for (const part of all()) if (part.name.startsWith(name + "/")) Object.assign(part, { icon: c.icon, color: c.color });
  ctx.redraw?.(name);
}

// --- a new project or course, or the details of one ----------------------------------------------

const field = (name, label, { value = "", hint = "", help = "", choose = "", lead = "", locked = false } = {}) =>
  `<div class="field"><label for="pf-${name}">${label}</label>
    <div class="fieldrow">${lead}<input id="pf-${name}" name="${name}" type="text" value="${esc(value ?? "")}" placeholder="${esc(hint)}"
      autocomplete="off" spellcheck="false"${help ? ` aria-describedby="ph-${name}"` : ""}${locked ? " readonly" : ""}>${
      choose ? `<button type="button" class="k" data-choose="${name}" data-kind="${choose}">Choose…</button>` : ""}</div>
    ${help ? `<p class="help" id="ph-${name}">${help}</p>` : ""}</div>`;

// openProject({ kind, name }) makes one ("bets/" starts a part of bets);
// openProject({ name, edit: true }) changes one. Resolves to its name once
// saved, or null.
export async function openProject({ kind = "project", name = "", edit = false } = {}) {
  const old = edit ? find(name) : null;
  if (edit && !old) return null;
  if (old) kind = old.kind;
  const parent = name.includes("/") ? topOf(name) : null;      // a part: its look is its project's
  if (parent) kind = find(parent)?.kind ?? kind;
  const what = parent ? "part" : kind;
  // Its look: what it has, or what the server would give it. `picked` holds your choices.
  let look = parent ? lookOf(parent) : old ? { ...old } : await get(`/api/collections/default-look?kind=${kind}`);
  const picked = {};
  const shownLook = () => ({ ...look, ...Object.fromEntries(Object.entries(picked).filter(([, v]) => v)),
    icon_chosen: picked.icon === undefined ? old?.icon_chosen : Boolean(picked.icon),
    color_chosen: picked.color === undefined ? old?.color_chosen : Boolean(picked.color) });

  const lead = parent ? `<span class="lookstill">${draw(look)}</span>`
    : `<button type="button" class="k lookbutton" data-look aria-label="Icon and color" title="Icon and color">${draw(look)}</button>`;
  const example = kind === "course" ? "220a" : "platform-fees";
  const place = kind === "course" ? `phd/coursework/2026-fall/${example}/readings` : `phd/research/${example}/readings`;
  const kinds = edit && !parent ? `<div class="field"><span id="pf-kind">Kind</span><div class="seg" role="group" aria-labelledby="pf-kind">${
    ["project", "course"].map((k) => `<button type="button" data-kind-is="${k}" aria-pressed="${k === kind}">${
      k === "project" ? "Project" : "Course"}</button>`).join("")}</div></div>` : "";
  const nameHelp = old?.implicit ? "It has the name of its folder. To rename it, rename the folder."
    : edit ? "Its papers follow a new name." : parent ? "" : `A / makes a part, as in ${example}/lit.`;
  const body = `${field("name", "Name", { value: name, hint: example, lead, help: nameHelp, locked: old?.implicit })}
    ${kinds}
    <div data-term${kind === "course" ? "" : " hidden"}>${field("term", "Term, optional", { value: old?.term, hint: "2026-fall" })}</div>
    ${field("folder", "Folder, optional", { value: old?.folder, hint: place, choose: "folder" })}
    <div data-with-folder${old?.folder ? "" : " hidden"}>
      <label class="tick"><input type="checkbox" name="make_folder"> <span>Make this folder if it is not there</span></label>
      <label class="tick"><input type="checkbox" name="shared"${old?.shared ? " checked" : ""}> <span>The folder is shared with coauthors</span></label>
    </div>
    ${field("bib_file", ".bib file, optional", { value: old?.bib_file, hint: `~/research/${example}/refs.bib`, choose: "bib",
      help: "refs learns the keys you use there. It adds to the file only when you ask it to." })}
    <p class="bad" role="alert" data-bad hidden></p>`;

  return new Promise((done) => {
    let saved = null, asked = 0;
    const win = openDialog({
      title: edit ? `Edit ${name}` : `New ${what}`, body, width: 440,
      actions: [{ label: "Cancel", key: "esc", cancel: true }, { label: edit ? "Save" : "Create", key: "⏎", main: true, submit: true }],
      onSubmit: save, onClose: () => { picker?.close(); done(saved); },
    });
    const root = win.root, $f = (n) => root.querySelector(`[name="${n}"]`);
    const bad = (text) => { const p = root.querySelector("[data-bad]"); p.textContent = text; p.hidden = !text; };
    const redraw = () => { const b = root.querySelector("[data-look]"); if (b) b.innerHTML = draw(shownLook()); };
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
      if (b.dataset.look !== undefined) {
        openPicker(b, name, { look: shownLook, set: async (change) => {
          Object.assign(picked, change);
          if (change.icon === "" && old) {          // back to the default: what would that be?
            look = await get(`/api/collections/default-look?kind=${kind}&name=${encodeURIComponent(old.name)}`);
          }
          redraw();
        } });
      } else if (b.dataset.kindIs) {
        kind = b.dataset.kindIs;
        for (const k of root.querySelectorAll("[data-kind-is]")) k.setAttribute("aria-pressed", String(k === b));
        root.querySelector("[data-term]").hidden = kind !== "course";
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

    async function save() {
      const value = (n) => $f(n).value.trim();
      let called = value("name");
      if (!called || called.endsWith("/")) { bad("Give it a name."); $f("name").focus(); return false; }
      if (edit && called !== old.name) {
        const answer = await post("/api/collections/rename", { old: old.name, new: called });
        if (answer.detail) { bad(sentence(answer.detail)); return false; }
        called = answer.name;
        // Renamed already: a second try after another mistake starts from here.
        old.name = called;
        $f("name").value = called;
      }
      const folder = value("folder");
      const body = { name: called, kind, term: kind === "course" ? value("term") : "",
        folder: edit ? folder : folder || null, bib_file: value("bib_file"),
        make_folder: Boolean(folder) && $f("make_folder").checked, shared: Boolean(folder) && $f("shared").checked };
      if (!called.includes("/")) Object.assign(body, picked);
      const answer = await post("/api/collections/new", body);
      if (answer.detail) { bad(sentence(answer.detail)); return false; }
      saved = answer.name;
      const unwatched = answer.entry.folder && !answer.watched ? " refs does not watch its folder." : "";
      say(`${edit ? "Saved" : "Made"} ${saved}.${unwatched}`, 8000);
      await ctx.loadSidebar();
      if (edit && ctx.state.collection !== name) ctx.search?.();     // the list's names and icons
      else ctx.showCollection(saved);
      return true;
    }
  });
}

const sentence = (text) => { const t = String(text); return t[0].toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? "" : "."); };

// --- which ones the sidebar shows --------------------------------------------------------------------

const day = (t) => (t ? new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }) : "");
const termName = (term) => { const [year, season] = String(term).split("-"); return season ? `${season[0].toUpperCase()}${season.slice(1)} ${year}` : term; };

// Every project and course, to show, hide or pin many at once. Each change
// is made, and saved, as you make it.
export function openChooser() {
  let typed = "";
  const byName = (a, b) => (a.order ?? Infinity) - (b.order ?? Infinity) || a.name.localeCompare(b.name);
  const win = openDialog({
    title: "Projects and courses in the sidebar", width: 620,
    body: `<div class="choosebar"><input type="search" class="choosefind" placeholder="Filter" aria-label="Filter" autocomplete="off" spellcheck="false">
        <span class="choosebulk"></span></div>
      <div class="choosebox"></div>
      <p class="help">A hidden project or course keeps its papers, and search still finds it. Pinned ones are listed first.</p>`,
    actions: [{ label: "Done", key: "esc", main: true, cancel: true }],
  });
  const root = win.root, box = root.querySelector(".choosebox");

  function groups() {
    const tops = all().filter((c) => !c.name.includes("/"));
    const courses = tops.filter((c) => c.kind === "course");
    const terms = [...new Set(courses.map((c) => c.term ?? ""))].sort((a, b) => termRank(b) - termRank(a));
    return [["Projects", tops.filter((c) => c.kind !== "course").sort(byName)],
      ...terms.map((t) => [t ? `Courses, ${termName(t)}` : "Courses", courses.filter((c) => (c.term ?? "") === t).sort(byName)])]
      .map(([title, list]) => [title, list.flatMap((c) => [c, ...all().filter((p) => p.name.startsWith(c.name + "/")).sort(byName)])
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
    const bulk = (key, n, label) => n ? `<button type="button" class="k" data-bulk="${key}">${label}</button>` : "";
    root.querySelector(".choosebulk").innerHTML = bulk("empty", empty().length, `Hide ${empty().length} empty`)
      + bulk("past", past().length, `Hide ${past().length} from past terms`) + bulk("all", hidden, `Show all`);
    box.innerHTML = groups().map(([title, list], g) => `<table class="choose">
      <thead><tr><th><input type="checkbox" data-group="${g}" data-at="g${g}" aria-label="Show all of ${esc(title)}"${
        list.every((c) => !c.hidden) ? " checked" : ""}></th><th scope="col">${esc(title)}</th><th scope="col" class="num">Papers</th>
        <th scope="col">Last added</th><th scope="col"><span class="sr">Pinned</span></th></tr></thead>
      <tbody>${list.map((c) => {
        const depth = c.name.split("/").length - 1, id = `choose-${c.name}`;
        return `<tr class="${c.hidden ? "off" : ""}"><td><input type="checkbox" id="${esc(id)}" data-show="${esc(c.name)}" data-at="s${esc(c.name)}"${
          c.hidden ? "" : " checked"}></td>
          <td><label for="${esc(id)}" style="padding-left: ${depth * 22}px">${depth ? "" : projectIcon(c.name)}<span>${
            esc(depth ? c.name.split("/").slice(1).join("/") : c.name)}</span></label></td>
          <td class="num">${c.works}</td><td>${esc(day(c.used_at))}</td>
          <td><button type="button" class="pin" data-pin="${esc(c.name)}" data-at="p${esc(c.name)}" aria-pressed="${Boolean(c.pinned)}"
            aria-label="Pin ${esc(c.name)} to the top">${c.pinned ? "Pinned" : "Pin"}</button></td></tr>`;
      }).join("")}</tbody></table>`).join("") || `<p class="help">${typed ? `Nothing is called ${esc(typed)}.` : "No projects or courses yet."}</p>`;
    groups().forEach(([, list], g) => {
      const shown = list.filter((c) => !c.hidden).length;
      box.querySelector(`[data-group="${g}"]`).indeterminate = shown > 0 && shown < list.length;
    });
    box.scrollTop = top;
    if (kept) [...box.querySelectorAll("[data-at]")].find((el) => el.dataset.at === kept)?.focus({ preventScroll: true });
  }
  // The sidebar's own functions change the collections in place, draw it and save.
  const hide = (names, hidden) => { ctx.hideCollections(names, hidden); redraw(); };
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
    if (b?.dataset.pin) { ctx.pinCollections([b.dataset.pin], b.getAttribute("aria-pressed") !== "true"); redraw(); }
    else if (b?.dataset.bulk === "all") hide(all().filter((c) => c.hidden).map((c) => c.name), false);
    else if (b?.dataset.bulk) hide((b.dataset.bulk === "past" ? past() : empty()).map((c) => c.name), true);
  });
  redraw();
  return win;
}
