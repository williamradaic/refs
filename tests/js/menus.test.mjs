// The parts of the menus and panels that need no browser. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const js = new URL("../../src/refs/web/static/js/", import.meta.url);
const { SEP, tidy, nextItem, place } = await import(new URL("menu.js", js));
const { MEDIUM, SMALL, windowSize, arrange, flipped } = await import(new URL("panels.js", js));
const { SHORTCUTS } = await import(new URL("shortcuts.js", js));

const a = { label: "a" }, b = { label: "b" };

test("a menu has no separator at an end, and never two in a row", () => {
  assert.deepEqual(tidy([SEP, false, a, SEP, null, SEP, b, SEP, undefined]), [a, SEP, b]);
  assert.deepEqual(tidy([SEP, false, SEP]), []);
});

test("the arrow keys skip what cannot be chosen, and go round", () => {
  const items = [{ label: "x", off: true }, a, SEP, b, { label: "y", off: "why" }];
  assert.equal(nextItem(items, -1, 1), 1);
  assert.equal(nextItem(items, -1, -1), 3);
  assert.equal(nextItem(items, 1, 1), 3);
  assert.equal(nextItem(items, 3, 1), 1);
  assert.equal(nextItem(items, 1, -1), 3);
  assert.equal(nextItem([SEP, { label: "x", off: true }], -1, 1), -1);
});

test("a menu stays inside the window", () => {
  const view = { width: 1000, height: 600 };
  assert.deepEqual(place({ x: 100, y: 50, width: 200, height: 300 }, view), { left: 100, top: 50 });
  // No room at the right: it hangs from the pointer's other side, or from the menu it came from.
  assert.deepEqual(place({ x: 900, y: 50, width: 200, height: 300 }, view), { left: 700, top: 50 });
  assert.deepEqual(place({ x: 900, y: 50, width: 200, height: 300, flip: 650 }, view), { left: 450, top: 50 });
  // No room below, and none on either side.
  assert.equal(place({ x: 10, y: 500, width: 200, height: 300 }, view).top, 296);
  assert.equal(place({ x: 150, y: 0, width: 200, height: 10, flip: 160 }, { width: 300, height: 600 }).left, 96);
});

test("which panels show, by the window's size", () => {
  const kept = { side: true, detail: true }, open = { side: false, detail: false };
  assert.equal(windowSize(SMALL), "small");
  assert.equal(windowSize(SMALL + 1), "medium");
  assert.equal(windowSize(MEDIUM + 1), "wide");
  assert.deepEqual(arrange("wide", kept, open), { side: "shown", detail: "shown" });
  assert.deepEqual(arrange("medium", kept, open), { side: "shown", detail: "hidden" });
  assert.deepEqual(arrange("small", kept, open), { side: "hidden", detail: "hidden" });
  assert.deepEqual(arrange("medium", kept, { side: false, detail: true }), { side: "shown", detail: "over" });
  // Hidden, but something in the details wants to be seen.
  assert.equal(arrange("wide", { side: true, detail: false }, { side: false, detail: true }).detail, "shown");
});

test("hiding a panel beside the list is remembered; over the list it is only for now", () => {
  const kept = { side: true, detail: true }, open = { side: false, detail: false };
  const hidden = flipped("side", "wide", kept, open);
  assert.deepEqual(hidden, { kept: { side: false, detail: true }, open });
  assert.deepEqual(flipped("side", "wide", hidden.kept, hidden.open), { kept, open });
  assert.deepEqual(flipped("detail", "medium", kept, open), { kept, open: { side: false, detail: true } });
  assert.deepEqual(flipped("side", "small", kept, open), { kept, open: { side: true, detail: false } });
  // Brought up for a note while hidden: the button hides it again, and it stays hidden.
  assert.deepEqual(flipped("detail", "wide", { side: true, detail: false }, { side: false, detail: true }),
    { kept: { side: true, detail: false }, open });
});

test("the shortcuts window lists the keys the page knows, no more and no fewer", () => {
  const source = readFileSync(new URL("keys.js", js), "utf8");
  const known = new Set([...source.matchAll(/key === "([^"]+)"/g)].map((m) => m[1]));
  for (const key of ["j", "k"]) if (source.includes(`${key}: `)) known.add(key);
  const listed = new Set(SHORTCUTS.flatMap(([, rows]) => rows.flatMap(([keys]) => keys.split(" "))));
  const names = { "⏎": "Enter", esc: "Escape", "⌘A": "a", "⌘Z": "z" };
  for (const key of listed) {
    if (["⌘", "⇧", "1–4"].includes(key)) continue;        // with a click; and a range
    assert(known.has(names[key] ?? key), `${key} is listed, and does nothing`);
  }
  // o is the same as Enter, s and Enter save in a note.
  for (const key of known) {
    const shown = Object.entries(names).find(([k, name]) => name === key && k !== "⌘A")?.[0] ?? key;
    assert(listed.has(shown) || ["o", "s"].includes(key), `${key} does something, and is not listed`);
  }
});
