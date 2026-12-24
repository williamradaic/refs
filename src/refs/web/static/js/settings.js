// Settings view (extracted from app.js): edits ~/.config/refs/config.toml via /api/settings.

import { $, aiNote, clock, esc, get, post, say } from "./api.js";

const settings = { data: null, draft: {}, error: null, authors: null };
const LIST_KINDS = new Set(["folders", "names", "globs", "rules", "authors", "tags"]);

const sValue = (f) => (f.key in settings.draft ? settings.draft[f.key] : f.value);
const sDirty = () => Object.keys(settings.draft).length > 0;

function sSet(key, value, redraw = true) {
  const field = settings.data.fields.find((f) => f.key === key);
  if (JSON.stringify(value) === JSON.stringify(field.value)) delete settings.draft[key];
  else settings.draft[key] = value;
  if (settings.error?.key === key) settings.error = null;
  if (redraw) return drawSettings();
  const n = Object.keys(settings.draft).length;
  const save = $("list").querySelector("[data-s-save]");
  if (save) { save.disabled = !n; save.textContent = `save changes${n ? ` (${n})` : ""}`; }
  const name = $("list").querySelector(`[data-field="${key}"] .name`);
  if (name) name.innerHTML = esc(field.label) + (key in settings.draft ? `<span class="badge"> · changed</span>` : "");
}

export async function showSettings(token, ctx) {
  const data = await get("/api/settings");
  if (token !== ctx.listToken()) return;
  ctx.state.items = [];
  $("count").textContent = "settings";
  settings.data = data;
  drawSettings();
}

// The AI service picked on the page, saved or not. A model belongs to its
// service, so picking another service starts with that one's own default.
const sPicked = (key) => sValue(settings.data.fields.find((f) => f.key === key));
const sAi = () => settings.data.ai_services.find((a) => a.provider === sPicked("ai_provider"));
const sModel = () => ("ai_model" in settings.draft || !("ai_provider" in settings.draft) ? sPicked("ai_model") : "");

function sCost(ai) {
  const model = sModel() || ai.default_model;
  if (model !== ai.model) return "";               // its price is known once saved
  const cost = `about $${Number(ai.per_pdf.toPrecision(1))} a PDF`;
  if (ai.listed) return cost;
  return ai.provider === "openrouter" ? "OpenRouter reports its cost after each call; until then refs assumes the highest price"
    : `refs does not know its price and counts it as ${cost}, so the monthly limits stop early`;
}

