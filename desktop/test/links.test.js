const assert = require("node:assert/strict");
const { test } = require("node:test");
const { placeOf } = require("../links.js");

const HOME = "http://refs.localhost:8377/";

test("where links go", () => {
  for (const [url, place] of [
    ["http://refs.localhost:8377/?q=tax#c=bets", "stay"],
    ["http://refs.localhost:8377/file?path=lib%2Fa.pdf", "pdf"],
    ["http://refs.localhost:8377/bookmarklet", "outside"],
    ["https://doi.org/10.1000/1", "outside"],
    ["http://refs.localhost:9999/file?path=a.pdf", "outside"],
    ["obsidian://open?vault=v&file=a", "outside"],
    ["file:///etc/passwd", "no"],
    ["javascript:alert(1)", "no"],
    ["not a link", "no"],
  ]) assert.equal(placeOf(url, HOME), place, url);
});
