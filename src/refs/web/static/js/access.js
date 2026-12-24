// Folders this Mac will not let refs read (access.py): what to say, and the
// buttons that help. Used by the first-run pages, the list and Downloads.

import { esc, post, say } from "./api.js";

// `blocked`: [{ path, by, why }]; `program`: what macOS must allow.
export function blockedHtml(blocked, program, { library = "", retry = true } = {}) {
  if (!blocked?.length) return "";
  const names = blocked.slice(0, 5).map((b) => `<b>${esc(b.path || library)}</b>`).join(", ")
    + (blocked.length > 5 ? ` and ${blocked.length - 5} more` : "");
  const again = retry ? `<button class="act" data-access="retry">look again</button>` : "";
  if (blocked.every((b) => b.by === "waiting")) {
    return `<div class="blocked waiting"><p>Waiting for macOS to open ${names}.</p>
      <p class="where">macOS is probably asking on this Mac's screen whether refs may read this folder. The question
        names the program that runs refs:</p>
      <p class="path">${esc(program)}</p>
      <p class="where">Allow it to see the PDFs in there. If you don't, the rest of refs works the same.
        This page goes on by itself once you have answered.</p></div>`;
  }
  if (!blocked.some((b) => b.by === "macos")) {
    return `<div class="blocked"><p class="bad">refs cannot read ${names} (${esc(blocked[0].why)}).</p>
      <p class="where">What is in there is not counted or listed. Check the permissions in Finder (Get Info).</p>
      <div class="acts">${again}</div></div>`;
  }
  return `<div class="blocked"><p class="bad">macOS is not letting refs read ${names}.</p>
    <p class="where">What is in there is not counted or listed. To allow it, open System Settings, Privacy &amp; Security,
      Full Disk Access, and add this program with + (or drag it in from Finder):</p>
    <p class="path">${esc(program)}</p>
    <p class="where">If it is already listed under Files &amp; Folders, turning the folder on there is enough.
      Otherwise run <code>refs service restart</code> in Terminal afterwards.
      Full Disk Access lets that program read all your files, so take it off the list if you stop using refs.</p>
    <div class="acts"><button class="act" data-access="settings">open System Settings</button>
      <button class="act" data-access="program">show the program in Finder</button>${again}</div></div>`;
}

document.addEventListener("click", async (event) => {
  const what = event.target.closest?.("[data-access]")?.dataset.access;
  if (!what) return;
  await post("/api/access", { what });
  if (what === "retry") say("looking again …");
});
