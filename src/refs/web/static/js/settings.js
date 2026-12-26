// The settings window. What each setting is, says and accepts comes from
// settings.py (/api/settings); this file lays the sections out.
//
// Two kinds of change. How things look (LIVE below, and the whole "Sidebar and
// list" section) is saved as you click. Everything else is a draft until "Save
// changes", because it can start a scan, and is checked as a whole.

import { $, aiNote, clock, copyText, esc, get, localHelp, localModels, localState, modelOptions, post, say } from "./api.js";
import { APP, HELPER } from "./brand.js";
import { COLUMNS, layout, showColumn } from "./columns.js";
import { openDialog } from "./dialog.js";
import { pref, setPref } from "./prefs.js";
import { openChooser } from "./projects.js";
import { KEEP_SECTIONS, hideSection, loadSidebar, saveSide } from "./sidebar.js";
import { state } from "./state.js";

// Saved at once, by prefs.js (config.PAGE_ONLY).
const LIVE = new Set(["theme", "mode", "helper", "cite_style"]);
const LISTS = new Set(["folders", "globs", "authors", "tags"]);
// Short choices are shown side by side; the others are a pop-up menu.
const SIDE_BY_SIDE = new Set(["mode", "auto_process", "read_effort", "ask", "ask_effort"]);
// A thin line goes above these.
const RULED = new Set(["downloads_folder", "chat_notes", "cite_style", "auto_process", "embedding_model", "library_proxy"]);
// The folder dialog each kind opens (/api/settings/folder).
const DIALOG = { library: "library", folders: "folders", notes: "notes", local: "local" };

const st = {
  data: null,          // what /api/settings said
  draft: {},           // changed, not saved: key → value
  typed: {},           // typed in an "Add…" box, not added yet: key → text
  error: null,         // { key, message } of the last save that failed
  authors: null,       // names found in the PDFs, once asked for
  section: "look",     // the one shown, remembered while the page is open
  newKey: false,       // replacing an API key that is already stored
  saving: false,
  local: null,         // the models on this Mac, once asked for (localModels)
};

const box = () => $("settings");
const field = (key) => st.data.fields.find((f) => f.key === key);
const value = (key) => (key in st.draft ? st.draft[key] : field(key).value);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// --- opening and closing ------------------------------------------------------------

function makeWindow() {
  const dialog = document.createElement("dialog");
  dialog.id = "settings";
  dialog.className = "dialog settings-window";
  dialog.setAttribute("aria-label", "Settings");
  dialog.addEventListener("click", onClick);
  dialog.addEventListener("change", onChange);
  dialog.addEventListener("input", onInput);
  dialog.addEventListener("keydown", onKey);
  dialog.addEventListener("cancel", (event) => { event.preventDefault(); closeSettings(); });
  let pressed = false;         // a drag that starts in a field and ends outside is not a click outside
  dialog.addEventListener("pointerdown", (event) => { pressed = event.target === dialog; });
  dialog.addEventListener("click", (event) => { if (pressed && event.target === dialog) closeSettings(); });
  document.body.append(dialog);
  return dialog;
}

// `section`: an id of settings.SECTIONS, or a setting's key, to show it.
export async function openSettings(section = null) {
  const dialog = box() ?? makeWindow();
  if (!dialog.open) dialog.showModal();
  if (!st.data) dialog.innerHTML = `<div class="set-wait" role="status">Reading the settings…</div>`;
  const fresh = await get("/api/settings").catch(() => ({ error: `${APP} is not answering.` }));
  if (!dialog.open) return;
  st.data = fresh;
  st.local = null;
  st.newKey = false;
  if (section && !fresh.error) st.section = field(section)?.section ?? section;
  draw();
  $("set-body")?.focus({ preventScroll: true });
}

let confirmingDiscard = false;
export async function closeSettings() {
  if (confirmingDiscard) return;
  const n = changes();
  if (n) {
    confirmingDiscard = true;
    let discard = false;
    try { discard = await discardThem(n); }
    finally { confirmingDiscard = false; }
    if (!discard) return;
  }
  forget();
  box()?.close();
}

const discardThem = (n) => new Promise((done) => openDialog({
  title: n === 1 ? "Discard the change?" : `Discard the ${n} changes?`,
  body: `<p>${n === 1 ? "It is" : "They are"} not saved yet.</p>`, width: 360,
  foot: `<span class="space"></span><button class="btn" data-close="" autofocus>Keep editing</button>
    <button class="btn danger" data-close="yes">Discard</button>`,
  onClose: (answer) => done(answer === "yes"),
}));

