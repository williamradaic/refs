// Choosing where something goes: the folder a PDF moves or is copied to, and the
// project or course a paper is added to. Both are the same window: a field that
// filters, a list below it, and Enter.

import { esc, get, post, termRank } from "./api.js";
import { ask, NOT_ANSWERING } from "./ask.js";
import { APP } from "./brand.js";
import { renderDetail } from "./detail.js";
import { button, cancelButton, chooser, openForm } from "./forms.js";
import { goTo } from "./go.js";
import { search } from "./list.js";
import { say, sayBad } from "./messages.js";
import { projectIcon } from "./projects.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { undoBatch } from "./triage.js";
import { count, fileName } from "./words.js";

const selectedId = () => state.items[state.selected]?.id ?? null;

// --- folders -----------------------------------------------------------------------------

const FOLDER = `<svg class="folder" aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none"
  stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"><path d="M1.8 12.7V3.3h4.1l1.6 1.8h6.7v7.6z"/></svg>`;

// Folders matching what is typed: every word anywhere in the path. A path with
// a slash that is no folder yet can be made (the server checks where).
export function folderRows(folders, pdfs, typed) {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  const path = typed.trim().replace(/^\/+|\/+$/g, "");
  const fresh = typed.includes("/") && path && !/\s/.test(path) && !folders.includes(path)
    && !path.split("/").some((part) => !part || part.startsWith("."));
  // A first folder that every choice shares ("phd/") says nothing: leave it out.
  const first = folders[0]?.split("/")[0];
  const cut = first && folders.every((f) => f.startsWith(`${first}/`)) ? first.length + 1 : 0;
  const rows = folders.filter((f) => words.every((w) => f.toLowerCase().includes(w))).slice(0, 60)
    .map((f) => ({ value: { folder: f, create: false },
      html: `${FOLDER}<span class="mono name">${esc(f.slice(cut))}</span><span class="dim n">${count(pdfs[f] ?? 0, "PDF")}</span>` }));
  const make = { value: { folder: path, create: true }, kind: "new",
    html: `<span class="plus" aria-hidden="true">+</span><span class="mono name">${esc(path)}</span><span class="dim n">new folder</span>` };
  return fresh ? [make, ...rows] : rows;
}

// `hint` is html. `onPick({ folder, create })` does the work, and returns what went wrong, if anything did.
export async function openFolderPicker({ title, ok, hint, onPick }) {
  let folders = [], pdfs = {}, loading = true;
  let list = null;
  const pick = async (it) => {
    const chosen = list.value();
    if (!chosen) { it.fail("Choose a folder first."); return; }
    it.busy(true);
    const wrong = await Promise.resolve(onPick(chosen)).catch(() => NOT_ANSWERING);
    it.busy(false);
    if (wrong) it.fail(wrong); else it.close(chosen);
  };
  const it = openForm({
    title, width: 480, className: "picker",
    body: `<input class="field mono" autofocus autocomplete="off" spellcheck="false" aria-label="Find a folder" placeholder="Type to find a folder">
      <div class="choices"></div><p class="hint">${hint}</p>`,
    lead: `<span class="keyhint"><kbd>tab</kbd> new folder inside</span>`,
    foot: cancelButton + button(ok, { main: true, key: "⏎" }),
    onSubmit: pick,
  });
  const input = it.find("input");
  list = chooser({
    input, box: it.find(".choices"),
    rows: (typed) => folderRows(folders, pdfs, typed),
    empty: (typed) => (loading ? "Loading your folders …"
      : typed.includes("/") ? `${APP} cannot make that folder: a name cannot have spaces or start with a dot.`
      : `${typed.trim() ? "No folder has these words." : "There are no folders to choose from yet besides the one new papers go into."} For a new one, type its path with a /.`),
  });
  // Double-click: this one. Tab: a new folder inside the one that is selected.
  it.find(".choices").addEventListener("dblclick", () => pick(it));
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Tab" || event.shiftKey || !list.value() || list.value().create) return;
    event.preventDefault();
    input.value = `${list.value().folder}/`;
    list.top();
  });
  list.draw();
  try { ({ folders, pdfs = {} } = await get("/api/folders")); }
  catch { it.fail(NOT_ANSWERING); }
  loading = false;
  list.draw();
  return it.closed;
}

