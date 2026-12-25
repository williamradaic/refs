// The app's name, and the helper's name and everything it says. Both may
// change: docs/interface.md lists the few places to edit. (`refs`, the command
// typed in Terminal, is not the app's name.) The helper's drawing is in
// helper.js, the app's wordmark and icon in logo.js.

export const APP = "Lampion";

export const HELPER = {
  name: "Lume",
  // What it says, and in which of its five moods. Nothing is said only here:
  // every screen must read the same with the helper turned off.
  says: {
    welcome: ["hello", "Hello! I’m {name}. I keep the light on while you read."],
    reading: ["reading", "Go get a coffee, I’ll keep reading."],
    ready: ["done", "All filed. Happy reading!"],
    empty: ["asleep", "Drop a PDF here to light me up."],
    nothing: ["puzzled", "Try fewer words, or a filter like `author:smith`."],
  },
};
