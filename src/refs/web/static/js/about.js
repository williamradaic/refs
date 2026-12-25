// Help › About: which refs this is, what is in the library and how far you have read.

import { esc, get } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { APP } from "./brand.js";
import { openDialog } from "./dialog.js";
import { appIcon, wordmark } from "./logo.js";
import { count } from "./words.js";

const NAMES = { unread: "Unread", queued: "Queued", reading: "Reading", skimmed: "Skimmed", read: "Read" };

function bars(rows) {
  const most = Math.max(1, ...rows.map((r) => r.count));
  return rows.map(({ status, count: n }) => `<dt>${NAMES[status] ?? esc(status)}</dt>
    <dd><span class="progress still" aria-hidden="true"><span style="width:${n ? Math.max(4, Math.round((n / most) * 100)) : 0}%"></span></span>
      <span class="mono">${n.toLocaleString("en-US")}</span></dd>`).join("");
}

export async function openAbout() {
  let about = null;
  try { about = await get("/api/about"); } catch { /* said in the window */ }
  openDialog({
    label: `About ${APP}`, width: 420, className: "about",
    body: `<div class="about-top"><h2 class="dialog-title">About ${APP}</h2><button type="button" class="btn" data-close="" autofocus>Close<kbd>esc</kbd></button></div>
      <div class="about-id">${appIcon(112)}<div><strong class="name">${wordmark(46)}</strong>${about ? `<span class="dim">Version ${esc(about.version)}</span>
        <span>${count(about.papers, "paper")}, ${about.with_pdf.toLocaleString("en-US")} with a PDF</span>` : `<span class="bad">${NOT_ANSWERING}</span>`}</div></div>
      ${about ? `<dl>${bars(about.reading)}</dl>` : ""}
      <p class="dim">Free and open source, under the MIT license.</p>`,
  });
}
