// Showing and hiding the two side panels: the library sidebar ([) and the
// details (]), and what becomes of them in a narrow window.
//
//   wide     both beside the list, unless you hid them (remembered in this browser)
//   medium   the details fold away; Enter or a click on a paper opens them over the list
//   small    the list alone; the three lines open the sidebar and the menus over it
//
// The page's CSS (css/panels.css) follows three attributes this file keeps on
// <html>: data-window = wide | medium | small, and data-side and data-detail =
// shown | hidden | over. A panel beside the list opens like the drawers of the
// early Mac OS X: it slides out from under the list. One over the list comes in
// from the window's edge.

import { $ } from "./api.js";
import { ICONS } from "./icons.js";

export const MEDIUM = 1040, SMALL = 760;      // at or under this many pixels
export const windowSize = (width) => (width <= SMALL ? "small" : width <= MEDIUM ? "medium" : "wide");

// What shows, from the window's size, what you chose to keep on screen (kept)
// and what is open for now (open).
export function arrange(size, kept, open) {
  return {
    side: size === "small" ? (open.side ? "over" : "hidden") : kept.side ? "shown" : "hidden",
    detail: size === "wide" ? (kept.detail || open.detail ? "shown" : "hidden") : open.detail ? "over" : "hidden",
  };
}

// The new { kept, open } after the button or key of one panel. Beside the list
// it is a choice to remember; over the list it is only for now.
export function flipped(which, size, kept, open) {
  const shows = arrange(size, kept, open)[which] !== "hidden";
  const beside = size === "wide" || (which === "side" && size === "medium");
  return beside
    ? { kept: { ...kept, [which]: !shows }, open: { ...open, [which]: false } }
    : { kept, open: { ...open, [which]: !shows } };
}

const KEY = "refs-panels";
let kept = { side: true, detail: true };
let open = { side: false, detail: false };
let size = "wide";

export const panelShows = (which) => arrange(size, kept, open)[which] !== "hidden";
export const panelOver = (which) => arrange(size, kept, open)[which] === "over";

function apply() {
  const root = document.documentElement, now = arrange(size, kept, open);
  stopSliding();
  root.dataset.window = size;
  for (const which of ["side", "detail"]) {
    root.dataset[which] = now[which];
    const shows = now[which] !== "hidden";
    for (const button of document.querySelectorAll(`[data-panel-toggle="${which}"]`)) {
      button.setAttribute("aria-pressed", String(shows));
      button.innerHTML = button.id === "narrow-menu" ? ICONS.lines : ICONS[which](shows);
    }
  }
  document.dispatchEvent(new CustomEvent("refs:panels", { detail: now }));
}

// --- the slide ---------------------------------------------------------------------

const OPENING = { duration: 260, easing: "cubic-bezier(.25, 1.18, .5, 1)" };     // goes a little too far, and settles
const CLOSING = { duration: 190, easing: "cubic-bezier(.4, 0, .2, 1)" };
const TUCK = 28;      // how far a drawer moves by itself while the list uncovers it
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
let sliding = [];     // the animations on the move
let settle = null;    // what to do when they end

function stopSliding() {
  for (const animation of sliding) animation.cancel();
  sliding = [];
  settle?.();
  settle = null;
}

// Where things are at this moment, also in the middle of a slide.
function measure() {
  const at = (id) => ($(id).getClientRects().length ? new DOMMatrix(getComputedStyle($(id)).transform).m41 : null);
  return { columns: getComputedStyle(document.querySelector("main")).gridTemplateColumns,
           brand: document.querySelector(".brandbox").getBoundingClientRect().width,
           shade: $("panelshade").getClientRects().length ? getComputedStyle($("panelshade")).opacity : 0,
           side: at("side"), detail: at("detail") };
}

