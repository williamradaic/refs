// First run: a few questions, one on each screen, then the first read of the library.
// Everything is saved at the end, through the same call as settings. onboarding.py
// says what to offer; the look is in css/dialogs.css.

import { blockedHtml } from "./access.js";
import { longRead, span, stageName, stageNumbers } from "./activity.js";
import { $, aiNote, esc, get, post } from "./api.js";
import { APP } from "./brand.js";
import { button } from "./forms.js";
import { helper } from "./helper.js";
import { fileText, openImportText } from "./importer.js";
import { wordmark } from "./logo.js";
import { say, sayBad, sayBusy } from "./messages.js";
import { count, sentence } from "./words.js";

const STEPS = ["welcome", "from", "zotero", "library", "folders", "new", "private", "notes", "reading", "progress"];
const NUMBERS = { 7: "Seven", 8: "Eight" };
const WHOLE = ".";                 // in `roots`: the library folder itself (config.WHOLE)
const SILENT = `${APP} is not answering. Try again in a moment.`;

const ob = {
  step: 0, info: null, library: null, survey: null, open: new Set(),
  roots: new Set(), dump: "", exclude: new Set(), noLlm: new Set(), suggested: false,
  notes: null, ai: null, subject: null, key: "", read: "dump", readChosen: false,
  saving: false, error: null, startedPass: null, counted: null,
  from: "none", list: null,         // what you use today: "zotero", "list" (then { name, text }) or "none"
  zotero: { folder: "", found: null, error: "", copy: true },
};
let status = null;                // the last /api/changes answer, on the last screen
let put = null;                   // why PDFs were put off, if they were: { put_off, why }
let library = null;               // how many papers and unidentified PDFs setup ended with

// --- what the answers come to ---------------------------------------------------------

const stepName = () => STEPS[ob.step];
const skipped = (name) => name === "zotero" && ob.from !== "zotero";
const questions = () => STEPS.slice(1, -1).filter((name) => !skipped(name));

// The AI service chosen here (saved with everything else at the end).
const service = () => ob.info.ai_services.find((s) => s.provider === (ob.ai ?? ob.info.ai));
const hasKey = () => service().key !== "missing";
// The subject whose fields and methods papers are tagged with (null: lists of your own).
const subject = () => ob.subject ?? ob.info.subject;

const under = (path, folders) => [...folders].some((f) => f === WHOLE || path === f || path.startsWith(`${f}/`));
// PDFs in the library folder itself, in none of its folders.
const loose = () => { const { tree } = ob.survey; return tree.pdfs - tree.children.reduce((n, c) => n + c.pdfs, 0); };
function pdfs() {
  let n = 0;
  const walk = (node) => {
    if (ob.roots.has(node.path || WHOLE) && !under(node.path, ob.exclude)) { n += node.pdfs; return; }
    node.children.forEach(walk);
  };
  if (ob.survey?.tree) walk(ob.survey.tree);
  return n;
}
const bringing = () => Boolean(ob.from === "zotero" && ob.zotero.found);
const zoteroPdfs = () => (bringing() && ob.zotero.copy ? ob.zotero.found.pdfs : 0);
const toRead = () => pdfs() + zoteroPdfs();
// What to read, unless you chose: everything when it is free or cheap.
const readDefault = () => (!hasKey() || toRead() * service().per_pdf <= 5 ? "all" : "dump");

// Where notes go unless you chose: your Obsidian vault, or a folder in the library.
const plainNotes = () => `${ob.library.replace(/\/+$/, "")}/${ob.info.notes_name}`;
const notesAt = () => ob.notes ?? (ob.info.notes || ob.info.notes_in_vaults[0] || plainNotes());

const number = (n) => n.toLocaleString("en-US");
const dollars = (x) => (x < 0.01 ? "under $0.01" : `about $${x < 10 ? x.toFixed(2) : Math.round(x)}`);
const megabytes = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
// "/Users/ana/Dropbox" is "~/Dropbox" to the person whose Mac it is.
const home = (path) => esc(path.replace(/^\/(Users|home)\/[^/]+(?=\/|$)/, "~"));

// --- the pieces of a screen --------------------------------------------------------------

const p = (html) => `<p>${html}</p>`;
const dim = (html) => `<p class="dim">${html}</p>`;
const act = (label, attrs) => button(label, { attrs });
const options = (rows) => `<div class="options">${rows.join("")}</div>`;
const option = (type, attrs, on, label, note = "") => `<label class="check"><input type="${type}" ${attrs}${on ? " checked" : ""}>
  <span>${label}${note ? ` <span class="dim">${note}</span>` : ""}</span></label>`;
