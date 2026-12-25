// Citekeys and finished citations.

import { $, copyReference, post } from "./api.js";
import { pref, setPref } from "./prefs.js";
import { noticeText, state } from "./state.js";

export function preferredCitekey(item) {
  if (!item?.citekey) return { key: "", alias: false };
  const colBib = state.collection && state.collectionInfo?.[state.collection]?.bib_file;
  const bibKeys = item.bib_keys ?? state.currentWork?.bib_keys ?? {};
  if (colBib) {
    const clean = colBib.replace(/^(~|Dropbox)\//, "");
    const base = clean.split("/").pop();
    for (const [k, file] of Object.entries(bibKeys)) {
      const f = String(file).replace(/^(~|Dropbox)\//, "");
      if (f === clean || f.endsWith("/" + clean) || (base && f.endsWith("/" + base))) {
        return { key: k, alias: true, file: f };
      }
    }
  }
  return { key: item.citekey, alias: false };
}

export function appendBibTarget(item) {
  const candidates = [state.collection, ...(item.collections ?? [])].filter(Boolean);
  for (const name of candidates) {
    const info = state.collectionInfo?.[name];
    if (info?.bib_file) return { name, bib_file: info.bib_file };
    const top = name.split("/")[0];
    if (top !== name && state.collectionInfo?.[top]?.bib_file) {
      return { name: top, bib_file: state.collectionInfo[top].bib_file };
    }
  }
  return null;
}

// Citation styles, and the one `c` copies (a setting, prefs.js).
export const CITE_STYLES = { apa: "APA", chicago: "Chicago", aer: "AER" };
export let citeStyle = pref("cite_style");
state.currentCitations = null;            // the shown paper's { work, apa, chicago, aer }
export const setCiteStyle = (style) => setPref("cite_style", style);
document.addEventListener("refs-pref", ({ detail }) => { if (detail.key === "cite_style") drawCiteStyle(detail.value); });
function drawCiteStyle(style) {
  citeStyle = style;
  for (const el of $("detail").querySelectorAll("[data-cite-style]")) {
    const on = el.dataset.citeStyle === style;
    el.classList.toggle("on", on);
    el.setAttribute("aria-pressed", String(on));
  }
  for (const el of $("detail").querySelectorAll("[data-cite-name]")) el.textContent = CITE_STYLES[style];
  const box = $("citation");
  if (box && state.currentCitations) box.innerHTML = state.currentCitations[style].html;
}
// What a "copied" message starts with (its end can be cut off) when some of those papers were retracted.
export function retractedNote(ids) {
  const flagged = state.items.filter((i) => ids.includes(i.work_id) && ["retracted", "concern"].includes(i.notices?.[0]?.kind));
  if (!flagged.length) return "";
  return ids.length === 1 ? `careful, ${noticeText(flagged[0].notices[0])} · `
    : `careful, ${flagged.length} retracted or doubted · `;
}
// Copy finished references: { work_ids } or { name } (a collection).
export function copyCitations(which, style = citeStyle) {
  const ids = which.work_ids ?? [];
  const ready = ids.length === 1 && state.currentCitations?.work === ids[0] ? state.currentCitations[style] : null;
  const item = ids.length === 1 ? state.items.find((i) => i.work_id === ids[0]) : null;
  // (A paper without a PDF is listed as "no-file"; its record says who checked it.)
  const status = state.currentWork && state.currentWork.id === ids[0] ? state.currentWork.meta.status : item?.status;
  const unsure = ids.length === 1 && ["needs-review", "extracted", "imported"].includes(status);
  return copyReference(ready ?? post("/api/citations", { style, ...which }), (made) => {
    const count = made.count ?? 1;
    return `${retractedNote(ids)}copied ${CITE_STYLES[style]} ${count === 1 ? "citation" : `citations for ${count} papers`}${
      which.name ? ` in #${which.name}` : ""}${unsure ? " · no registry confirmed this record, so check it" : ""}`;
  });
}
