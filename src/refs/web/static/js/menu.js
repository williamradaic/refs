// The menu surface: every menu of the app is drawn, placed and steered here.
// What is in the menus is menus.js; this file knows nothing about papers.
//
// An item is
//   { label, run, key, off, danger, on, radio, dot, icon, stay, sub }
//     key     the shortcut or count at the right
//     off     true, or the reason it cannot be chosen (its tooltip)
//     on      true or false: the item has a checkmark column
//     radio   one of a set, for screen readers (with `on`)
//     dot     a colour shown before the label; icon: markup shown there
//     stay    the menu stays open and is drawn again after it runs
//     sub     the items of a submenu, or a function that returns them
// or SEP. Anything false or null is skipped, so a builder can write `cond && {...}`.

import { say, esc } from "./api.js";

export const SEP = Object.freeze({ sep: true });

// Leave out the skipped items, and separators with nothing to separate.
export function tidy(items) {
  const list = [];
  for (const item of items) {
    if (!item || (item.sep && (!list.length || list.at(-1).sep))) continue;
    list.push(item);
  }
  while (list.at(-1)?.sep) list.pop();
  return list;
}

// The next item that can be chosen, going round at the ends (at -1: none yet).
export function nextItem(items, at, step) {
  const usable = items.map((item, n) => (item.sep || item.off ? -1 : n)).filter((n) => n >= 0);
  if (!usable.length) return -1;
  const now = usable.indexOf(at);
  return usable[now < 0 ? (step > 0 ? 0 : usable.length - 1) : (now + step + usable.length) % usable.length];
}

// Where a menu of this size goes in a window: at (x, y), or on the other side
// of the pointer (`flip` is the right edge to hang from instead) when there is
// no room, and never over the window's edge.
export function place({ x, y, width, height, flip = x }, view, margin = 4) {
  const left = x + width > view.width - margin && flip - width >= margin ? flip - width : x;
  return {
    left: Math.max(margin, Math.min(left, view.width - margin - width)),
    top: Math.max(margin, Math.min(y, view.height - margin - height)),
  };
}

const HOVER_MS = 140;          // rest this long on an item before its submenu opens or another's closes
const levels = [];             // the open menus, outermost first: { el, items, at, build, row }
let open = null;               // what the open menu belongs to: { owner, anchor, bar, focus, onClose }
let hover = null;
let ids = 0;

export const menuOpen = () => levels.length > 0;
export const menuOwner = () => open?.owner ?? null;

const CHEVRON = `<svg aria-hidden="true" width="8" height="10" viewBox="0 0 8 10" fill="none" stroke="currentColor"
  stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M2 1.5 5.5 5 2 8.5"/></svg>`;

function itemHtml(item, n, id, checks) {
  if (item.sep) return `<div class="msep" role="separator"></div>`;
  const role = !("on" in item) ? "menuitem" : item.radio ? "menuitemradio" : "menuitemcheckbox";
  const attrs = [`id="${id}-${n}"`, `role="${role}"`, `data-n="${n}"`,
    "on" in item && `aria-checked="${Boolean(item.on)}"`, item.off && `aria-disabled="true"`,
    item.sub && `aria-haspopup="menu" aria-expanded="false"`,
    typeof item.off === "string" && `title="${esc(item.off)}"`].filter(Boolean).join(" ");
  return `<div class="mitem${item.danger ? " danger" : ""}${item.off ? " off" : ""}" ${attrs}>${
    checks ? `<span class="mcheck" aria-hidden="true">${item.on ? "✓" : ""}</span>` : ""}${
    item.dot ? `<span class="mdot" aria-hidden="true" style="background:${esc(item.dot)}"></span>` : ""}${
    item.icon ? `<span class="micon" aria-hidden="true">${item.icon}</span>` : ""}<span class="mlabel">${
    esc(item.label)}</span>${item.sub ? `<span class="mkey">${CHEVRON}</span>`
      : item.key != null ? `<span class="mkey">${esc(item.key)}</span>` : ""}</div>`;
}

function fill(level) {
  const { el, items, title } = level;
  const checks = items.some((item) => "on" in item);
  el.innerHTML = (title ? `<div class="mtitle" title="${esc(title)}">${esc(title)}</div>` : "")
    + items.map((item, n) => itemHtml(item, n, el.id, checks)).join("");
}

