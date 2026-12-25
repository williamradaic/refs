// A paper's online appendices, and bringing marks over from other copies.

import { follow } from "./adding.js";
import { $, post, say, sayBad } from "./api.js";
import { askText } from "./ask.js";
import { APP } from "./brand.js";
import { renderDetail } from "./detail.js";
import { search } from "./list.js";
import { askBringMarks } from "./questions.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { count } from "./words.js";

// --- appendices (appendices.py) --------------------------------------------------------
// An online appendix is filed with its paper, never as a paper or a version.

// Say that a PDF ({ path }) or a whole paper ({ other_id }) is an appendix of `workId`.
export async function attachAppendix(workId, what) {
  const res = await post(`/api/work/${workId}/appendix`, what);
  if (res.detail) { sayBad(res.detail); return; }
  say(`Filed as an appendix of ${res.citekey}.${res.absorbed ? ` The key ${res.absorbed} still finds it.` : ""}`, 9000);
  loadSidebar(); search(res.id);
}

export async function detachAppendix(path) {
  const res = await post(`/api/work/${state.currentWork.id}/appendix/remove`, { path });
  if (res.detail) { sayBad(res.detail); return; }
  say(res.restored ? `${res.restored} is a paper of its own again.`
    : res.now?.id === res.id ? "Now a version of this paper, not its appendix."
    : res.now ? `Now filed as ${res.now.citekey}.` : "No longer an appendix of this paper.", 9000);
  loadSidebar(); search(res.id);
}

export async function renameAppendix(extra) {
  const label = await askText({
    title: "Rename this appendix", label: "Name", value: extra.label, ok: "Rename",
    save: async (name) => (await post(`/api/work/${state.currentWork.id}/appendix/label`, { path: extra.path, label: name })).detail,
  });
  if (label) renderDetail();
}

// PDFs chosen for, or dropped on, a paper's appendices.
export async function uploadAppendices(files, workId) {
  for (const file of files) {
    say(`Adding ${file.name} …`, 0);
    const upload = fetch(`/api/upload?name=${encodeURIComponent(file.name)}&appendix_of=${encodeURIComponent(workId)}`, {
      method: "POST", headers: { "X-Refs": "1", "Content-Type": "application/pdf" }, body: file,
    }).then((response) => response.json());
    await follow(upload, file.name, { keepId: workId });
  }
}
$("detail").addEventListener("change", (event) => {
  if (event.target.id !== "appendix-file" || !state.currentWork) return;
  uploadAppendices([...event.target.files], state.currentWork.id);
});

export async function pullMarks(path) {
  const item = state.items[state.selected];
  if (!item?.work_id) return;
  if (!await askBringMarks(path)) return;
  say("Bringing the marks over …", 0);
  const answer = await post(`/api/work/${item.work_id}/pull`, { path });
  if (answer.detail) { sayBad(answer.detail); return; }
  say(answer.added ? `Brought ${count(answer.added, "mark")} into the copy in your library` +
      (answer.skipped ? `, all but ${answer.skipped} of a kind ${APP} cannot redraw` : "") +
      `. The copy as it was is in ${answer.backup}.` : "The copy in your library has every mark already.", 12000);
  renderDetail();
}