function forget() { st.draft = {}; st.typed = {}; st.error = null; }

// --- the draft ----------------------------------------------------------------------

const changes = () => new Set([...Object.keys(st.draft), ...Object.keys(st.typed)]).size;

function put(key, next) {
  if (same(next, field(key).value)) delete st.draft[key];
  else st.draft[key] = next;
  if (st.error?.key === key) st.error = null;
}

// What was typed in an "Add…" box joins its list.
function addTyped(key) {
  const text = (st.typed[key] ?? "").trim();
  delete st.typed[key];
  if (!text) return;
  const now = value(key);
  if (field(key).kind !== "tags") { put(key, [...now.filter((v) => v !== text), text]); return; }
  const have = new Set(now.map((v) => v.toLowerCase()));
  const names = text.split(",").map((v) => v.trim().replace(/\s+/g, " "))
    .filter((v) => v && !have.has(v.toLowerCase()) && have.add(v.toLowerCase()));
  put(key, [...now, ...names]);
}

async function save() {
  for (const key of Object.keys(st.typed)) addTyped(key);
  if (!changes() || st.saving) { draw(); return; }
  st.saving = true;
  drawFoot();
  let ok = false, answer;
  try {
    const response = await fetch("/api/settings", { method: "POST",
      headers: { "Content-Type": "application/json", "X-Refs": "1" }, body: JSON.stringify({ changes: st.draft }) });
    ok = response.ok;
    answer = await response.json();
  } catch { answer = { error: `${APP} is not answering.` }; }
  st.saving = false;
  if (!ok) {
    st.error = { key: answer.key ?? null, message: answer.error ?? "The change could not be saved." };
    const where = answer.key && field(answer.key)?.section;
    if (where) st.section = where;
    draw();
    box().querySelector(".set-row.bad")?.scrollIntoView({ block: "center" });
    return;
  }
  const retagged = "fields" in st.draft || "methods" in st.draft;
  forget();
  st.data = answer;
  draw();
  say(retagged ? "Saved. New papers get the new tags; papers already read keep theirs."
    : "Saved. Checking the folders with the new settings…", 6000);
  setTimeout(loadSidebar, 1500);
}

// --- drawing ------------------------------------------------------------------------

function draw() {
  const dialog = box(), data = st.data;
  if (data.error) {
    dialog.innerHTML = `<div class="set-main"><button class="set-esc" data-set="close" aria-label="Close settings">esc</button>
      <header class="set-head"><h1>The settings cannot be read</h1><p>Correct the file in a text editor, then open the settings again.</p></header>
      <div class="set-body" id="set-body" tabindex="-1"><p class="set-bad" role="alert">${esc(data.error)}</p>
      <div class="set-line"><button class="btn" data-set="file">Open the file</button>
        <button class="btn" data-set="reveal">Show in Finder</button></div></div></div>`;
    return;
  }
  const scroll = $("set-body")?.dataset.section === st.section ? $("set-body").scrollTop : 0;
  const focus = focusMark();
  let nav = "", group = null;
  for (const s of data.sections) {
    if (s.group !== group) nav += `<h2>${esc(group = s.group)}</h2>`;
    nav += `<button data-set-section="${s.id}"${s.id === st.section ? ` aria-current="page"` : ""}>${esc(s.title)}</button>`;
  }
  const section = data.sections.find((s) => s.id === st.section) ?? data.sections[0];
  const rows = { show: showRows, file: fileRows }[section.id]?.()
    ?? data.fields.filter((f) => f.section === section.id).map(fieldRow).join("");
  dialog.innerHTML = `<nav class="set-nav" aria-label="Settings sections">
      <div class="set-name"><span aria-hidden="true">,</span> settings</div>${nav}</nav>
    <div class="set-main">
      <button class="set-esc" data-set="close" aria-label="Close settings">esc</button>
      <header class="set-head"><h1>${esc(section.title)}</h1><p>${esc(section.intro)}</p></header>
      <div class="set-body" id="set-body" tabindex="-1" data-section="${section.id}">
        ${data.not_set_up && section.id === "folders" ? `<p class="set-warn">${APP} is not set up yet: choose your library folder.</p>` : ""}
        ${section.id === "subjects" ? subjectRow() : ""}${section.id === "sources" ? openalexRow() : ""}${section.id === "chat" ? chatRows() : ""}${rows}
      </div>
      <div class="set-foot" id="set-foot" hidden></div>
    </div>`;
  $("set-body").scrollTop = scroll;
  drawFoot();
  restoreFocus(focus);
}

