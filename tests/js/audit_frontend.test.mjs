// Regression tests for frontend security, bugs, races, performance, and CSS tokens.
// Run by tests/test_page.py and `node --test tests/js/*.mjs`.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const staticDir = new URL("../../src/refs/web/static/", import.meta.url);
const jsDir = new URL("js/", staticDir);
const cssDir = new URL("css/", staticDir);
const readStatic = (rel) => readFileSync(new URL(rel, staticDir), "utf8");

const { esc } = await import(new URL("api.js", jsDir));

test("esc() escapes HTML metacharacters including single quotes", () => {
  assert.equal(
    esc(`<a title="'x' & \"y\"">`),
    "&lt;a title=&quot;&#39;x&#39; &amp; &quot;y&quot;&quot;&gt;",
  );
  assert.equal(esc(null), "");
  assert.equal(esc(undefined), "");
});

test("router.pushHash syncs with Back/Forward hashchange and does not drop navigation", async () => {
  const listeners = new Map();
  const pushed = [];
  globalThis.location = { hash: "", pathname: "/", search: "" };
  globalThis.history = {
    pushState(_s, _t, url) {
      globalThis.location.hash = url.startsWith("#") ? url : "";
      pushed.push(globalThis.location.hash);
    },
    replaceState(_s, _t, url) {
      globalThis.location.hash = url.startsWith("#") ? url : "";
    },
  };
  globalThis.window = {
    addEventListener(type, fn) { listeners.set(type, fn); },
  };
  const { pushHash } = await import(new URL("router.js", jsDir));

  // Navigate A -> B
  pushHash({ view: "all", collection: "a", collectionFilter: "all", query: "" });
  pushHash({ view: "all", collection: "b", collectionFilter: "all", query: "" });
  assert.deepEqual(pushed, ["#c=a", "#c=b"]);

  // Simulate Back button returning to A
  globalThis.location.hash = "#c=a";
  listeners.get("hashchange")?.();

  // Navigate to B again: must actually push #c=b, not no-op on stale lastHash
  pushHash({ view: "all", collection: "b", collectionFilter: "all", query: "" });
  assert.deepEqual(pushed, ["#c=a", "#c=b", "#c=b"]);

  delete globalThis.window;
  delete globalThis.history;
  delete globalThis.location;
});

test("messages.notice() reappears after dismissing via its action button", async () => {
  const byId = new Map();
  function makeEl(tag) {
    const handlers = {};
    const el = {
      tagName: tag.toUpperCase(),
      id: "",
      className: "",
      hidden: false,
      textContent: "",
      children: [],
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = v; },
      replaceChildren(...nodes) { this.children = [...nodes]; },
      append(...nodes) { this.children.push(...nodes); },
      addEventListener(type, fn) { handlers[type] = fn; },
      click() { handlers.click?.(); },
      set innerHTML(_v) {
        const noticeEl = makeEl("div");
        noticeEl.id = "notice";
        const msgEl = makeEl("div");
        msgEl.id = "message";
        byId.set("notice", noticeEl);
        byId.set("message", msgEl);
      },
    };
    return el;
  }
  globalThis.document = {
    body: { append(el) { if (el.id) byId.set(el.id, el); } },
    getElementById(id) { return byId.get(id) ?? null; },
    createElement(tag) { return makeEl(tag); },
  };
  const { notice } = await import(new URL("messages.js", jsDir));

  let ran = 0;
  notice("Folder blocked", { tone: "bad", actions: [{ label: "Fix", run: () => { ran++; } }] });
  const noticeEl = byId.get("notice");
  assert.equal(noticeEl.hidden, false);
  const btn = noticeEl.children.find((c) => c.tagName === "BUTTON");
  btn.click();
  assert.equal(ran, 1);
  assert.equal(noticeEl.hidden, true);

  // Calling notice with the exact same arguments must show it again.
  notice("Folder blocked", { tone: "bad", actions: [{ label: "Fix", run: () => { ran++; } }] });
  assert.equal(noticeEl.hidden, false);
  assert.equal(noticeEl.children.some((c) => c.textContent === "Folder blocked"), true);

  delete globalThis.document;
});

