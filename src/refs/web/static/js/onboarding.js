// First-run onboarding wizard (extracted from app.js).

import { $, aiNote, esc, get, post, say } from "./api.js";
import { blockedHtml } from "./access.js";

const ob = {
  step: 0, info: null, library: null, survey: null, open: new Set(),
  roots: new Set(), dump: "papers-dump", exclude: new Set(), noLlm: new Set(),
  notes: null, read: "dump", saving: false, startedPass: null,
  zotero: { folder: "", found: null, error: "", bring: true, copy: true },
};
const OB_STEPS = ["welcome", "library", "papers", "dump", "zotero", "private", "notes", "reading", "progress"];
let obStatus = null;
let obLibrary = null;             // how many papers and unidentified PDFs setup ended with
// The AI service chosen here (saved with everything else at the end).
const obAi = () => ob.info.ai_services.find((s) => s.provider === (ob.ai ?? ob.info.ai));
const obHasKey = () => obAi().key !== "missing";
// The subject whose fields and methods papers are tagged with (null: lists of your own).
const obSubject = () => ob.subject ?? ob.info.subject;
// What to read, unless you chose: everything when it is free or cheap.
const obReadDefault = () => (!obHasKey() || obToRead() * obAi().per_pdf <= 5 ? "all" : "dump");

const obUnder = (path, folders) => [...folders].some((f) => path === f || path.startsWith(f + "/"));
function obPdfs() {
  let n = 0;
  const walk = (node) => {
    if (ob.roots.has(node.path) && !obUnder(node.path, ob.exclude)) { n += node.pdfs; return; }
    node.children.forEach(walk);
  };
  if (ob.survey) walk(ob.survey.tree);
  return n;
}
// The Zotero step is there only when there is a Zotero library to bring in.
const obSkipped = (name) => name === "zotero" && !ob.zotero.folder;
const obBringing = () => Boolean(ob.zotero.folder && ob.zotero.bring && ob.zotero.found);
const obZoteroPdfs = () => (obBringing() && ob.zotero.copy ? ob.zotero.found.pdfs : 0);
const obToRead = () => obPdfs() + obZoteroPdfs();
const megabytes = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
const obRules = () => (ob.survey?.term_rules ?? []).filter((r) => obUnder(r.split("/{term}")[0], ob.roots));
// Where notes go unless you chose: your Obsidian vault, or a folder in the library.
const obPlainNotes = () => `${ob.library.replace(/\/+$/, "")}/${ob.info.notes_name}`;
const obNotes = () => ob.notes ?? (ob.info.notes || ob.info.notes_in_vaults[0] || obPlainNotes());
const dollars = (x) => (x < 0.01 ? "under $0.01" : `about $${x < 10 ? x.toFixed(2) : Math.round(x)}`);

function obTree(node, depth) {
  const kids = node.children.filter((c) => c.pdfs > 0 || depth === 0);
  return kids.map((c) => {
    const inside = obUnder(c.path, [...ob.roots].filter((r) => r !== c.path));
    const checked = ob.roots.has(c.path) || inside;
    const more = c.children.some((g) => g.pdfs > 0);
    const opened = ob.open.has(c.path);
    const refused = ob.survey.blocked.some((b) => b.path === c.path);
    return `<div class="ob-row${c.pdfs ? "" : " dim"}" style="padding-left:${depth * 2.5}ch">
      <button class="act ob-fold" data-ob-fold="${esc(c.path)}"${more ? "" : " disabled"}>${more ? (opened ? "▾" : "▸") : " "}</button>
      <label><input type="checkbox" data-ob-root="${esc(c.path)}"${checked ? " checked" : ""}${inside ? " disabled" : ""}>
      ${esc(c.name)}</label><span class="n${refused ? " bad" : ""}">${refused ? "cannot read" : c.pdfs.toLocaleString()}</span></div>`
      + (opened ? obTree(c, depth + 1) : "");
  }).join("");
}