function sField(f) {
  const value = sValue(f);
  const changed = f.key in settings.draft ? `<span class="badge"> · changed</span>` : "";
  const bad = settings.error?.key === f.key ? `<p class="bad">${esc(settings.error.message)}</p>` : "";
  const choose = (kind) => `<button class="act" data-s-choose="${esc(f.key)}" data-kind="${kind}">choose…</button>`;
  let edit = "";

  if (f.kind === "choice") {
    edit = `<select data-s-key="${esc(f.key)}">${f.choices.map((c) =>
      `<option value="${esc(c)}"${c === value ? " selected" : ""}>${esc(f.labels[c] ?? c)}</option>`).join("")}</select>`;
  } else if (f.key === "ai_model") {
    const ai = sAi();
    edit = `<input data-s-key="ai_model" type="text" list="s-models" value="${esc(sModel())}"
      placeholder="${esc(ai.default_model)}" spellcheck="false" autocomplete="off">
      <datalist id="s-models">${ai.models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
      <span class="where">${sCost(ai)}</span>`;
  } else if (f.kind === "notes") {
    const vaults = settings.data.notes_folders.filter((v) => v !== value);
    edit = `<input data-s-key="${esc(f.key)}" type="text" value="${esc(value)}"
      placeholder="${esc(f.placeholder)}" spellcheck="false" autocomplete="off"> ${choose("notes")}
      ${vaults.map((v) => `<button class="act" data-s-use="${esc(f.key)}" data-value="${esc(v)}"
        title="a folder in your Obsidian vault">use ${esc(v)}</button>`).join(" ")}`;
  } else if (LIST_KINDS.has(f.kind)) {
    const chips = f.builtin.map((v) => `<span class="chip fixed" title="built in: always on">${esc(v)}</span>`);
    value.forEach((v, i) => chips.push(`<span class="chip">${v === "" ? "<i>(no name)</i>" : esc(v)}<button
      class="act" data-s-remove="${esc(f.key)}" data-index="${i}" title="remove">×</button></span>`));
    edit = `<div class="chips">${chips.join("") || `<span class="where">none</span>`}</div>
      <div class="adder"><input data-s-add="${esc(f.key)}" placeholder="${esc(f.placeholder || "add…")}"
        spellcheck="false" autocomplete="off">
      ${f.kind === "folders" ? choose("folders") : ""}
      ${f.key === "fields" ? sSubjects() : ""}
      ${f.kind === "authors" ? `<button class="act" data-s-authors="1">find names in my PDFs</button>` : ""}</div>`;
    if (f.kind === "authors" && settings.authors) edit += sAuthors(value);
  } else {
    const type = f.kind === "number" ? "number" : "text";
    edit = `<input data-s-key="${esc(f.key)}" type="${type}" value="${esc(value)}"
      placeholder="${esc(f.placeholder)}" spellcheck="false" autocomplete="off"${type === "number" ? ` min="0" step="0.5"` : ""}>
      ${f.kind === "library" ? choose("library") : f.kind === "folder" ? choose("folder") : ""}`;
  }
  return `<div class="setting${bad ? " has-bad" : ""}" data-field="${esc(f.key)}">
    <div class="name">${esc(f.label)}${changed}</div>
    <div class="edit-it">${edit}</div>
    <p class="help">${esc(f.help)}</p>${bad}</div>`;
}

// Ready-made lists for a subject: they replace both lists on the page, unsaved.
function sSubjects() {
  return `<select data-s-subject="1" aria-label="Use a subject's fields and methods">
    <option value="">use the lists for…</option>
    ${settings.data.subjects.map((s) => `<option>${esc(s.name)}</option>`).join("")}</select>`;
}

function sAuthors(value) {
  if (!settings.authors.length) return `<p class="where">no highlights or notes found in your PDFs.</p>`;
  return `<div class="found">${settings.authors.slice(0, 12).map((a) =>
    `<label><input type="checkbox" data-s-author="${esc(a.name)}"${value.includes(a.name) ? " checked" : ""}>
      ${a.name ? esc(a.name) : "<i>(no name)</i>"} <span class="badge">· ${a.files} files, ${a.marks} marks</span></label>`).join("")}</div>`;
}

