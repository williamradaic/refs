const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { command, start, whoAnswers } = require("../server.js");

const listen = (body) => new Promise((done) => {
  const it = http.createServer((_ask, answer) => answer.end(body)).listen(0, "127.0.0.1", () => done(it));
});
const address = (it) => `http://refs.localhost:${it.address().port}/`;

async function freeAddress() {
  const it = await listen("");
  const home = address(it);
  await new Promise((done) => it.close(done));
  return home;
}

test("tells refs from another program and from nobody", async () => {
  const refs = await listen('{"generation": 3}'), other = await listen("<h1>hello</h1>");
  assert.equal(await whoAnswers(address(refs)), "refs");
  assert.equal(await whoAnswers(address(other)), "other");
  await assert.rejects(start({ home: address(other) }), /Another program is using port/);
  refs.close(); other.close();
  assert.equal(await whoAnswers(await freeAddress()), null);
});

test("leaves a refs that was already running alone", async () => {
  const refs = await listen('{"generation": 3}');
  const found = await start({ home: address(refs) });
  assert.equal(found.own, false);
  await found.stop();
  assert.equal(await whoAnswers(address(refs)), "refs");
  refs.close();
});

// A stand-in for refs, which says what the test wants.
function standIn(t, body) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "refs-desktop-"));
  t.after(() => { delete process.env.REFS_COMMAND; fs.rmSync(folder, { recursive: true }); });
  process.env.REFS_COMMAND = path.join(folder, "refs");
  const write = (text) => fs.writeFileSync(process.env.REFS_COMMAND, `#!${process.execPath}\n${text}`, { mode: 0o755 });
  write(body);
  return { write, log: path.join(folder, "refs.log") };
}
const SERVES = `const [serve, flag, port] = process.argv.slice(2);
  if (serve !== "serve" || flag !== "--port") process.exit(2);
  require("node:http").createServer((ask, answer) => {
    if (ask.url === "/crash") process.exit(1);
    answer.end(JSON.stringify({ generation: process.pid }));
  }).listen(Number(port), "127.0.0.1");`;

test("starts refs, and stops the one it started", async (t) => {
  const { write, log } = standIn(t, SERVES);
  const home = await freeAddress();
  const found = await start({ home, log });
  assert.equal(found.own, true);
  await found.stop();
  assert.equal(await whoAnswers(home), null);

  write(`console.error("no settings"); process.exit(3);`);
  await assert.rejects(start({ home, log }), /ended with code 3[^]*no settings/);
  assert.match(fs.readFileSync(log, "utf8"), /no settings/);
});

test("starts refs again when it ends by itself, but not for ever", async (t) => {
  const { log } = standIn(t, SERVES);
  const home = await freeAddress();
  const found = await start({ home, log });
  t.after(found.stop);
  const crash = () => new Promise((done) => http.get({ host: "127.0.0.1", port: new URL(home).port, path: "/crash" }).on("error", done));
  const answers = async () => {
    for (let n = 0; n < 30; n++) {
      if (await whoAnswers(home) === "refs") return true;
      await new Promise((done) => setTimeout(done, 100));
    }
    return false;
  };
  for (const again of [true, true, true, false]) { await crash(); assert.equal(await answers(), again); }
});

test("runs the refs inside the app, or the checkout", () => {
  assert.equal(command({ resources: "/Applications/A.app/Contents/Resources", env: {} }).file, "/Applications/A.app/Contents/Resources/bin/refs");
  assert.equal(command({ env: {} }).file, "uv");
});
