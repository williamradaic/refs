// Settings: a dialog over the window, sections on the left and one section's
// settings on the right. Edits ~/.config/refs/config.toml via /api/settings.
// Changes wait in a draft until you save (saving rescans the folders); closing
// the dialog keeps the draft.

import { $, aiNote, clock, esc, get, post, say } from "./api.js";

// The sections, under their headings. A setting's `group` (settings.py) is its section's title.
const NAV = [
  ["Library", [
    ["Folders", "Where your papers live."],
    ["Courses and projects", "How folders become courses and projects."],
    ["Notes and citekeys", "Reading notes, highlights, and the keys your projects use."],
    ["Privacy", "What refs may read, and what may leave this Mac."]]],
  ["Reading and search", [
    ["AI service", "Reads new PDFs and helps with unsure searches, on your own key."],
    ["Search", "Search runs on this Mac. The AI steps in only when it is unsure."],
    ["Paper sources", "Where refs looks papers up, and how it gets past paywalls."]]],
  ["Advanced", [
    ["Settings file", "Everything here is also a text file you can edit."]]],
];
const INTRO = Object.fromEntries(NAV.flatMap(([, sections]) => sections));
const KEY_SECTIONS = { key: "AI service", openalex: "Paper sources" };     // the two keys, which are not in the file

const settings = { data: null, draft: {}, error: null, authors: null, section: "Folders", replacing: null };
const LIST_KINDS = new Set(["folders", "names", "globs", "rules", "authors"]);

const sField = (key) => (settings.data.fields ?? []).find((f) => f.key === key);
const sValue = (f) => (f.key in settings.draft ? settings.draft[f.key] : f.value);

function sSet(key, value, redraw = true) {
  const field = sField(key);
  if (JSON.stringify(value) === JSON.stringify(field.value)) delete settings.draft[key];
  else settings.draft[key] = value;
  if (settings.error?.key === key) settings.error = null;
  if (redraw) drawPane();
  drawChanges();
}

// Open at a section: by its title, by a setting's key, or at one of the two
// keys ("key", "openalex"). Without one, where you last were.
export async function openSettings(at = null) {
  const dialog = $("settings");
  if (dialog.open) return;
  settings.data = await get("/api/settings");
  settings.authors = settings.replacing = null;
  const fields = settings.data.fields ?? [];
  if (at) settings.section = KEY_SECTIONS[at] ?? fields.find((f) => f.key === at)?.group ?? at;
  $("s-message").textContent = "";
  drawNav();
  drawPane();
  drawChanges();
  if (dialog.open) return;                 // opened twice while the answer was on its way
  dialog.showModal();
  $("s-nav").querySelector(".on")?.focus();
  if (at) showSetting(at);
}

function showSetting(key) {
  const el = $("s-pane").querySelector(`[data-field="${key}"]`);
  el?.scrollIntoView({ block: "center" });
  el?.querySelector("input, select, button")?.focus();
}

// --- the sections -----------------------------------------------------------------

function drawNav() {
  $("s-nav").innerHTML = `<div class="stitle" id="s-title"><i>,</i> settings</div>` + NAV.map(([heading, sections]) =>
    `<div class="label">${esc(heading)}</div>` + sections.map(([title]) =>
      `<button data-section="${esc(title)}">${esc(title)}<span class="dot" title="changed, not saved" hidden>●</span></button>`).join("")).join("");
}

function goSection(title) {
  if (title === settings.section) return;
  addTyped();
  settings.section = title;
  settings.replacing = null;
  drawPane();
  drawChanges();
  $("s-pane").scrollTop = 0;
}

// What a change shows, in place: nothing you may be about to click is replaced.
function drawChanges() {
  const changed = new Set(Object.keys(settings.draft));
  const typed = [...$("s-pane").querySelectorAll("[data-s-add]")].filter((el) => el.value.trim()).map((el) => el.dataset.sAdd);
  typed.forEach((key) => changed.add(key));
  const groups = new Set([...changed].map((key) => sField(key)?.group));
  for (const button of $("s-nav").querySelectorAll("button")) {
    const on = button.dataset.section === settings.section;
    button.classList.toggle("on", on);
    if (on) button.setAttribute("aria-current", "true"); else button.removeAttribute("aria-current");
    button.querySelector(".dot").hidden = !groups.has(button.dataset.section);
  }
  for (const el of $("s-pane").querySelectorAll("[data-field] .badge")) {
    el.hidden = !changed.has(el.closest("[data-field]").dataset.field);
  }
  const n = changed.size;
  $("s-bar").classList.toggle("dirty", n > 0);
  $("s-count").textContent = n ? `${n} ${n === 1 ? "change" : "changes"}. Saving rescans your folders.` : "";
}

