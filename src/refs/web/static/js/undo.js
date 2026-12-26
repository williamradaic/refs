// Undo, for whatever you did last: `u`, ⌘Z, the Edit menu, or the button on the message
// that said it was done. What was done since the page was opened is kept here, the last on top.

import { redrawRows } from "./actions.js";
import { post } from "./api.js";
import { APP } from "./brand.js";
import { search, select } from "./list.js";
import { say, sayBad } from "./messages.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { count } from "./words.js";

const KEPT = 50;
const done = [];             // { what, run, renames }: `what` as in "Undo marking berry1995 read"

export const lastUndo = () => done.at(-1);

// Something that can be undone was done. Returns the button for its message.
export function undoable(what, run, more = {}) {
  const entry = { what, run, ...more };
  done.push(entry);
  if (done.length > KEPT) done.shift();
  return [{ label: "Undo", key: "u", run: () => undo(entry) }];
}

export async function undo(entry = lastUndo()) {
  if (!done.includes(entry)) { say("There is nothing to undo.", 4000, { tone: "dim" }); return; }
  const at = done.indexOf(entry);
  done.splice(at, 1);
  try { await entry.run(); } catch (error) { done.splice(at, 0, entry); throw error; }
}

// The same for changes to papers: `tokens` are what the server answered with (web/undo.py).
// `details`: titles or authors changed, so the list is asked for again.
export function undoableChange(what, tokens, { details = false } = {}) {
  const kept = [tokens].flat().filter(Boolean);
  if (!kept.length) return [];
  return undoable(what, async () => {
    const answer = await post("/api/undo-changes", { tokens: kept });
    if (answer.detail) { sayBad(answer.detail); return; }
    const ids = Object.keys(answer.undone);
    const why = [answer.changed && `${count(answer.changed, "paper was", "papers were")} changed again since`,
      answer.forgotten && `${APP} was restarted since`].filter(Boolean).join(", and ");
    say(!ids.length ? `Could not undo ${what}: ${why}.` : why ? `Undid ${what}, but not all of it: ${why}.` : `Undid ${what}.`,
      why ? 9000 : 4000, { tone: why ? "warn" : "ok" });
    if (ids.length) await showAgain(answer.undone, details);
  });
}

// Views and filters whose papers depend on what may have been undone.
const DEPENDS = /(^|\s)[-−]?(read|queued|tag|status):/;

async function showAgain(works, details) {
  for (const item of [...state.items, ...(state.collectionAll ?? []), ...state.marked.values()]) {
    if (works[item.work_id]) Object.assign(item, works[item.work_id]);
  }
  loadSidebar();
  const ids = Object.keys(works), here = state.items[state.selected]?.id ?? null;
  if (details || state.view !== "all" || state.tag || DEPENDS.test(state.query)) await search(ids.length === 1 ? ids[0] : here);
  else redrawRows();
  // Back to the paper it was about.
  const at = ids.length === 1 ? state.items.findIndex((i) => i.work_id === ids[0]) : -1;
  if (at >= 0) select(at);
}