function drawFoot() {
  const foot = $("set-foot"), n = changes();
  if (!foot) return;
  foot.hidden = !n;
  // The error of a setting is shown beside it; one about the whole file, here.
  const general = st.error && !st.error.key ? `<span class="set-bad" role="alert">${esc(st.error.message)}</span>` : "";
  foot.innerHTML = `<span class="set-count" role="status">${general || `${n === 1 ? "1 change" : `${n} changes`}. Saving rescans your folders.`}</span>
    <button class="btn plain" data-set="discard"${st.saving ? " disabled" : ""}>Discard</button>
    <button class="btn main" data-set="save"${st.saving ? " disabled" : ""}>${st.saving ? "Saving…" : "Save changes"}</button>`;
}

// A redraw replaces the control in use: remember which it was, by its data-* names.
function focusMark() {
  const el = document.activeElement;
  if (!el || !box().contains(el) || el.id === "set-body") return null;
  const names = [...el.attributes].filter((a) => a.name.startsWith("data-"));
  return names.length ? { at: names.map((a) => `[${a.name}="${CSS.escape(a.value)}"]`).join(""),
    from: el.selectionStart, to: el.selectionEnd } : null;
}
function restoreFocus(mark) {
  const el = mark && box().querySelector(mark.at);
  if (!el) { if (mark) $("set-body").focus({ preventScroll: true }); return; }
  el.focus({ preventScroll: true });
  if (typeof mark.from === "number" && el.type !== "number") try { el.setSelectionRange(mark.from, mark.to); } catch {}
}

// One line of a section: its name on the left, the control and a few words on the right.
function row(label, control, { key = "", help = "", error = "", ruled = false, group = false } = {}) {
  return `${ruled ? `<hr class="set-rule">` : ""}<div class="set-row${error ? " bad" : ""}"${key ? ` data-row="${esc(key)}"` : ""}>
    <div class="set-label"${key ? ` id="set-l-${esc(key)}"` : ""}>${esc(label)}:</div>
    <div class="set-edit"${group ? ` role="group"${key ? ` aria-labelledby="set-l-${esc(key)}"` : ""}` : ""}>${control}
      ${error ? `<p class="set-bad" role="alert"${key ? ` id="set-e-${esc(key)}"` : ""}>${esc(error)}</p>` : ""}
      ${help ? `<div class="set-help">${help}</div>` : ""}</div></div>`;
}

function fieldRow(f) {
  const error = st.error?.key === f.key ? st.error.message : "";
  const named = `aria-labelledby="set-l-${esc(f.key)}"${error ? ` aria-invalid="true" aria-describedby="set-e-${esc(f.key)}"` : ""}`;
  const options = { key: f.key, help: esc(f.help), error, ruled: RULED.has(f.key) };
  const now = LIVE.has(f.key) ? pref(f.key) : value(f.key);

  if (f.key === "theme") return row(f.label, palettes(f, now), { ...options, group: true });
  if (f.kind === "flag") return row(f.label, `<label class="set-tick"><input type="checkbox" data-set-flag="${esc(f.key)}"${
    now ? " checked" : ""}>${f.placeholder ? esc(f.placeholder) : `Show ${esc(HELPER.name)}`}</label>`, options);
  if (f.key === "ai_provider") {
    const elsewhere = now === "local" && st.local?.here === false;
    return row(f.label, popup(f, now, named), { ...options, help: esc(f.help) + (elsewhere
      ? `<p class="set-warn">This address is not on this Mac: the text of your papers goes to that computer.</p>` : aiNote(now)) })
      + (now === "local" ? localRow() : keyRow());
  }
  if (f.key === "ai_model") return service().local ? localModelRow(f, named, options) : modelRow(f, named, options);
  if (f.key === "ai_address") return service().local ? addressRow(f, now, named, options) : "";
  if (f.key === "read_monthly_cap" && service().local) return "";          // nothing to limit
  if (f.kind === "choice") return SIDE_BY_SIDE.has(f.key)
    ? row(f.label, segments(f, now), { ...options, group: true }) : row(f.label, popup(f, now, named), options);
  if (f.kind === "number") {
    const spent = st.data.spending?.[f.key === "read_monthly_cap" ? "read" : "ask"];
    return row(f.label, `<div class="set-line"><span class="set-unit" aria-hidden="true">$</span>
      <input class="field set-num" type="number" min="0" step="0.5" data-set-key="${esc(f.key)}" value="${esc(now)}" ${named}>
      ${spent === undefined ? "" : `<span class="set-dim">${dollars(spent)} used this month</span>`}</div>`, options);
  }
  if (LISTS.has(f.kind)) return row(f.label, listEditor(f, now, named), options);

  const vaults = f.kind === "notes" ? st.data.notes_folders.filter((v) => v !== now) : [];
  return row(f.label, `<div class="set-line"><input class="field" type="text" data-set-key="${esc(f.key)}" value="${esc(now)}"
      placeholder="${esc(f.placeholder)}" spellcheck="false" autocomplete="off" ${named}>${chooser(f)}</div>${
    vaults.length ? `<div class="set-line">${vaults.map((v) => `<button class="btn" data-set-use="${esc(f.key)}" data-value="${esc(v)}"
      title="A folder in your Obsidian vault">Use ${esc(v)}</button>`).join("")}</div>` : ""}`, options);
}