// --- one section --------------------------------------------------------------------

// Redraw the pane, keeping what is typed but not added, the focus and the scroll.
function drawPane() {
  const pane = $("s-pane"), data = settings.data, title = settings.section;
  const same = pane.dataset.section === title;
  const handle = (el) => ["sKey", "sAdd", "sSecret", "sPick"].filter((k) => el?.dataset?.[k] !== undefined)
    .map((k) => `[data-${k.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}="${CSS.escape(el.dataset[k])}"]`).join("");
  const typed = same ? [...pane.querySelectorAll("[data-s-add], [data-s-secret]")].map((el) => [handle(el), el.value]) : [];
  const focused = same && pane.contains(document.activeElement) ? handle(document.activeElement) : "";
  const scroll = pane.scrollTop;

  let html = `<h1>${esc(title)}</h1><p class="intro">${esc(INTRO[title] ?? "")}</p>`;
  if (data.error) {
    html += `<p class="bad">The settings file has a mistake: ${esc(data.error)}</p>
      <p>Fix it in a text editor, then open settings again.</p>`;
  } else {
    if (data.not_set_up) html += `<p class="setup">${esc(data.not_set_up)}</p>`;
    if (title === "Paper sources") html += openalexHtml(data.openalex);
    for (const f of data.fields) {
      if (f.group !== title) continue;
      html += fieldHtml(f);
      if (f.key === "ai_provider") html += aiKeyHtml();
    }
    if (title === "Settings file") html += fileHtml(data);
  }
  pane.innerHTML = html;
  pane.dataset.section = title;
  pane.scrollTop = same ? scroll : 0;
  for (const [selector, value] of typed) {
    const el = value && pane.querySelector(selector);
    if (el) el.value = value;
  }
  if (focused) pane.querySelector(focused)?.focus();
}

// The AI service picked in the dialog, saved or not. A model belongs to its
// service, so picking another service starts with that one's own default.
const sPicked = (key) => sValue(sField(key));
const sAi = () => settings.data.ai_services.find((a) => a.provider === sPicked("ai_provider"));
const sModel = () => ("ai_model" in settings.draft || !("ai_provider" in settings.draft) ? sPicked("ai_model") : "");

function costText(ai) {
  const model = sModel() || ai.default_model;
  if (model !== ai.model) return "";               // its price is known once saved
  const cost = `about $${Number(ai.per_pdf.toPrecision(1))} a PDF`;
  if (ai.listed) return cost;
  return ai.provider === "openrouter" ? "OpenRouter reports its cost after each call; until then refs assumes the highest price"
    : `refs does not know its price and counts it as ${cost}, so the monthly limits stop early`;
}

// A few short choices are a switch, longer ones a menu.
const isSwitch = (f) => f.kind === "choice" && f.choices.length <= 4
  && f.choices.map((c) => f.labels[c] ?? c).join("").length <= 30;