// Apply what changed, and slide there from where things are. A second press in the
// middle of a slide turns it around.
function applySliding() {
  if (calm()) { apply(); return; }
  const root = document.documentElement, main = document.querySelector("main");
  const from = measure(), before = { side: root.dataset.side, detail: root.dataset.detail };
  apply();
  const to = measure(), now = arrange(size, kept, open);
  // A panel on its way out stays on the page until the slide ends.
  const moving = ["side", "detail"].filter((which) => (from[which] === null) !== (to[which] === null) || from[which]);
  if (!moving.length) return;
  const leaving = moving.filter((which) => to[which] === null);
  const timing = leaving.length === moving.length ? CLOSING : OPENING;
  const over = Object.fromEntries(moving.map((which) => [which, [now[which], before[which]].includes("over")]));
  root.dataset.sliding = moving.join(" ");
  for (const which of leaving) if (over[which]) root.dataset[which] = "over";
  settle = () => {
    delete root.dataset.sliding;
    for (const which of leaving) root.dataset[which] = "hidden";
  };

  const slide = (el, start, end, how = timing) => {
    const animation = el.animate([start, end], { ...how, fill: "forwards" });
    sliding.push(animation);
    return animation;
  };
  const x = (px) => ({ transform: `translateX(${px}px)` });
  for (const which of moving) {
    const el = $(which), outward = which === "side" ? -1 : 1;
    const away = over[which] ? outward * (el.offsetWidth + 24) : -outward * TUCK;
    // Over the list there is no overshoot: it would show a gap at the window's edge.
    const how = over[which] ? { ...timing, easing: "cubic-bezier(.2, .8, .3, 1)" } : timing;
    const ends = [x(from[which] ?? away), x(to[which] ?? away)];
    slide(el, ...ends, how);
    if (which === "side" && over.side) {
      slide(document.querySelector(".menubar"), ...ends, how);
      slide($("panelshade"), { opacity: from.shade }, { opacity: leaving.includes("side") ? 0 : 1 }, CLOSING);
    }
    if (which === "detail" && over.detail) slide($("closedetail"), ...ends, how);
  }
  if (from.columns !== to.columns) {
    slide(main, { gridTemplateColumns: from.columns }, { gridTemplateColumns: to.columns });
    slide(document.querySelector(".brandbox"), { width: `${from.brand}px` }, { width: `${to.brand}px` });
    sliding.push($("list").animate([{}, { boxShadow: "var(--panelsh), var(--drawersh)", offset: 0.3 }, {}], timing.duration));
  }
  const mine = sliding;
  Promise.all(mine.map((animation) => animation.finished)).then(() => { if (sliding === mine) stopSliding(); }, () => {});
}

export function togglePanel(which) {
  ({ kept, open } = flipped(which, size, kept, open));
  try { localStorage.setItem(KEY, JSON.stringify(kept)); } catch {}
  if (which === "side" && size === "small" && open.side) open.detail = false;
  applySliding();
  if (panelOver(which)) $(which)?.focus({ preventScroll: true });
}

// Bring the details up for something that happens there (a note, the record's
// form), wherever they were hidden. For now only: your choice stays as it was.
export function revealDetails() {
  if (panelShows("detail")) return;
  open.detail = true;
  applySliding();
}

// A paper was picked with a click or Enter. In a medium or small window that
// opens the details over the list, unless you chose to hide them.
// True when it opened them, so Enter first shows a paper and then opens its PDF.
export function pickedPaper() {
  if (size === "wide" || panelShows("detail") || !kept.detail) return false;
  revealDetails();
  return true;
}

// Close whatever lies over the list. True when something did.
export function closeOver() {
  if (!panelOver("side") && !panelOver("detail")) return false;
  open = { side: false, detail: false };
  applySliding();
  return true;
}

export function wirePanels() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY));
    for (const which of ["side", "detail"]) if (typeof saved?.[which] === "boolean") kept[which] = saved[which];
  } catch {}
  size = windowSize(innerWidth);
  $("side").tabIndex = -1;
  $("detail").tabIndex = -1;
  apply();
  window.addEventListener("resize", () => {
    const now = windowSize(innerWidth);
    if (now === size) return;
    size = now;
    open = { side: false, detail: false };
    apply();
  });
  document.addEventListener("click", (event) => {
    const which = event.target.closest?.("[data-panel-toggle]")?.dataset.panelToggle;
    if (which) { togglePanel(which); return; }
    if (event.target.closest?.("[data-panel-close]") || event.target.id === "panelshade") closeOver();
  });
  // In a small window, choosing something in the sidebar closes it.
  $("side").addEventListener("click", (event) => {
    if (panelOver("side") && event.target.closest(".nav:not(.more)")) closeOver();
  });
}
