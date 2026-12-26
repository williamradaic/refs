// refs in a window of its own (Electron). The page is the one `refs serve` gives a
// browser; this file only starts the server, opens windows and sends links where they belong.

const { app, BrowserWindow, Menu, dialog, nativeTheme, screen, session, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { placeOf } = require("./links.js");
const server = require("./server.js");

const MAC = process.platform === "darwin";
const ICON = path.join(__dirname, "icon.png");
// REFS_DESKTOP_URL shows a server that is already running, such as tests/demo.py.
const HOME = process.env.REFS_DESKTOP_URL || server.HOME;

// Not "refs": on a Mac that is the folder of refs' own index.
app.setPath("userData", process.env.REFS_DESKTOP_DATA || path.join(app.getPath("appData"), "refs-desktop"));

// On a Mac the page's top bar is the title bar: it leaves room for the three window
// buttons and some to drag the window by, between the menus and the search box.
const MAC_BAR = `
  body > header { -webkit-app-region: drag; }
  body > header :is(a, button, input, label), dialog, .pop { -webkit-app-region: no-drag; }
  html:not([data-fullscreen]) body > header { padding-left: 76px; }
  html:not([data-fullscreen]) .brandbox { width: calc(var(--side-w, 200px) - 68px); }
  html[data-window="wide"] .searchbox { margin-left: 56px; }
`;

let win = null;                          // the main window
let running = null;                      // what server.start gave
let starting = null;                     // in-flight server.start promise
let stopSpawned = null;                  // stop handle exposed immediately on spawn
let quitting = false;

const boundsFile = () => path.join(app.getPath("userData"), "window.json");

function boundsVisible(b, displays) {
  return displays.some(({ workArea: a }) =>
    b.x + b.width > a.x + 50 && b.x < a.x + a.width - 50 &&
    b.y + b.height > a.y + 50 && b.y < a.y + a.height - 50);
}

function savedBounds() {
  try {
    const { width, height, x, y } = JSON.parse(fs.readFileSync(boundsFile(), "utf8"));
    if ([width, height, x, y].every(Number.isFinite) && width > 0 && height > 0) {
      const bounds = { width, height, x, y };
      if (boundsVisible(bounds, screen.getAllDisplays())) return bounds;
      return { width, height };
    }
  } catch { /* the first time, or a damaged file */ }
  return { width: 1440, height: 900 };
}

const ground = () => (nativeTheme.shouldUseDarkColors ? "#110f0c" : "#ede7da");
const SAFE = { contextIsolation: true, nodeIntegration: false, sandbox: true };

function openPdf(url) {
  const name = path.basename(new URL(url).searchParams.get("path") ?? "") || "PDF";
  const pdf = new BrowserWindow({ width: 900, height: 1000, title: name, icon: ICON, webPreferences: { ...SAFE, plugins: true } });
  pdf.on("page-title-updated", (event) => event.preventDefault());
  sendLinksOut(pdf.webContents);
  pdf.loadURL(url);
}

function sendLinksOut(contents) {
  const follow = (url) => {
    const place = placeOf(url, HOME);
    if (place === "pdf") openPdf(url);
    else if (place === "outside") shell.openExternal(url).catch(() => {});
    return place;
  };
  contents.setWindowOpenHandler(({ url }) => {
    if (follow(url) === "stay") contents.loadURL(url);
    return { action: "deny" };
  });
  const intercept = (event, url) => {
    const target = url || event.url;
    if (placeOf(target, HOME) !== "stay") { event.preventDefault(); follow(target); }
  };
  contents.on("will-navigate", intercept);
  contents.on("will-redirect", intercept);
}

function ensureServer() {
  if (running) return Promise.resolve(running);
  if (!starting) {
    starting = server.start({
      packaged: app.isPackaged,
      home: HOME,
      log: (text) => process.stdout.write(text),
      onSpawn: (stop) => {
        stopSpawned = stop;
        if (quitting) stop();
      },
    }).then((found) => {
      running = found;
      if (!found.own) stopSpawned = null;
      return found;
    }).finally(() => {
      starting = null;
    });
  }
  return starting;
}

async function openMain() {
  win = new BrowserWindow({
    ...savedBounds(), minWidth: 600, minHeight: 420, title: app.name, icon: ICON, backgroundColor: ground(),
    ...(MAC ? { titleBarStyle: "hidden", trafficLightPosition: { x: 14, y: 14 } } : { autoHideMenuBar: true }),
    webPreferences: SAFE,
  });
  const shown = win;
  const contents = shown.webContents;
  sendLinksOut(contents);
  if (MAC) {
    const setFull = () => {
      if (shown.isDestroyed()) return;
      contents.executeJavaScript(`document.documentElement.toggleAttribute("data-fullscreen", ${shown.isFullScreen()})`).catch(() => {});
    };
    const bar = () => {
      if (shown.isDestroyed()) return;
      contents.insertCSS(MAC_BAR).catch(() => {});
      setFull();
    };
    contents.on("dom-ready", bar);
    for (const change of ["enter-full-screen", "leave-full-screen"]) shown.on(change, setFull);
  }
  shown.on("close", () => {
    try { fs.writeFileSync(boundsFile(), JSON.stringify(shown.getNormalBounds())); } catch { /* only a convenience */ }
  });
  shown.on("closed", () => { if (win === shown) win = null; });

  if (!running) await shown.loadFile("starting.html").catch(() => {});
  try {
    await ensureServer();
  } catch (error) {
    if (quitting) return;
    dialog.showErrorBox(`${app.name} could not start`, error.message);
    app.quit();
    return;
  }
  if (quitting) { if (running?.own) await running.stop(); return; }
  if (!shown.isDestroyed()) await shown.loadURL(HOME).catch(() => {});
}

// The page has its own menus. These are what the system expects of any app: without
// the Edit menu, a Mac would not even copy and paste.
function menu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(MAC ? [{ role: "appMenu" }] : []),
    { role: "fileMenu" },                // on a Mac, Close with ⌘W, which the Window menu there lacks
    { role: "editMenu" },
    { label: "View", submenu: [
      { role: "reload" }, { type: "separator" },
      { role: "resetZoom" }, { role: "zoomIn" }, { role: "zoomOut" }, { type: "separator" },
      { role: "togglefullscreen" }, { role: "toggleDevTools" },
    ] },
    { role: "windowMenu" },
  ]));
}

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on("second-instance", () => {
    if (!win) return void openMain();
    if (win.isMinimized()) win.restore();
    win.focus();
  });
  app.whenReady().then(() => {
    // The page copies citations. It needs no camera, place or anything else.
    session.defaultSession.setPermissionRequestHandler((_contents, wanted, answer) => answer(wanted === "clipboard-sanitized-write"));
    if (MAC && !app.isPackaged) app.dock.setIcon(ICON);
    menu();
    openMain();
    app.on("activate", () => { if (!win) openMain(); });
  });
  // A Mac app stays open without a window, and refs goes on following the folders.
  app.on("window-all-closed", () => { if (!MAC) app.quit(); });
  app.on("before-quit", (event) => {
    if (quitting) return;
    quitting = true;
    const stop = running?.own ? running.stop : stopSpawned;
    if (!stop && !starting) return;
    event.preventDefault();
    const done = stop
      ? stop()
      : starting.then((found) => (found?.own ? found.stop() : null), () => stopSpawned?.());
    done.finally(() => app.quit());
  });
}