const dollars = (n) => (n > 0 && n < 0.01 ? "Under $0.01" : `$${n.toFixed(2)}`);
const chooser = (f) => (DIALOG[f.kind] ? `<button class="btn" data-set-choose="${esc(f.key)}" aria-label="Choose: ${esc(f.label)}">Choose folder…</button>` : "");

const segments = (f, now) => `<div class="seg">${f.choices.map((c) =>
  `<button data-set-pick="${esc(f.key)}" data-value="${esc(c)}" aria-pressed="${c === now}">${esc(f.labels[c] ?? c)}</button>`).join("")}</div>`;

const popup = (f, now, named) => `<span class="set-select"><select class="field" data-set-key="${esc(f.key)}" ${named}>${f.choices.map((c) =>
  `<option value="${esc(c)}"${c === now ? " selected" : ""}>${esc(f.labels[c] ?? c)}</option>`).join("")}</select></span>`;

// Chips, and a box to add one more.
function listEditor(f, now, named) {
  const chips = [...f.builtin.map((v) => `<span class="tagchip fixed" title="Built in, always on">${esc(v)}</span>`),
    ...now.map((v, i) => `<span class="tagchip">${v === "" ? "<i>no name</i>" : esc(v)}<button data-set-remove="${esc(f.key)}"
      data-index="${i}" aria-label="Remove ${esc(v || "marks with no name")}">×</button></span>`)];
  const find = f.kind === "authors" ? `<button class="btn" data-set="authors">Find names in my PDFs</button>` : "";
  return `${chips.length ? `<div class="set-chips">${chips.join("")}</div>` : ""}
    <div class="set-line"><input class="field" type="text" data-set-add="${esc(f.key)}" value="${esc(st.typed[f.key] ?? "")}"
      placeholder="${esc(f.placeholder)}" spellcheck="false" autocomplete="off" ${named}>${
      chooser(f) || find || `<button class="btn" data-set-added="${esc(f.key)}">Add</button>`}</div>${
      f.kind === "authors" && st.authors ? foundAuthors(now) : ""}`;
}

function foundAuthors(now) {
  if (!st.authors.length) return `<p class="set-dim">No highlights or notes in your PDFs yet.</p>`;
  const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  return `<div class="set-found">${st.authors.slice(0, 12).map((a) => `<label class="set-tick"><input type="checkbox"
    data-set-author="${esc(a.name)}"${now.includes(a.name) ? " checked" : ""}>${a.name ? esc(a.name) : "<i>no name</i>"}
    <span class="set-dim">${count(a.files, "file")}, ${count(a.marks, "mark")}</span></label>`).join("")}</div>`;
}

// --- Appearance ---------------------------------------------------------------------

// Each card is a small window drawn with that palette's own colors.
function palettes(f, now) {
  const bars = (...widths) => widths.map((w) => `<i style="width:${w}%"></i>`).join("");
  return `<div class="set-palettes">${f.choices.map((c) => `<button data-set-pick="theme" data-value="${esc(c)}" aria-pressed="${c === now}">
    <span class="mini" aria-hidden="true" data-theme="${esc(c)}" data-mode="${esc(pref("mode"))}"><span class="mini-side">${bars(80, 95, 65)}</span>
      <span class="mini-list">${bars(70)}<b>${bars(82)}</b>${bars(60, 74)}</span><span class="mini-more"><u></u></span></span>
    ${esc(f.labels[c])}</button>`).join("")}</div>`;
}

// --- Sidebar and list ---------------------------------------------------------------
// Kept in this browser (columns.js, sidebar.js), and shown in the window behind at once.