function drawSettings() {
  const data = settings.data;
  if (!data) return;
  if (data.error) {
    $("list").innerHTML = `<div class="empty">The settings file has a mistake: ${esc(data.error)}
      Fix it in a text editor, then reload this page.</div>`;
    return;
  }
  const n = Object.keys(settings.draft).length;
  let html = `<div class="bar">
    <button class="act" data-s-save="1"${n ? "" : " disabled"}>save changes${n ? ` (${n})` : ""}</button>
    ${n ? `<button class="act" data-s-discard="1">discard</button>` : ""}
    ${settings.error && !settings.error.key ? `<span class="bad">${esc(settings.error.message)}</span>` : ""}
  </div>`;
  if (data.not_set_up) html += `<p class="setup">${esc(data.not_set_up)}</p>`;
  let group = null;
  for (const f of data.fields) {
    if (f.group !== group) html += `<div class="topic"><span>${esc(group = f.group)}</span></div>`;
    html += sField(f);
  }
  const scroll = $("list").scrollTop;
  const focused = document.activeElement?.dataset?.sAdd;
  $("list").innerHTML = `<div class="settings">${html}</div>`;
  $("list").scrollTop = scroll;
  if (focused) $("list").querySelector(`[data-s-add="${focused}"]`)?.focus();

  const ai = sAi();
  const key = { set: "stored in the macOS Keychain", environment: `from ${ai.key_env}`,
                missing: "not set: refs identifies only PDFs that print a DOI, arXiv or NBER number" }[ai.key];
  $("detail").innerHTML = `<div class="label">Settings</div>
    <p>Saved in <code>${esc(data.file)}</code>. Comments you write there are kept; the previous
    version is kept as <code>config.toml.bak</code>.</p>
    <p class="where" style="margin-top:8px">Saving applies the changes at once and rescans the
    watched folders. Folders are inside the library folder; "choose…" opens the Finder dialog.</p>
    <div class="label">${esc(ai.company)} API key</div>
    <p class="${ai.key === "missing" ? "bad" : "where"}">${esc(key)}</p>
    <div class="adder"><input id="s-key" type="password" placeholder="${ai.key_prefix ? `${esc(ai.key_prefix)}…` : "paste the key"}" autocomplete="off" spellcheck="false">
      <button class="act" data-s-key-save="1">${ai.key === "missing" ? "save key" : "replace key"}</button></div>
    <p class="where" style="margin-top:6px"><a href="${esc(ai.key_page)}" target="_blank" rel="noreferrer">Get a key</a>.
    refs uses it to read new PDFs and to rank unsure searches. It is never shown again or written to a file.</p>
    ${aiNote(ai.provider)}
    ${openalexHtml(data.openalex)}`;
}

function openalexHtml(o) {
  if (!o) return "";
  const state = { set: "stored in the macOS Keychain", environment: "from OPENALEX_API_KEY",
                  missing: "not set: about 100 searches a day" }[o.key];
  const until = o.limited_until ? `<p class="bad">Today's allowance is used up until ${esc(clock(o.limited_until))}.</p>` : "";
  return `<div class="label">OpenAlex key (optional)</div>
    <p class="where">${esc(state)}</p>${until}
    <div class="adder"><input id="s-oakey" type="password" placeholder="OpenAlex key" autocomplete="off" spellcheck="false">
      <button class="act" data-s-oakey="save">${o.key === "missing" ? "save key" : "replace key"}</button>
      ${o.key === "set" ? `<button class="act" data-s-oakey="remove">remove</button>` : ""}</div>
    <p class="where" style="margin-top:6px">refs asks OpenAlex about papers Crossref does not settle. A
    <a href="${esc(o.page)}" target="_blank" rel="noreferrer">free key</a> allows ten times more searches a day,
    which helps when you bring in a few hundred papers at once.</p>`;
}

async function saveOpenalexKey(key) {
  say(key ? "checking the key with OpenAlex …" : "removing the key …", 0);
  const answer = await post("/api/settings/openalex-key", { key });
  if (!answer.openalex) { say(answer.error ?? "could not save the key", 8000); return; }
  settings.data.openalex = answer.openalex;
  say(key ? "OpenAlex key saved in the Keychain" : "OpenAlex key removed");
  drawSettings();
}

async function saveSettings(ctx) {
  for (const input of $("list").querySelectorAll("input[data-s-add]")) if (input.value.trim()) sAddTyped(input);
  if (!sDirty()) return;
  say("saving …", 0);
  const response = await fetch("/api/settings", { method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ changes: settings.draft }) });
  const answer = await response.json();
  if (!response.ok) {
    settings.error = { key: answer.key ?? null, message: answer.error ?? "could not save" };
    say(answer.error ?? "could not save", 8000);
    drawSettings();
    $("list").querySelector(".has-bad")?.scrollIntoView({ block: "center" });
    return;
  }
  const retagged = "fields" in settings.draft || "methods" in settings.draft;
  settings.data = answer;
  settings.draft = {};
  settings.error = null;
  drawSettings();
  say(retagged ? "saved. New papers get the new tags; papers already read keep theirs" : "saved. Rescanning with the new settings …",
    retagged ? 6000 : undefined);
  setTimeout(ctx.loadSidebar, 1500);
}

