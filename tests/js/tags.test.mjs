// Choosing a tag, and which words of a search count. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";

const js = new URL("../../src/refs/web/static/js/", import.meta.url);
const { sameTag, tagRows } = await import(new URL("tag_rows.js", js));
const { wordsKept } = await import(new URL("words.js", js));

const TAGS = [{ name: "industrial organization", works: 40, yours: false }, { name: "job market", works: 3, yours: true },
  { name: "Machine-Learning", works: 9, yours: false }];
const names = (typed, more) => tagRows(TAGS, typed, more).map((r) => (r.kind === "new" ? `+${r.value}` : r.value));

test("yours come first, then the most used", () => {
  assert.deepEqual(names(""), ["job market", "industrial organization", "Machine-Learning"]);
});

test("a near match comes before a new tag, and another spelling makes none", () => {
  assert.deepEqual(names("mark"), ["job market", "+mark"]);
  assert.deepEqual(names("machine learning"), ["Machine-Learning"]);
  assert.deepEqual(names("  To   teach "), ["+To teach"]);
  assert.equal(sameTag("Job-Market "), sameTag("job  market"));
});

test("a tag they all have is not offered", () => {
  assert.deepEqual(names("job market", { except: ["Job-market"] }), []);
});

test("a tag is text, not HTML", () => {
  assert(!tagRows([], "<b>x").at(-1).html.includes("<b>x"));
});

test("what a minus leaves out is not marked in the titles", () => {
  assert.equal(wordsKept('demand -survey long-run −author:x').replace(/\s+/g, " ").trim(), "demand long-run");
  assert.equal(wordsKept('-"field experiment" demand').trim(), "demand");
  assert.equal(wordsKept('demand -"field exp').trim(), "demand");
});