// Move PDFs to a folder, or copy them there: menu, key and selection alike.
export function openMoveTo(paths, mode = "move") {
  if (!paths.length) { say("There is no PDF to move: this paper has none yet.", 6000, { tone: "warn" }); return null; }
  const copy = mode === "copy", what = paths.length > 1 ? count(paths.length, "PDF") + " " : "";
  return openFolderPicker({
    title: `${copy ? "Copy" : "Move"} ${what}to folder`,
    ok: copy ? "Copy" : "Move",
    hint: copy ? "The PDF stays where it is too, and <kbd>u</kbd> moves the copy to the Trash."
      : paths.length > 1 ? "The PDFs move on your Mac, and <kbd>u</kbd> puts them back." : "The PDF moves on your Mac, and <kbd>u</kbd> puts it back.",
    onPick: ({ folder, create }) => fileTo(paths, folder, mode, create),
  });
}

// Returns what went wrong when nothing was moved, for the window to say.
export async function fileTo(paths, folder, mode = "move", create = false) {
  const copy = mode === "copy";
  const result = await post("/api/file-many", { paths, folder, mode, create });
  if (result.detail) return result.detail;
  const { done, refused } = result;
  if (!done.length) return `Nothing was ${copy ? "copied" : "moved"}: ${refused[0]?.why ?? `${APP} does not say why`}.`;
  // Papers in the selection that moved now live at their new path (a later copy needs it).
  if (!copy) {
    const moved = new Map(done.map((d) => [d.from, d.to]));
    for (const item of state.marked.values()) {
      for (const loc of item.locations) if (moved.has(loc.path)) loc.path = moved.get(loc.path);
    }
  }
  state.lastFiled = done.length;
  const what = done.length === 1 ? fileName(done[0].to) : count(done.length, "PDF");
  const left = refused.length ? ` ${refused.length} stayed where they were: ${refused[0].why}.` : "";
  say(`${copy ? "Copied" : "Moved"} ${what} to ${result.folder}.${left}`, 12000, {
    tone: refused.length ? "warn" : "ok",
    actions: [{ label: "Undo", key: "u", run: () => undoBatch(state.lastFiled) }],
  });
  loadSidebar();
  search(selectedId());
  return null;
}

// --- projects and courses ------------------------------------------------------------------

// /api/collections, kept in state.collectionList and dropped after any change.
export const projects = async () => (state.collectionList ??= (await get("/api/collections")).collections ?? []);

// The order to offer them in: this term's courses, projects, older courses,
// and last the ones hidden from the library.
export function projectOrder(list) {
  const terms = list.filter((c) => c.kind === "course" && c.term).map((c) => c.term);
  const now = terms.sort((a, b) => termRank(b) - termRank(a))[0];
  const hidden = new Set(list.filter((c) => c.hidden).map((c) => c.name));
  const rank = (c) => (hidden.has(c.name.split("/")[0]) ? 3
    : c.kind === "course" && c.term === now ? 0 : c.kind === "course" ? 2 : 1);
  return [...list].sort((a, b) => rank(a) - rank(b)
    || (rank(a) === 2 ? termRank(b.term) - termRank(a.term) : 0) || a.name.localeCompare(b.name));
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
    if (!name) { it.fail("Choose a project or a course first."); return; }
    it.busy(true);
    const wrong = await collect(ids, name).catch(() => NOT_ANSWERING);
    it.busy(false);
    if (wrong) it.fail(wrong); else it.close(name);
  };
  const it = openForm({
    title: ids.length > 1 ? `Add ${ids.length} papers to a project or course` : "Add to a project or course",
    width: 440, className: "picker",
    body: `<input class="field" autofocus autocomplete="off" spellcheck="false" aria-label="Find a project or course"
        placeholder="Type a name; a new one makes a project">
      <div class="choices"></div><p class="hint">A paper can be in several. Its PDF stays where it is.</p>`,
    foot: cancelButton + button("Add", { main: true, key: "⏎" }),
    onSubmit: pick,
  });
  choices = chooser({
    input: it.find("input"), box: it.find(".choices"), rows: (typed) => projectRows(list, typed),
    empty: (typed) => (loading ? "Loading …" : typed ? "A name has letters, digits and dashes. A / makes a part, as in 219a/lit."
      : "No projects yet. Type a name to make the first."),
  });
  it.find(".choices").addEventListener("dblclick", () => pick(it));
  choices.draw();
  try { list = await projects(); } catch { it.fail(NOT_ANSWERING); }
  loading = false;
  choices.draw();
  return it.closed;
}

// Put papers into a project or course, or take them out, and update their rows
// where they are, so the list keeps its place. Returns what went wrong, if anything did.
export async function collect(ids, name, add = true) {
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
  const undo = n ? [{ label: "Undo", run: () => collect(answer.changed, project, !add) }] : [];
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
