// The shell every dialog uses: a native <dialog>, so the page behind it is inert, the
// keyboard stays inside, and focus goes back where it was. The look is in css/controls.css.

import { esc } from "./api.js";

// openDialog({ title, body, foot, width, label, className, onClose }) returns the element.
//   title  its heading (plain text); leave it out and give `label` when the body has its own
//   body   HTML, or an element
//   foot   HTML of the bottom row: <span class="space"></span> pushes what follows to the right
// Escape, a click outside, and any [data-close] button close it. `onClose(value)` gets the
// button's data-close value, or "" for escape.
export function openDialog({ title = "", body = "", foot = "", width = 480, label = "", className = "", onClose = null }) {
  const el = document.createElement("dialog");
  el.className = `dialog ${className}`.trim();
  el.setAttribute("aria-label", label || title);
  el.style.setProperty("--dialog-w", `${width}px`);
  el.innerHTML = `<div class="dialog-body">${title ? `<h2 class="dialog-title">${esc(title)}</h2>` : ""}</div>`
    + (foot ? `<div class="dialog-foot">${foot}</div>` : "");
  const inside = el.querySelector(".dialog-body");
  if (typeof body === "string") inside.insertAdjacentHTML("beforeend", body);
  else inside.append(body);
  let pressed = false;          // a drag that starts inside and ends outside is not a click outside
  el.addEventListener("pointerdown", (event) => { pressed = event.target === el && !within(el, event); });
  el.addEventListener("click", (event) => {
    const button = event.target.closest("[data-close]");
    if (button) el.close(button.dataset.close);
    else if (pressed && event.target === el && !within(el, event)) el.close("");
  });
  el.addEventListener("close", () => { el.remove(); onClose?.(el.returnValue); });
  document.body.append(el);
  el.showModal();
  return el;
}

// The topmost open dialog, if any: page shortcuts do nothing while there is one.
export const dialogOpen = () => document.querySelector("dialog[open]");

function within(el, event) {
  const box = el.getBoundingClientRect();
  return event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
}
