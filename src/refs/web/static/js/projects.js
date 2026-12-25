// Projects and courses as they look on the page. A plain stand-in: names and a gray cap, until
// the thread that builds project colors and icons replaces this file. The calls stay the same.

import { esc } from "./api.js";
import { state } from "./state.js";

// The icon of a project or course, by name.
export function projectIcon(name, size = 14) {
  return `<span class="pic" style="width:${size}px" aria-hidden="true"></span>`;
}

// The list's "In" column: the first name, then an icon for each of the others; all on hover.
export function inCell(names) {
  if (!names?.length) return "";
  return `<span class="incell" title="${esc(names.join(", "))}">${projectIcon(names[0])}<span class="name">${
    esc(names[0])}</span>${names.length > 1 ? `<span class="dim">+${names.length - 1}</span>` : ""}</span>`;
}

// The title over a project's list, with how much of it is read.
export function projectTitle(name, { read = 0, total = 0 } = {}) {
  return `<h1 class="ptitle">${projectIcon(name, 16)}<span>${esc(name)}</span></h1>
    <span class="progress still"><span style="width:${total ? Math.round((100 * read) / total) : 0}%"></span></span>
    <span class="mono dim">${read} of ${total} read</span>`;
}

// A project or course in the details panel.
export function projectChip(name) {
  return `<button class="tagchip" data-coll-show="${esc(name)}">${projectIcon(name)}${esc(name)}</button>`;
}

export const projectInfo = (name) => state.collectionInfo?.[name] ?? {};
