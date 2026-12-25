// The helper: the lamp from the icon with five moods, and the balloon it talks
// in. It appears in setup, on empty screens and during long reads, never while
// you work, and settings can turn it off. Its name and its
// words are in brand.js; to change the character, replace `draw` with another
// drawing that has the same five moods.

import { HELPER } from "./brand.js";
import { esc } from "./api.js";

export const MOODS = ["hello", "reading", "puzzled", "done", "asleep"];

// --- the drawing -----------------------------------------------------------------------
// The icon's lamp: its flame has the face, and the braces beside it are the arms.

const FLAME = "M99 190C61 190 36 165 36 128C36 84 74 60 98 38C110 27 117 17 116 5C142 20 152 46 141 70C134 85 120 90 118 100C146 104 164 122 164 146C164 172 138 190 99 190Z";

// Standing on the base whatever its size, leaning by `turn` degrees.
const flame = (size = 0.48, turn = 0) =>
  `<g transform="rotate(${turn} 73 95) translate(${(73 - 99 * size).toFixed(2)} ${(95.5 - 190 * size).toFixed(2)}) scale(${size})">
    <path class="h-ink" stroke-width="${(1.8 / size).toFixed(2)}" d="${FLAME}"/></g>`;

const arm = (d) => (x, y = 76, turn = 0) => `<path class="h-arm" transform="translate(${x} ${y}) rotate(${turn})" d="${d}"/>`;
const left = arm("M10-22Q3-22 3-15V-6Q3 0-4 0Q3 0 3 6V15Q3 22 10 22");
const right = arm("M-10-22Q-3-22-3-15V-6Q-3 0 4 0Q-3 0-3 6V15Q-3 22-10 22");

const BASE = `
  <path class="h-metal" stroke-width="1.8" d="M61 100h24q2 9 13 11.5q2 .5 2 2.5v1.5H46V114q0-2 2-2.5Q59 109 61 100z"/>
  <rect class="h-metal" stroke-width="1.8" x="57" y="93" width="32" height="8" rx="2.5"/>`;

const eyes = (dx = 0, dy = 0) => [63, 83].map((x) =>
  `<ellipse class="h-eye blink" cx="${x + dx}" cy="${70 + dy}" rx="2.7" ry="3.8"/>`).join("");
const face = (d, width = 1.9) => `<path class="h-face" stroke-width="${width}" d="${d}"/>`;
const GRIN = `<path class="h-face h-eye" stroke-width="1.4" d="M66.5 78.5h13q-.5 6.5-6.5 6.5t-6.5-6.5z"/>`;

const PAGE = `<g transform="rotate(-7 22 92)"><path class="h-card" stroke-width="1.7" d="M4 66h22l8 8v36H4z"/>
  <path class="h-line" stroke-width="1.5" d="M26 66v8h8"/><path class="h-dim" stroke-width="1.5" d="M10 81h18M10 87h18M10 93h18M10 99h11"/></g>`;
const QUESTION = `<path class="h-line" stroke-width="3" d="M116 20q0-8 7.5-8t7.5 7q0 5-7.5 8.5v4M123.5 38v.5"/>`;
const SNORE = `<path class="h-dim snore" stroke-width="1.6" d="M100 38h7l-7 8h7M113 24h5.5l-5.5 6.5h5.5"/>`;

const POSES = {
  hello: flame() + left(26) + `<g class="wave">${right(121, 62, 16)}</g>` + eyes() + GRIN,
  reading: flame(0.48, -4) + PAGE + right(120) + eyes(-4, 1) + face("M64 81q4 3 8 0"),
  puzzled: flame(0.48, 6) + left(26) + right(120) + QUESTION + eyes(3, -1)
    + face("M56 61l7-1.5M80 58.5q4-2.5 8 .5M67 82q4-4 7-1.5t7-1.5"),
  done: flame(0.51) + left(23, 64, -14) + right(123, 64, 14) + face("M57 71q5-7 10 0M79 71q5-7 10 0", 2) + GRIN,
  asleep: flame(0.3) + left(34, 88) + right(112, 88) + face("M62 80q3 3 6.5 0M75 80q3 3 6.5 0", 1.7) + SNORE,
};

// The helper as an svg, 150 by 122 at size 1. Decoration: hidden from screen readers.
export function draw(mood, size = 1) {
  return `<svg class="helper-art" aria-hidden="true" width="${+(150 * size).toFixed(1)}" height="${+(122 * size).toFixed(1)}"
    viewBox="-2 0 150 122" fill="none" stroke-linecap="round" stroke-linejoin="round">${BASE}${POSES[mood] ?? POSES.hello}</svg>`;
}

// --- where it speaks ---------------------------------------------------------------------

const words = (text) => esc(text.replace("{name}", HELPER.name))
  .replace(/`([^`]+)`/g, `<span class="mono">$1</span>`);

// The helper with its balloon, for one of the moments in HELPER.says. The page
// hides `.helper` by itself while the helper is off, so an open screen follows
// the setting without being drawn again.
export function helper(moment, { size = 0.95, side = false } = {}) {
  const [mood, text] = HELPER.says[moment];
  return `<div class="helper${side ? " at-side" : ""}">${draw(mood, size)}${text ? `
    <div class="balloon" role="note">${words(text)}<svg aria-hidden="true" width="9" height="14" viewBox="0 0 9 14">
      <path d="M9 1 1.5 7 9 13"/></svg></div>` : ""}</div>`;
}