function drawOnboarding() {
  const box = $("onboard");
  const info = ob.info;
  const name = OB_STEPS[ob.step];
  const back = ob.step > 1 && name !== "progress" ? `<button class="act" data-ob-back="1">back</button>` : "";
  const next = (label = "next", disabled = false) =>
    `<button class="act primary" data-ob-next="1"${disabled ? " disabled" : ""}>${label}</button>`;
  const dots = OB_STEPS.slice(1, -1).filter((s) => !obSkipped(s))
    .map((s) => `<span class="${OB_STEPS.indexOf(s) <= ob.step ? "on" : ""}">·</span>`).join("");
  let body = "";

  if (name === "welcome") {
    body = `<h1>Set up refs</h1>
      <p>refs indexes the PDFs you already keep in folders (Dropbox, iCloud Drive, any folder),
      works out what each paper is, and follows the folders as you add, move and rename files.
      Your files stay where they are.</p>
      <p class="where">A few questions: where your papers are, what to keep private, and how
      much to read with an AI service. Everything can be changed later under settings.</p>
      <div class="ob-nav">${next("start")}</div>`;
  } else if (name === "library") {
    const options = [...info.libraries];
    if (!options.some((o) => o.path === ob.library)) options.push({ label: "chosen", path: ob.library });
    body = `<h1>Where do you keep your papers?</h1>
      <p class="where">The library folder: refs looks for papers inside it, and nowhere else.
      Usually your Dropbox or iCloud Drive.</p>
      <div class="ob-choices">${options.map((o) => `<label><input type="radio" name="ob-lib" value="${esc(o.path)}"
        ${o.path === ob.library ? " checked" : ""}> ${esc(o.label)} <span class="badge">${esc(o.path)}</span></label>`).join("")}</div>
      <button class="act" data-ob-choose="library">choose another folder…</button>
      <div class="ob-nav">${back}${next()}</div>`;
  } else if (name === "papers") {
    if (!ob.survey) body = `<h1>Counting PDFs …</h1><p class="where">in ${esc(ob.library)}</p>`;
    else if (ob.survey.error) body = `<h1>That folder cannot be read</h1><p class="bad">${esc(ob.survey.error)}</p><div class="ob-nav">${back}</div>`;
    else if (ob.survey.blocked.some((b) => !b.path)) {
      body = `<h1>refs cannot open that folder</h1>${blockedHtml(ob.survey.blocked, ob.survey.program, { library: ob.library, retry: false })}
        <div class="ob-nav">${back}<button class="act primary" data-ob-recount="1">try again</button></div>`;
    } else {
      const n = obPdfs();
      const none = !ob.survey.tree.pdfs && !ob.survey.blocked.length;
      body = `<h1>Which folders hold papers?</h1>
        <p class="where">Tick the folders refs should watch; everything inside them is included.
        Numbers are PDFs. ▸ opens a folder, so you can pick only part of it.</p>
        ${ob.survey.complete ? "" : `<p class="bad">This library is large: counting stopped after ${ob.survey.seconds} s, so the numbers are low.</p>`}
        ${blockedHtml(ob.survey.blocked, ob.survey.program, { retry: false })}
        ${ob.survey.blocked.length ? `<p><button class="act" data-ob-recount="1">count again</button></p>` : ""}
        ${none ? `<p class="bad">There are no PDFs in ${esc(ob.library)}. Go back to choose another folder, or tick one to start with an empty library.</p>` : ""}
        <div class="ob-tree">${obTree(ob.survey.tree, 0)}</div>
        <p class="ob-sum">${ob.roots.size ? `${n.toLocaleString()} PDFs in ${ob.roots.size} folder${ob.roots.size > 1 ? "s" : ""}` : "nothing chosen yet"}</p>
        ${obRules().map((r) => `<p class="where">Term folders in <b>${esc(r.split("/{term}")[0])}</b>: the folders inside each term are courses, grouped by term.</p>`).join("")}
        <div class="ob-nav">${back}${next("next", !ob.roots.size)}</div>`;
    }
  } else if (name === "dump") {
    body = `<h1>Where should new papers go?</h1>
      <p class="where">The quick-add folder. Papers you add in refs are saved here, and refs gives them tidy names. Created if it does not exist, inside the library folder.</p>
      <div class="adder"><input id="ob-dump" value="${esc(ob.dump)}" spellcheck="false" autocomplete="off"></div>
      ${ob.zotero.folder ? "" : `<p class="where">Coming from Zotero? Setup is the one time refs can bring that library in, and it is not in the usual place on this Mac.
        <button class="act" data-ob-choose="zotero">choose Zotero's data folder…</button></p>`}
      <div class="ob-nav">${back}${next()}</div>`;
  } else if (name === "zotero") {
    body = obZoteroHtml(back, next);
  } else if (name === "private") {
    const shown = (ob.survey?.suggestions ?? []).filter((s) => obUnder(s.path, ob.roots));
    const row = (path, kind) => {
      const set = kind === "no_llm" ? ob.noLlm : ob.exclude;
      return `<label><input type="checkbox" data-ob-private="${esc(path)}" data-kind="${kind}"${set.has(path) ? " checked" : ""}>
        ${esc(path)} <span class="badge">· ${kind === "no_llm" ? "index, but never send to the AI" : "leave out entirely"}</span></label>`;
    };
    const chosen = [...ob.exclude].map((p) => [p, "exclude"]).concat([...ob.noLlm].map((p) => [p, "no_llm"]));
    const listed = new Set(shown.map((s) => s.path));
    body = `<h1>Anything private in there?</h1>
      <p class="where">Paperwork (visa, taxes, insurance) can be <b>left out entirely</b>. Confidential work (a manuscript you referee) can be indexed but <b>never sent to an AI service</b>.</p>
      ${shown.length ? `<p>Suggested from folder names:</p>` : `<p class="where">No folder names suggest paperwork.</p>`}
      <div class="ob-choices">${shown.map((s) => row(s.path, s.kind)).join("")}
        ${chosen.filter(([p]) => !listed.has(p)).map(([p, k]) => row(p, k)).join("")}</div>
      <div class="acts"><button class="act" data-ob-choose="exclude">leave out a folder…</button>
        <button class="act" data-ob-choose="no_llm">keep a folder from the AI…</button></div>
      <div class="ob-nav">${back}${next()}</div>`;
  } else if (name === "notes") {
    const at = obNotes();
    const places = [...new Set([...info.notes_in_vaults, obPlainNotes(), info.notes, at].filter(Boolean))];
    const about = (p) => (info.notes_in_vaults.includes(p) ? "in your Obsidian vault"
      : p === obPlainNotes() ? "in the library folder" : "");
    body = `<h1>Where should your notes go?</h1>
      <p class="where">What you write about a paper in refs is saved as a Markdown file, one per paper, in a folder
      you choose. Open them in any editor; a folder in an Obsidian vault works too. Created if it does not exist.</p>
      <div class="ob-choices">${places.map((p) => `<label><input type="radio" name="ob-notes" value="${esc(p)}"
        ${p === at ? " checked" : ""}> ${esc(p)}${about(p) ? ` <span class="badge">· ${about(p)}</span>` : ""}</label>`).join("")}
        <label><input type="radio" name="ob-notes" value=""${at ? "" : " checked"}> no notes for now</label></div>
      <button class="act" data-ob-choose="notes">choose another folder…</button>
      <div class="ob-nav">${back}${next()}</div>`;
  } else if (name === "reading") {
    const n = obToRead();
    const cost = n * obAi().per_pdf;
    const minutes = Math.max(1, Math.round(n * 4 / 60));
    const key = { set: "found in the macOS Keychain", environment: `from ${obAi().key_env}` }[obAi().key];
    const option = (value, label, note) => `<label><input type="radio" name="ob-read" value="${value}"
      ${ob.read === value ? " checked" : ""}> ${label} <span class="badge">· ${note}</span></label>`;
    const withKey = obHasKey();
    body = `<h1>Identifying your papers</h1>
      <p><b>With an API key</b> for one of these services, refs sends the text of each PDF's first three pages (an image of page one for scans) to it, then checks Crossref and OpenAlex. It also writes a short summary and tags.</p>
      <p><b>Without one</b>, refs identifies the PDFs that print a DOI, arXiv or NBER number, by asking Crossref or arXiv. Free, and no page text is sent. The rest are listed by file name until you add a key.</p>
      <div class="label">Service</div>
      <p><select id="ob-ai">${info.ai_services.map((a) => `<option value="${esc(a.provider)}"${a === obAi() ? " selected" : ""}>${esc(a.label)}</option>`).join("")}</select>
        <span class="where">${esc(obAi().model)}, about $${Number(obAi().per_pdf.toPrecision(1))} a PDF</span></p>
      ${aiNote(obAi().provider)}
      <div class="label">${esc(obAi().company)} API key${withKey ? "" : " (optional)"}</div>
      ${key ? `<p class="where">${esc(key)} ✓</p>` : `<p class="where">Create one at
        <a href="${esc(obAi().key_page)}" target="_blank" rel="noreferrer">${esc(new URL(obAi().key_page).host)}</a>,
        then paste it here (stored in the macOS Keychain).</p>
        <div class="adder"><input id="ob-key" type="password" placeholder="${obAi().key_prefix ? `${esc(obAi().key_prefix)}…` : "paste the key"}" autocomplete="off" spellcheck="false">
        <button class="act" data-ob-key="1">check and save</button></div>`}
      <div class="label">Subject</div>
      <p><select id="ob-subject">${obSubject() ? "" : `<option value="" selected>your own lists</option>`}${info.subjects.map((s) =>
        `<option${s.name === obSubject() ? " selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
        <span class="where">the fields and methods the AI tags papers with; edit them under settings</span></p>
      <div class="label">What to identify</div>
      <div class="ob-choices">
        ${option("all", `everything: ${obZoteroPdfs() ? "up to " : ""}${n.toLocaleString()} PDFs now`, withKey ? `${dollars(cost)}, ${minutes} min or so, then each new PDF` : "free, then each new PDF")}
        ${option("dump", "only papers I add from now on", "the others are listed as “not identified yet”")}
        ${option("none", "nothing for now", "read later with <code>refs process</code>")}
      </div>
      ${withKey && ob.read === "all" && cost > info.read_cap ? `<p class="where">Above the monthly limit ($${info.read_cap}): raise it under settings.</p>` : ""}
      <div class="ob-nav">${back}${next(ob.saving ? "saving …" : "finish setup", ob.saving)}</div>
      ${ob.error ? `<p class="bad">${esc(ob.error)}</p>` : ""}`;
  } else if (name === "progress") {
    body = obProgressHtml();
  }
  box.innerHTML = `<div class="ob-page"><div class="ob-dots">${dots}</div>${body}</div>`;
}

function obZoteroHtml(back, next) {
  const z = ob.zotero;
  const other = `<button class="act" data-ob-choose="zotero">choose another folder…</button>`;
  if (z.error) {
    return `<h1>Bring in your Zotero library?</h1><p class="bad">${esc(z.error)}</p>
      <div class="acts"><button class="act" data-ob-zotero="again">try again</button>${other}</div>
      <div class="ob-nav">${back}${next("go on without it")}</div>`;
  }
  if (!z.found) return `<h1>Reading your Zotero library …</h1><p class="where">in ${esc(z.folder)}</p><div class="ob-nav">${back}</div>`;
  const f = z.found;
  const n = (count, one, many) => (count ? `<li>${count.toLocaleString()} ${count === 1 ? one : many}</li>` : "");
  const left = [f.other && `${f.other.toLocaleString()} ${f.other === 1 ? "item that is" : "items that are"} not papers or books (web pages, for example)`,
    f.loose_notes && `${f.loose_notes.toLocaleString()} ${f.loose_notes === 1 ? "note" : "notes"} without a reference`,
    f.missing && `${f.missing.toLocaleString()} ${f.missing === 1 ? "PDF whose file is" : "PDFs whose files are"} not on this Mac`].filter(Boolean);
  return `<h1>Bring in your Zotero library?</h1>
    <p class="where">${esc(z.folder)} ${other}</p>
    <ul class="ob-list">
      ${n(f.references, "reference", "references")}
      ${n(f.pdfs, "PDF", "PDFs")}
      ${n(f.highlights, "highlight or comment made in Zotero's reader", "highlights and comments made in Zotero's reader")}
      ${n(f.notes, "note", "notes")}
      ${n(f.collections, "collection", "collections")}
    </ul>
    <p class="where">Tags and citation keys come too. ${left.length ? `Left in Zotero: ${left.join("; ")}.` : ""}
      This is offered only now, during setup. Zotero itself is not changed.</p>
    <div class="ob-choices">
      <label><input type="radio" name="ob-zotero" value="yes"${z.bring ? " checked" : ""}> bring it in</label>
      <label><input type="radio" name="ob-zotero" value="no"${z.bring ? "" : " checked"}> start without it</label>
    </div>
    ${z.bring && f.pdfs ? `<div class="ob-choices"><label><input type="checkbox" data-ob-zotero-copy="1"${z.copy ? " checked" : ""}>
      copy the PDFs that are only in Zotero into ${esc(ob.dump)} <span class="badge">· up to ${megabytes(f.bytes)}</span></label></div>
      ${f.highlights ? `<p class="where">Your highlights are drawn into those copies, so any PDF program shows them. PDFs already in your folders are not altered: refs lists their highlights with the paper.</p>` : ""}` : ""}
    <div class="ob-nav">${back}${next()}</div>`;
}

function obProgressHtml() {
  const s = obStatus;
  const p = s?.progress;
  const finished = s && !p && !s.pending && s.last_pass && s.last_pass !== ob.startedPass;
  if (!ob.info.watching) {
    return `<h1>Saved</h1><p class="where">Running without the folder watcher (--no-watch). Run <code>refs process --all</code> to read.</p>
      <div class="ob-nav"><button class="act primary" data-ob-done="1">open my library</button></div>`;
  }
  if (!finished) {
    const what = !p ? "starting …"
      : p.stage === "scanning" ? `scanning: ${p.done.toLocaleString()} of ${p.total.toLocaleString()} PDFs`
      : p.stage === "zotero" ? `bringing in your Zotero library: ${p.done.toLocaleString()} of ${p.total.toLocaleString()}`
      : p.stage === "indexing" ? "building the search index (the first time, this downloads a 130 MB search model)"
      : p.stage === "filing" ? "filing what was read and updating the index"
      : `${s.reader === "identifiers" ? "looking up printed identifiers" : `reading with ${s.ai?.name ?? "the AI"}`}: ${p.done.toLocaleString()} of ${p.total.toLocaleString()} PDFs`;
    const share = p && p.total ? Math.round((100 * p.done) / p.total) : 0;
    return `<h1>Setting up your library</h1><p>${esc(what)}</p>
      <div class="ob-bar"><span style="width:${share}%"></span></div>
      <p class="where">You can use refs while this runs; reading continues in the background.</p>
      <div class="ob-nav"><button class="act" data-ob-done="1">use refs now</button></div>`;
  }
  const login = { running: "refs runs in the background and starts at login ✓",
                  installed: "refs is set to start at login",
                  none: "Run <code>refs service install</code> in Terminal to start at login." }[ob.info.service];
  return `<h1>Your library is ready</h1>
    ${obOutcome(s)}
    <div class="label">Next</div>
    <ul class="ob-list">
      <li>Search with <kbd>/</kbd>, open with <kbd>⏎</kbd>, all keys with <kbd>?</kbd>.</li>
      <li>Add papers with the <a href="/bookmarklet" target="_blank">bookmarklet</a>, or with <kbd>a</kbd>.</li>
      <li>${login}</li>
    </ul>
    <div class="ob-nav"><button class="act primary" data-ob-done="1">open my library</button></div>`;
}

// What setup ended with. A library that looks empty always says why.
function obOutcome(s) {
  const n = (count, one, many) => `${count.toLocaleString()} ${count === 1 ? one : many}`;
  let html = blockedHtml(s.blocked, ob.info.program);
  if (s.zotero?.state === "failed") {
    html += `<div class="blocked"><p class="bad">Your Zotero library was not brought in: ${esc(s.zotero.error)}.</p>
      <div class="acts"><button class="act" data-ob-zotero="retry">try again</button>
        <button class="act" data-ob-zotero="skip">go on without it</button></div></div>`;
  }
  if (s.zotero?.state === "done") html += s.zotero.lines.map((line) => `<p>${esc(line)}</p>`).join("");
  const { all = 0, unprocessed = 0 } = obLibrary ?? {};
  if (all) html += `<p>${n(all, "paper", "papers")} ${s.zotero?.state === "done" ? "in your library" : "identified"}.</p>`;
  if (unprocessed) {
    const why = s.held ? `They wait for your OK, because reading them costs about $${s.held.dollars.toFixed(2)}: “read them” is at the bottom of the page.`
      : ob.read !== "all" ? "You chose not to identify them now."
      : s.reader === "identifiers" ? "They print no DOI, arXiv or NBER number that refs could match. With an API key, an AI service can read them."
      : "refs could not read them this time; the watcher panel (w) says why.";
    html += `<p>${n(unprocessed, "PDF is", "PDFs are")} not identified yet. ${why}</p>
      <p class="where">They are listed by file name at the end of “all papers”, where you can identify them any time.</p>`;
  }
  if (!all && !unprocessed && !s.blocked?.length) {
    html += `<p>There are no PDFs in the folders you chose yet. Add a paper with <kbd>a</kbd>, or choose other folders under settings (<kbd>,</kbd>).</p>`;
  }
  return html;
}

async function obCount() {
  ob.survey = null; drawOnboarding();
  const answer = await fetch(`/api/onboarding/survey?root=${encodeURIComponent(ob.library)}`);
  ob.survey = await answer.json();
  drawOnboarding();
}

async function obReadZotero() {
  const z = ob.zotero;
  z.found = null; z.error = ""; drawOnboarding();
  const folder = z.folder;
  const answer = await fetch(`/api/onboarding/zotero?folder=${encodeURIComponent(folder)}`)
    .then((r) => r.json(), () => ({ error: "refs did not answer." }));
  if (folder !== z.folder) return;            // another folder was chosen meanwhile
  if (answer.error) z.error = answer.error; else z.found = answer;
  drawOnboarding();
}

async function obFollow() {
  while (OB_STEPS[ob.step] === "progress" && $("onboard")) {
    try { obStatus = await get("/api/changes"); } catch {}
    const finished = obStatus && !obStatus.progress && !obStatus.pending
      && obStatus.last_pass && obStatus.last_pass !== ob.startedPass;
    if (finished) { try { obLibrary = (await get("/api/sidebar")).presets; } catch {} }
    drawOnboarding();
    if (finished || !ob.info.watching) return;
    await new Promise((r) => setTimeout(r, 1000));
  }
}

async function obNext() {
  const name = OB_STEPS[ob.step];
  const box = $("onboard");
  if (name === "library") {
    ob.library = box.querySelector("input[name=ob-lib]:checked")?.value ?? ob.library;
    ob.roots.clear(); ob.open.clear();
    ob.exclude.clear(); ob.noLlm.clear(); ob.suggested = false;
    ob.step++;
    return obCount();
  }
  if (name === "dump") {
    ob.dump = $("ob-dump").value.trim().replace(/^\/+|\/+$/g, "") || ob.info.dump;
    if (!ob.suggested) {
      ob.suggested = true;
      for (const s of ob.survey?.suggestions ?? []) {
        if (s.ticked && obUnder(s.path, ob.roots)) (s.kind === "no_llm" ? ob.noLlm : ob.exclude).add(s.path);
      }
    }
  }
  if (name === "notes") {
    // Kept only when it is not the suggestion, which follows the library folder.
    const picked = box.querySelector("input[name=ob-notes]:checked")?.value ?? "";
    if (picked !== obNotes()) ob.notes = picked;
  }
  if (name === "reading") return obFinish();
  do ob.step++; while (obSkipped(OB_STEPS[ob.step]));
  if (OB_STEPS[ob.step] === "zotero" && !ob.zotero.found) return obReadZotero();
  if (OB_STEPS[ob.step] === "reading" && !ob.readChosen) {
    ob.read = obReadDefault();
  }
  drawOnboarding();
}

async function obFinish() {
  ob.read = $("onboard").querySelector("input[name=ob-read]:checked")?.value ?? ob.read;
  ob.saving = true; ob.error = null; drawOnboarding();
  ob.startedPass = (await get("/api/changes")).last_pass;
  const changes = {
    dropbox_root: ob.library, roots: [...ob.roots], dump: ob.dump,
    exclude_paths: [...ob.exclude], no_llm: [...ob.noLlm],
    notes_folder: obNotes(), auto_process: ob.read,
    contexts: obRules(), ai_provider: obAi().provider,
  };
  const subject = ob.info.subjects.find((s) => s.name === ob.subject);
  if (subject && subject.name !== ob.info.subject) Object.assign(changes, { fields: subject.fields, methods: subject.methods });
  const response = await fetch("/api/settings", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ changes, approve_reads: ob.read === "all",
      zotero_import: obBringing() ? { folder: ob.zotero.folder, copy_pdfs: ob.zotero.copy } : null }) });
  const answer = await response.json();
  ob.saving = false;
  if (!response.ok) { ob.error = answer.error; return drawOnboarding(); }
  ob.step++;
  obFollow();
}