const SIDE = [["library", "Library"], ["review", "Triage"], ["pinned", "Pinned"], ["searches", "Searches"],
  ["project", "Projects"], ["fields", "Fields"]];
export const COLUMN_NAMES = { rd: "Reading status", st: "Record status", nt: "Notes and highlights", authors: "Authors", year: "Year",
  title: "Title", abbr: "Journal", venue: "Journal, full name", in: "In", read_at: "Last read", added: "Added",
  in_refs: `Added to ${APP}`, modified: "Modified" };

function showOrHide(kind, id, on) {
  const side = state.side;
  if (kind === "column") showColumn(id, on);
  else if (kind === "section") hideSection(id, !on, true);
  else {
    if (id === "review") side.quiet = on;
    else side.empty[id] = on;
    saveSide();
  }
}

function showRows() {
  const ticks = (items, kind) => `<div class="set-ticks">${items.map((i) => `<label class="set-tick${i.fixed ? " off" : ""}"><input
    type="checkbox" data-set-show="${kind}" data-value="${esc(i.id)}"${i.on ? " checked" : ""}${i.fixed ? " disabled" : ""}>${esc(i.name)}</label>`).join("")}</div>`;
  const side = state.side;
  const sections = SIDE.map(([id, name]) => ({ id, name, on: !side.hidden.includes(id), fixed: KEEP_SECTIONS.has(id) }));
  const quiet = [
    { id: "project", name: "Hide empty projects", on: Boolean(side.empty.project) },
    { id: "review", name: "Hide empty triage lists", on: side.quiet },
  ];
  const columns = layout.order.map((id) => ({ id, name: COLUMN_NAMES[id] ?? COLUMNS[id].name ?? COLUMNS[id].label,
    on: !layout.hidden.includes(id), fixed: id === "title" }));
  return row("Sidebar", ticks(sections, "section"), { group: true,
      help: "Right-click a heading in the sidebar to sort what is under it." })
    + row("Empty ones", ticks(quiet, "quiet"), { group: true,
      help: "A hidden project keeps its papers, and search still finds it." })
    + row("Projects", `<div class="set-line"><button class="btn" data-set="chooser">Choose which ones show…</button></div>`,
      { help: "Pin or hide many at once." })
    + row("Columns", ticks(columns, "column"), { group: true, ruled: true,
      help: "Drag a column heading in the list to move it." });
}

// --- Fields and methods -------------------------------------------------------------

function subjectRow() {
  const on = st.data.subjects.find((s) => same(s.fields, value("fields")) && same(s.methods, value("methods")));
  return row("Start from", `<span class="set-select"><select class="field" data-set-subject="1" aria-labelledby="set-l-subject">
    ${on ? "" : `<option value="">Your own lists</option>`}${st.data.subjects.map((s) =>
      `<option${s === on ? " selected" : ""}>${esc(s.name)}</option>`).join("")}</select></span>`,
    { key: "subject", help: "Replaces both lists below with ready-made ones." });
}

// --- AI service ---------------------------------------------------------------------

const service = () => st.data.ai_services.find((a) => a.provider === value("ai_provider"));
// A model belongs to its service: another service starts with its own default.
const model = () => ("ai_model" in st.draft || !("ai_provider" in st.draft) ? value("ai_model") : "");

function keyRow() {
  const ai = service();
  const get_ = `Never shown again or written to a file. <a href="${esc(ai.key_page)}" target="_blank" rel="noreferrer">Get a key</a>`;
  const stored = { set: "Stored in the macOS Keychain", environment: `From ${ai.key_env}` }[ai.key];
  if (stored && !st.newKey) {
    return row("API key", `<div class="set-line"><span class="set-ok" aria-hidden="true"></span><span class="set-grow">${esc(stored)}</span>
      <button class="btn" data-set="newkey">Replace…</button></div>`, { key: "ai_key", help: get_ });
  }
  const error = st.error?.key === "ai_key" ? st.error.message : "";
  return row("API key", `<div class="set-line"><input class="field" type="password" id="set-key" data-secret="ai" aria-labelledby="set-l-ai_key"
      placeholder="${ai.key_prefix ? `${esc(ai.key_prefix)}…` : "Paste the key"}" autocomplete="off" spellcheck="false">
      <button class="btn" data-set="savekey">Check and save</button>${stored ? `<button class="btn plain" data-set="oldkey">Cancel</button>` : ""}</div>
      ${stored || error ? "" : `<p class="set-warn">No key yet. ${APP} identifies only PDFs that print a DOI, arXiv or NBER number.</p>`}`,
    { key: "ai_key", help: get_, error });
}

