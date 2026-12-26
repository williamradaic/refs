// The refs server behind the window: the one already running, or one of our own.

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const PORT = 8377;                       // the bookmarklet knows refs by this port
const HOME = `http://refs.localhost:${PORT}/`;
const LOGIN_SERVICE = path.join(os.homedir(), "Library/LaunchAgents/com.williamradaic.refs.plist");
const LOG_LIMIT = 5e6;                   // bytes; a longer log is begun again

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

// The program to run: REFS_COMMAND, the refs inside the packaged app (`resources` is where
// the app keeps its files), or this checkout (`npm start`).
function command({ resources = null, env = process.env } = {}) {
  if (env.REFS_COMMAND) return { file: env.REFS_COMMAND, args: [] };
  if (resources) return { file: path.join(resources, "bin", "refs"), args: [] };
  return { file: "uv", args: ["run", "refs"], cwd: path.join(__dirname, "..") };
}

// Resolves to { home, own, stop } once refs answers. `stop` ends only a server started
// here: one that was already running (the login service) is left as it was. A server of
// our own that ends by itself is started again, up to three times a minute.
// `log`: the file its output goes to. `service`: the login service's file; where there
// is one it gets `head` ms to answer first, since both may be starting at login.
async function start({ resources, log, home = HOME, patience = 60000, service = LOGIN_SERVICE, head = 20000 }) {
  const { port } = new URL(home);
  const until = Date.now() + (Number(port) === PORT && fs.existsSync(service) ? head : 0);
  let there = await whoAnswers(home);
  while (there === null && Date.now() < until) { await wait(300); there = await whoAnswers(home); }
  if (there === "refs") return { home, own: false, stop: async () => {} };
  if (there === "other") throw new Error(`Another program is using port ${port}. Quit it, then open the app again.`);

  const run = command({ resources });
  fs.mkdirSync(path.dirname(log), { recursive: true });
  if ((fs.statSync(log, { throwIfNoEntry: false })?.size ?? 0) > LOG_LIMIT) fs.truncateSync(log);
  const from = fs.statSync(log, { throwIfNoEntry: false })?.size ?? 0;

  let child, ended = null, ready = false, stopping = false;
  const begun = [];
  const launch = () => {
    if (stopping) return;
    ended = null;
    begun.push(Date.now());
    const out = fs.openSync(log, "a");   // a file, not a pipe: refs can write even if the app is gone
    child = spawn(run.file, [...run.args, "serve", "--port", port, "--with-parent"], { cwd: run.cwd ?? os.homedir(), stdio: ["ignore", out, out] });
    fs.closeSync(out);
    const over = (why) => {
      if (ended !== null) return;
      ended = why;
      if (ready && begun.filter((at) => at > Date.now() - 60000).length <= 3) setTimeout(launch, 500);
    };
    child.on("error", (error) => over(error.message));
    child.on("exit", (code, signal) => over(`it ended with ${signal ?? `code ${code}`}`));
  };
  const stop = async () => {
    stopping = true;
    if (ended !== null) return;
    child.kill("SIGTERM");
    for (let n = 0; n < 50 && ended === null; n++) await wait(100);
    if (ended === null) child.kill("SIGKILL");
  };

  launch();
  const last = Date.now() + patience;
  while (Date.now() < last && ended === null) {
    if (await whoAnswers(home) === "refs") { ready = true; return { home, own: true, stop }; }
    await wait(150);
  }
  const why = ended ?? "it did not answer in time";
  await stop();
  const said = fs.readFileSync(log).subarray(from).toString().slice(-2000).trim();
  throw new Error(`refs could not start: ${why}.\n\n${said}`.trim());
}

module.exports = { HOME, command, start, whoAnswers };
