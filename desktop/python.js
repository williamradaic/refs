// `npm run python`: makes bundle/python, a Python of its own with refs in it, for the app
// to carry. A whole Python rather than one frozen program, because refs starts itself again
// with `python -m refs.cli` to read a PDF. Needs uv, which also downloads the Python.

const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const VERSION = "3.14";
const REPO = path.join(__dirname, "..");
const OUT = path.join(__dirname, "bundle", "python");

const run = (file, args, options = {}) => execFileSync(file, args, { cwd: REPO, stdio: ["ignore", "pipe", "inherit"], encoding: "utf8", ...options });
const work = fs.mkdtempSync(path.join(os.tmpdir(), "refs-python-"));
try {
  // Python itself, which works from any folder it is moved to.
  const store = path.join(work, "store");
  run("uv", ["python", "install", "--install-dir", store, "--no-bin", VERSION]);
  const made = fs.readdirSync(store, { withFileTypes: true }).find((entry) => entry.isDirectory() && entry.name.startsWith("cpython-"));
  fs.rmSync(OUT, { recursive: true, force: true });
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.cpSync(path.join(store, made.name), OUT, { recursive: true, verbatimSymlinks: true });
  const python = path.join(OUT, "bin", "python3");

  // What refs needs, exactly as in uv.lock, and refs.
  const needs = path.join(work, "requirements.txt");
  run("uv", ["export", "--quiet", "--frozen", "--no-dev", "--no-emit-project", "--output-file", needs]);
  const install = ["pip", "install", "--quiet", "--python", python, "--break-system-packages", "--link-mode", "copy"];
  run("uv", [...install, "--require-hashes", "--requirements", needs]);
  run("uv", ["build", "--quiet", "--wheel", "--out-dir", work]);
  run("uv", [...install, "--no-deps", ...fs.readdirSync(work).filter((name) => name.endsWith(".whl")).map((name) => path.join(work, name))]);

  // Left out: what refs never uses (Tk, pip, headers), and scripts that name this folder.
  const lib = path.join("lib", `python${VERSION}`);
  for (const name of ["include", "share", "lib/pkgconfig", ...["test", "idlelib", "tkinter", "turtledemo", "ensurepip", "site-packages/pip"].map((part) => path.join(lib, part))]) {
    fs.rmSync(path.join(OUT, name), { recursive: true, force: true });
  }
  const drop = (folder, unwanted) => fs.readdirSync(path.join(OUT, folder)).filter(unwanted)
    .forEach((name) => fs.rmSync(path.join(OUT, folder, name), { recursive: true }));
  drop("bin", (name) => !/^python3(\.\d+)?$/.test(name));
  drop("lib", (name) => /^(itcl|thread|tcl|tk|libtcl|libtk)/.test(name));
  drop(path.join(lib, "lib-dynload"), (name) => name.startsWith("_tkinter"));
  drop(path.join(lib, "site-packages"), (name) => /^pip-/.test(name));

  // Compiled now, since the app may not write into itself. The check is by neither date nor
  // content: copying the app changes the dates.
  run(python, ["-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash", path.join(OUT, "lib")]);
  console.log(run(python, ["-c", "import sys, refs; print('refs', refs.__version__, 'with Python', sys.version.split()[0])"], { cwd: work }).trim());
} finally {
  fs.rmSync(work, { recursive: true, force: true });
}
