// The rows of the window that tags papers, for what is typed there.

import { esc } from "./api.js";
import { count } from "./words.js";

// "Machine-Learning" and "machine learning" are one tag (works.same_tag).
export const sameTag = (tag) => tag.toLowerCase().replace(/-/g, " ").replace(/\s+/g, " ").trim();

// Rows for what is typed: the tags there are, yours first, then a new one, so that Enter on
// a near match never makes a second spelling. `except`: tags they all have.
export function tagRows(list, typed, { except = [] } = {}) {
  const wanted = sameTag(typed), have = new Set(except.map(sameTag));
  const rows = list.filter((t) => !have.has(sameTag(t.name)) && wanted.split(" ").every((w) => sameTag(t.name).includes(w)))
    .sort((a, b) => b.yours - a.yours || b.works - a.works || a.name.localeCompare(b.name))
    .slice(0, 60).map((t) => ({ value: t.name,
      html: `<span class="name">${esc(t.name)}</span><span class="dim n">${t.yours ? "yours, " : ""}${count(t.works, "paper")}</span>` }));
  if (wanted && !have.has(wanted) && !list.some((t) => sameTag(t.name) === wanted)) {
    const name = typed.trim().replace(/\s+/g, " ");
    rows.push({ value: name, kind: "new",
      html: `<span class="plus" aria-hidden="true">+</span><span class="name">${esc(name)}</span><span class="dim n">new tag</span>` });
  }
  return rows;
}