const mono = (html) => `<span class="mono">${html}</span>`;

// Each screen: { title, body, next (the main button), ready (it can be pressed), says (the helper) }.
const SCREENS = {
  welcome: () => ({
    title: `Set up ${APP}`, says: "welcome", next: "Start",
    body: p(`${APP} reads the PDFs you already keep in folders, works out what each paper is, and follows along as you add, move and rename files.`)
      + p("<strong>Your files stay where they are.</strong>")
      + dim(`${NUMBERS[questions().length]} short questions. You can change every answer later in settings.`),
  }),

  // Before the folders: people who come from another app start from what is in it.
  from() {
    const { folder } = ob.zotero, row = (value, label, note) => option("radio", `name="from" value="${value}"`, ob.from === value, label, note);
    return {
      title: "Do you use a reference manager?",
      ready: ob.from === "zotero" ? Boolean(folder) : ob.from !== "list" || Boolean(ob.list),
      body: dim(`${APP} can start from the references you already have.`)
        + options([row("zotero", "Zotero", folder ? "found on this Mac" : ""),
          row("list", "Mendeley, EndNote or another app", "with a .bib or RIS file it exported"),
          row("none", "No, I only have PDFs, or I am starting fresh")])
        + (ob.from === "zotero" ? dim(folder ? "You see what is in it next. This is offered only now, during setup." : "It is not in the usual place on this Mac.")
          + (folder ? "" : `<div class="buttons">${act("Choose Zotero’s data folder…", `data-choose="zotero"`)}</div>`) : "")
        + (ob.from === "list" ? (ob.list ? p(`<strong>${esc(ob.list.name)}</strong>`) + dim("When setup is done, you see what is in it and choose what to add.") : "")
          + `<div class="buttons">${act(ob.list ? "Choose another file…" : "Choose the file…", "data-list")}</div>
            <input type="file" accept=".bib,.ris,.txt" hidden>` : ""),
    };
  },

  library() {
    const rows = [...ob.info.libraries];
    if (!rows.some((o) => o.path === ob.library)) rows.push({ label: "Chosen", path: ob.library });
    return {
      title: "Where do you keep your papers?",
      body: dim(`${APP} looks inside this folder and nowhere else. It is usually your Dropbox or iCloud Drive.`)
        + options(rows.map((o) => option("radio", `name="library" value="${esc(o.path)}"`, o.path === ob.library,
          esc(o.label === "set now" ? "Set now" : o.label), mono(home(o.path)))))
        + `<div class="buttons">${act("Choose another folder…", `data-choose="library"`)}</div>`,
    };
  },

  folders() {
    const { survey } = ob;
    if (!survey) return { title: "Counting your PDFs", body: dim(`Looking in ${mono(home(ob.library))}.`) + `<div class="progress busy" role="progressbar" aria-label="Counting"><span></span></div>`, ready: false };
    if (survey.error) {
      return { title: "That folder cannot be read", body: `<p class="bad" role="alert">${esc(sentence(survey.error))}</p>`,
        extra: act("Try again", "data-recount"), ready: false };
    }
    if (survey.blocked.some((b) => !b.path)) {
      return { title: `${APP} cannot open that folder`, body: blockedHtml(survey.blocked, survey.program, { library: ob.library, retry: false }),
        extra: act("Try again", "data-recount"), ready: false };
    }
    const { tree } = survey, n = pdfs(), alone = loose(), here = mono(home(ob.library));
    const again = survey.blocked.length ? act("Count again", "data-recount") : "";
    if (!tree.pdfs && !survey.blocked.length) {
      return { title: "There are no PDFs in there yet", next: "Start with an empty library",
        body: p(`${here} holds no PDFs. You can start with an empty library, and ${APP} makes a folder in there for the papers you add.`)
          + dim("If your papers are somewhere else, go back and choose that folder.") };
    }
    return {
      title: "Which folders hold papers?", ready: ob.roots.size > 0,
      extra: ob.roots.size ? "" : act("Start with an empty library", "data-empty"),
      body: dim(`${APP} watches the folders you tick, with everything inside them. The numbers are PDFs.`)
        + (survey.complete ? "" : `<p class="warn">This library is large: counting stopped after ${survey.seconds} s, so the numbers are low.</p>`)
        + blockedHtml(survey.blocked, survey.program, { retry: false })
        + (again ? `<div class="buttons">${again}</div>` : "")
        + `<div class="tree">${wholeLeaf()}${branch(tree, 0)}</div>`
        + p(ob.roots.has(WHOLE) ? `<strong>${count(n, "PDF")}</strong> in ${here}`
          : ob.roots.size ? `<strong>${count(n, "PDF")}</strong> in ${count(ob.roots.size, "folder")}` : "No folder ticked yet")
        + (alone && ob.roots.size && !ob.roots.has(WHOLE) ? `<p class="warn">${count(alone, "PDF is", "PDFs are")} in no folder, so ${
          alone === 1 ? "it is" : "they are"} left out. Tick the first line to include ${alone === 1 ? "it" : "them"}.</p>` : "")
        + dim("Each folder directly inside a ticked one becomes a project."),
    };
  },

  new: () => ({
    title: "Where should new papers go?",
    body: dim(`Papers you add in ${APP} are saved in this folder, with tidy names. ${APP} makes it if it does not exist.`)
      + `<div class="inline"><input class="field" name="dump" value="${esc(ob.dump)}" autofocus spellcheck="false" autocomplete="off" aria-label="Folder for new papers">
        ${act("Choose folder…", `data-choose="dump"`)}</div>`
      + dim(`Inside ${mono(home(ob.library))}.`),
  }),

  zotero() {
    const z = ob.zotero, f = z.found, title = "Your Zotero library";
    const other = act("Choose another folder…", `data-choose="zotero"`);
    if (z.error) {
      return { title, ready: false, extra: act("Go on without it", `data-zotero="without"`), body: `<p class="bad" role="alert">${esc(sentence(z.error))}</p>
        <div class="buttons">${act("Try again", `data-zotero="again"`)}${other}</div>` };
    }
    if (!f) return { title: "Reading your Zotero library", ready: false, body: dim(`Looking in ${mono(home(z.folder))}.`)
      + `<div class="progress busy" role="progressbar" aria-label="Reading"><span></span></div>` };
    const row = (n, one, many) => (n ? `<li><span class="mono">${number(n)}</span> ${n === 1 ? one : many}</li>` : "");
    const left = [f.other && `${number(f.other)} ${f.other === 1 ? "item that is" : "items that are"} not papers or books (web pages, for example)`,
      f.loose_notes && `${count(f.loose_notes, "note")} without a reference`,
      f.missing && `${number(f.missing)} ${f.missing === 1 ? "PDF whose file is" : "PDFs whose files are"} not on this Mac`].filter(Boolean);
    return {
      title, next: "Bring it in", extra: act("Go on without it", `data-zotero="without"`),
      body: dim(`Found in ${mono(home(z.folder))}. This is offered only now, and Zotero itself is not changed.`)
        + `<ul class="counts">${row(f.references, "reference", "references")}${row(f.pdfs, "PDF", "PDFs")}${
          row(f.highlights, "highlight or comment made in Zotero’s reader", "highlights and comments made in Zotero’s reader")}${
          row(f.notes, "note", "notes")}${row(f.collections, "collection", "collections")}</ul>`
        + dim(`Tags and citation keys come too.${left.length ? ` Left in Zotero: ${left.join("; ")}.` : ""}`)
        + (f.pdfs ? options([option("checkbox", `name="zotero-copy"`, z.copy, "Copy the PDFs that are only in Zotero into the folder for new papers", `up to ${megabytes(f.bytes)}`)])
          + (f.highlights ? dim(`Your highlights are drawn into those copies, so any PDF program shows them. PDFs already in your folders are not altered: ${APP} lists their highlights with the paper.`) : "") : "")
        + `<div class="buttons">${other}</div>`,
    };
  },

  private() {
    const suggested = (ob.survey?.suggestions ?? []).filter((s) => under(s.path, ob.roots)), listed = new Set(suggested.map((s) => s.path));
    const row = (path, kind) => option("checkbox", `data-private="${esc(path)}" data-kind="${kind}"`,
      (kind === "no_llm" ? ob.noLlm : ob.exclude).has(path), mono(esc(path)), kind === "no_llm" ? "indexed, never sent to the AI" : "left out entirely");
    const added = [...[...ob.exclude].map((path) => [path, "exclude"]), ...[...ob.noLlm].map((path) => [path, "no_llm"])]
      .filter(([path]) => !listed.has(path));
    return {
      title: "Anything private in there?",
      body: dim(`Leave paperwork out entirely, or let ${APP} index a folder, such as a manuscript you referee, without ever sending its text to an AI service.`)
        + (suggested.length ? `<p class="name">Suggested from folder names</p>` : dim("No folder names suggest paperwork."))
        + (suggested.length || added.length ? options([...suggested.map((s) => row(s.path, s.kind)), ...added.map((a) => row(...a))]) : "")
        + `<div class="buttons">${act("Leave out a folder…", `data-choose="exclude"`)}${act("Keep a folder from the AI…", `data-choose="no_llm"`)}</div>`,
    };
  },

  notes() {
    const at = notesAt(), { info } = ob;
    const places = [...new Set([...info.notes_in_vaults, plainNotes(), info.notes, at].filter(Boolean))];
    const about = (path) => (info.notes_in_vaults.includes(path) ? "in your Obsidian vault" : path === plainNotes() ? "in the library folder" : "");
    return {
      title: "Where should your notes go?",
      body: dim("One Markdown file for each paper, which any editor can open.")
        + options([...places.map((path) => option("radio", `name="notes" value="${esc(path)}"`, path === at, mono(home(path)), about(path))),
          option("radio", `name="notes" value=""`, !at, "No notes for now")])
        + `<div class="buttons">${act("Choose another folder…", `data-choose="notes"`)}</div>`,
    };
  },

  reading() {
    const { info } = ob, ai = service(), n = toRead(), cost = n * ai.per_pdf, paid = hasKey();
    const minutes = count(Math.max(1, Math.round((n * 4) / 60)), "minute");
    const read = (value, label, note = "") => option("radio", `name="read" value="${value}"`, ob.read === value, label, note);
    const where = { set: "Found in the macOS Keychain.", environment: `Taken from ${esc(ai.key_env)}.` }[ai.key];
    return {
      title: `How should ${APP} identify papers?`, next: ob.saving ? "Saving …" : "Finish setup", ready: !ob.saving,
      body: dim(`With an API key, an AI service reads the first three pages of each PDF, and writes a short summary and tags. Without one, ${APP} identifies only PDFs that print a DOI, arXiv or NBER number, for free.`)
        + `<div class="pair"><label class="stack"><span>Service</span><select class="field" name="ai">${info.ai_services.map((a) =>
            `<option value="${esc(a.provider)}"${a === ai ? " selected" : ""}>${esc(a.label)}</option>`).join("")}</select>
            <span class="dim">${esc(ai.model)}, about $${Number(ai.per_pdf.toPrecision(1))} a PDF</span></label>
          <label class="stack"><span>Subject</span><select class="field" name="subject">${subject() ? "" : `<option value="" selected>Your own lists</option>`}${
            info.subjects.map((s) => `<option${s.name === subject() ? " selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
            <span class="dim">Sets the fields and methods in the tags</span></label></div>${aiNote(ai.provider)}`
        + (where ? `<div class="stack"><span>API key</span><p class="ok">${where}</p></div>`
          : `<div class="stack"><label for="ob-key">API key, optional</label><div class="inline"><input class="field" id="ob-key" name="key" type="password" value="${esc(ob.key)}"
              placeholder="${ai.key_prefix ? `${esc(ai.key_prefix)}…` : "Paste the key"}" autocomplete="off" spellcheck="false">${act("Check and save", "data-key")}</div>
            <span class="dim">Kept in the macOS Keychain. <a class="link" href="${esc(ai.key_page)}" target="_blank" rel="noreferrer">Get a key</a></span></div>`)
        + `<div class="stack"><span>Read</span>${options([
          read("all", n ? `${n === 1 ? "The one PDF" : `${zoteroPdfs() ? "Up to" : "All"} ${number(n)} PDFs`} now` : "Every PDF in my library", paid && n ? `${dollars(cost)}, ${minutes}` : "free"),
          read("dump", "Only papers I add from now on"), read("none", "Nothing for now")])}</div>`
        + (paid && ob.read === "all" && cost > info.read_cap ? `<p class="warn">That is above the monthly limit of $${info.read_cap}. Raise it in settings to read them all.</p>` : "")
        + (ob.error ? `<p class="bad" role="alert">${esc(sentence(ob.error))}</p>` : ""),
    };
  },

  progress() {
    if (!ob.info.watching) {
      return { title: "Your answers are saved", next: "Open my library",
        body: dim(`This ${APP} does not follow your folders: it was started with --no-watch. Run <code>refs process --all</code> in Terminal to read them.`) };
    }
    if (!finished()) {
      return { title: "Setting up your library", says: "reading", next: `Use ${APP} now`,
        body: `<p id="ob-now"></p><div class="progress" id="ob-bar" role="progressbar" aria-label="Progress"><span></span></div><p class="dim" id="ob-left"></p>` };
    }
    const login = { running: `${APP} runs in the background and starts at login.`, installed: `${APP} is set to start at login.`,
                    app: `${APP} follows your folders while it is open, even with its window closed. To start it at login, choose Open at Login in the ${APP} menu.`,
                    none: "Run <code>refs service install</code> in Terminal to start at login." }[ob.info.service];
    const key = (k, what) => `<dt><kbd>${k}</kbd></dt><dd>${what}</dd>`;
    return { title: "Your library is ready", says: status.zotero?.state === "failed" || status.blocked?.length || library?.unprocessed || !library?.all ? "" : "ready", next: "Open my library",
      body: `${outcome(status)}<dl class="keylist">${key("/", "Search")}${key("⏎", "Open the PDF")}${key("a", "Add a paper")}${key("?", "All the keys")}</dl>`
        + dim(`${login} To add papers from your browser, get the <a class="link" href="/bookmarklet" target="_blank">bookmarklet</a>.`) };
  },
};

// The first line: the library folder itself, with everything in it.
function wholeLeaf() {
  const { tree } = ob.survey, on = ob.roots.has(WHOLE), alone = loose();
  return `<div class="leaf${on ? "" : " off"}" style="--depth: 0"><i></i><label><input type="checkbox" data-root="${WHOLE}"${on ? " checked" : ""}><span>Everything in ${
    esc(tree.name)}${alone ? `, with ${count(alone, "PDF")} in no folder` : ""}</span><span class="mono dim">${number(tree.pdfs)}</span></label></div>`;
}

function branch(node, depth) {
  return node.children.filter((c) => c.pdfs > 0 || depth === 0).map((c) => {
    const inside = under(c.path, [...ob.roots].filter((r) => r !== c.path)), on = ob.roots.has(c.path) || inside;
    const more = c.children.some((g) => g.pdfs > 0), opened = ob.open.has(c.path);
    const refused = ob.survey.blocked.some((b) => b.path === c.path);
    return `<div class="leaf${on ? "" : " off"}" style="--depth: ${depth}">${more ? `<button type="button" data-fold="${esc(c.path)}" aria-expanded="${opened}"
        aria-label="${opened ? "Close" : "Open"} ${esc(c.name)}">${opened ? "▾" : "▸"}</button>` : "<i></i>"}<label><input type="checkbox" data-root="${esc(c.path)}"${
      on ? " checked" : ""}${inside ? " disabled" : ""}><span>${esc(c.name)}</span><span class="mono ${refused ? "bad" : "dim"}">${
      refused ? "cannot read" : number(c.pdfs)}</span></label></div>${opened ? branch(c, depth + 1) : ""}`;
  }).join("");
}

// What setup ended with. A library that looks empty always says why.
function outcome(s) {
  let html = blockedHtml(s.blocked, ob.info.program);
  if (s.zotero?.state === "failed") {
    html += `<div class="blocked" role="alert"><p><strong class="bad">Your Zotero library was not brought in</strong></p><p>${esc(sentence(s.zotero.error))}</p>
      <div class="buttons">${act("Try again", `data-zotero="retry"`)}${act("Go on without it", `data-zotero="skip"`)}</div></div>`;
  }
  if (s.zotero?.state === "done") html += s.zotero.lines.map((line) => p(esc(sentence(line)))).join("");
  const { all = 0, unprocessed = 0 } = library ?? {}, done = all ? `${count(all, "paper")} ${s.zotero?.state === "done" ? "in your library" : "identified"}. ` : "";
  if (unprocessed) {
    const one = unprocessed === 1;
    const why = s.held ? `${one ? "It waits" : "They wait"} for your OK, because reading ${one ? "it" : "them"} costs about $${s.held.dollars.toFixed(2)}.`
      : ob.read !== "all" ? "You chose not to read them now."
      : put?.put_off ? `${put.put_off === unprocessed ? "" : `${number(put.put_off)} of them were put off. `}${sentence(put.why)}.`
      : s.reader === "identifiers" ? `${one ? "It prints" : "They print"} no DOI, arXiv or NBER number that ${APP} could match. With an API key, an AI service can read ${one ? "it" : "them"}.`
      : `${APP} could not read ${one ? "it" : "them"} this time, and folder activity (<kbd>w</kbd>) says why.`;
    html += p(`${done}${count(unprocessed, "PDF is", "PDFs are")} not identified yet.`) + dim(`${why} You find ${one ? "it" : "them"} at the end of All papers, where you can also say what ${one ? "it is" : "each one is"} yourself.`);
  } else if (done) html += p(done);
  else if (!s.blocked?.length) html += p(`Your library is empty. Add a paper, or save PDFs in ${mono(esc(ob.dump))}.`);
  return html;
}

// --- drawing ---------------------------------------------------------------------------------

let drawn = null;                 // { title, html }: the screen as it stands
function draw() {
  const box = $("onboard");
  if (!box) return;
  const name = stepName(), all = questions(), at = all.indexOf(name) + 1;
  const { title, body, says = "", next = "Continue", ready = true, extra = "" } = SCREENS[name]();
  const html = `<div class="top"><b class="brand">${wordmark(20)}</b><span class="space"></span>${at ? `<span class="dashes" aria-hidden="true">${
      all.map((_, i) => `<i${i < at ? ` class="on"` : ""}></i>`).join("")}</span><span class="mono dim">${at} of ${all.length}</span>` : ""}</div>
    <div class="step"><h1 tabindex="-1">${title}</h1>${says ? helper(says) : ""}${body}</div>
    <div class="foot">${at ? `<button type="button" class="btn back" data-back>Back</button>` : ""}<span class="space"></span>${extra}
      <button class="btn main"${ready ? "" : " disabled"}>${next}<kbd>⏎</kbd></button></div>`;
  if (drawn?.html !== html) {
    const form = box.firstElementChild, same = drawn?.title === title;
    // The same screen again: the focus and the place in the tree stay where they were.
    const parts = () => [...form.querySelectorAll("button, input, select, a")];
    const focused = same ? parts().indexOf(document.activeElement) : -1, scrolled = same ? form.querySelector(".tree")?.scrollTop : 0;
    form.innerHTML = html;
    drawn = { title, html };
    const tree = form.querySelector(".tree");
    if (tree && scrolled) tree.scrollTop = scrolled;
    const target = focused >= 0 ? parts()[focused] : form.querySelector("[autofocus]") ?? form.querySelector(".btn.main:enabled");
    (target ?? form.querySelector("h1")).focus({ preventScroll: same });
    if (!same) box.scrollTop = 0;
  }
  if ($("ob-now")) drawProgress();
}

function drawProgress() {
  const now = status?.progress, { share, left } = now ? stageNumbers(now, status.now) : { share: null, left: null };
  $("ob-now").textContent = !now ? "Starting …"
    : `${stageName(status)}${share === null ? "" : `: ${number(now.done)} of ${number(now.total)}${now.stage === "zotero" ? "" : " PDFs"}`}`;
  const bar = $("ob-bar");
  bar.classList.toggle("busy", share === null);
  bar.firstElementChild.style.width = `${Math.round((share ?? 1) * 100)}%`;
  if (share === null) bar.removeAttribute("aria-valuenow"); else bar.setAttribute("aria-valuenow", Math.round(share * 100));
  $("ob-left").textContent = `${left !== null && longRead(now) ? `About ${span(left >= 90 ? Math.round(left / 60) * 60 : left)} left. ` : ""}${
    now?.stage === "indexing" ? "The first time, this downloads a 130 MB search model. " : ""}You can use ${APP} while this runs.`;
}

// --- asking the server ------------------------------------------------------------------------

const askServer = (url) => fetch(url).then((r) => r.json()).catch(() => ({ error: SILENT }));
const send = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Refs": "1" }, body: JSON.stringify(body) })
  .then(async (response) => ({ ok: response.ok, answer: await response.json() }))
  .catch(() => ({ ok: false, answer: { error: SILENT } }));

async function countPdfs() {
  ob.survey = null; draw();
  const { library: asked } = ob, survey = await askServer(`/api/onboarding/survey?root=${encodeURIComponent(asked)}`);
  if (asked !== ob.library) return;            // another folder was chosen meanwhile
  ob.survey = survey;
  // All of them lie loose in the folder: there is only one line to tick.
  if (survey.tree && loose() && !survey.tree.children.some((c) => c.pdfs)) ob.roots.add(WHOLE);
  draw();
}

async function readZotero() {
  const z = ob.zotero, { folder } = z;
  z.found = null; z.error = ""; draw();
  const answer = await askServer(`/api/onboarding/zotero?folder=${encodeURIComponent(folder)}`);
  if (folder !== z.folder) return;
  if (answer.error) z.error = answer.error; else z.found = answer;
  draw();
}

const finished = () => Boolean(status && !status.progress && !status.pending && status.last_pass && status.last_pass !== ob.startedPass);
async function follow() {
  draw();
  while (stepName() === "progress" && $("onboard") && ob.info.watching) {
    try { status = await get("/api/changes"); } catch { /* asked again in a second */ }
    if (finished()) { try { library = (await get("/api/sidebar")).presets; put = await get("/api/unidentified"); } catch { /* the counts are left out */ } }
    draw();
    if (finished()) return;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

// Returns whether the key in the field works and is kept.
async function saveKey() {
  const ai = service();
  sayBusy(`Checking the key with ${ai.company} …`);
  const { ok, answer } = await send("/api/settings/key", { key: ob.key.trim(), provider: ai.provider });
  if (!ok) { sayBad(sentence(answer.error ?? answer.detail)); return false; }
  say("The key works. It is saved in the Keychain.");
  ai.key = answer.key; ob.key = "";
  if (!ob.readChosen) ob.read = readDefault();
  draw();
  return true;
}

async function finish() {
  if (ob.key.trim() && !hasKey() && !await saveKey()) return;       // typed, but not checked yet
  ob.saving = true; ob.error = null; draw();
  try { ob.startedPass = (await get("/api/changes")).last_pass; } catch { /* the save says so */ }
  const changes = {
    dropbox_root: ob.library, roots: ob.roots.size ? [...ob.roots] : [ob.dump], dump: ob.dump, exclude_paths: [...ob.exclude], no_llm: [...ob.noLlm],
    notes_folder: notesAt(), auto_process: ob.read, ai_provider: service().provider,
  };
  const lists = ob.info.subjects.find((s) => s.name === ob.subject);
  if (lists && lists.name !== ob.info.subject) Object.assign(changes, { fields: lists.fields, methods: lists.methods });
  const { ok, answer } = await send("/api/settings", { changes, approve_reads: ob.read === "all",
    zotero_import: bringing() ? { folder: ob.zotero.folder, copy_pdfs: ob.zotero.copy } : null });
  ob.saving = false;
  if (!ok) { ob.error = answer.error ?? answer.detail ?? "The answers could not be saved"; draw(); return; }
  ob.step += 1;
  await follow();
}

// --- moving through it ---------------------------------------------------------------------------

async function next() {
  const name = stepName();
  if (name === "library") {
    // Another library folder: what was said about folders inside the last one no longer holds.
    if (ob.counted !== ob.library) {
      for (const set of [ob.roots, ob.open, ob.exclude, ob.noLlm]) set.clear();
      ob.suggested = false; ob.counted = ob.library; ob.step += 1;
      await countPdfs();
      return;
    }
  }
  if (name === "new") {
    ob.dump = ob.dump.trim().replace(/^\/+|\/+$/g, "") || ob.info.dump;
    if (!ob.suggested) {
      ob.suggested = true;
      for (const s of ob.survey?.suggestions ?? []) {
        if (s.ticked && under(s.path, ob.roots)) (s.kind === "no_llm" ? ob.noLlm : ob.exclude).add(s.path);
      }
    }
  }
  if (name === "reading") { await finish(); return; }
  do ob.step += 1; while (skipped(stepName()));
  if (stepName() === "zotero" && !ob.zotero.found) { await readZotero(); return; }
  if (stepName() === "reading" && !ob.readChosen) ob.read = readDefault();
  draw();
}

const DIALOGS = { library: "the library folder", notes: "a folder for your notes", dump: "a folder for new papers",
  zotero: "the Zotero data folder (it holds zotero.sqlite)", exclude: "a folder to leave out", no_llm: "a folder to keep from the AI" };
async function choose(kind) {
  const { answer } = await send("/api/settings/folder", { prompt: `${APP}: ${DIALOGS[kind]}`,
    kind: ["library", "notes", "zotero"].includes(kind) ? kind : "folders", library: ob.library });
  if (answer.error || answer.detail) sayBad(sentence(answer.error ?? answer.detail));
  if (!answer.path) return;
  if (kind === "library") ob.library = answer.path;
  else if (kind === "notes") ob.notes = answer.path;
  else if (kind === "dump") ob.dump = answer.path;
  else if (kind === "zotero") {
    ob.zotero.folder = answer.path;
    if (stepName() === "from") await next(); else await readZotero();
    return;
  } else (kind === "no_llm" ? ob.noLlm : ob.exclude).add(answer.path);
  draw();
}

async function onClick(event) {
  const el = event.target.closest("button");
  if (!el) return;
  const { choose: kind, fold, zotero, access } = el.dataset;
  if ("back" in el.dataset) { do ob.step -= 1; while (skipped(stepName())); draw(); }
  else if ("recount" in el.dataset) await countPdfs();
  else if ("key" in el.dataset) { if (ob.key.trim()) await saveKey(); else $("ob-key").focus(); }
  else if (kind) await choose(kind);
  else if (fold) { if (!ob.open.delete(fold)) ob.open.add(fold); draw(); }
  else if ("list" in el.dataset) $("onboard").querySelector("input[type=file]").click();
  else if ("empty" in el.dataset) { ob.roots.clear(); ob.step += 1; draw(); }
  else if (zotero === "again") await readZotero();
  else if (zotero === "without") { ob.from = "none"; ob.step += 1; draw(); }
  else if (zotero || (access === "retry" && stepName() === "progress")) {      // on the last screen: follow the new pass
    const before = await get("/api/changes").then((s) => s.last_pass, () => ob.startedPass);
    if (zotero) await post("/api/onboarding/zotero", { what: zotero }).catch(() => sayBad(SILENT));
    if (zotero !== "skip") { status = null; library = null; ob.startedPass = before; }
    await follow();
  }
}

function onChange({ target: el }) {
  if (el.name === "library") ob.library = el.value;
  else if (el.name === "notes") ob.notes = el.value;
  else if (el.name === "subject") ob.subject = el.value || null;
  else if (el.name === "zotero-copy") ob.zotero.copy = el.checked;
  else if (el.name === "from") { ob.from = el.value; draw(); }
  else if (el.type === "file") {
    const [file] = el.files;
    if (file) fileText(file).then((text) => { ob.list = { name: file.name, text }; draw(); });
  }
  else if (el.name === "read") { ob.read = el.value; ob.readChosen = true; draw(); }
  else if (el.name === "ai") {
    ob.ai = el.value; ob.key = "";
    if (!ob.readChosen) ob.read = readDefault();
    draw();
  } else if (el.dataset.root !== undefined) {
    const path = el.dataset.root;
    if (el.checked) {
      for (const r of [...ob.roots]) if (under(r, [path])) ob.roots.delete(r);
      ob.roots.add(path);
    } else ob.roots.delete(path);
    draw();
  } else if (el.dataset.private !== undefined) {
    (el.dataset.kind === "no_llm" ? ob.noLlm : ob.exclude)[el.checked ? "add" : "delete"](el.dataset.private);
  }
}

// Whether setup is needed. Without an answer the page cannot tell, and an empty library
// would look like a finished one, so it says so and offers to ask again.
async function askSetup() {
  for (;;) {
    const info = await get("/api/onboarding").catch(() => ({}));
    if ("needed" in info) return info;
    const box = document.createElement("section");
    box.id = "onboard";
    box.setAttribute("role", "alertdialog");
    box.setAttribute("aria-label", `${APP} could not start`);
    box.innerHTML = `<form novalidate><div class="step"><h1 tabindex="-1">${APP} could not start</h1>
      ${p(`It could not tell whether it is set up. If this stays, run <code>refs doctor</code> in Terminal, which says what is wrong.`)}</div>
      <div class="foot"><span class="space"></span><button class="btn main">Try again<kbd>⏎</kbd></button></div></form>`;
    document.body.append(box);
    box.querySelector(".btn.main").focus();
    await new Promise((resolve) => box.addEventListener("submit", (event) => { event.preventDefault(); resolve(); }));
    box.remove();
  }
}

// Opens over the window when refs is not set up yet. `ctx`: { loadSidebar, search }.
export async function maybeOnboard(ctx) {
  const info = await askSetup();
  if (!info.needed) return;
  ob.info = info;
  ob.library = info.libraries[0]?.path ?? info.library;
  ob.dump = info.dump;
  ob.zotero.folder = info.zotero ?? "";
  if (info.zotero) ob.from = "zotero";
  const box = document.createElement("section");
  box.id = "onboard";
  box.setAttribute("aria-label", `Set up ${APP}`);
  box.innerHTML = `<form novalidate></form>`;
  document.body.append(box);
  for (const el of [document.querySelector("body > header"), document.querySelector("main"), document.querySelector("body > footer")]) el.inert = true;
  const close = () => {
    box.remove();
    for (const el of document.querySelectorAll("[inert]")) el.inert = false;
    ctx.loadSidebar(); ctx.search();
    if (ob.from === "list" && ob.list) openImportText(ob.list.text);
  };
  box.addEventListener("click", onClick);
  box.addEventListener("change", onChange);
  box.addEventListener("input", ({ target }) => {
    if (target.name === "dump") ob.dump = target.value;
    if (target.name === "key") ob.key = target.value;
  });
  let moving = false;                          // Enter held down, or pressed twice, goes on once
  box.firstElementChild.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (moving || !box.querySelector(".btn.main:enabled")) return;
    if (stepName() === "progress") { close(); return; }
    moving = true;
    try { await Promise.race([next(), new Promise((r) => setTimeout(r, 400))]); } finally { moving = false; }
  });
  draw();
}