function modelRow(f, named, options) {
  const ai = service(), typed = model();
  const each = `about $${Number(ai.per_pdf.toPrecision(1))} a PDF`;
  // The price that came with the settings is that of the saved model.
  const known = (typed || ai.default_model) === ai.model;
  const cost = !known ? "" : ai.listed ? each
    : ai.provider === "openrouter" ? `OpenRouter reports its cost after each call; until then ${APP} assumes the highest price`
      : `${APP} does not know its price and counts it as ${each}, so the monthly limits stop early`;
  const help = typed ? `${cost ? `${cost[0].toUpperCase()}${cost.slice(1)}. ` : ""}${f.help}`
    : `Empty means ${ai.default_model}${cost ? `, ${cost}` : ""}. ${f.help}`;
  return row(f.label, `<input class="field" type="text" data-set-key="ai_model" list="set-models" value="${esc(typed)}"
      placeholder="${esc(ai.default_model)}" spellcheck="false" autocomplete="off" ${named}>
    <datalist id="set-models">${ai.models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>`, { ...options, help: esc(help) });
}

// --- a model on this Mac ---

function localRow() {
  if (!st.local) findLocal();
  const now = localState(st.local);
  return row("Server", `<div class="set-line">${now.ready ? `<span class="set-ok" aria-hidden="true"></span>` : ""}
      <span class="set-grow${now.missing ? " set-warn" : ""}" role="status">${esc(now.text)}</span>
      <button class="btn" data-set="findlocal"${st.local ? "" : " disabled"}>Look again</button></div>`,
    { key: "ai_server", help: now.missing ? localHelp : "" });
}

function localModelRow(f, named, options) {
  const models = st.local?.models ?? [], now = model();
  const gone = now && !models.some((m) => m.name === now);         // chosen before, not there now
  const help = "Models that cannot see are marked: they read text, not scanned PDFs. Larger ones read better and take longer.";
  return row(f.label, `<span class="set-select"><select class="field" data-set-key="ai_model" ${named}>
      ${now ? "" : `<option value="" selected>${models.length ? "Choose one" : "None yet"}</option>`}
      ${gone ? `<option value="${esc(now)}" selected>${esc(now)}${st.local ? " (not there now)" : ""}</option>` : ""}${modelOptions(models, now)}</select></span>`,
    { ...options, help: esc(help) });
}

const addressRow = (f, now, named, options) => row(f.label, `<input class="field" type="text" data-set-key="ai_address" value="${esc(now)}"
  placeholder="${esc(f.placeholder)}" spellcheck="false" autocomplete="off" ${named}>`, options);

let asked = 0;                     // only the last answer counts
async function findLocal() {
  const turn = ++asked, found = await localModels(value("ai_address"));
  if (turn !== asked || !st.data?.fields) return;
  st.local = found;
  // The first one is as good a start as any, until you choose.
  if (found.models?.length && value("ai_provider") === "local" && !model()) put("ai_model", found.models[0].name);
  if ($("set-body") && st.section === "ai") draw();
}

async function saveKey() {
  const input = $("set-key"), ai = service(), key = input.value.trim();
  if (!key) { input.focus(); return; }
  const button = box().querySelector(`[data-set="savekey"]`);
  button.disabled = true;
  button.textContent = "Checking…";
  let answer;
  try { answer = await post("/api/settings/key", { key, provider: ai.provider }); }
  catch { answer = { error: `${APP} is not answering.` }; }
  if (answer.key) {
    ai.key = answer.key;
    st.newKey = false;
    if (st.error?.key === "ai_key") st.error = null;
    say(`${ai.company} key saved in the Keychain${"ai_provider" in st.draft ? ". Save the changes to start using it" : ""}.`, 6000);
  } else st.error = { key: "ai_key", message: answer.error ?? "The key could not be saved." };
  draw();
}

// --- Paper sources ------------------------------------------------------------------

