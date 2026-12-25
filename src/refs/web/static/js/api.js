// Shared DOM, HTTP, formatting and clipboard helpers for refs.

export const $ = (id) => document.getElementById(id);

export const esc = (text) => String(text ?? "").replace(/[&<>"]/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const SEASONS = { winter: 0, spring: 1, summer: 2, fall: 3 };
export const termRank = (term) => {
  const [year, season] = String(term ?? "").split("-");
  return term ? Number(year) * 4 + (SEASONS[season] ?? 0) : Infinity;
};

export const clock = (t) => new Date(t * 1000).toLocaleTimeString([], {
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

export const shortDay = (iso) => new Date(iso).toLocaleDateString([], {
  day: "numeric", month: "short",
});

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

let sayTimer = null;
export function say(text, ms = 4000) {
  const el = $("message");
  if (!el) return;
  el.textContent = text;
  clearTimeout(sayTimer);
  if (ms) sayTimer = setTimeout(() => (el.textContent = ""), ms);
}

export async function copyText(text, message) {
  try {
    if (typeof text !== "string" && window.ClipboardItem) {
      const blob = Promise.resolve(text).then((t) => new Blob([t], { type: "text/plain" }));
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
    } else {
      await navigator.clipboard.writeText(await text);
    }
    say(typeof message === "function" ? message(await text) : message ?? "copied");
  } catch {
    say("could not copy: the browser refused the clipboard", 8000);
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
    say("could not copy the citation", 8000);
  }
}

export function copyBibtex(ids, note = "") {
  const text = Promise.all(ids.map((id) => get(`/api/work/${id}`).then((d) => d.bibtex ?? "", () => "")))
    .then((entries) => entries.filter(Boolean).join("\n"));
  copyText(text, `${note}copied BibTeX for ${ids.length === 1 ? "1 paper" : `${ids.length} papers`}`);
}

// An RIS file of some papers ({ work_ids }) or a collection ({ name }), saved
// by the browser: EndNote, Mendeley and Zotero import it.
export async function saveRis(which) {
  const made = await post("/api/ris", which);
  if (!made.count) { say(made.detail ?? "nothing to export", 8000); return; }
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
  say(`saved ${filename} (${count} ${count === 1 ? "paper" : "papers"})`, 6000);
}

// What to know about an AI service before sending it your papers.
export const aiNote = (provider) => ({
  google: `<p class="where">On Google's free tier, Google may use what it is sent to improve its products. With billing on, it does not.</p>`,
  openrouter: `<p class="where">refs asks OpenRouter to use only hosts that do not keep what they are sent.</p>`,
}[provider] ?? "");
