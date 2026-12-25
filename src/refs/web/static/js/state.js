// What the page knows right now, shared by every module.

export const state = {
  query: "",          // what is typed in the search bar
  view: "all",        // sidebar preset: all | queue | unread | reading | skimmed | read | review | wanted | notices | updates | import | renames | copies | downloads | inbox | settings | sidebar
  context: null,      // selected folder key, e.g. "referee/econometrica"
  collection: null,   // selected collection (course or project), e.g. "220a" or "219a/public-economics"
  collectionFilter: "all", // per-collection filter pill: all | queued | unread | reading | skimmed | read | wanted
  collectionAll: null,     // full unfiltered items in the current collection (for workspace pill counts)
  tag: null,          // selected field tag
  scope: "library",   // "library" = papers only, "all" = course material too
  items: [],          // current search results
  selected: 0,        // index of the highlighted row
  adding: false,      // true while the bar is in "add a paper" mode
  picked: new Set(),  // renames view: paths ticked for renaming; downloads view: file names ticked
  dlOthers: false,    // downloads view: also list the PDFs that do not look like papers
  dlMode: "move",     // downloads view: "move" out of Downloads, or "copy" (the original stays)
  dlQueue: false,     // downloads view: also put what is taken in on the reading queue
  marked: new Map(),  // rows selected for a batch action (⌘-click, ⇧-click, x): id → item.
  lastFiled: 0,       // how many files the last file to… / copy to… moved (u undoes them)
  lastBatch: 0,       // how many renames the last "rename selected" did (for undo)
  dump: "refs-library", // the library folder's name (config.toml `dump`), from the sidebar
};

// Record status: squares (filled = confirmed by a registry, framed = by you,
// half = transcribed only, empty = no PDF). Circles belong to your reading.
export const GLYPH = { verified: "■", confirmed: "▣", imported: "◆", extracted: "◧",
  "needs-review": "!", "no-file": "□", classified: "·" };

// Retractions and corrections (notices.py): the tag in the list, and in words.
export const NOTICE_TAG = { retracted: "RETRACTED", concern: "CONCERN", corrected: "corrected" };
const NOTICE_WORDS = { retracted: "retracted", concern: "under an expression of concern", corrected: "corrected" };
export const noticeText = (n) => NOTICE_WORDS[n.kind] + (n.date ? ` ${n.date}` : "");
