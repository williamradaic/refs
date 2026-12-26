const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { placeOf } = require("../links.js");

const HOME = "http://refs.localhost:8377/";

test("where links go", () => {
  for (const [url, place] of [
    ["http://refs.localhost:8377/?q=tax#c=bets", "stay"],
    ["http://refs.localhost:8377/file?path=lib%2Fa.pdf", "pdf"],
    ["http://refs.localhost:8377/bookmarklet", "outside"],
    ["http://refs.localhost:8377/capture?cid=1", "outside"],
    ["https://doi.org/10.1000/1", "outside"],
    ["http://refs.localhost:9999/file?path=a.pdf", "outside"],
    ["obsidian://open?vault=v&file=a", "outside"],
    ["file:///etc/passwd", "no"],
    ["javascript:alert(1)", "no"],
    ["not a link", "no"],
  ]) assert.equal(placeOf(url, HOME), place, url);
});

test("main.js intercepts will-redirect, checks displays, and tracks in-flight startup", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "main.js"), "utf8");
  assert.match(src, /contents\.on\("will-navigate",\s*intercept\)/);
  assert.match(src, /contents\.on\("will-redirect",\s*intercept\)/);
  assert.match(src, /screen\.getAllDisplays\(\)/);
  assert.match(src, /insertCSS\(MAC_BAR\)\.catch\(/);
  assert.match(src, /executeJavaScript\(.+\)\.catch\(/);
  assert.match(src, /onSpawn:\s*\(stop\)\s*=>/);
});
