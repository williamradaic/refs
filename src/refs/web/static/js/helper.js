// The helper: a card catalog drawer with five moods, and the balloon it talks
// in. It appears in setup, on empty screens, during long reads and in the About
// window, never while you work, and settings can turn it off. Its name and its
// words are in brand.js; to change the character, replace `draw` with another
// drawing that has the same five moods.

import { HELPER } from "./brand.js";
import { esc } from "./api.js";

export const MOODS = ["hello", "reading", "puzzled", "done", "asleep"];

// --- the drawing -----------------------------------------------------------------------

const line = (d, width = 1.8) => `<path d="${d}" class="h-line" stroke-width="${width}"/>`;

const card = (x, y, { ink = false, turn = 0, mark = "" } = {}) =>
  `<g transform="rotate(${turn} ${x + 14} 52)"><path class="${ink ? "h-ink" : "h-card"}" stroke-width="1.7"
    d="M${x} 54V${y + 6}h3l2-5h10l2 5h11V54z"/>${mark}</g>`;

const writing = (x, y) => `<path class="h-dim" stroke-width="1.4" d="M${x + 5} ${y + 13}h17M${x + 5} ${y + 18}h11"/>`;

const eyes = (dx, dy) => [56, 90].map((x) =>
  `<ellipse class="h-eye blink" cx="${x + dx}" cy="${77 + dy}" rx="3.4" ry="4.6"/>`).join("");

const POSES = {
  hello: {
    cards: card(34, 34) + `<g class="wave">${card(80, 14, { ink: true, turn: 12 })}</g>` + card(56, 30),
    eyes: eyes(0, 0),
    mouth: "M62 87h22q-1 10-11 10t-11-10z", open: true,
  },
  reading: {
    cards: card(34, 20, { turn: -9, mark: writing(34, 20) }) + card(60, 10, { turn: 2, mark: writing(60, 10) })
      + card(82, 24, { ink: true, turn: 12 }),
    eyes: eyes(0, -4),
    mouth: "M65 88h16q-1 7-8 7t-8-7z", open: true,
  },
  puzzled: {
    cards: card(36, 38) + card(60, 8, { turn: 4, mark: line("M70 24q0-5 4.5-5t4.5 4q0 3-4.5 5v2.5M74.5 34v.4", 1.9) })
      + card(84, 38, { ink: true }),
    eyes: eyes(2, -3) + line("M49 67l8-1.5M88 64q4-2.5 8 .5"),
    mouth: "M64 92q5-6 9-2t9-2",
  },
  done: {
    cards: card(34, 26, { turn: -8 }) + card(82, 26, { ink: true, turn: 8 })
      + card(58, 8, { mark: line("M66 26l5 5 9-11", 2.2) }),
    eyes: line("M50 77q6-8 12 0M84 77q6-8 12 0"),
    mouth: "M59 85h28q-1 14-14 14T59 85z", open: true,
  },
  asleep: {
    cards: card(38, 44) + card(62, 43, { ink: true }) + card(84, 45),
    eyes: line("M50 75q6 5 12 0M84 75q6 5 12 0"),
    mouth: "M67 91h12",
    more: `<path class="h-dim snore" stroke-width="1.6" d="M120 34h6l-6 7h6M130 23h4.5l-4.5 5.5h4.5"/>`,
  },
};

const DRAWER = `
  <rect class="h-box" x="24" y="50" width="98" height="60" rx="6" stroke-width="1.8"/>
  <rect class="h-face" x="30" y="56" width="86" height="48" rx="3" stroke-width="1.4"/>
  <path class="h-shine" d="M32 57.5h82" stroke-width="1.4"/>
  <path class="h-box" d="M36 110v5h8v-5M102 110v5h8v-5" stroke-width="1.8"/>
  <rect class="h-card" x="61" y="60.5" width="24" height="8.5" rx="1.5" stroke-width="1.3"/>
  <path class="h-dim" d="M65 64.8h13" stroke-width="1.3"/>`;

// The helper as an svg, 150 by 122 at size 1. Decoration: hidden from screen readers.
export function draw(mood, size = 1) {
  const pose = POSES[mood] ?? POSES.hello;
  return `<svg class="helper-art" aria-hidden="true" width="${+(150 * size).toFixed(1)}" height="${+(122 * size).toFixed(1)}"
    viewBox="-2 0 150 122" fill="none" stroke-linecap="round" stroke-linejoin="round">${pose.cards}${DRAWER}${pose.eyes}
    <path class="${pose.open ? "h-ink" : "h-line"}" stroke-width="1.8" d="${pose.mouth}"/>${pose.more ?? ""}</svg>`;
}

// --- where it speaks ---------------------------------------------------------------------

export const helperShown = () => document.documentElement.dataset.helper !== "off";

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
