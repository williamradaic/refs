// Choosing the project a paper is added to: a field that filters, a list below
// it, and Enter.

import { esc, get, post } from "./api.js";
import { ask, NOT_ANSWERING } from "./ask.js";
import { renderDetail } from "./detail.js";
import { button, cancelButton, chooser, openForm } from "./forms.js";
import { goTo } from "./go.js";
import { search } from "./list.js";
import { say, sayBad } from "./messages.js";
import { projectIcon } from "./projects.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { undoable } from "./undo.js";
import { count, fileName } from "./words.js";

const selectedId = () => state.items[state.selected]?.id ?? null;

// --- projects ------------------------------------------------------------------

// /api/collections, kept in state.collectionList and dropped after any change.
export const projects = async () => (state.collectionList ??= (await get("/api/collections")).collections ?? []);

// The order to offer them in: by name, and last the ones hidden from the sidebar.
export function projectOrder(list) {
  const hidden = new Set(list.filter((c) => c.hidden).map((c) => c.name));
  const away = (c) => hidden.has(c.name.split("/")[0]);
  return [...list].sort((a, b) => away(a) - away(b) || a.name.localeCompare(b.name));
}

const NAME = /^[a-z0-9][a-z0-9._-]*(\/[a-z0-9][a-z0-9._-]*)*$/;
// "#Trade Costs" is the project trade-costs; null when it cannot be a name.
export function projectName(typed) {
  const name = typed.trim().replace(/^#/, "").toLowerCase().replace(/\s*\/\s*/g, "/").replace(/\s+/g, "-");
  return NAME.test(name) ? name : null;
}

// Rows for what is typed. A name nothing has yet comes last, so that Enter on
// a near match ("220" while 220a exists) never makes a new project by accident.
export function projectRows(list, typed, { except = [] } = {}) {
  const words = typed.replace(/^#/, "").toLowerCase().split(/\s+/).filter(Boolean);
  const rows = projectOrder(list).filter((c) => !except.includes(c.name) && words.every((w) => c.name.includes(w)))
    .slice(0, 60).map((c) => ({ value: c.name,
      html: `<span class="icon">${projectIcon(c.name)}</span><span class="name">${esc(c.name)}</span>
        <span class="dim n">${count(c.works ?? 0, "paper")}</span>` }));
  const fresh = projectName(typed);
  if (fresh && !except.includes(fresh) && !list.some((c) => c.name === fresh)) {
    rows.push({ value: fresh, kind: "new",
      html: `<span class="plus" aria-hidden="true">+</span><span class="name">${esc(fresh)}</span><span class="dim n">new project</span>` });
  }
  return rows;
}

export async function openAddTo(ids) {
  if (!ids.length) return null;
  let list = [], loading = true, choices = null;
  const pick = async (it) => {
    const name = choices.value();
    if (!name) { it.fail("Choose a project first."); return; }
    it.busy(true);
    const wrong = await collect(ids, name).catch(() => NOT_ANSWERING);
    it.busy(false);
    if (wrong) it.fail(wrong); else it.close(name);
  };
  const it = openForm({
    title: ids.length > 1 ? `Add ${ids.length} papers to a project` : "Add to a project",
    width: 440, className: "picker",
    body: `<input class="field" autofocus autocomplete="off" spellcheck="false" aria-label="Find a project"
        placeholder="Type a name; a new one makes a project">
      <div class="choices"></div><p class="hint">A paper can be in several. Its PDF stays where it is.</p>`,
    foot: cancelButton + button("Add", { main: true, key: "⏎" }),
    onSubmit: pick,
  });
  choices = chooser({
    input: it.find("input"), box: it.find(".choices"), rows: (typed) => projectRows(list, typed),
    empty: (typed) => (loading ? "Loading …" : typed ? "A name has letters, digits and dashes. A / makes a part, as in thesis/lit."
      : "No projects yet. Type a name to make the first."),
  });
  it.find(".choices").addEventListener("dblclick", () => pick(it));
  choices.draw();
  try { list = await projects(); } catch { it.fail(NOT_ANSWERING); }
  loading = false;
  choices.draw();
  return it.closed;
}

// Put papers into a project, or take them out, and update their rows
// where they are, so the list keeps its place. Returns what went wrong, if anything did.
export async function collect(ids, name, add = true, undoing = false) {
  if (!ids.length || !name) return null;
  const answer = await post("/api/collections/change", { work_ids: ids, name, add });
  if (answer.detail) { if (!add) sayBad(answer.detail); return answer.detail; }
  state.collectionList = null;
  for (const item of [...state.items, ...state.marked.values()]) {
    if (answer.works[item.work_id]) Object.assign(item, answer.works[item.work_id]);
  }
  const n = answer.changed.length, papers = count(n, "paper"), project = answer.name;
  const copied = answer.copied?.length ? ` ${count(answer.copied.length, "PDF")} copied to the shared folder.` : "";
  const missed = answer.not_copied?.length ? ` ${count(answer.not_copied.length, "PDF")} not copied: ${answer.not_copied[0].why}.` : "";
  const stays = !add && n < ids.length ? " A paper whose PDF is in its folder stays in it." : "";
  const undo = n && !undoing ? undoable(add ? `adding ${papers} to ${project}` : `taking ${papers} out of ${project}`,
    () => collect(answer.changed, project, !add, true)) : [];
  if (add) {
    say((n ? `Added ${papers} to ${project}.` : `Already in ${project}.`) + copied + missed, 9000, {
      tone: missed ? "warn" : "ok",
      actions: n && state.collection !== project ? [{ label: "Show", run: () => goTo({ collection: project }) }, ...undo] : undo });
  } else {
    say((n ? `Took ${papers} out of ${project}.` : `Not taken out of ${project}.`) + stays, 9000, { tone: n ? "ok" : "warn", actions: undo });
  }
  loadSidebar();
  // Taken out of the project the list shows, or put back in it: the list changes.
  if (state.collection && n && (!add || state.collection === project)) search(selectedId());
  else renderDetail();
  await offerSharedCopies(project, answer.shared_copies ?? []);
  return null;
}

// Taken out of a project shared with coauthors: its copies in the shared
// folder go only if you say so.
async function offerSharedCopies(project, paths) {
  if (!paths.length) return;
  const one = paths.length === 1;
  if (!await ask({
    title: one ? "Move the shared copy to the Trash?" : `Move the ${paths.length} shared copies to the Trash?`,
    body: `${project} is shared with coauthors. They would no longer see ${one ? "this PDF" : "these PDFs"}. Yours stays in your library.`,
    files: paths, ok: "Move to Trash", cancel: "Keep", danger: true })) return;
  let trashed = 0, wrong = "";
  for (const path of paths) {
    const done = await post("/api/trash", { path });
    if (done.detail) wrong = `${fileName(path)}: ${done.detail}`; else trashed += 1;
  }
  if (wrong) sayBad(wrong);
  else say(`Moved ${count(trashed, "shared copy", "shared copies")} to the Trash.`, 6000);
}
