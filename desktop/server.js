// The refs server behind the window: the one already running, or one of our own.

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const PORT = 8377;                       // the bookmarklet knows refs by this port
const HOME = `http://refs.localhost:${PORT}/`;

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

// Who answers at this address: "refs", "other" (some other program), or null (nobody).
function whoAnswers(home) {
  const { port } = new URL(home);
  return new Promise((done) => {
    const ask = http.get({ host: "127.0.0.1", port, path: "/api/changes", headers: { Host: "localhost" }, timeout: 2000 }, (answer) => {
      let text = "";
      answer.setEncoding("utf8");
      answer.on("data", (part) => { text += part; });
      answer.on("error", () => done("other"));
      answer.on("end", () => {
        try { done("generation" in JSON.parse(text) ? "refs" : "other"); } catch { done("other"); }
      });
    });
    ask.on("timeout", () => { ask.destroy(); done("other"); });
    ask.on("error", (error) => done(error.code === "ECONNREFUSED" ? null : "other"));
  });
}

// The program to run: REFS_COMMAND, this checkout (`npm start`), or the installed `refs`.
// An app opened from Finder does not get the shell's PATH, so the usual places are named.
function command({ packaged, env = process.env, home = os.homedir(), exists = fs.existsSync } = {}) {
  if (env.REFS_COMMAND) return { file: env.REFS_COMMAND, args: [] };
  if (!packaged) return { file: "uv", args: ["run", "refs"], cwd: path.join(__dirname, "..") };
  const folders = [path.join(home, ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", ...(env.PATH ?? "").split(path.delimiter)];
  const file = folders.filter(Boolean).map((folder) => path.join(folder, "refs")).find((name) => exists(name));
  return file ? { file, args: [] } : null;
}

// Resolves to { home, stop } once refs answers. `stop` ends only a server started here:
// one that was already running (the login service) is left as it was.
async function start({ packaged, home = HOME, log = () => {}, patience = 60000 } = {}) {
  const there = await whoAnswers(home);
  if (there === "refs") return { home, own: false, stop: async () => {} };
  if (there === "other") throw new Error(`Another program is using port ${new URL(home).port}. Quit it, then open the app again.`);

  const run = command({ packaged });
  if (!run) throw new Error("The refs command was not found. Install refs first, then open the app again.");
  const child = spawn(run.file, [...run.args, "serve", "--port", new URL(home).port], { cwd: run.cwd, stdio: ["ignore", "pipe", "pipe"] });
  let ended = null, said = "";
  const hear = (data) => { said = (said + data).slice(-2000); log(String(data)); };
  child.stdout.on("data", hear);
  child.stderr.on("data", hear);
  child.on("error", (error) => { ended ??= error.message; });
  child.on("exit", (code, signal) => { ended ??= `it ended with ${signal ?? `code ${code}`}`; });

  const stop = async () => {
    if (ended !== null) return;
    child.kill("SIGTERM");
    for (let n = 0; n < 50 && ended === null; n++) await wait(100);
    if (ended === null) child.kill("SIGKILL");
  };

  const until = Date.now() + patience;
  while (Date.now() < until && ended === null) {
    if (await whoAnswers(home) === "refs") return { home, own: true, stop };
    await wait(150);
  }
  const why = ended ?? "it did not answer in time";
  await stop();
  throw new Error(`refs could not start: ${why}.\n\n${said.trim()}`.trim());
}

module.exports = { HOME, command, start, whoAnswers };
