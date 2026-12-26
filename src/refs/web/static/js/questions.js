// The questions asked before something is removed, renamed or read again, and what is
// done about the answer. Menus, keys and buttons all come through here.

import { get, post } from "./api.js";
import { ask, askText } from "./ask.js";
import { APP } from "./brand.js";
import { search } from "./list.js";
import { say, sayBad } from "./messages.js";
import { foldsFollow, loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { undoable } from "./undo.js";
import { count, fileName } from "./words.js";

const redraw = (keep = state.items[state.selected]?.id ?? null) => { loadSidebar(); search(keep); };
const hasParts = (name) => Object.keys(state.collectionInfo ?? {}).some((other) => other.startsWith(`${name}/`));

// "Kleinberg et al. (2018)"
export function byline(item) {
  const names = (item.surnames ?? item.authors ?? []).map((a) => (typeof a === "string" ? a : a.family)).filter(Boolean);
  const who = names.length > 2 ? `${names[0]} et al.` : names.join(" and ");
  return [who, item.year && `(${item.year})`].filter(Boolean).join(" ");
}

// --- papers -------------------------------------------------------------------------------

// Takes papers out of the library, by id. Their PDFs go to the Trash, never further.
export async function removePapers(ids) {
  const rows = [...state.items, ...state.marked.values()];
  const papers = await Promise.all(ids.map(async (id) => {
    const { appendices = [] } = await get(`/api/work/${id}`);
    return { ...rows.find((row) => row.work_id === id), work_id: id, extras: appendices.length };
  }));
  if (!papers.length) return false;
  const one = papers.length === 1 && papers[0];
  const files = papers.reduce((n, i) => n + (i.locations?.length ?? 0) + (i.extras ?? 0), 0);
  const back = one ? "If you drag the PDF back, its notes, projects and reading history come back too."
    : "If you drag them back, their notes, projects and reading history come back too.";
  if (!await ask({
    title: one ? `Remove this paper from ${APP}?` : `Remove ${papers.length} papers from ${APP}?`,
    subject: one ? { title: one.title || one.citekey, sub: byline(one) } : null,
    body: !files ? `${one ? "It has" : "They have"} no PDF, so nothing goes to the Trash. Adding ${one ? "it" : "them"} again starts over.`
      : `${one && files === 1 ? "Its PDF moves" : one ? `Its ${files} PDFs move` : `Their ${count(files, "PDF")} ${files === 1 ? "moves" : "move"}`} to the Trash. ${back}`,
    ok: "Remove", danger: true })) return false;
  let removed = 0, stayed = null, wrong = "";
  for (const item of papers) {
    const answer = await post(`/api/work/${item.work_id}/remove`, { trash_files: files > 0 });
    if (answer.detail) wrong = answer.detail;
    else if (answer.skipped.length) stayed = answer.skipped[0];
    else { removed += 1; state.marked.delete(item.id); }
  }
  if (wrong) sayBad(wrong);
  else if (stayed) say(`${fileName(stayed.path)} was left in place: ${stayed.why}. Its paper stays in the list.`, 12000, { tone: "warn" });
  else say(one ? `Removed ${byline(one) || one.citekey}.` : `Removed ${count(removed, "paper")}.`, 8000);
  redraw(null);
  return true;
}

export async function trashCopy(path) {
  const item = state.items[state.selected];
  const others = (item?.locations ?? []).map((l) => l.path).filter((p) => p !== path);
  if (!await ask({
    title: "Move this copy to the Trash?", files: [path],
    body: others.length ? `${APP} keeps the copy in ${others[0].slice(0, others[0].lastIndexOf("/"))}.` : "",
    ok: "Move to Trash", danger: true })) return;
  const answer = await post("/api/trash", { path });
  if (answer.detail) { sayBad(answer.detail); return; }
  say(`Moved ${fileName(path)} to the Trash.`, 6000);
  redraw();
}

// `keep` stays; the paper with the id `dropId` becomes part of it.
export async function mergePapers(keep, dropId) {
  if (!await ask({
    title: "Merge these two papers?", subject: { title: keep.meta?.title ?? keep.title ?? keep.citekey, sub: `stays, as ${keep.citekey}` },
    body: "The files, projects, tags and reading history of the other one move here, and its citation key still finds this paper. This cannot be undone.",
    ok: "Merge" })) return;
  const answer = await post(`/api/work/${keep.id}/merge`, { other_id: dropId });
  if (answer.detail) { sayBad(answer.detail); return; }
  say(`Merged ${answer.dropped_citekey} into ${keep.citekey}.`, 9000);
  redraw(keep.id);
}

// Highlights and comments made in another copy, drawn into the one refs keeps.
export const askBringMarks = (path) => ask({
  title: "Bring in the marks from this copy?", files: [path],
  body: `Its highlights and comments are added to the copy in your library. ${APP} keeps that copy as it was, too. A mark deleted in one copy is not deleted in the other.`,
  ok: "Bring them in" });

// Reading PDFs again. Resolves to null (no), or { clear }: whether your own edits go.
export async function askReread({ total, edited = false, skipped = 0, dollars = 0, reader = "the AI", free = false }) {
  if (total === 1) {
    if (!edited) return { clear: false };
    return await ask({ title: "Read this PDF again?", ok: "Read it again",
      body: "You edited this paper's details yourself. They are replaced by what the PDF and the registries say." }) ? { clear: true } : null;
  }
  const cost = free ? "for free" : dollars < 0.01 ? "for under $0.01" : `for about $${dollars.toFixed(2)}`;
  return await ask({ title: `Read ${total.toLocaleString("en-US")} PDFs again?`, ok: "Read them",
    body: [`${reader} reads them again, ${cost}. Keys, projects, notes and your own edits stay.`,
      skipped ? `${count(skipped, "selected paper has", "selected papers have")} no PDF and ${skipped === 1 ? "is" : "are"} left out.` : ""] })
    ? { clear: false } : null;
}

export async function trashFromDownloads(names) {
  const one = names.length === 1;
  return ask({ title: one ? "Move this PDF from Downloads to the Trash?" : `Move ${names.length} PDFs from Downloads to the Trash?`,
    files: names.slice(0, 6).concat(names.length > 6 ? [`and ${names.length - 6} more`] : []),
    body: `${APP} has the same ${one ? "file" : "files"}, so nothing is lost.`, ok: "Move to Trash", danger: true });
}

// --- projects ------------------------------------------------------------------

// The list may be showing the project that changed, or a part of it.
function follow(old, name) {
  if (name) foldsFollow(old, name);
  const shown = state.collection;
  if (!shown || (shown !== old && !shown.startsWith(`${old}/`))) return;
  state.collection = name && name + shown.slice(old.length);
  if (!name) state.view = "all";
}

async function projectsChanged() {
  state.collectionList = null;
  await loadSidebar();
  markSidebar();
  search();
}

export function renameProject(c) {
  return askText({
    title: `Rename ${c.name}`, label: "New name", value: c.name, ok: "Rename",
    hint: `${hasParts(c.name) ? "Its parts follow. " : ""}Its folder keeps its name.${
      c.from_folders ? " Papers that are in it because of their folder keep the old name." : ""}`,
    save: async (name) => {
      const answer = await post("/api/collections/rename", { old: c.name, new: name });
      if (answer.detail) return answer.detail;
      follow(answer.old, answer.name);
      say(`Renamed ${answer.old} to ${answer.name}.`, 6000);
      await projectsChanged();
      return null;
    },
  });
}

// Into the project `into`, or with null out of the one it is in: dragging in the
// sidebar. `then(name)` runs once it is there, with its new name.
export async function moveProject(name, into, then = null) {
  const c = state.collectionInfo[name], leaf = name.split("/").pop();
  if (c.implicit) {
    sayBad(`${name} has the name of its folder, so it cannot move. Move the folder instead.`);
    return;
  }
  const answer = await post("/api/collections/rename", { old: name, new: into ? `${into}/${leaf}` : leaf });
  if (answer.detail) { sayBad(answer.detail); return; }
  if (into) delete state.side.closed[into];              // so that you see it there
  follow(answer.old, answer.name);
  await projectsChanged();
  then?.(answer.name);
  const stay = c.from_folders ? ` Papers in it because of their folder stay in ${name}.` : "";
  say(into ? `Put ${leaf} in ${into}.${stay}` : `Took ${leaf} out of ${name.slice(0, -leaf.length - 1)}.${stay}`, 9000, {
    actions: undoable(`moving ${leaf}`, async () => {
      const back = await post("/api/collections/rename", { old: answer.name, new: name, order: c.order });
      if (back.detail) { sayBad(back.detail); return; }
      follow(back.old, back.name);
      await projectsChanged();
      say(`Moved ${leaf} back.`, 6000);
    }) });
}

export async function deleteProject(c) {
  const papers = c.works ? `${c.works === 1 ? "Its paper stays" : `Its ${count(c.works, "paper")} stay`} in your library.` : "It has no papers.";
  if (!await ask({
    title: `Delete ${c.name}${hasParts(c.name) ? " and its parts" : ""}?`, ok: "Delete", danger: true,
    body: [`${papers} Its icon, color, folder link and .bib link are forgotten. No file is touched.`,
      c.from_folders ? "Papers that are in it because of their folder stay in it." : ""] })) return false;
  const answer = await post("/api/collections/delete", { name: c.name });
  if (answer.detail) { sayBad(answer.detail); return false; }
  follow(answer.name, null);
  say(`Deleted ${answer.name}.`, 6000);
  await projectsChanged();
  return true;
}