function fieldHtml(f) {
  const value = sValue(f), key = esc(f.key), label = esc(f.label);
  const bad = settings.error?.key === f.key ? `<p class="bad">${esc(settings.error.message)}</p>` : "";
  const choose = (kind) => `<button class="btn" data-s-choose="${key}" data-kind="${kind}">Choose…</button>`;
  const text = (attrs = "") => `<input class="field" data-s-key="${key}" type="text" value="${esc(value)}"
    placeholder="${esc(f.placeholder)}" aria-label="${label}" spellcheck="false" autocomplete="off"${attrs}>`;
  let edit = "";

  if (isSwitch(f)) {
    edit = `<div class="seg" role="group" aria-label="${label}">${f.choices.map((c) =>
      `<button data-s-pick="${esc(c)}" data-s-key="${key}" class="${c === value ? "on" : ""}" aria-pressed="${c === value}">${
        esc(f.labels[c] ?? c)}</button>`).join("")}</div>`;
  } else if (f.kind === "choice") {
    edit = `<select class="field" data-s-key="${key}" aria-label="${label}">${f.choices.map((c) =>
      `<option value="${esc(c)}"${c === value ? " selected" : ""}>${esc(f.labels[c] ?? c)}</option>`).join("")}</select>`;
  } else if (f.key === "ai_model") {
    const ai = sAi();
    edit = `<input class="field" data-s-key="ai_model" type="text" list="s-models" value="${esc(sModel())}"
      placeholder="${esc(ai.default_model)}" aria-label="${label}" spellcheck="false" autocomplete="off">
      <datalist id="s-models">${ai.models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
      <span class="where" id="s-cost">${esc(costText(ai))}</span>`;
  } else if (f.kind === "number") {
    edit = `<label class="money">$ <input class="field" data-s-key="${key}" type="number" min="0" step="0.5"
      value="${esc(value)}" aria-label="${label} in dollars"></label>`;
  } else if (f.kind === "notes") {
    const vaults = settings.data.notes_folders.filter((v) => v !== value);
    edit = `${text()} ${choose("notes")} ${vaults.map((v) => `<button class="act" data-s-use="${key}" data-value="${esc(v)}"
        title="a folder in your Obsidian vault">use ${esc(v)}</button>`).join(" ")}`;
  } else if (LIST_KINDS.has(f.kind)) {
    const chips = f.builtin.map((v) => `<span class="chip fixed" title="built in: always on">${esc(v)}</span>`);
    value.forEach((v, i) => chips.push(`<span class="chip">${v === "" ? "<i>(no name)</i>" : esc(v)}<button
      class="act" data-s-remove="${key}" data-index="${i}" aria-label="remove ${esc(v || "no name")}">×</button></span>`));
    edit = `${chips.length ? `<div class="chips">${chips.join("")}</div>` : ""}
      <div class="adder"><input class="field" data-s-add="${key}" placeholder="${esc(f.placeholder)}"
        aria-label="add to ${label}" spellcheck="false" autocomplete="off">
      ${f.kind === "folders" ? choose("folders") : `<button class="btn" data-s-add-now="${key}">Add</button>`}
      ${f.kind === "authors" ? `<button class="btn" data-s-authors="1">Find names in my PDFs</button>` : ""}</div>`;
    if (f.kind === "authors" && settings.authors) edit += authorsHtml(value);
  } else {
    edit = `${text()} ${f.kind === "library" ? choose("library") : f.kind === "folder" ? choose("folder") : ""}`;
  }
  const side = isSwitch(f) || f.kind === "number";
  return settingHtml(f.key, label, esc(f.help), edit, { side, bad });
}

// `label` and `help` are HTML. The control goes beside the words when it is small.
function settingHtml(key, label, help, edit, { side = false, bad = "" } = {}) {
  return `<div class="setting${side ? " side" : ""}${bad ? " has-bad" : ""}" data-field="${esc(key)}">
    <div><div class="name">${label}<span class="badge" hidden> · changed</span></div><p class="help">${help}</p></div>
    <div class="edit-it">${edit}</div>${bad}</div>`;
}

function authorsHtml(value) {
  if (!settings.authors.length) return `<p class="where">No highlights or notes found in your PDFs.</p>`;
  return `<div class="found">${settings.authors.slice(0, 12).map((a) =>
    `<label><input type="checkbox" data-s-author="${esc(a.name)}"${value.includes(a.name) ? " checked" : ""}>
      ${a.name ? esc(a.name) : "<i>(no name)</i>"} <span class="where">${a.files} files, ${a.marks} marks</span></label>`).join("")}</div>`;
}

// A key's line: where it is kept, and a box to type one when there is none or you replace it.
function keyEdit(which, status, state, placeholder, removable = false) {
  const open = status === "missing" || settings.replacing === which;
  const line = `<span class="state ${status}${which === "openalex" ? " optional" : ""}"><i>●</i>${esc(state)}</span>`;
  if (!open) return `${line}${removable && status === "set" ? `<button class="btn quiet" data-s-forget="${which}">Remove</button>` : ""}
    <button class="btn" data-s-replace="${which}">Replace…</button>`;
  return `${line}<div class="adder"><input class="field" data-s-secret="${which}" type="password" placeholder="${esc(placeholder)}"
    aria-label="new key" autocomplete="off" spellcheck="false">
    <button class="btn" data-s-secret-save="${which}">Save key</button></div>`;
}

