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

test("starts refs, and stops the one it started", async (t) => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "refs-desktop-"));
  t.after(() => { delete process.env.REFS_COMMAND; fs.rmSync(folder, { recursive: true }); });
  process.env.REFS_COMMAND = path.join(folder, "refs");
  fs.writeFileSync(process.env.REFS_COMMAND, `#!${process.execPath}
    const [serve, flag, port] = process.argv.slice(2);
    if (serve !== "serve" || flag !== "--port") process.exit(2);
    require("node:http").createServer((_ask, answer) => answer.end('{"generation": 0}')).listen(Number(port), "127.0.0.1");`, { mode: 0o755 });
  const home = await freeAddress();
  const found = await start({ home });
  assert.equal(found.own, true);
  await found.stop();
  assert.equal(await whoAnswers(home), null);

  fs.writeFileSync(process.env.REFS_COMMAND, `#!${process.execPath}\nconsole.error("no settings"); process.exit(3);`, { mode: 0o755 });
  await assert.rejects(start({ home }), /ended with code 3[^]*no settings/);
});

test("finds the installed command without the shell's PATH", () => {
  const find = (there) => command({ packaged: true, env: { PATH: "/usr/bin" }, home: "/Users/ana", exists: (name) => name === there });
  assert.equal(find("/Users/ana/.local/bin/refs").file, "/Users/ana/.local/bin/refs");
  assert.equal(find("/usr/bin/refs").file, "/usr/bin/refs");
  assert.equal(find("/nowhere"), null);
});
