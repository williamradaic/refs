// Folders this Mac will not let refs read (access.py): what to say, and the buttons that
// help. Used by setup, the list, the folder activity panel and Downloads.

import { esc, post } from "./api.js";
import { APP } from "./brand.js";
import { say } from "./messages.js";

// `blocked`: [{ path, by, why }]; `program`: what macOS must allow.
export function blockedHtml(blocked, program, { library = "", retry = true } = {}) {
  if (!blocked?.length) return "";
  const names = blocked.slice(0, 5).map((b) => `<b class="mono">${esc(b.path || library)}</b>`).join(", ")
    + (blocked.length > 5 ? ` and ${blocked.length - 5} more` : "");
  const again = retry ? `<button type="button" class="btn" data-access="retry">Look again</button>` : "";
  if (blocked.every((b) => b.by === "waiting")) {
    return `<div class="blocked waiting" role="status"><p><strong>Waiting for macOS to open ${names}</strong></p>
      <p>macOS is probably asking on this Mac’s screen whether ${APP} may read this folder. The question names the program that runs ${APP}:</p>
      <p class="mono program">${esc(program)}</p>
      <p>Allow it to see the PDFs in there. If you don’t, the rest of ${APP} works the same. This page goes on by itself once you have answered.</p></div>`;
  }
  if (!blocked.some((b) => b.by === "macos")) {
    return `<div class="blocked" role="alert"><p><strong class="bad">${APP} cannot read ${names}</strong></p>
      <p>${esc(blocked[0].why)}. What is in there is not counted or listed. Check the permissions in Finder (Get Info).</p>
      ${again ? `<div class="buttons">${again}</div>` : ""}</div>`;
  }
  return `<div class="blocked" role="alert"><p><strong class="bad">macOS is not letting ${APP} read ${names}</strong></p>
    <p>What is in there is not counted or listed. To allow it, open System Settings, Privacy &amp; Security, Full Disk Access,
      and add this program with + (or drag it in from Finder):</p>
    <p class="mono program">${esc(program)}</p>
    <p class="dim">If it is already listed under Files &amp; Folders, turning the folder on there is enough. Otherwise run
      <code>refs service restart</code> in Terminal afterwards. Full Disk Access lets that program read all your files, so take it off the list if you stop using ${APP}.</p>
    <div class="buttons"><button type="button" class="btn main" data-access="settings">Open System Settings</button>
      <button type="button" class="btn" data-access="program">Show the program</button>${again}</div></div>`;
}

document.addEventListener("click", async (event) => {
  const what = event.target.closest?.("[data-access]")?.dataset.access;
  if (!what) return;
  await post("/api/access", { what });
  if (what === "retry") say("Looking again …");
});
