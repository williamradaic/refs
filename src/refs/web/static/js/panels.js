// Showing and hiding the two side panels: the library sidebar ([) and the
// details (]), and what becomes of them in a narrow window.
//
//   wide     both beside the list, unless you hid them (remembered in this browser)
//   medium   the details fold away; Enter or a click on a paper opens them over the list
//   small    the list alone; the three lines open the sidebar and the menus over it
//
// The page's CSS (css/panels.css) follows three attributes this file keeps on
// <html>: data-window = wide | medium | small, and data-side and data-detail =
// shown | hidden | over.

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

export function togglePanel(which) {
  ({ kept, open } = flipped(which, size, kept, open));
  try { localStorage.setItem(KEY, JSON.stringify(kept)); } catch {}
  if (which === "side" && size === "small" && open.side) open.detail = false;
  apply();
  if (panelOver(which)) $(which)?.focus({ preventScroll: true });
}

// Bring the details up for something that happens there (a note, the record's
// form), wherever they were hidden. For now only: your choice stays as it was.
export function revealDetails() {
  if (panelShows("detail")) return;
  open.detail = true;
  apply();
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
  apply();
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
