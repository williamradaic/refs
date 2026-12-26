// What refs tells you while you work: a small bar at the bottom of the window,
// with a colored dot and, where there is something to do about it, buttons.
// Two can be up at once: the last thing that happened, and a notice that stays
// until it is dealt with (say, new PDFs waiting to be read).

import { sentence } from "./words.js";

const TONES = ["ok", "warn", "bad", "dim"];
let timer = null;

function host() {
  let el = document.getElementById("messages");
  if (!el) {
    el = document.createElement("div");
    el.id = "messages";
    el.innerHTML = `<div class="message" id="notice" role="status" hidden></div>
      <div class="message" id="message" role="status" hidden></div>`;
    document.body.append(el);
  }
  return el;
}

// `actions`: [{ label, key, run }]. Pressing one takes the message away.
function fill(el, text, tone, actions) {
  el.className = `message ${TONES.includes(tone) ? tone : "dim"}`;
  el.replaceChildren();
  el.hidden = !text;
  if (!text) return;
  const dot = document.createElement("i");
  dot.setAttribute("aria-hidden", "true");
  const words = document.createElement("span");
  words.textContent = text;
  el.append(dot, words);
  for (const { label, key, run } of actions) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = label;
    if (key) { const k = document.createElement("kbd"); k.textContent = key; button.append(k); }
    button.addEventListener("click", () => {
      if (el.id === "notice") last = "";
      fill(el, "", "", []);
      run?.();
    });
    el.append(button);
  }
}

// `ms`: how long it stays; 0 until the next one. A sentence, in plain words.
export function say(text, ms = 4000, { tone = "ok", actions = [] } = {}) {
  host();
  const el = document.getElementById("message");
  clearTimeout(timer);
  fill(el, text, tone, actions);
  // With something to press, it waits longer; and never goes while you point at it.
  if (!ms) return;
  const later = () => {
    timer = setTimeout(() => (el.matches(":hover, :focus-within") ? later() : fill(el, "", "", [])),
                       actions.length ? Math.max(ms, 9000) : ms);
  };
  later();
}

export const sayBad = (text, actions = []) => say(sentence(text), 9000, { tone: "bad", actions });
export const sayBusy = (text) => say(text, 0, { tone: "dim" });

// The notice: drawn again only when it changes, so a button is never
// replaced under the pointer. No text: nothing to say.
let last = "";
export function notice(text = "", { tone = "dim", actions = [] } = {}) {
  const now = JSON.stringify([text, tone, actions.map((a) => a.label)]);
  if (now === last) return;
  last = now;
  host();
  fill(document.getElementById("notice"), text, tone, actions);
}
