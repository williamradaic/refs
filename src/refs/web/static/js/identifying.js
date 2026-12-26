// Saying what something is: the registries' records that a title, a DOI or an ISBN may mean,
// to pick from. For a PDF that could not be identified, and for "Add a paper". Only what you
// pick is used: a search never decides.

import { esc, post } from "./api.js";
import { follow } from "./adding.js";
import { NOT_ANSWERING } from "./ask.js";
import { APP } from "./brand.js";
import { button, cancelButton, openForm } from "./forms.js";
import { sentence } from "./words.js";

const REGISTRY = { crossref: "Crossref", openalex: "OpenAlex", arxiv: "arXiv" };

// { matches, words, trouble, confidential } or { error }.
export async function findMatches(body) {
  try {
    const answer = await post("/api/find", body);
    return answer.detail ? { error: sentence(answer.detail) } : answer;
  } catch { return { error: NOT_ANSWERING }; }
}

const people = (authors) => (authors.length > 4 ? `${authors.slice(0, 3).join(", ")} and ${authors.length - 3} more` : authors.join(", "));

export function matchesHtml(matches) {
  return `<div class="options matches" role="radiogroup" aria-label="Matches">${matches.map((m, n) => `<label class="check"><input type="radio" name="match" value="${n}">
    <span><strong>${esc(m.title)}</strong><br><span class="dim">${esc([people(m.authors), m.where, m.year].filter(Boolean).join(" · "))}</span>
      <br><span class="dim">${m.doi ? `<a class="link" href="https://doi.org/${esc(m.doi)}" target="_blank" rel="noreferrer">${esc(m.doi)}</a>, ` : ""}${
        REGISTRY[m.registry] ?? ""}${m.work_id ? ", in your library already" : ""}</span></span></label>`).join("")}</div>`;
}

// What to say over or instead of the matches.
export function matchesNote({ matches, trouble, error }) {
  if (error) return `<p class="warn">${esc(error)}</p>`;
  const kept = trouble.length ? `<p class="warn">${esc(sentence(trouble.join("; ")))}</p>` : "";
  if (!matches.length) return kept || `<p class="dim">Crossref and OpenAlex have nothing like that. Try fewer words of the title.</p>`;
  return `${kept}<p class="dim">Pick the right one. Reviews and reprints often have the same title.</p>`;
}

export const BUSY = `<div class="progress busy" role="progressbar" aria-label="Searching"><span></span></div>`;

// "Given Family; Given Family" or "Family, Given; Family, Given"
export function parseAuthors(text) {
  return text.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
    if (part.includes(",")) {
      const [family, given] = part.split(",").map((x) => x.trim());
      return { given: given ?? "", family };
    }
    const words = part.split(/\s+/);
    return { given: words.slice(0, -1).join(" "), family: words[words.length - 1] };
  });
}

// --- a PDF nothing identified ----------------------------------------------------------------------

export function openIdentify(path) {
  const name = path.split("/").pop();
  const it = openForm({ title: "Which paper is this?", width: 560, className: "identify", onSubmit: () => it.next() });
  let answer = null, words = "", asked = 0;

  const file = (record) => {
    it.close(true);
    follow(post("/api/identify/as", { path, record }), name, { verb: "filing" });
  };

  function search() {
    it.fill({
      title: "Which paper is this?",
      body: `<p class="mono dim">${esc(name)}</p>
        <div class="inline"><input class="field" name="words" value="${esc(words)}" autofocus autocomplete="off" spellcheck="false"
          aria-label="Title, DOI or ISBN" placeholder="Its title, DOI or ISBN">${button("Search", { attrs: "data-search" })}</div>
        <div class="found" aria-live="polite"></div>`,
      lead: button("Type the details…", { attrs: "data-details" }),
      foot: cancelButton + button("Use this one", { main: true, key: "⏎" }),
    });
    const field = it.form.elements.words;
    const draw = () => {
      it.find(".found").innerHTML = answer?.confidential
        ? `<p class="dim">This PDF is in a folder you keep private, so ${APP} has not searched for it. What you type here is sent to Crossref and OpenAlex.</p>`
        : answer ? matchesNote(answer) + (answer.matches?.length ? matchesHtml(answer.matches) : "") : BUSY;
    };
    const look = async (body) => {
      const mine = ++asked;
      answer = null;
      draw();
      const found = await findMatches(body);
      if (mine !== asked || !it.el.isConnected || !it.find(".found")) return;
      answer = found;
      if (!field.value.trim() && found.words) field.value = found.words;
      words = field.value.trim();
      draw();
    };
    it.find("[data-search]").addEventListener("click", () => { if (field.value.trim()) look({ words: field.value.trim() }); });
    it.find("[data-details]").addEventListener("click", details);
    it.next = () => {
      // Enter in the field searches first, when what it says has changed.
      if (field.value.trim() && field.value.trim() !== words) return look({ words: field.value.trim() });
      const picked = it.form.querySelector("input[name=match]:checked");
      if (!picked) { it.fail(answer?.matches?.length ? "Pick one of them, or type the details." : "Search for it, or type the details."); return null; }
      return file(answer.matches[Number(picked.value)].record);
    };
    if (answer) draw(); else look({ path });
  }

  function details() {
    const row = (field, label, hint = "", cls = "") => `<label for="id-${field}">${label}</label>
      <input class="field ${cls}" id="id-${field}" name="${field}" placeholder="${esc(hint)}" autocomplete="off" spellcheck="false">`;
    it.fill({
      title: "Type the details",
      body: `<div class="form">${row("title", "Title", "", "text")}${row("authors", "Authors", "Given Family; Given Family", "text")}
        ${row("year", "Year")}${row("venue", "Published in", "journal, book title or series", "text")}
        <label for="id-type">Kind</label><select class="field" id="id-type" name="type"><option value="journal-article">Article</option>
          <option value="book">Book</option><option value="book-chapter">Chapter</option><option value="report">Working paper</option>
          <option value="preprint">Preprint</option><option value="archive">Archive document</option></select></div>
        <p class="dim">No registry checks these, so they stay as you type them.</p>`,
      lead: button("Back", { attrs: "data-back" }),
      foot: cancelButton + button("Save", { main: true, key: "⏎" }),
    });
    it.form.elements.title.value = words;
    it.form.elements.title.focus();
    it.find("[data-back]").addEventListener("click", search);
    it.next = () => {
      const typed = Object.fromEntries([...new FormData(it.form)].map(([key, value]) => [key, String(value).trim()]));
      if (!typed.title) { it.fail("It needs a title at least."); return; }
      if (typed.year && !/^\d{4}$/.test(typed.year)) { it.fail("The year has four digits."); return; }
      file({ ...typed, authors: parseAuthors(typed.authors) });
    };
  }

  search();
  return it.closed;
}