function openalexRow() {
  const o = st.data.openalex;
  if (!o) return "";
  const error = st.error?.key === "openalex" ? st.error.message : "";
  const stored = { set: "Stored in the macOS Keychain", environment: "From OPENALEX_API_KEY" }[o.key];
  const until = o.limited_until ? `<p class="set-warn">Today’s allowance is used up until ${esc(clock(o.limited_until))}.</p>` : "";
  const line = stored && !error ? `<span class="set-ok" aria-hidden="true"></span><span class="set-grow">${esc(stored)}</span>
      ${o.key === "set" ? `<button class="btn" data-set="dropalex">Remove</button>` : ""}`
    : `<input class="field" type="password" id="set-alex" data-secret="openalex" aria-labelledby="set-l-openalex" placeholder="Optional"
        autocomplete="off" spellcheck="false"><button class="btn" data-set="savealex">Save key</button>`;
  return row("OpenAlex key", `<div class="set-line">${line}</div>${until}`, { key: "openalex", error,
    help: `A <a href="${esc(o.page)}" target="_blank" rel="noreferrer">free key</a> allows ten times more searches a day, for when you bring in a few hundred papers at once.` });
}

async function saveOpenalex(key) {
  let answer;
  try { answer = await post("/api/settings/openalex-key", { key }); }
  catch { answer = { error: `${APP} is not answering.` }; }
  if (answer.openalex) {
    st.data.openalex = answer.openalex;
    if (st.error?.key === "openalex") st.error = null;
    say(key ? "OpenAlex key saved in the Keychain." : "OpenAlex key removed.");
  } else st.error = { key: "openalex", message: answer.error ?? "The key could not be saved." };
  draw();
}

// --- Chat apps ----------------------------------------------------------------------

function chatRows() {
  const chat = st.data.chat, bad = (key) => (st.error?.key === key ? st.error.message : "");
  const button = (label, action) => `<button class="btn" data-set="${action}">${label}</button>`;
  const chatgpt = {
    none: button("Connect", "chatgpt"),
    connected: `<span class="set-ok" aria-hidden="true"></span><span class="set-grow">Connected</span>${button("Disconnect", "nochatgpt")}`,
    old: `<span class="set-grow set-warn">Connected to another copy of ${APP}</span>${button("Use this one", "chatgpt")}`,
    unreadable: `<span class="set-warn">Its settings file, ~/.codex/config.toml, cannot be read.</span>`,
  }[chat.chatgpt];
  return `<p class="set-help set-lead">What a chat app looks up here goes to its company as part of your chat, the text of papers included.
      Papers in the folders under <button class="set-link" data-set-section="privacy">Privacy</button> never do: a chat app does not even learn they are there.</p>`
    + row("Claude", `<div class="set-line">${button("Add to Claude…", "claude")}</div>`, { key: "claude", error: bad("claude"),
      help: "Opens Claude’s desktop app, which asks whether to install it. To remove it, use Claude’s own settings, under Extensions." })
    + row("ChatGPT", `<div class="set-line">${chatgpt}</div>`, { key: "chatgpt", error: bad("chatgpt"),
      help: "The desktop app, and Codex, which shares its settings. Quit it and open it again after a change." })
    + row("Other apps", `<div class="set-line">${button("Copy the settings", "copychat")}</div>`, { key: "otherchat",
      help: "For any app that can run a local MCP server. Paste them into its settings file." });
}

async function connectChat(name, on, done) {
  let answer;
  try { answer = await post("/api/settings/chat", { name, on }); }
  catch { answer = { error: `${APP} is not answering.` }; }
  if (answer.chat) {
    st.data.chat = answer.chat;
    if (st.error?.key === name) st.error = null;
    say(done, 6000);
  } else st.error = { key: name, message: answer.error ?? "It could not be connected." };
  draw();
}

// --- Settings file ------------------------------------------------------------------

const fileRows = () => row("Location", `<div class="set-line"><code class="set-grow">${esc(st.data.file)}</code>
    <button class="btn" data-set="file">Open</button><button class="btn" data-set="reveal">Show in Finder</button></div>`,
  { help: "Comments you write there are kept. The previous version is saved as <code>config.toml.bak</code>." });

// --- events -------------------------------------------------------------------------

async function onClick(event) {
  const el = event.target.closest("button");
  if (!el) return;
  const d = el.dataset;
  if (d.setSection) { st.section = d.setSection; st.newKey = false; draw(); }
  else if (d.setPick) {
    if (LIVE.has(d.setPick)) setPref(d.setPick, d.value);
    else put(d.setPick, d.value);
    draw();
  }
  else if (d.setRemove) { put(d.setRemove, value(d.setRemove).filter((_, i) => i !== Number(d.index))); draw(); }
  else if (d.setAdded) { addTyped(d.setAdded); draw(); }
  else if (d.setUse) { put(d.setUse, d.value); draw(); }
  else if (d.setChoose) await chooseFolder(field(d.setChoose));
  else if (d.set) await ACTIONS[d.set]?.(el);
}