export async function maybeOnboard(ctx) {
  const info = await get("/api/onboarding");
  if (!info.needed) return;
  ob.info = info;
  ob.library = info.libraries[0]?.path ?? info.library;
  ob.dump = info.dump;
  ob.zotero.folder = info.zotero ?? "";
  let box = $("onboard");
  if (!box) {
    box = document.createElement("section");
    box.id = "onboard";
    box.setAttribute("aria-label", "Set up refs");
    document.querySelector("main").append(box);
  }
  drawOnboarding();

  document.addEventListener("click", async (event) => {
    const cur = $("onboard");
    const el = event.target.closest("button");
    if (!cur || !el || !cur.contains(el)) return;
    const d = el.dataset;
    if (d.obNext) await obNext();
    else if (d.obRecount) await obCount();
    else if (d.access === "retry") {            // on the last page: follow the new pass
      obStatus = null; obLibrary = null;
      ob.startedPass = (await get("/api/changes")).last_pass;
      drawOnboarding(); obFollow();
    }
    else if (d.obZotero === "again") await obReadZotero();
    else if (d.obZotero) {                      // on the last page: the import failed
      const before = (await get("/api/changes")).last_pass;
      await post("/api/onboarding/zotero", { what: d.obZotero });
      if (d.obZotero === "retry") { obStatus = null; obLibrary = null; ob.startedPass = before; }
      drawOnboarding(); obFollow();
    }
    else if (d.obBack) { do ob.step--; while (obSkipped(OB_STEPS[ob.step])); drawOnboarding(); }
    else if (d.obFold) { ob.open.has(d.obFold) ? ob.open.delete(d.obFold) : ob.open.add(d.obFold); drawOnboarding(); }
    else if (d.obChoose) {
      const kind = d.obChoose;
      if (kind === "zotero" && $("ob-dump")) ob.dump = $("ob-dump").value.trim() || ob.dump;
      const answer = await post("/api/settings/folder", {
        prompt: { library: "refs: the library folder", notes: "refs: a folder for your notes",
                  zotero: "refs: the Zotero data folder (it holds zotero.sqlite)",
                  exclude: "refs: a folder to leave out", no_llm: "refs: a folder to keep from the AI" }[kind],
        kind: ["library", "notes", "zotero"].includes(kind) ? kind : "folders", library: ob.library });
      if (answer.error) say(answer.error, 8000);
      if (!answer.path) return;
      if (kind === "library") ob.library = answer.path;
      else if (kind === "notes") ob.notes = answer.path;
      else if (kind === "zotero") {
        ob.zotero.folder = answer.path;
        if (OB_STEPS[ob.step] === "dump") return obNext();
        return obReadZotero();
      }
      else (kind === "no_llm" ? ob.noLlm : ob.exclude).add(answer.path);
      drawOnboarding();
    } else if (d.obKey) {
      const input = $("ob-key");
      say(`checking the key with ${obAi().company} …`, 0);
      const response = await fetch("/api/settings/key", { method: "POST",
        headers: { "Content-Type": "application/json", "X-Refs": "1" }, body: JSON.stringify({ key: input.value, provider: obAi().provider }) });
      const answer = await response.json();
      if (!response.ok) { say(answer.error, 8000); return; }
      say("key saved in the Keychain");
      obAi().key = answer.key;
      if (!ob.readChosen) ob.read = obReadDefault();
      drawOnboarding();
    } else if (d.obDone) {
      cur.remove();
      ctx.loadSidebar(); ctx.search();
    }
  });

  document.addEventListener("change", (event) => {
    const cur = $("onboard");
    const el = event.target;
    if (!cur || !cur.contains(el)) return;
    if (el.id === "ob-ai") {
      ob.ai = el.value;
      if (!ob.readChosen) ob.read = obReadDefault();
      return drawOnboarding();
    }
    if (el.id === "ob-subject") { ob.subject = el.value || null; return; }
    if (el.dataset.obRoot !== undefined) {
      const path = el.dataset.obRoot;
      if (el.checked) {
        for (const r of [...ob.roots]) if (r.startsWith(path + "/")) ob.roots.delete(r);
        ob.roots.add(path);
      } else ob.roots.delete(path);
      drawOnboarding();
    } else if (el.dataset.obPrivate !== undefined) {
      const set = el.dataset.kind === "no_llm" ? ob.noLlm : ob.exclude;
      el.checked ? set.add(el.dataset.obPrivate) : set.delete(el.dataset.obPrivate);
    } else if (el.name === "ob-zotero") {
      ob.zotero.bring = el.value === "yes"; drawOnboarding();
    } else if (el.dataset.obZoteroCopy !== undefined) {
      ob.zotero.copy = el.checked;
    } else if (el.name === "ob-read") {
      ob.read = el.value; ob.readChosen = true; drawOnboarding();
    } else if (el.name === "ob-notes") {
      ob.notes = el.value;
    } else if (el.name === "ob-lib") {
      ob.library = el.value;
    }
  });
}