function aiKeyHtml() {
  const ai = sAi();
  const state = { set: "Stored in the macOS Keychain", environment: `From ${ai.key_env}`,
                  missing: "Not set: refs identifies only PDFs that print a DOI, arXiv or NBER number" }[ai.key];
  return settingHtml("key", `${esc(ai.company)} API key`,
    `Never shown again or written to a file. <a href="${esc(ai.key_page)}" target="_blank" rel="noreferrer">Get a key</a>`,
    keyEdit("ai", ai.key, state, ai.key_prefix ? `${ai.key_prefix}…` : "Paste the key") + aiNote(ai.provider));
}

function openalexHtml(o) {
  if (!o) return "";
  const state = { set: "Stored in the macOS Keychain", environment: "From OPENALEX_API_KEY",
                  missing: "Not set: about 100 searches a day" }[o.key];
  const until = o.limited_until ? `<p class="bad">Today's allowance is used up until ${esc(clock(o.limited_until))}.</p>` : "";
  return settingHtml("openalex", "OpenAlex key",
    `Optional. refs asks OpenAlex about papers Crossref does not settle. A <a href="${esc(o.page)}" target="_blank"
      rel="noreferrer">free key</a> allows ten times more searches a day, which helps when you bring in a few hundred papers at once.`,
    keyEdit("openalex", o.key, state, "Paste the key", true) + until);
}

const fileHtml = (data) => settingHtml("file", "Location",
  `Comments you write there are kept. The previous version is saved as <code>config.toml.bak</code>.`,
  `<code>${esc(data.file)}</code>`);

// --- saving -------------------------------------------------------------------------

async function saveKey(which, key) {
  const ai = which === "ai" ? sAi() : null;
  say(!key ? "removing the key …" : `checking the key with ${ai ? ai.company : "OpenAlex"} …`, 0);
  const answer = ai ? await post("/api/settings/key", { key, provider: ai.provider })
    : await post("/api/settings/openalex-key", { key });
  if (ai ? !answer.key : !answer.openalex) { say(answer.error ?? "could not save the key", 8000); return; }
  if (ai) ai.key = answer.key; else settings.data.openalex = answer.openalex;
  settings.replacing = null;
  const box = $("s-pane").querySelector(`[data-s-secret="${which}"]`);
  if (box) box.value = "";
  drawPane();
  drawChanges();
  if (!key) say("OpenAlex key removed");
  else say(`${ai ? ai.company : "OpenAlex"} key saved in the Keychain`
    + (ai && "ai_provider" in settings.draft ? "; save changes to start using it" : ""), 6000);
}

async function saveSettings(ctx) {
  addTyped();
  if (!Object.keys(settings.draft).length) { drawChanges(); return; }
  say("saving …", 0);
  const response = await fetch("/api/settings", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ changes: settings.draft }) });
  const answer = await response.json();
  if (!response.ok) {
    const wrong = answer.key && sField(answer.key);
    settings.error = { key: answer.key ?? null, message: answer.error ?? "could not save" };
    if (wrong) settings.section = wrong.group;       // the mistake may be in another section
    say(answer.error ?? "could not save", 8000);
    drawPane();
    drawChanges();
    if (wrong) showSetting(wrong.key);
    return;
  }
  settings.data = answer;
  settings.draft = {};
  settings.error = null;
  drawPane();
  drawChanges();
  say("Saved. Rescanning with the new settings …");
  setTimeout(() => { ctx.loadSidebar(); if ($("settings").open) ctx.refresh(); }, 1500);
}

// Put what is typed in an "add" box (or in all of them) on its list.
function addTyped(boxes = $("s-pane").querySelectorAll("[data-s-add]")) {
  const lists = {};
  for (const input of boxes) {
    const text = input.value.trim();
    input.value = "";
    if (text) lists[input.dataset.sAdd] = text;
  }
  for (const [key, text] of Object.entries(lists)) sSet(key, [...sValue(sField(key)).filter((v) => v !== text), text]);
}

function closeSettings() {
  addTyped();
  $("settings").close();
}

