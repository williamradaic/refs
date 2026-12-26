// The `refs` command for the terminal: a link in ~/.local/bin to the one inside the app.

const fs = require("node:fs");
const path = require("node:path");

const IN_AN_APP = /\/Contents\/Resources\/bin\/refs$/;

// "made", "there" (already this app's), or "taken" (a refs installed some other way,
// which is left alone). A link to another copy of the app, or to one now gone, is replaced.
function link(from, to) {
  const found = fs.lstatSync(to, { throwIfNoEntry: false });
  if (found) {
    const old = found.isSymbolicLink() ? fs.readlinkSync(to) : "";
    if (old === from) return "there";
    if (!IN_AN_APP.test(old)) return "taken";
    fs.unlinkSync(to);
  }
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.symlinkSync(from, to);
  return "made";
}

module.exports = { link };
