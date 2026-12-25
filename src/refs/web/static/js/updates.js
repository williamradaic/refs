// Review -> published: check working papers against Crossref & OpenAlex for published upgrades.

import { $, esc, get, post, proxyUrl, say, sayBad, shortDay } from "./api.js";
import { APP } from "./brand.js";
import { screen } from "./empty.js";
import { barHtml } from "./list.js";

let latestData = null;

export async function showUpdates(token, ctx) {
  const data = await get("/api/updates");
  if (token !== ctx.listToken()) return;
  latestData = data;
  ctx.state.items = [];
  $("count").textContent = data.items.length === 1 ? "1 paper" : `${data.items.length} papers`;
  renderUpdates(data, ctx);
}

function renderUpdates(data, ctx) {
  const n = data.candidates;
  $("list").innerHTML = `<div class="listtop">${barHtml("<h1>Published since</h1>",
    data.checked_at ? `checked ${esc(shortDay(data.checked_at.slice(0, 10)))}` : "not checked yet",
    n ? `<button class="btn${data.items.length ? "" : " main"}" data-upd-check="1">Check ${n} working paper${n === 1 ? "" : "s"}</button>` : "")}</div>${
    data.items.length ? data.items.map((item) => updateHtml(item, ctx.state.proxy)).join("")
      : screen(data.checked_at || !n ? { title: "Nothing new", text: "None of your working papers has come out in a journal since." }
        : { title: "Not checked yet", text: `${APP} can look up whether your working papers have come out in a journal since.` })}`;
  $("detail").innerHTML = `<div class="takein"><h1>Published since</h1>
    <p>${APP} looks up your working papers and drafts, and NBER, arXiv and SSRN papers, in Crossref and OpenAlex.</p>
    <p class="dim">Accept changes the journal, year, volume, pages and DOI. The citekey, projects, reading log, note and PDF stay,
      and the working paper's own record is kept.</p></div>`;
}

function updateHtml(item, proxy) {
  const cur = item.current ?? {}, prop = item.proposed ?? {};
  const issue = [prop.volume, prop.issue && `(${prop.issue})`].filter(Boolean).join("");
  const via = item.open_url && proxy ? proxyUrl(proxy, item.open_url) : item.open_url;
  return `<section class="update"><h2>${esc(item.title)}</h2>
    <dl class="facts"><dt>Now</dt><dd class="dim">${esc([cur.venue || "working paper", cur.year, cur.doi].filter(Boolean).join(" · "))}</dd>
    <dt>Found</dt><dd>${esc([prop.venue, prop.year, issue, prop.pages].filter(Boolean).join(" · "))}${prop.doi
      ? ` · <a class="link" href="https://doi.org/${esc(prop.doi)}" target="_blank" rel="noreferrer">${esc(prop.doi)}</a>` : ""}</dd>
    <dt>Match</dt><dd class="dim">${esc(item.similarity)}% · ${esc(item.citekey)}</dd></dl>
    <div class="buttons"><button class="btn main" data-upd-apply="${esc(item.work_id)}">Accept</button>
    <button class="btn" data-upd-ignore="${esc(item.work_id)}" data-upd-key="${esc(item.key)}">Ignore</button>${via
      ? `<a class="btn" href="${esc(via)}" target="_blank" rel="noreferrer">${proxy ? "Open it at the library" : "Open the journal"}</a>` : ""}</div></section>`;
}

export async function handleUpdatesClick(el, ctx) {
  if (el.dataset.updCheck) {
    say("Looking the working papers up in Crossref and OpenAlex …", 0);
    await ctx.follow(post("/api/updates/check", {}), "published updates");
    return true;
  }
  if (el.dataset.updApply) {
    const workId = el.dataset.updApply;
    const item = latestData?.items?.find((i) => i.work_id === workId);
    const res = await post("/api/updates/apply", { work_id: workId, proposed: item?.proposed ?? null });
    if (res.detail) { sayBad(res.detail); return true; }
    say(`${res.work.citekey} is now in ${res.work.meta.venue} (${res.work.meta.year}).`, 8000);
    ctx.loadSidebar();
    ctx.search();
    return true;
  }
  if (el.dataset.updIgnore) {
    await post("/api/updates/ignore", { work_id: el.dataset.updIgnore, key: el.dataset.updKey });
    say("Ignored.");
    ctx.loadSidebar();
    ctx.search();
    return true;
  }
  return false;
}
