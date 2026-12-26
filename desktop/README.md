# The desktop app

refs as an app, with [Electron](https://www.electronjs.org): a window of its own around the page that `refs serve` gives a browser, with Python and refs inside. For the Mac first. It has no Apple signature (`npm run pack` seals it with an ad hoc one) and does not update itself yet.

```sh
cd desktop
npm install
npm start        # runs refs from this checkout, with uv
npm test
npm run pack     # an app in desktop/dist, with Python and refs in it, for this kind of computer only
```

`npm start` opens **your own library**. To look at a made-up one instead:

```sh
uv run python tests/demo.py                                         # in one terminal
REFS_DESKTOP_URL=http://refs.localhost:8765/ npm start              # in desktop/, in another
```

## How it works

| File | Job |
|---|---|
| `server.js` | finds the refs already running on port 8377 (the login service), or starts one, starts it again if it ends by itself, and stops it when the app quits |
| `main.js` | the windows, the system's menus, one copy of the app at a time, opening at login |
| `links.js` | where a link goes: PDFs to a window of the app, other sites and the bookmarklet to your browser |
| `python.js` | makes `bundle/python` for the packaged app: a whole Python, what `uv.lock` names, and refs |
| `bin/refs` | runs the refs inside the app, for its server and for the terminal |
| `link.js` | *Install the refs Command…*: links `~/.local/bin/refs` to it, and leaves a `refs` installed some other way alone |

- On a Mac, closing the window leaves the app and refs running, so it goes on following your folders. Quitting ends the refs that the app started, never the login service.
- *Open at Login*, in the app's menu, starts it at login without a window.
- Where the login service (`refs service install`) is set up, the app waits for it and shows its page. That is then the refs you installed, not the one inside the app. `refs service uninstall` makes the app use its own.
- The refs inside the app gets `REFS_APP`, the app's path. `src/refs/host.py` then says "quit Lampion and open it again" instead of naming a command, and macOS is told about the app when a folder needs permission.
- What refs prints goes to `~/Library/Logs/refs.log` on a Mac, `refs.log` in the app's data elsewhere.
- The app's own data (window size, column widths) is in `refs-desktop` in the system's folder for apps, apart from refs' index.
- Column widths and hidden sidebars are kept by each browser, so the app starts with its own.
- For trying things out: `REFS_COMMAND` names another refs to start, `REFS_DESKTOP_DATA` another folder for the app's data.

## Not there yet

Signing and updates. Until the app is signed, macOS blocks a downloaded copy until you allow it in System Settings, and may ask again for folder and Keychain access after each new build. On Windows refs itself does not start. On Linux, refs cannot open files or folders in other programs, and Chromium fetches a spelling dictionary from Google.