function sAddTyped(input) {
  const key = input.dataset.sAdd;
  const text = input.value.trim();
  if (!text) return;
  const field = settings.data.fields.find((f) => f.key === key);
  input.value = "";
  if (field.kind === "tags") {
    const have = new Set(sValue(field).map((v) => v.toLowerCase()));
    const names = text.split(",").map((v) => v.trim().replace(/\s+/g, " "))
      .filter((v) => v && !have.has(v.toLowerCase()) && have.add(v.toLowerCase()));
    sSet(key, [...sValue(field), ...names]);
    return;
  }
  sSet(key, [...sValue(field).filter((v) => v !== text), text]);
}

export function wireSettingsEvents(ctx) {
  $("list").addEventListener("click", async (event) => {
    const el = event.target.closest("button");
    if (!el || ctx.state.view !== "settings") return;
    const d = el.dataset;
    if (d.sSave) await saveSettings(ctx);
    else if (d.sDiscard) { settings.draft = {}; settings.error = null; drawSettings(); }
    else if (d.sRemove) {
      const field = settings.data.fields.find((f) => f.key === d.sRemove);
      sSet(d.sRemove, sValue(field).filter((_, i) => i !== Number(d.index)));
    }
    else if (d.sUse) sSet(d.sUse, d.value);
    else if (d.sChoose) {
      const field = settings.data.fields.find((f) => f.key === d.sChoose);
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
      drawSettings();
    }
  });

  $("list").addEventListener("change", (event) => {
    const el = event.target;
    if (ctx.state.view !== "settings") return;
    if (el.dataset.sKey) {
      const field = settings.data.fields.find((f) => f.key === el.dataset.sKey);
      if (field.key === "ai_provider") delete settings.draft.ai_model;
      sSet(field.key, field.kind === "number" ? Number(el.value) : el.value, field.key.startsWith("ai_"));
    } else if (el.dataset.sSubject) {
      const subject = settings.data.subjects.find((s) => s.name === el.value);
      if (!subject) return;
      sSet("fields", [...subject.fields], false);
      sSet("methods", [...subject.methods]);
    } else if (el.dataset.sAuthor !== undefined) {
      const field = settings.data.fields.find((f) => f.kind === "authors");
      const name = el.dataset.sAuthor;
      const now = sValue(field).filter((v) => v !== name);
      sSet(field.key, el.checked ? [...now, name] : now);
    }
  });

  $("list").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.dataset?.sAdd) { event.preventDefault(); sAddTyped(event.target); }
  });

  $("detail").addEventListener("click", async (event) => {
    const openalex = event.target.closest("[data-s-oakey]")?.dataset.sOakey;
    if (openalex === "remove") { await saveOpenalexKey(""); return; }
    if (openalex === "save") {
      if ($("s-oakey").value.trim()) await saveOpenalexKey($("s-oakey").value);
      return;
    }
    if (!event.target.closest("[data-s-key-save]")) return;
    const input = $("s-key"), ai = sAi();
    say(`checking the key with ${ai.company} …`, 0);
    const response = await fetch("/api/settings/key", { method: "POST",
      headers: { "Content-Type": "application/json", "X-Refs": "1" },
      body: JSON.stringify({ key: input.value, provider: ai.provider }) });
    const answer = await response.json();
    input.value = "";
    if (!response.ok) { say(answer.error, 8000); return; }
    ai.key = answer.key;
    say(`${ai.company} key saved in the Keychain`
      + ("ai_provider" in settings.draft ? "; save changes to start using it" : ""), 6000);
    drawSettings();
  });
}
