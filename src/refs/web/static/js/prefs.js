// How the page looks and copies: the palette, light or dark, the helper, the
// citation style. They are settings (config.toml), and the server writes them
// on the <html> tag of every page it serves, so nothing is drawn twice:
//
//   <html data-theme="paper-orange" data-mode="auto" data-helper="on" data-cite-style="apa">
//
// The styles read those attributes. A change here is shown at once, saved, and
// announced on `document` as "refs-pref" with detail { key, value }.

import { post, sayBad } from "./api.js";
import { APP } from "./brand.js";

const root = document.documentElement;
const ATTRIBUTE = { theme: "theme", mode: "mode", helper: "helper", cite_style: "citeStyle" };
const DEFAULT = { theme: "paper-orange", mode: "auto", helper: true, cite_style: "apa" };

export function pref(key) {
  const value = root.dataset[ATTRIBUTE[key]];
  if (value === undefined) return DEFAULT[key];
  return key === "helper" ? value !== "off" : value;
}

function show(key, value) {
  if (pref(key) === value) return;
  root.dataset[ATTRIBUTE[key]] = key === "helper" ? (value ? "on" : "off") : value;
  document.dispatchEvent(new CustomEvent("refs-pref", { detail: { key, value } }));
}

// One save at a time and in order, so quick clicks end on the last one.
let saving = Promise.resolve();
function save(changes, more = {}) {
  saving = saving.then(async () => {
    const answer = await post("/api/preferences", { changes, ...more });
    if (answer.error) sayBad(`Not saved: ${answer.error}`);
    return answer;
  }).catch(() => { sayBad(`Not saved: ${APP} is not answering.`); return { error: "offline" }; });
  return saving;
}

export function setPref(key, value) {
  if (pref(key) === value) return saving;
  show(key, value);
  return save({ [key]: value });
}

// Is the page dark now, by choice or because the Mac is?
const night = matchMedia("(prefers-color-scheme: dark)");
export const isDark = () => (pref("mode") === "auto" ? night.matches : pref("mode") === "dark");

// The `t` key: the other of light and dark. When that is what the Mac shows
// anyway, the page goes back to following it.
export function toggleMode() {
  const dark = !isDark();
  return setPref("mode", dark === night.matches ? "auto" : dark ? "dark" : "light");
}

// Before these were settings, this browser remembered light or dark and the
// citation style. Take them over once; a choice already saved wins.
export async function takeOverOldChoices() {
  const OLD = { "refs-theme": ["mode", ["light", "dark"]], "refs-cite-style": ["cite_style", ["apa", "chicago", "aer"]] };
  try {
    const changes = {};
    for (const [name, [key, allowed]] of Object.entries(OLD)) {
      const value = localStorage.getItem(name);
      if (allowed.includes(value)) changes[key] = value;
    }
    if (Object.keys(changes).length) {
      const saved = await save(changes, { only_unset: true });
      if (saved.error) return;                     // tried again at the next visit
      for (const key of Object.keys(changes)) show(key, saved[key]);
    }
    for (const name of Object.keys(OLD)) localStorage.removeItem(name);
  } catch {}                                       // no storage: nothing was remembered
}