function addLevel({ items, title = null, label = null, build = null, row = null }, at) {
  const el = document.createElement("div");
  el.className = "menusurface";
  el.id = `menu-${++ids}`;
  el.tabIndex = -1;
  el.setAttribute("role", "menu");
  if (title || label) el.setAttribute("aria-label", title ?? label);
  const level = { el, items, title, build, row, at: -1 };
  fill(level);
  // A dialog in the browser's top layer would cover the menu: open inside it.
  (document.querySelector("dialog:modal") ?? document.body).append(el);
  const box = el.getBoundingClientRect();
  const { left, top } = place({ ...at, width: box.width, height: box.height },
    { width: innerWidth, height: innerHeight });
  el.style.left = `${left}px`;
  el.style.top = `${top}px`;
  levels.push(level);
  return level;
}

function mark(level, n) {
  level.at = n;
  for (const row of level.el.querySelectorAll(".mitem")) row.classList.toggle("at", Number(row.dataset.n) === n);
  const row = level.el.querySelector(".mitem.at");
  if (row) { level.el.setAttribute("aria-activedescendant", row.id); row.scrollIntoView({ block: "nearest" }); }
  else level.el.removeAttribute("aria-activedescendant");
}

function dropTo(depth) {
  while (levels.length > depth) {
    const gone = levels.pop();
    gone.row?.setAttribute("aria-expanded", "false");
    gone.el.remove();
  }
}

// { x, y, flip, items, title, label, owner, anchor, bar, keyboard, build, onClose }
//   owner   the button that opened it: it shows as pressed, and a press on it is its own to handle
//   anchor  what the menu is about: it stays marked while the menu is open
//   bar     { step(by) }: a menu of the menu bar, left with ← and →
//   build   makes the items again, for items that `stay`
// Returns false, and opens nothing, when there are no items.
export function openMenu({ x, y, flip, items, title, label, owner = null, anchor = null, bar = null,
  keyboard = false, build = null, onClose = null }) {
  const focus = open?.focus ?? document.activeElement;       // moving along the menu bar keeps the first one
  closeMenu(false);
  const list = tidy(items);
  if (!list.length) return false;
  open = { owner, anchor, bar, focus, onClose };
  const level = addLevel({ items: list, title, label, build }, { x, y, flip });
  owner?.setAttribute("aria-expanded", "true");
  anchor?.classList.add("menuon");
  level.el.focus({ preventScroll: true });
  if (keyboard) mark(level, nextItem(list, -1, 1));
  return true;
}

// refocus: give the keyboard back to what had it.
export function closeMenu(refocus = true) {
  clearTimeout(hover);
  if (!open) return;
  const was = open;
  open = null;
  const had = levels.some((level) => level.el.contains(document.activeElement));
  dropTo(0);
  was.owner?.setAttribute("aria-expanded", "false");
  was.anchor?.classList.remove("menuon");
  if (refocus && had && was.focus?.isConnected && was.focus !== document.body) was.focus.focus({ preventScroll: true });
  was.onClose?.();
}

// A menu under a button: opens it, or closes it if this button's is open.
export function toggleMenu(button, menu, { alignRight = false, keyboard = false } = {}) {
  if (open?.owner === button) { closeMenu(); return false; }
  const box = button.getBoundingClientRect();
  const made = openMenu({ x: box.left, y: box.bottom + 4, flip: box.right, owner: button, keyboard, ...menu });
  // Hung from the button's right edge when asked, not only when there is no room.
  if (made && alignRight) {
    const el = levels[0].el;
    el.style.left = `${Math.max(4, box.right - el.offsetWidth)}px`;
  }
  return made;
}

function openSub(depth, keyboard = false) {
  const level = levels[depth], item = level?.items[level.at];
  if (!item?.sub || item.off) return false;
  const row = level.el.querySelector(".mitem.at");
  if (levels[depth + 1]?.row === row) {                      // already open: only step into it
    if (keyboard) mark(levels[depth + 1], nextItem(levels[depth + 1].items, -1, 1));
    return true;
  }
  dropTo(depth + 1);
  const build = typeof item.sub === "function" ? item.sub : null;
  const items = tidy(build ? build() : item.sub);
  if (!items.length) return false;
  const box = row.getBoundingClientRect(), outer = level.el.getBoundingClientRect();
  // Level with its item, over the edge of the menu it came from.
  const sub = addLevel({ items, label: item.label, build, row },
    { x: outer.right - 6, y: box.top - 5, flip: outer.left + 6 });
  row.setAttribute("aria-expanded", "true");
  if (keyboard) mark(sub, nextItem(items, -1, 1));
  return true;
}

// Run an item now, inside the click or key press (the clipboard needs that).
function choose(depth, n) {
  const level = levels[depth], item = level?.items[n];
  if (!item || item.sep || item.off) return;
  if (item.sub) { mark(level, n); openSub(depth, true); return; }
  if (!item.stay) closeMenu();
  try {
    Promise.resolve(item.run()).catch((error) => say(String(error?.message ?? error), 8000));
  } catch (error) { say(String(error?.message ?? error), 8000); }
  if (item.stay && level.build && levels[depth] === level) {
    level.items = tidy(level.build());
    fill(level);
    mark(level, n);
  }
}

