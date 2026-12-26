// Projects as they look on the page: the icon and color, the "In" cell, the
// title over a project's papers, the chip in the details, and the picker that changes them.
//
// Every collection from the server has an icon and a color (looks.py). The colors are
// classes, pc-<color>, in css/projects.css; the drawings are in project-icons.js.
// Making and editing a project, and choosing which show: project_windows.js.

import { esc, post, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { ICONS } from "./project-icons.js";
import { state } from "./state.js";

const HUES = ["Red", "Orange", "Amber", "Lime", "Green", "Teal", "Cyan", "Blue",
  "Indigo", "Violet", "Purple", "Magenta", "Pink", "Graphite"];
const SHADES = ["light", "", "dark"];
// [["red-light", "Red, light"], ["red", "Red"], …], as COLORS in looks.py.
const COLORS = HUES.flatMap((hue) => SHADES.map((shade) =>
  [hue.toLowerCase() + (shade && `-${shade}`), hue + (shade && `, ${shade}`)]));
const MANY = 4;            // more icons than this after the first name become "+2"


const projectInfo = (name) => state.collectionInfo?.[name] ?? {};
const topOf = (name) => name.split("/")[0];
const parentOf = (name) => name.slice(0, Math.max(0, name.lastIndexOf("/")));      // "" for a project
// A name nothing knows gets the gray cap. Before the sidebar has loaded nothing
// is known, so its place stays empty until repaintLooks().
export const lookOf = (name) => state.collectionInfo?.[name] ?? state.collectionInfo?.[parentOf(name)] ?? state.collectionInfo?.[topOf(name)]
  ?? { icon: state.collectionInfo ? "graduation-cap" : "", color: "gray" };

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

export function drawLook({ icon, color }, size = 14, name = "") {
  sprite();
  return `<svg class="pi pc-${esc(color)}"${name && ` data-look-of="${esc(name)}"`} width="${size}" height="${size}" aria-hidden="true">` +
    `<use href="#pi-${esc(icon)}${size >= 20 ? "-l" : ""}"/></svg>`;
}

// A project's icon in its color; a part has its project's unless it was given its own.
export const projectIcon = (name, size = 14) => drawLook(lookOf(name), size, name);

// Give everything on the page the look its project has now: after a change, and
// when the sidebar's details arrive later than the list that shows them.
export function repaintLooks() {
  for (const el of document.querySelectorAll("[data-look-of]")) {
    const { icon, color } = lookOf(el.dataset.lookOf);
    const wantClass = `pc-${color}`;
    if (!el.classList.contains(wantClass)) {
      for (const cls of [...el.classList]) if (cls.startsWith("pc-")) el.classList.remove(cls);
      el.classList.add(wantClass);
    }
    const use = el.querySelector(":scope > use");
    if (use) {
      const wantHref = `#pi-${icon}${Number(el.getAttribute("width")) >= 20 ? "-l" : ""}`;
      if (use.getAttribute("href") !== wantHref) use.setAttribute("href", wantHref);
    }
  }
}

// What the "In" column says: the first project, then an icon for
// each of the others. All the names are on hover. `names` as the server sends
// them: yours first, then the folders'.
export function inCell(names) {
  const tops = [...new Set((names ?? []).map(topOf))];
  if (!tops.length) return "";
  // "bets" is left out of the hover text when "bets/lit" is there: it says so.
  const every = names.filter((n) => !names.some((m) => m.startsWith(n + "/")));
  const [first, ...rest] = tops;
  const more = rest.length > MANY ? rest.slice(0, MANY - 1) : rest;
  return `<span class="incell" title="${esc(every.join(", "))}">${projectIcon(first)}<span class="inname">${esc(first)}</span>` +
    (rest.length ? `<span class="inmore" role="img" aria-label="also in ${esc(rest.join(", "))}">${more.map((n) => projectIcon(n)).join("")}${
      more.length < rest.length ? `<span>+${rest.length - more.length}</span>` : ""}</span>` : "") + "</span>";
}

// The chip in the details, next to "In".
export function projectChip(name) {
  return `<button class="tagchip" data-coll-show="${esc(name)}">${projectIcon(name)}${esc(name)}</button>`;
}

// The title over a project's papers: icon, name and progress take its color,
// nothing else does. The icon is a button that opens the picker.
export function projectTitle(name, { read = 0, total = 0 } = {}) {
  const look = lookOf(name), of = `${read} of ${total} read`;
  return `<h1 class="ptitle pc-${esc(look.color)}" data-look-of="${esc(name)}"><button class="picon" type="button" data-project-look="${esc(name)}"
      aria-label="Icon and color of ${esc(name)}" title="Icon and color">${drawLook(look, 20, name)}</button><span>${esc(name)}</span></h1>` +
    (total ? `<span class="pprog pc-${esc(look.color)}" data-look-of="${esc(name)}"><span class="pbar" role="img" aria-label="${of}"><i style="width: ${
      Math.round(100 * read / total)}%"></i></span>${of}</span>` : "");
}

document.addEventListener("click", (event) => {
  const el = event.target.closest?.("[data-project-look]");
  if (el) openPicker(el, el.dataset.projectLook);
});

// --- the picker ------------------------------------------------------------------------------

let picker = null;                     // { box, anchor, close }
export const closePicker = () => picker?.close();

// Icon and color of the project `name`, under `anchor`. A click on
// one shows and saves it at once. With `use` ({ look(), set(change) }),
// it changes that instead: the window that makes or edits a project.
export function openPicker(anchor, name, use = null) {
  if (picker?.anchor === anchor) { picker.close(); return; }
  picker?.close();
  const box = document.createElement("div");
  box.className = "pop lookpicker";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", "Icon and color");
  box.popover = "manual";
  (anchor.closest?.("dialog") ?? document.body).append(box);   // what is outside an open window is inert

  const now = () => use ? use.look() : lookOf(name);
  const set = async (change) => { if (use) await use.set(change); else await saveLook(name, change); mark(); };
  const cells = COLORS.map(([color, label], i) => `<button type="button" class="swatch pc-${color}" data-color="${color}"
      style="grid-area: ${i % 3 + 1} / ${Math.floor(i / 3) + 1}" title="${label}" aria-label="${label}"><i></i></button>`).join("");
  const icons = Object.entries(ICONS).map(([icon, [label]]) => `<button type="button" class="pickicon" data-icon="${icon}"
      title="${label}" aria-label="${label}">${drawLook({ icon, color: "now" }, 24)}</button>`).join("");
  // A part can have the look of what it is in, now and when that changes.
  const inside = state.collectionInfo?.[parentOf(name)] ? parentOf(name) : null;
  const inherit = inside ? `<button type="button" class="btn picksame" data-inherit>Same as ${esc(inside)}</button>` : "";
  box.innerHTML = `${inherit}<h2 class="heading" id="pickcolor">Color</h2><div class="swatches" role="group" aria-labelledby="pickcolor">${cells}</div>
    <h2 class="heading" id="pickicon">Icon</h2><div class="pickicons" role="group" aria-labelledby="pickicon">${icons}</div>`;

  // Show what is chosen; one button per group is in the tab order, arrows do the rest.
  function mark() {
    const look = now();
    box.querySelector("[data-inherit]")?.setAttribute("aria-pressed", String(!look.icon_chosen && !look.color_chosen));
    box.querySelector(".pickicons").className = `pickicons pc-${look.color}`;
    for (const [key, value] of [["color", look.color], ["icon", look.icon]]) {
      const group = [...box.querySelectorAll(`[data-${key}]`)];
      const on = group.find((b) => b.dataset[key] === value);
      for (const b of group) {
        b.setAttribute("aria-pressed", String(b === on));
        b.tabIndex = b === (on ?? group[0]) ? 0 : -1;
      }
    }
  }
  box.addEventListener("click", (event) => {
    const b = event.target.closest("button");
    if (!b) return;
    if (b.dataset.inherit !== undefined) set({ icon: "", color: "" });
    else if (b.dataset.color) set({ color: b.dataset.color });
    else set({ icon: b.dataset.icon });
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
let line = Promise.resolve(), clicks = 0;
async function saveLook(name, change) {
  const c = state.collectionInfo?.[name];
  const before = c && { ...c };
  if (c && (change.icon || change.color)) {
    Object.assign(c, change, change.icon ? { icon_chosen: true } : {}, change.color ? { color_chosen: true } : {});
    repaint(name, before);
  }
  // One after another: only the answer to the last click counts.
  const mine = ++clicks;
  const next = line.then(() => post("/api/collections/look", { name, ...change }));
  line = next.catch(() => {});
  let answer;
  try { answer = await next; }
  catch { answer = { detail: NOT_ANSWERING }; }
  if (mine !== clicks) return;
  if (answer.detail) {
    if (c) { const tried = { ...c }; Object.assign(c, before); repaint(name, tried); }
    sayBad(answer.detail);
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

// Redraw what shows this project, and the parts that take their look from it.
function repaint(name, was) {
  const c = state.collectionInfo[name];
  if (was.icon === c.icon && was.color === c.color) return;
  const parts = Object.values(state.collectionInfo).filter((p) => p.name.startsWith(name + "/"))
    .sort((a, b) => a.name.split("/").length - b.name.split("/").length);        // the outer ones first
  for (const part of parts) {
    const from = state.collectionInfo[parentOf(part.name)] ?? c;
    if (!part.icon_chosen) part.icon = from.icon;
    if (!part.color_chosen) part.color = from.color;
  }
  repaintLooks();
}

export { openChooser, openProject } from "./project_windows.js";
