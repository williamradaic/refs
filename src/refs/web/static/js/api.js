// Shared DOM, HTTP, formatting and clipboard helpers for refs.

import { APP } from "./brand.js";
import { say, sayBad } from "./messages.js";

export { say, sayBad };    // most files get it from here, with the rest

export const $ = (id) => document.getElementById(id);

export const esc = (text) => String(text ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export const clock = (t) => new Date(t * 1000).toLocaleTimeString([], {
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

export const shortDay = (iso) => new Date(iso).toLocaleDateString([], {
  day: "numeric", month: "short",
});

// The address of a PDF, opened at a page (from 1) if there is one.
export const fileHref = (path, page = null) => `/file?path=${encodeURIComponent(path)}${page ? `#page=${page}` : ""}`;

export function proxyUrl(proxy, url) {
  if (!proxy || !url) return url || "";
  return proxy + (/qurl=$/i.test(proxy) ? encodeURIComponent(url) : url);
}

export async function get(url, signal = undefined) {
  return (await fetch(url, signal ? { signal } : undefined)).json();
}

export async function post(url, body) {
  // The X-Refs header is what the server checks before changing anything.
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify(body ?? {}),
  });
  return response.json();
}

export async function copyText(text, message) {
  try {
    if (typeof text !== "string" && window.ClipboardItem) {
      const blob = Promise.resolve(text).then((t) => new Blob([t], { type: "text/plain" }));
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
    } else {
      await navigator.clipboard.writeText(await text);
    }
    say(typeof message === "function" ? message(await text) : message ?? "Copied.");
  } catch {
    sayBad("Could not copy: the browser refused the clipboard.");
  }
}

// Finished references: with italics and links where the target takes them
// (Word, Google Docs, an email), as plain text elsewhere. `made` is
// { text, html } or a promise of it.
export async function copyReference(made, message) {
  try {
    if (window.ClipboardItem) {
      const as = (key, type) => Promise.resolve(made).then((m) => {
        if (!m[key]) throw new Error(m.detail ?? "nothing to copy");
        return new Blob([m[key]], { type });
      });
      await navigator.clipboard.write([new ClipboardItem({
        "text/plain": as("text", "text/plain"), "text/html": as("html", "text/html") })]);
    } else {
      await navigator.clipboard.writeText((await made).text);
    }
    say(message(await made), 6000);
  } catch {
    sayBad("Could not copy the citation.");
  }
}

export function copyBibtex(ids, note = "") {
  const text = Promise.all(ids.map((id) => get(`/api/work/${id}`).then((d) => d.bibtex ?? "", () => "")))
    .then((entries) => entries.filter(Boolean).join("\n"));
  copyText(text, `Copied BibTeX for ${ids.length === 1 ? "1 paper" : `${ids.length} papers`}.${note}`);
}

// An RIS file of some papers ({ work_ids }) or a collection ({ name }), saved
// by the browser: EndNote, Mendeley and Zotero import it.
export async function saveRis(which) {
  const made = await post("/api/ris", which);
  if (!made.count) { sayBad(made.detail ?? "Nothing to export."); return; }
  saveText(made.ris, made.filename, "application/x-research-info-systems", made.count);
}

// Have the browser save `text`, the references of `count` papers, as a file.
export function saveText(text, filename, type, count) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  say(`Saved ${filename}, with ${count === 1 ? "1 paper" : `${count} papers`}.`, 6000);
}

// The models on this Mac, as the server at `address` ("": wherever one is found) lists them (local.py).
export const localModels = (address = "") => post("/api/settings/local", { address })
  .catch(() => ({ error: `${APP} is not answering.` }));

// What the line about them says, and whether there is one to choose.
export function localState(found) {
  if (!found) return { text: "Looking for models on this Mac…" };
  const said = found.error || found.problem;
  if (said) return { text: `${said[0].toUpperCase()}${said.slice(1)}.`, missing: true };
  const n = found.models.length, name = `${found.server[0].toUpperCase()}${found.server.slice(1)}`;
  return n ? { text: `${name} has ${n === 1 ? "one model" : `${n} models`}`, ready: true }
    : { text: `${name} is running, but has no ${found.cloud ? "model that runs on this Mac" : "model"} yet.`, missing: true };
}

// The way to get one, while there is none.
export const localHelp = `Get <a class="link" href="https://lmstudio.ai/download" target="_blank" rel="noreferrer">LM Studio</a>, download a model in it
  (Qwen3.5 4B is a start), and turn on its server: Developer, then Start server. Its settings can start the server at login. Then look again.
  <a class="link" href="https://ollama.com/download" target="_blank" rel="noreferrer">Ollama</a> works too, and needs nothing turned on.`;
export const modelOptions = (models, chosen) => models.map((m) =>
  `<option value="${esc(m.name)}"${m.name === chosen ? " selected" : ""}>${esc(m.name)}${m.vision === false ? " (no scanned PDFs)" : ""}</option>`).join("");

// What to know about an AI service before sending it your papers.
export const aiNote = (provider) => ({
  google: `<p class="where">On Google's free tier, Google may use what it is sent to improve its products. With billing on, it does not.</p>`,
  local: `<p class="where">What ${APP} asks it stays on this Mac, and is free. It is slower than a service, and small models make more mistakes.</p>`,
  openrouter: `<p class="where">${APP} asks OpenRouter to use only hosts that do not keep what they are sent.</p>`,
}[provider] ?? "");
