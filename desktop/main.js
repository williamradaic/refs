// refs in a window of its own (Electron). The page is the one `refs serve` gives a
// browser; this file only starts the server, opens windows and sends links where they belong.

const { app, BrowserWindow, Menu, dialog, nativeTheme, session, shell } = require("electron");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { link } = require("./link.js");
const { placeOf } = require("./links.js");
const server = require("./server.js");

const MAC = process.platform === "darwin";
const ICON = path.join(__dirname, "icon.png");
// REFS_DESKTOP_URL shows a server that is already running, such as tests/demo.py.
const HOME = process.env.REFS_DESKTOP_URL || server.HOME;

// Where refs writes what it says: on a Mac the login service's log, which `refs doctor` names.
const LOG = MAC && !process.env.REFS_DESKTOP_DATA ? path.join(os.homedir(), "Library/Logs/refs.log") : null;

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
let serving = null;                      // the promise of server.start
let running = null;                      // what it gave
let quitting = false;

const boundsFile = () => path.join(app.getPath("userData"), "window.json");

function savedBounds() {
  try {
    const { width, height, x, y } = JSON.parse(fs.readFileSync(boundsFile(), "utf8"));
    if ([width, height, x, y].every(Number.isFinite)) return { width, height, x, y };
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
  contents.on("will-navigate", (event) => {
    if (placeOf(event.url, HOME) !== "stay") { event.preventDefault(); follow(event.url); }
  });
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
    const bar = () => {
      contents.insertCSS(MAC_BAR);
      contents.executeJavaScript(`document.documentElement.toggleAttribute("data-fullscreen", ${shown.isFullScreen()})`);
    };
    contents.on("dom-ready", bar);
    for (const change of ["enter-full-screen", "leave-full-screen"]) {
      shown.on(change, () => contents.executeJavaScript(
        `document.documentElement.toggleAttribute("data-fullscreen", ${shown.isFullScreen()})`));
    }
  }
  shown.on("close", () => {
    try { fs.writeFileSync(boundsFile(), JSON.stringify(shown.getNormalBounds())); } catch { /* only a convenience */ }
  });
  shown.on("closed", () => { if (win === shown) win = null; });

  if (!running) await shown.loadFile("starting.html");
  if (await serve() && !shown.isDestroyed()) await shown.loadURL(HOME).catch(() => {});
}

// Starts refs, once. It goes on without a window, following the folders. False: no refs, and the app quits.
async function serve() {
  serving ??= server.start({ resources: app.isPackaged ? process.resourcesPath : null, home: HOME,
                             log: LOG ?? path.join(app.getPath("userData"), "refs.log") });
  try {
    running = await serving;
  } catch (error) {
    if (!quitting) {
      quitting = true;
      dialog.showErrorBox(`${app.name} could not start`, error.message);
      app.quit();
    }
    return false;
  }
  return !quitting;
}

function showMain() {
  if (!win) return openMain();
  if (win.isMinimized()) win.restore();
  win.focus();
}

// Opens one of the page's own windows (About, Settings) from the system's menu.
async function inPage(file, open) {
  await showMain();
  await win?.webContents.executeJavaScript(`import("/static/js/${file}").then((it) => { it.${open}(); })`).catch(() => {});
}

function openAtLogin(wanted) {
  app.setLoginItemSettings({ openAtLogin: wanted });
  const { status } = app.getLoginItemSettings();
  if (wanted && status === "requires-approval") {
    dialog.showMessageBoxSync({ message: `Allow ${app.name} in System Settings`, detail: `macOS asks you to turn ${app.name} on under General, Login Items & Extensions.` });
    shell.openExternal("x-apple.systempreferences:com.apple.LoginItems-Settings.extension").catch(() => {});
  } else if (wanted !== app.getLoginItemSettings().openAtLogin) {
    dialog.showErrorBox("macOS did not change this", `You can add ${app.name} yourself in System Settings, General, Login Items & Extensions.`);
  }
  menu();
}

function installCommand() {
  const from = path.join(process.resourcesPath, "bin", "refs"), to = path.join(os.homedir(), ".local/bin/refs");
  if (from.includes("/AppTranslocation/")) {     // macOS runs a downloaded app from a passing place until it is moved
    dialog.showErrorBox("Move the app first", `Drag ${app.name} to the Applications folder, open it from there and try again.`);
    return;
  }
  let done;
  try { done = link(from, to); } catch (error) { dialog.showErrorBox("The command was not installed", error.message); return; }
  if (done === "taken") dialog.showErrorBox("There already is a refs command", `${to} was installed some other way, and was left as it is.`);
  else dialog.showMessageBoxSync({ message: "The refs command is installed", detail: `Type refs in a new Terminal window. If it is not found, add ~/.local/bin to your PATH.` });
}

const appMenu = () => ({ label: app.name, submenu: [
  { label: `About ${app.name}`, click: () => inPage("about.js", "openAbout") },
  { type: "separator" },
  { label: "Settings…", accelerator: "Cmd+,", click: () => inPage("settings.js", "openSettings") },
  { label: "Open at Login", type: "checkbox", enabled: app.isPackaged, checked: app.isPackaged && app.getLoginItemSettings().openAtLogin,
    click: (item) => openAtLogin(item.checked) },
  { label: "Install the refs Command…", enabled: app.isPackaged, click: installCommand },
  { type: "separator" },
  { role: "services" }, { type: "separator" },
  { role: "hide" }, { role: "hideOthers" }, { role: "unhide" }, { type: "separator" },
  { role: "quit" },
] });

// The page has its own menus. These are what the system expects of any app: without
// the Edit menu, a Mac would not even copy and paste.
function menu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(MAC ? [appMenu()] : []),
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
  app.on("second-instance", showMain);
  app.whenReady().then(() => {
    // The page copies citations. It needs no camera, place or anything else.
    session.defaultSession.setPermissionRequestHandler((_contents, wanted, answer) => answer(wanted === "clipboard-sanitized-write"));
    if (MAC && !app.isPackaged) app.dock.setIcon(ICON);
    menu();
    if (MAC) app.on("did-become-active", menu);  // Open at Login may have been changed in System Settings
    // Opened by the Mac at login: refs in the background, and a window when you click the Dock.
    if (MAC && app.getLoginItemSettings().wasOpenedAtLogin) serve();
    else openMain();
    app.on("activate", () => { if (!win) openMain(); });
  });
  // A Mac app stays open without a window, and refs goes on following the folders.
  app.on("window-all-closed", () => { if (!MAC) app.quit(); });
  app.on("before-quit", (event) => {
    if (quitting) return;
    quitting = true;
    if (!serving) return;
    event.preventDefault();              // also while it is still starting
    serving.then((it) => it.stop()).catch(() => {}).finally(() => app.quit());
  });
}