// --- the keyboard: while a menu is open it has it -------------------------------------------
// ↑/↓ (or j/k) move, Enter runs, → opens a submenu, ← leaves it, Esc closes; in
// the menu bar ←/→ also go to the next menu. Any other key closes the menu and
// does what it always does, so a key read off a menu works right there.

function onKey(event) {
  if (!open) return;
  if (["Shift", "Meta", "Control", "Alt"].includes(event.key)) return;
  // The keyboard is in the innermost menu that has a marked item.
  let depth = levels.length - 1;
  while (depth > 0 && levels[depth].at < 0) depth--;
  const level = levels[depth], key = event.key;
  const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[key];
  if (event.metaKey || event.ctrlKey || event.altKey) { closeMenu(); return; }
  if (step) { clearTimeout(hover); dropTo(depth + 1); mark(level, nextItem(level.items, level.at, step)); }
  else if (key === "Home" || key === "End") { dropTo(depth + 1); mark(level, nextItem(level.items, -1, key === "Home" ? 1 : -1)); }
  else if (key === "ArrowRight" || key === "l") { if (!openSub(depth, true)) open.bar?.step(1); }
  else if (key === "ArrowLeft" || key === "h") { if (depth) dropTo(depth); else open.bar?.step(-1); }
  else if (key === "Enter" || key === " ") choose(depth, level.at);
  else if (key === "Escape") { if (depth) dropTo(depth); else closeMenu(); }
  else if (key === "Tab") closeMenu();
  else {
    // Not back into a text field: the key would be typed there as well.
    closeMenu(!open.focus?.matches?.("input, textarea, select, [contenteditable]"));
    return;
  }
  event.preventDefault();
  event.stopPropagation();
}

// --- the pointer ------------------------------------------------------------------------------

const levelOf = (target) => levels.findIndex((level) => level.el.contains(target));

function onMove(event) {
  if (!open) return;
  const depth = levelOf(event.target);
  if (depth < 0) return;
  const row = event.target.closest(".mitem"), level = levels[depth];
  const n = row && !row.classList.contains("off") ? Number(row.dataset.n) : -1;
  if (n === level.at) {
    // Back from the submenu over the item it belongs to: that item has the keyboard again.
    if (levels[depth + 1]) { clearTimeout(hover); hover = null; }
    return;
  }
  mark(level, n);
  clearTimeout(hover);
  // Not at once: on the way to a submenu the pointer crosses other items.
  hover = setTimeout(() => {
    if (levels[depth] !== level || level.at !== n) return;
    if (!openSub(depth)) dropTo(depth + 1);
  }, HOVER_MS);
}

function onEnterSub(event) {
  // In the submenu: keep the item it came from marked, whatever was crossed on the way.
  const depth = levelOf(event.target);
  if (depth < 1) return;
  clearTimeout(hover);
  const from = levels[depth - 1], n = Number(levels[depth].row.dataset.n);
  if (from.at !== n) mark(from, n);
}

const outside = (event) => open && levelOf(event.target) < 0;

if (typeof window !== "undefined") {
  window.addEventListener("keydown", onKey, true);
  window.addEventListener("mousedown", (event) => {
    if (outside(event) && !open.owner?.contains(event.target)) closeMenu(false);
    else if (open && levelOf(event.target) >= 0) event.preventDefault();       // the menu keeps the keyboard
  }, true);
  window.addEventListener("wheel", (event) => { if (outside(event)) closeMenu(); }, { capture: true, passive: true });
  window.addEventListener("blur", () => closeMenu());
  window.addEventListener("resize", () => closeMenu());
  document.addEventListener("mouseover", onEnterSub);
  document.addEventListener("mousemove", onMove);
  document.addEventListener("click", (event) => {
    const depth = open ? levelOf(event.target) : -1;
    if (depth < 0) return;
    event.stopPropagation();          // the page's own click handlers stay out of it
    const row = event.target.closest(".mitem");
    if (row) choose(depth, Number(row.dataset.n));
  }, true);
  // Press on a menu's title, drag to an item and let go, as on a Mac. (A plain
  // click is the handler above: it ends where it began.)
  document.addEventListener("mouseup", (event) => {
    if (!open?.dragging) return;
    open.dragging = false;
    const depth = levelOf(event.target), row = depth >= 0 && event.target.closest(".mitem");
    if (row) choose(depth, Number(row.dataset.n));
  });
}

// The press that opened the menu is still down: letting go over an item chooses it.
export function dragFrom() { if (open) open.dragging = true; }
