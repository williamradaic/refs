# The desktop app (a trial)

refs in a window of its own, with [Electron](https://www.electronjs.org). It shows the page that `refs serve` gives a browser; nothing in `src/refs` depends on it. It is here to see whether Electron suits refs, so it is not signed, does not update itself and still needs refs to be installed.

```sh
cd desktop
npm install
npm start        # runs refs from this checkout, with uv
npm test
npm run pack     # an app in desktop/dist, for this computer only
```

`npm start` opens **your own library**. To look at a made-up one instead:

```sh
uv run python tests/demo.py                                         # in one terminal
REFS_DESKTOP_URL=http://refs.localhost:8765/ npm start              # in desktop/, in another
```

## How it works

| File | Job |
|---|---|
| `server.js` | finds the refs already running on port 8377 (the login service), or starts one and stops it again when the app quits |
| `main.js` | the windows, the system's menus, one copy of the app at a time |
| `links.js` | where a link goes: PDFs to a window of the app, other sites and the bookmarklet to your browser |

- On a Mac, closing the window leaves the app and refs running. Quitting ends the refs that the app started, never the login service.
- The packaged app looks for the `refs` command in `~/.local/bin`, Homebrew's folders and the `PATH`. `REFS_COMMAND` names another.
- The app's own data (window size, column widths) is in `refs-desktop` in the system's folder for apps, apart from refs' index.
- Column widths and hidden sidebars are kept by each browser, so the app starts with its own.

## Not there yet

Python inside the app, signing, updates, starting at login. On Windows refs itself does not start. On Linux, refs cannot open files or folders in other programs, and Chromium fetches a spelling dictionary from Google.