export function wireSettingsEvents(ctx) {
  const dialog = $("settings"), pane = $("s-pane");

  dialog.addEventListener("cancel", (event) => { event.preventDefault(); closeSettings(); });
  dialog.addEventListener("close", () => {
    const n = Object.keys(settings.draft).length;
    if (n) say(`${n} unsaved ${n === 1 ? "change" : "changes"} in settings`, 6000);
  });
  // A press that begins outside the box closes it (not a text selection that ends there).
  dialog.addEventListener("mousedown", (event) => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    const inside = event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
    if (!inside) closeSettings();
  });

  $("s-nav").addEventListener("click", (event) => {
    const button = event.target.closest("[data-section]");
    if (button) goSection(button.dataset.section);
  });
  $("s-nav").addEventListener("keydown", (event) => {
    const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[event.key];
    if (!step || event.metaKey || event.ctrlKey || event.altKey) return;
    event.preventDefault();
    const buttons = [...$("s-nav").querySelectorAll("[data-section]")];
    const next = buttons[buttons.indexOf(document.activeElement) + step];
    if (next) { next.focus(); goSection(next.dataset.section); }
  });

  dialog.addEventListener("click", async (event) => {
    const el = event.target.closest("button");
    if (!el) return;
    const d = el.dataset;
    if (el.id === "s-close") closeSettings();
    else if (d.sSave) await saveSettings(ctx);
    else if (d.sDiscard) {
      pane.querySelectorAll("[data-s-add]").forEach((input) => { input.value = ""; });
      settings.draft = {};
      settings.error = null;
      drawPane();
      drawChanges();
    }
    else if (d.sPick !== undefined) sSet(d.sKey, d.sPick);
    else if (d.sAddNow) addTyped(pane.querySelectorAll(`[data-s-add="${d.sAddNow}"]`));
    else if (d.sRemove) sSet(d.sRemove, sValue(sField(d.sRemove)).filter((_, i) => i !== Number(d.index)));
    else if (d.sUse) sSet(d.sUse, d.value);
    else if (d.sChoose) {
      const field = sField(d.sChoose);
      say("choose a folder in the Finder dialog …", 0);
      const answer = await post("/api/settings/folder", { prompt: `refs: ${field.label}`, kind: d.kind });
      say(answer.error ?? (answer.path ? "" : "nothing chosen"));
      if (!answer.path) return;
      if (d.kind === "folders") sSet(field.key, [...sValue(field).filter((v) => v !== answer.path), answer.path]);
      else sSet(field.key, answer.path);
    }
    else if (d.sAuthors) {
      say("reading the highlights in your PDFs …", 0);
      settings.authors = (await get("/api/settings/authors")).authors;
      say(`${settings.authors.length} names found`);
      drawPane();
      drawChanges();
    }
    else if (d.sReplace) {
      settings.replacing = d.sReplace;
      drawPane();
      drawChanges();
      pane.querySelector(`[data-s-secret="${d.sReplace}"]`)?.focus();
    }
    else if (d.sForget) await saveKey(d.sForget, "");
    else if (d.sSecretSave) await saveTypedKey(d.sSecretSave);
  });

  const saveTypedKey = async (which) => {
    const key = pane.querySelector(`[data-s-secret="${which}"]`).value.trim();
    if (key) await saveKey(which, key);
  };
  // While you type, only the words around the box change; a menu redraws the section.
  const typed = (el) => sSet(el.dataset.sKey, el.type === "number" ? Number(el.value) : el.value, false);
  pane.addEventListener("input", (event) => {
    const el = event.target;
    if (el.dataset.sAdd) drawChanges();
    else if (el.dataset.sKey && el.tagName === "INPUT") {
      typed(el);
      if (el.dataset.sKey === "ai_model") $("s-cost").textContent = costText(sAi());
    }
  });
  pane.addEventListener("change", (event) => {
    const el = event.target;
    if (el.dataset.sKey && el.tagName === "SELECT") {
      if (el.dataset.sKey === "ai_provider") { delete settings.draft.ai_model; settings.replacing = null; }
      sSet(el.dataset.sKey, el.value);
    } else if (el.dataset.sAuthor !== undefined) {
      const field = settings.data.fields.find((f) => f.kind === "authors");
      const now = sValue(field).filter((v) => v !== el.dataset.sAuthor);
      sSet(field.key, el.checked ? [...now, el.dataset.sAuthor] : now);
    }
  });
  pane.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing) return;
    if (event.target.dataset?.sAdd) { event.preventDefault(); addTyped([event.target]); }
    else if (event.target.dataset?.sSecret) { event.preventDefault(); saveTypedKey(event.target.dataset.sSecret); }
  });
}
