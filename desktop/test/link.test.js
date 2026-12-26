const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { link } = require("../link.js");

test("links the refs command, and leaves one installed some other way alone", (t) => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "refs-link-"));
  t.after(() => fs.rmSync(folder, { recursive: true }));
  const to = path.join(folder, "bin/refs"), from = "/Applications/A.app/Contents/Resources/bin/refs";
  assert.equal(link(from, to), "made");
  assert.equal(link(from, to), "there");
  assert.equal(link(from.replace("A.app", "B.app"), to), "made");
  assert.equal(fs.readlinkSync(to), from.replace("A.app", "B.app"));
  fs.unlinkSync(to);
  fs.symlinkSync("/Users/ana/.local/share/uv/tools/refs/bin/refs", to);
  assert.equal(link(from, to), "taken");
  fs.unlinkSync(to);
  fs.writeFileSync(to, "mine");
  assert.equal(link(from, to), "taken");
  assert.equal(fs.readFileSync(to, "utf8"), "mine");
});
