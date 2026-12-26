// Where a link of the page goes: a window of the app, the user's browser, or nowhere.

// Handed to the system. Anything else (file:, javascript:, an unknown app) is refused.
const OUTSIDE = new Set(["http:", "https:", "mailto:", "obsidian:"]);

// "stay": the page itself. "pdf": a window with that PDF. "outside": the browser,
// or the app the link is for. "no": not opened.
function placeOf(url, home) {
  let to;
  try { to = new URL(url); } catch { return "no"; }
  if (to.origin !== new URL(home).origin) return OUTSIDE.has(to.protocol) ? "outside" : "no";
  if (to.pathname === "/file") return "pdf";
  // The bookmarklet is dragged to a browser's bookmarks bar, so it has to be seen in one.
  if (to.pathname === "/bookmarklet" || to.pathname === "/capture") return "outside";
  return "stay";
}

module.exports = { placeOf };