const ACTIONS = {
  close: closeSettings,
  save,
  discard: () => { forget(); draw(); },
  newkey: () => { st.newKey = true; draw(); $("set-key").focus(); },
  oldkey: () => { st.newKey = false; if (st.error?.key === "ai_key") st.error = null; draw(); },
  savekey: saveKey,
  findlocal: () => { st.local = null; draw(); },
  savealex: () => { const key = $("set-alex").value.trim(); return key ? saveOpenalex(key) : $("set-alex").focus(); },
  dropalex: () => saveOpenalex(""),
  file: () => post("/api/settings/file", {}),
  reveal: () => post("/api/settings/file", { reveal: true }),
  chooser: openChooser,
  claude: () => connectChat("claude", true, "Claude is asking whether to install it."),
  chatgpt: () => connectChat("chatgpt", true, "Connected. Quit ChatGPT and open it again."),
  nochatgpt: () => connectChat("chatgpt", false, "Disconnected. Quit ChatGPT and open it again."),
  copychat: () => copyText(st.data.chat.config, "Copied. Paste it into the app’s settings file."),
  authors: async (button) => {
    button.disabled = true;
    button.textContent = "Reading your highlights…";
    st.authors = (await get("/api/settings/authors").catch(() => ({}))).authors ?? [];
    draw();
  },
};

async function chooseFolder(f) {
  const answer = await post("/api/settings/folder", { prompt: `${f.label}:`, kind: DIALOG[f.kind] })
    .catch(() => ({ error: `${APP} is not answering.` }));
  if (answer.error) st.error = { key: f.key, message: answer.error };
  else if (!answer.path) return;                                    // cancelled
  else if (f.kind === "folders") put(f.key, [...value(f.key).filter((v) => v !== answer.short), answer.short]);
  else put(f.key, answer.short);
  draw();
}

function onChange(event) {
  const el = event.target, d = el.dataset;
  if (d.setFlag) {
    if (LIVE.has(d.setFlag)) setPref(d.setFlag, el.checked);
    else { put(d.setFlag, el.checked); drawFoot(); }
    return;
  }
  if (d.setShow) { showOrHide(d.setShow, d.value, el.checked); draw(); return; }
  if (d.setSubject) {
    const subject = st.data.subjects.find((s) => s.name === el.value);
    if (!subject) return;
    put("fields", [...subject.fields]);
    put("methods", [...subject.methods]);
    draw();
  } else if (d.setAuthor !== undefined) {
    const rest = value("annotation_authors").filter((v) => v !== d.setAuthor);
    put("annotation_authors", el.checked ? [...rest, d.setAuthor] : rest);
    draw();
  } else if (d.setKey && el.tagName === "SELECT") {
    if (LIVE.has(d.setKey)) { setPref(d.setKey, el.value); return; }
    if (d.setKey === "ai_provider") { delete st.draft.ai_model; st.local = null; st.newKey = false; if (st.error?.key === "ai_key") st.error = null; }
    put(d.setKey, el.value);
    draw();
  } else if (d.setKey === "ai_address") {                // typed in full: look there
    st.local = null;
    draw();
  }
}

// Typing changes the draft and the foot only: the box itself is left alone.
function onInput(event) {
  const el = event.target, d = el.dataset;
  if (d.setAdd) {
    if (el.value.trim()) st.typed[d.setAdd] = el.value;
    else delete st.typed[d.setAdd];
  } else if (d.setKey && el.tagName === "INPUT") {
    put(d.setKey, field(d.setKey).kind === "number" && el.value !== "" ? Number(el.value) : el.value);
  } else return;
  drawFoot();
}

function onKey(event) {
  event.stopPropagation();                                          // the page's own keys rest meanwhile
  const el = event.target, d = el.dataset;
  if (event.key === "Enter" && el.tagName === "INPUT") {
    if (d.setAdd) { event.preventDefault(); addTyped(d.setAdd); draw(); }
    else if (d.secret === "ai") { event.preventDefault(); saveKey(); }
    else if (d.secret === "openalex") { event.preventDefault(); ACTIONS.savealex(); }
  } else if (event.key === "s" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); if (changes()) save(); }
}

// Any button elsewhere that leads to a section: data-open-settings="folders".
document.addEventListener("click", (event) => {
  const section = event.target.closest?.("[data-open-settings]")?.dataset.openSettings;
  if (section) openSettings(section);
});
