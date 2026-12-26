// Tags of yours, on one paper or on all that are selected.

import { get, post } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { renderDetail } from "./detail.js";
import { button, cancelButton, chooser, openForm } from "./forms.js";
import { search } from "./list.js";
import { say, sayBad } from "./messages.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { sameTag, tagRows } from "./tag_rows.js";
import { undoableChange } from "./undo.js";
import { count } from "./words.js";

const rowsOf = (ids) => [...state.items, ...state.marked.values()].filter((i) => ids.includes(i.work_id));

export async function openTag(ids) {
  if (!ids.length) return;
  const papers = rowsOf(ids), except = (papers[0]?.tags ?? []).filter((t) => papers.every((i) => i.tags?.includes(t)));
  let list = [], loading = true, choices = null;
  const pick = async (it) => {
    const tag = choices.value();
    if (!tag) { it.fail("Type a tag first."); return; }
    it.busy(true);
    const wrong = await tagPapers(ids, tag).catch(() => NOT_ANSWERING);
    it.busy(false);
    if (wrong) it.fail(wrong); else it.close(tag);
  };
  const it = openForm({
    title: ids.length > 1 ? `Tag ${ids.length} papers` : "Add a tag", width: 440, className: "picker",
    body: `<input class="field" autofocus autocomplete="off" spellcheck="false" aria-label="Find a tag"
        placeholder="Type a tag; a new one is made">
      <div class="choices"></div>`,
    foot: cancelButton + button("Add", { main: true, key: "⏎" }),
    onSubmit: pick,
  });
  choices = chooser({
    input: it.find("input"), box: it.find(".choices"), rows: (typed) => tagRows(list, typed, { except }),
    empty: (typed) => (loading ? "Loading …" : sameTag(typed) ? "They have it already." : "No tags yet. Type one to make the first."),
  });
  it.find(".choices").addEventListener("dblclick", () => pick(it));
  choices.draw();
  try { list = (await get("/api/tags")).tags; } catch { it.fail(NOT_ANSWERING); }
  loading = false;
  choices.draw();
}

// Tag papers, or take a tag of yours off them, and update their rows where they are.
// Returns what went wrong, if anything did.
export async function tagPapers(ids, tag, add = true) {
  const answer = await post("/api/tags/change", { work_ids: ids, tag, add });
  if (answer.detail) return answer.detail;
  for (const item of rowsOf(answer.changed)) Object.assign(item, answer.works[item.work_id]);
  const n = answer.changed.length, name = answer.tag, left = ids.length - n;
  const which = n === 1 ? rowsOf(answer.changed)[0]?.citekey ?? "1 paper" : count(n, "paper");
  const actions = undoableChange(add ? `tagging ${which} “${name}”` : `taking the tag “${name}” off ${which}`, answer.undo);
  if (!n) say(add ? `Already tagged “${name}”.` : `The tag “${name}” is not one of yours there.`, 5000, { tone: "dim" });
  else if (add) say(`Tagged ${which} “${name}”.${left ? ` ${count(left, "paper")} had it already.` : ""}`, 9000, { actions });
  else say(`Took the tag “${name}” off ${which}.`, 9000, { actions });
  loadSidebar();
  // A list of the papers with a tag changes with it.
  if (n && (state.tag || /(^|\s)[-−]?tag:/.test(state.query))) search(state.items[state.selected]?.id ?? null);
  else renderDetail();
  return null;
}

// The tags of yours that any of these papers has, by name.
export const yourTags = (items) => [...new Set(items.flatMap((i) => i.user_tags ?? []))].sort((a, b) => a.localeCompare(b));

export async function untag(ids, tag) {
  const wrong = await tagPapers(ids, tag, false);
  if (wrong) sayBad(wrong);
}