test("capture.html hardens DOM XSS, postMessage origin/source, job IDs, and proxy URLs", () => {
  const html = readStatic("capture.html");
  assert(!html.includes(`$("colls").innerHTML`), "must not interpolate collection names into innerHTML");
  assert.match(html, /document\.createElement\("option"\)/);
  assert.match(html, /if \(!window\.opener \|\| event\.source !== window\.opener\) return;/);
  assert.match(html, /\/api\/job\/\$\{encodeURIComponent\(jobId\)\}/);
  assert.match(html, /JOB_ID\s*=\s*\/\^\[a-zA-Z0-9_-\]\+\$\//);
  assert.match(html, /verifyUploaded\(event\.data\.cid \|\| cid/);
  assert.match(html, /if \(!response\.ok\)/);
  assert.match(html, /const failed = job\.state !== "done"/);
  assert.match(html, /const isHttp = \(url\) => \/\^https\?:\/i\.test/);
  assert.match(html, /if \(!isHttp\(url\) \|\| !isHttp\(proxy\)\) return;/);
});

test("bookmarklet.html sends X-Refs-Token header, removes form immediately, cleans listener, and has no // comments in grab()", () => {
  const html = readStatic("bookmarklet.html");
  assert(!html.includes(`"?token=" + encodeURIComponent(token)`), "pollToast must not leak token in URL query string");
  assert.match(html, /headers:\s*\{\s*"X-Refs-Token":\s*token\s*\}/);
  assert.match(html, /finally\s*\{\s*if \(form\.parentNode\) form\.parentNode\.removeChild\(form\);/);
  assert(!html.includes("removeChild(form); }, 2000"), "fallback form must be removed immediately after submit");
  assert.match(html, /function stopListening\(\)/);

  // Extract grab() and verify it compiles cleanly when serialized to a single line (no // comments).
  const start = html.indexOf("function grab(refs, token, name)");
  const end = html.indexOf("\n    fetch(\"/api/bookmarklet\")", start);
  assert(start > 0 && end > start, "could not locate grab() in bookmarklet.html");
  const grabSrc = html.slice(start, end).trim();
  const singleLine = grabSrc.replace(/\r?\n/g, " ");
  assert.doesNotThrow(() => new Function(`return (${singleLine});`), "grab() must survive single-line serialization");
});

test("list.js guards non-indexed triage rows, handles search errors cleanly, and avoids per-row RegExp", () => {
  const src = readStatic("js/list.js");
  assert.match(src, /row\.dataset\.i === undefined/);
  assert.match(src, /Number\.isInteger\(i\)/);
  assert(!src.includes("new RegExp("), "groupOf() must not compile RegExp per row");
  assert.match(src, /if \(token === listToken\) sayBad\(/);
});

test("activity.js guards review views from renderList() and uses monotonic checkChanges token", () => {
  const src = readStatic("js/activity.js");
  assert.match(src, /REVIEW_VIEWS/);
  assert.match(src, /changesToken/);
  assert.match(src, /if \(!inReview\(\)\) renderList\(\)/);
});

test("escaping, HTML balance, promise queues, and race guards across UI modules", () => {
  const importer = readStatic("js/importer.js");
  assert.match(importer, /<\/div><\/div>\s*\n\s*<input type="file"/);
  assert.match(importer, /<span class="\$\{esc\(tone\)\}">\$\{esc\(word\)\}<\/span>/);

  const onboarding = readStatic("js/onboarding.js");
  assert.match(onboarding, /\$\{esc\(sentence\(put\.why\)\)\}/);
  assert.match(onboarding, /if \(ob\.saving\) return;/);
  assert.match(onboarding, /if \(service\(\)\.local && !ob\.local\) \{ await findLocal\(\); return; \}/);

  const projects = readStatic("js/projects.js");
  assert.match(projects, /line = next\.catch\(\(\) => \{\}\)/);
  assert.match(projects, /!el\.classList\.contains\(wantClass\)/);
  assert.match(projects, /use\.getAttribute\("href"\) !== wantHref/);

  const projectWindows = readStatic("js/project_windows.js");
  assert.match(projectWindows, /\.catch\(\(\) => \{/);

  const detailExtras = readStatic("js/detail_extras.js");
  assert.match(detailExtras, /searchSeq/);
  assert.match(detailExtras, /onClose:\s*\(\)\s*=>\s*\{\s*clearTimeout\(timer\);\s*abort\?\.abort\(\);/);

  const sidebar = readStatic("js/sidebar.js");
  assert.match(sidebar, /sidebarSeq/);
  assert.match(sidebar, /return targetEl \? \{ el: targetEl/);

  const adding = readStatic("js/adding.js");
  assert.match(adding, /const mine = \+\+seq;/);
  assert.match(adding, /if \(mine !== seq \|\| !it\.el\.isConnected\) return;/);

  const record = readStatic("js/record.js");
  assert.match(record, /state\.items\.find\(\(i\) => i\.work_id === workId\)/);

  const actions = readStatic("js/actions.js");
  assert(!actions.includes("navigator.clipboard.writeText"), "actions.js must use copyText()");
  assert.match(actions, /state\.view === "queue" && leftQueue/);

  const searches = readStatic("js/searches.js");
  assert.match(searches, /state\.savedId = null;/);

  const questions = readStatic("js/questions.js");
  assert.match(questions, /actions:\s*undoable\(`moving \$\{leaf\}`/);

  const notes = readStatic("js/notes.js");
  assert.match(notes, /noteState\("Not saved"\)/);
  assert.match(notes, /if \(!data\?\.note \|\| \$\("note"\) !== box/);

  const detail = readStatic("js/detail.js");
  assert.match(detail, /try \{ return Number\(localStorage\.getItem\("refs-detail-tab"\)\) \|\| 1; \}/);
  assert.match(detail, /\/api\/unidentified\?path=\$\{encodeURIComponent\([^)]+\)\}`, controller\.signal\)/);

  const settings = readStatic("js/settings.js");
  assert.match(settings, /confirmingDiscard/);

  const keys = readStatic("js/keys.js");
  assert.match(keys, /const keys = selectedKeys\(\); if \(keys\.length\) copyKeys\(keys\)/);
  assert.match(keys, /const ids = selectedWorks\(\); if \(ids\.length\) copyBibtex\(ids, retractedNote\(ids\)\)/);

  const menus = readStatic("js/menus.js");
  assert.match(menus, /if \(!response\.ok \|\| data\.detail\) throw new Error/);

  const menu = readStatic("js/menu.js");
  assert.match(menu, /sayBad\(String\(error\?\.message \?\? error\)\)/);

  const batch = readStatic("js/batch.js");
  assert.match(batch, /runPool\(works, 4/);
  assert.match(batch, /catch \{ wrong \|\|= NOT_ANSWERING; return; \}/);

  const workspace = readStatic("js/workspace.js");
  assert.match(workspace, /export function countCollectionItems/);

  const folderImport = readStatic("js/folder_import.js");
  assert.match(folderImport, /new Map\(\)/);
  assert.match(folderImport, /showFolder\(token\); \}, 200\)/);

  const inbox = readStatic("js/inbox.js");
  assert.match(inbox, /new Map\(\)/);
});

test("CSS files follow docs/interface.md token rules and avoid duplicate .row.pick grid-template-columns", () => {
  const triageCss = readFileSync(new URL("triage.css", cssDir), "utf8");
  const detailCss = readFileSync(new URL("detail.css", cssDir), "utf8");
  const dialogsCss = readFileSync(new URL("dialogs.css", cssDir), "utf8");
  const tokensCss = readFileSync(new URL("tokens.css", cssDir), "utf8");

  assert(!detailCss.includes("light-dark("), "detail.css must use tokens from tokens.css");
  assert(!dialogsCss.includes("light-dark("), "dialogs.css must use tokens from tokens.css");
  assert.match(tokensCss, /--badedge:\s*light-dark\(/);
  assert.match(tokensCss, /--badbg:\s*light-dark\(/);
  assert.match(tokensCss, /--metal:\s*light-dark\(/);
  assert(!/\.row\.tri,\s*\.row\.pick\s*\{[^}]*grid-template-columns/.test(triageCss),
    "triage.css must not declare grid-template-columns twice for .row.pick");
});
