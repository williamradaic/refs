import AppKit

/// refs for macOS. A native front end on the refs engine: the engine keeps
/// the library (and serves the command line, the agent skill, the folder
/// watcher and the bookmarklet); this app is the window you work in.
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var main: MainWindowController!

    func applicationDidFinishLaunching(_ notification: Notification) {
        Theme.applySavedAppearance()
        MainMenu.shared.install()
        main = MainWindowController()
        Library.shared.window = main
        Keys.install()
        showMain()
        // Started as a bare binary (swift run), nothing brings the app forward; a
        // bundle is activated by the system, or stays behind when asked to (open -g).
        if !Bundle.main.bundlePath.hasSuffix(".app") { NSApp.activate(ignoringOtherApps: true) }
        main.window?.makeFirstResponder(main.list.table)
        main.footer.say("connecting to refs …", 0)

        Task { @MainActor in
            let lib = Library.shared
            guard await Engine.shared.ensureRunning() else {
                self.main.footer.say("the refs engine does not answer at \(Engine.shared.base.absoluteString). Run `refs service install`, or `refs serve`.", 0)
                Watcher.shared.start()
                return
            }
            self.main.footer.say("")
            lib.loadSidebar()
            lib.loadLibraryRoot()
            lib.search()
            Watcher.shared.start()
            DebugScript.runIfAsked()
        }
    }

    func showMain() {
        main.window?.makeKeyAndOrderFront(nil)
    }

    // Closing the window leaves the app in the Dock, as Mail does; a click there brings the library back.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showMain() }
        return true
    }

    /// refs://search?q=… and refs://add?thing=… (for Raycast and scripts), and
    /// PDFs dropped on the Dock icon.
    func application(_ application: NSApplication, open urls: [URL]) {
        let lib = Library.shared
        let files = urls.filter(\.isFileURL)
        if !files.isEmpty { lib.addFiles(files) }
        for url in urls where url.scheme == "refs" {
            let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
            func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
            showMain()
            if url.host == "add", let thing = value("thing") ?? value("add") {
                lib.setAdding(true, prefill: thing)
                lib.say("press Enter to add it")
            } else if let q = value("q") {
                lib.query = q
                main.header.setQuery(q)
                lib.search()
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        // A note still being typed is saved before the app goes.
        if let saving = main?.detail.saveNote() {
            let done = DispatchSemaphore(value: 0)
            Task.detached { await saving.value; done.signal() }
            let limit = Date().addingTimeInterval(2)
            while done.wait(timeout: .now()) == .timedOut, Date() < limit {
                RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.02))
            }
        }
        Engine.shared.stopOwnEngine()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
