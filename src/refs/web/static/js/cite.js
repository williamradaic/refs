// Citekeys and finished citations.

import { $, copyReference, post } from "./api.js";
import { pref } from "./prefs.js";
import { noticeText, state } from "./state.js";
import { count } from "./words.js";

export function preferredCitekey(item) {
  if (!item?.citekey) return { key: "", alias: false };
  const colBib = state.collection && state.collectionInfo?.[state.collection]?.bib_file;
  const bibKeys = item.bib_keys ?? state.currentWork?.bib_keys ?? {};
  if (colBib) {
    const clean = colBib.replace(/^~\//, "");
    const base = clean.split("/").pop();
    for (const [k, file] of Object.entries(bibKeys)) {
      const f = String(file).replace(/^~\//, "");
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
    if (info?.bib_live) return null;                // it is there, or will be in a moment
    if (info?.bib_file) return { name, bib_file: info.bib_file };
    const top = name.split("/")[0];
    if (top !== name && state.collectionInfo?.[top]?.bib_file) {
      return { name: top, bib_file: state.collectionInfo[top].bib_file };
    }
  }
  return null;
}

// What adding entries to a .bib file did (/api/collections/append-bib).
export function addedToBib({ added = [], present = [], bib_file }) {
  const there = present.length && `${count(present.length, "paper")} ${present.length === 1 ? "was" : "were"} there already`;
  if (added.length) return `Added ${count(added.length, "paper")} to ${bib_file}.${there ? ` ${there}.` : ""}`;
  return present.length === 1 ? `It is already in ${bib_file}.` : `All ${present.length} papers are already in ${bib_file}.`;
}

// What turning on "Keep it up to date" did (/api/collections/live-bib).
export function keptBib({ added, updated, clashes, problem }, bib_file) {
  if (problem) return `${bib_file} could not be updated: ${problem}.`;
  const did = [added.length && `${count(added.length, "paper")} added`, updated.length && `${updated.length} updated`]
    .filter(Boolean).join(", ");
  const left = clashes.length ? ` Left out ${clashes.join(", ")}: the file uses that key for another paper.` : "";
  return `${bib_file} is kept up to date${did ? `: ${did}` : ""}.${left}`;
}

// Citation styles, and the one `c` copies (a setting, prefs.js).
// The names are cite.STYLES' in cite.py; tests/test_cite.py compares the two.
export const CITE_STYLES = {
  apa: "APA", chicago: "Chicago author-date", "chicago-bibliography": "Chicago bibliography",
  "chicago-footnote": "Chicago footnote", aer: "AER", mla: "MLA", vancouver: "Vancouver", ieee: "IEEE",
};
export let citeStyle = pref("cite_style");
state.currentCitations = null;            // the shown paper's { work, apa, chicago, … }
export const citeTitle = () => `Copy the citation, ready to paste (c). Style: ${CITE_STYLES[citeStyle]}`;
document.addEventListener("refs-pref", ({ detail }) => {
  if (detail.key !== "cite_style") return;
  citeStyle = detail.value;
  $("detail").querySelector("[data-act=cite]")?.setAttribute("title", citeTitle());
});
// What a "Copied" message goes on to say when some of those papers were retracted.
export function retractedNote(ids) {
  const flagged = state.items.filter((i) => ids.includes(i.work_id) && ["retracted", "concern"].includes(i.notices?.[0]?.kind));
  if (!flagged.length) return "";
  return ids.length === 1 ? ` Careful: ${noticeText(flagged[0].notices[0])}.`
    : ` Careful: ${flagged.length} of them ${flagged.length === 1 ? "is" : "are"} retracted or doubted.`;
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
    const n = made.count ?? 1;
    return `Copied ${CITE_STYLES[style]} ${n === 1 ? "citation" : `citations for ${n} papers`}${
      which.name ? ` in ${which.name}` : ""}.${retractedNote(ids)}${unsure ? " No registry confirmed this record, so check it." : ""}`;
  });
}
