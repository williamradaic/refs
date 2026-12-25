// The app's name, and the helper's name and everything it says. Each is
// defined here and nowhere else, because both may change: to rename one, edit
// this file. (The `refs` command typed in Terminal is not the app's name.)
// The helper's drawing is in helper.js.

export const APP = "refs";

export const HELPER = {
  name: "Index",
  // What it says, and in which of its five moods. Nothing is said only here:
  // every screen must read the same with the helper turned off.
  says: {
    welcome: ["hello", "Hello! I’m {name}. I keep the cards in order."],
    reading: ["reading", "Go get a coffee, I’ll keep reading."],
    ready: ["done", "All filed. Happy reading!"],
    empty: ["asleep", "Drop a PDF here to wake me up."],
    nothing: ["puzzled", "Try fewer words, or a filter like `author:smith`."],
    about: ["done", ""],
  },
};
