// A paper's online appendices, and bringing marks over from other copies.

import { follow } from "./adding.js";
import { $, post, say } from "./api.js";
import { renderDetail } from "./detail.js";
import { search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- appendices (appendices.py) --------------------------------------------------------
// An online appendix is filed with its paper, never as a paper or a version.

// Say that a PDF ({ path }) or a whole paper ({ other_id }) is an appendix of `workId`.
export async function attachAppendix(workId, what) {
  const res = await post(`/api/work/${workId}/appendix`, what);
  if (res.detail) { say(res.detail, 9000); return; }
  say(`filed as an appendix of @${res.citekey}${res.absorbed ? ` (@${res.absorbed} still finds it)` : ""}`, 9000);
  loadSidebar(); search(res.id);
}

export async function detachAppendix(path) {
  const res = await post(`/api/work/${state.currentWork.id}/appendix/remove`, { path });
  if (res.detail) { say(res.detail, 9000); return; }
  say(res.restored ? `@${res.restored} is a paper of its own again`
    : res.now?.id === res.id ? "now a version of this paper, not its appendix"
    : res.now ? `now filed as @${res.now.citekey}` : "no longer an appendix of this paper", 9000);
  loadSidebar(); search(res.id);
}

export async function renameAppendix(extra) {
  const label = prompt("What to call this appendix:", extra.label)?.trim();
  if (!label || label === extra.label) return;
  const res = await post(`/api/work/${state.currentWork.id}/appendix/label`, { path: extra.path, label });
  if (res.detail) { say(res.detail, 9000); return; }
  renderDetail();
}

// PDFs chosen for, or dropped on, a paper's appendices.
export async function uploadAppendices(files, workId) {
  for (const file of files) {
    say(`adding ${file.name} …`, 0);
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
  if (!confirm(`Bring the marks in ${path.split("/").pop()} into the library copy?\n\n` +
               "Only the library copy changes; refs keeps a copy of it as it was. Marks deleted in " +
               "one copy are not deleted in the other.")) return;
  say("bringing the marks over …", 0);
  const answer = await post(`/api/work/${item.work_id}/pull`, { path });
  if (answer.detail) { say(answer.detail, 12000); return; }
  say(answer.added ? `brought ${answer.added} marks into the library copy` +
      (answer.skipped ? ` (${answer.skipped} of a kind refs cannot redraw)` : "") +
      `; the previous version is in ${answer.backup}` : "the library copy has every mark already", 12000);
  renderDetail();
}
