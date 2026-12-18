import AppKit

/// The single-key shortcuts of the list (j, k, r, q, …). One handler sees every
/// key press in the main window before the views do, as the page's `keydown`
/// listener does; while you type in a field or the note it stays out of the way.
enum Keys {
    static func install() {
        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in handle(event) ? nil : event }
    }

    private static func handle(_ event: NSEvent) -> Bool {
        let lib = Library.shared
        guard let main = lib.window, let window = main.window, event.window === window, window.attachedSheet == nil,
              Palette.current == nil else { return false }
        // Typing in a field: no shortcuts.
        if let text = window.firstResponder as? NSTextView, text.isEditable { return false }
        let flags = event.modifierFlags.intersection([.command, .control, .option])
        guard flags.isEmpty else { return false }
        if let page = lib.page {
            let named: [UInt16: String] = [125: "down", 126: "up", 36: "return", 76: "return", 53: "esc"]
            let key = named[event.keyCode] ?? event.charactersIgnoringModifiers ?? ""
            if page.key(key) { return true }
            // What else works on a page: the keys that are about the app, and, on
            // a row that is a paper, the keys that are about that paper.
            let always: Set<String> = ["/", "a", "?", "t", "w", ",", "R", "m", "u"]
            let onPaper: Set<String> = ["o", "p", "f", "y", "b", "r", "q", "Q", "n", "1", "2", "3", "4", "#"]
            guard always.contains(key) || (page.currentItem != nil && onPaper.contains(key)) else { return key.count == 1 }
            return run(key)
        }
        switch event.keyCode {
        case 125: lib.select(lib.selected + 1); return true          // ↓
        case 126: lib.select(lib.selected - 1); return true          // ↑
        case 36, 76: lib.act("open"); return true                    // return, enter
        case 53:                                                      // esc
            if WatcherPanel.isOpen { WatcherPanel.close(); return true }
            if !lib.marked.isEmpty { lib.clearMarks(); return true }
            return false
        default: break
        }
        guard let key = event.charactersIgnoringModifiers, key.count == 1 else { return false }
        return run(key)
    }

    /// What a key does. Also called by the menus, so a menu entry and its key
    /// can never do different things.
    @discardableResult
    static func run(_ key: String) -> Bool {
        let lib = Library.shared
        guard let main = lib.window else { return false }
        switch key {
        case "j": lib.select(lib.selected + 1)
        case "k": lib.select(lib.selected - 1)
        case "g": lib.select(0)
        case "G": lib.select(lib.items.count - 1)
        case "/": lib.setAdding(false); main.header.focus()
        case "a": lib.setAdding(true)
        case "o": lib.act("open")
        case ".": rowMenuFromKeys()
        case "p": lib.act("preview")
        case "f": lib.act("reveal")
        case "F", "C":
            let mode = key == "C" ? "copy" : "move"
            if !lib.marked.isEmpty { Actions.batch(mode) }
            else if let path = lib.current?.locations.first?.path { Pickers.folder(for: [path], mode: mode) }
        case "#":
            if !lib.marked.isEmpty { Actions.batch("collect") }
            else if let id = lib.current?.workId { Pickers.collection(for: [id]) }
        case "x":
            guard !lib.items.isEmpty else { return true }
            lib.mark(lib.selected)
            lib.select(lib.selected + 1)
            lib.paintMarks()
        case "u": lib.undoFiling()
        case "y": lib.act("citekey")
        case "b": lib.act("bibtex")
        case "r": lib.act("read")
        case "q": lib.act("queue")
        case "Q":
            guard let item = lib.current, item.workId != nil else { return true }
            // Queue it first (the reason is optional), then ask why.
            if item.isQueued { main.detail.editQueueNote() } else { lib.act("queue") { main.detail.editQueueNote() } }
        case "n": main.detail.focusNote()
        case "1", "2", "3", "4": main.detail.showTab(Int(key)!)
        case "m": lib.toggleScope()
        case "R": lib.rescan()
        case "t": Theme.toggle()
        case "?": HelpPanel.show()
        case "w": WatcherPanel.toggle(from: nil)
        case ",": lib.go(view: "settings")
        default: return false
        }
        return true
    }

    /// The highlighted paper's menu from the keyboard, under its row.
    private static func rowMenuFromKeys() {
        let lib = Library.shared
        guard let list = lib.window?.list, let row = list.row(forItem: lib.selected), let menu = Menus.row(lib.selected) else { return }
        let rect = list.table.rect(ofRow: row)
        menu.popUp(positioning: nil, at: NSPoint(x: rect.minX + 6 * Theme.ch, y: rect.maxY), in: list.table)
    }
}

/// The menu bar. File, Edit, View, Paper, Go and Triage mirror the page's
/// menu bar; they are rebuilt each time they open, from the same builders the
/// right-click menus use.
final class MainMenu: NSObject, NSMenuDelegate {
    static let shared = MainMenu()
    private var builders: [ObjectIdentifier: () -> [Entry?]] = [:]

    func install() {
        let bar = NSMenu()
        let lib = Library.shared

        // The app's own menu.
        let app = NSMenu()
        app.addItem(withTitle: "About refs", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(ActionItem("Settings…") { Library.shared.go(view: "settings") }.with(key: ",", [.command]))
        app.addItem(.separator())
        app.addItem(withTitle: "Hide refs", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = app.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Quit refs", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        add(bar, "refs", app)

        add(bar, "File", dynamic {[
            entry("Add a paper…", key: "a") { Keys.run("a") },
            entry("Batch import…") { lib.go(view: "import") },
            .sep,
            entry("Scan the folders now", key: "R") { Keys.run("R") },
            entry("Folder watcher", key: "w") { Keys.run("w") },
            .sep,
            entry("Bookmarklet…") { NSWorkspace.shared.open(Engine.shared.pageBase.appendingPathComponent("bookmarklet")) },
            entry("Open refs in the browser") { NSWorkspace.shared.open(Engine.shared.pageBase) },
        ]}, extra: { menu in
            menu.addItem(.separator())
            menu.addItem(ActionItem("Save") {
                if let settings = lib.page as? SettingsPage { settings.save() } else { lib.window?.detail.saveNote() }
            }.with(key: "s", [.command]))
            menu.addItem(NSMenuItem(title: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        })

        // Edit: the standard text commands (fields need them), then the list's own.
        add(bar, "Edit", dynamic {[
            entry("Search", key: "/") { Keys.run("/") },
            .sep,
            entry("Tick this row", key: "x", off: lib.items.isEmpty) { Keys.run("x") },
            entry("Clear the ticks", key: "esc", off: lib.marked.isEmpty) { lib.clearMarks() },
            .sep,
            entry("Undo the last filing", key: "u", why: lib.lastFiled > 0 ? nil : "nothing to undo") { Keys.run("u") },
        ]}, before: { menu in
            menu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
            let redo = menu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
            redo.keyEquivalentModifierMask = [.command, .shift]
            menu.addItem(.separator())
            menu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
            menu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
            menu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
            menu.addItem(withTitle: "Select All / Tick Every Row", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
            menu.addItem(.separator())
        })

        add(bar, "View", dynamic {
            let detail = lib.window?.detail
            var entries: [Entry?] = [entry("Show course material", key: "m", ticked: lib.scope == "all") { Keys.run("m") }, .sep]
            for (n, name) in ["overview", "note", "highlights", "record"].enumerated() {
                entries.append(entry("Detail: \(name)", key: String(n + 1), ticked: detail?.currentTab == n + 1) { detail?.showTab(n + 1) })
            }
            entries += [.sep, entry("Dark theme", key: "t", ticked: Theme.isDark) { Keys.run("t") }, .sep]
            entries += Menus.columnToggles()
            entries += [entry("Reset all columns") { lib.window?.list.resetColumns(); lib.setSort(nil) }]
            return entries
        }, extra: { menu in
            // The PDF viewer's zoom (enabled while a PDF window is in front).
            menu.addItem(.separator())
            menu.addItem(withTitle: "Zoom In", action: #selector(PDFWindowController.zoomIn(_:)), keyEquivalent: "+")
            menu.addItem(withTitle: "Zoom Out", action: #selector(PDFWindowController.zoomOut(_:)), keyEquivalent: "-")
            menu.addItem(withTitle: "Fit Width", action: #selector(PDFWindowController.fitWidth(_:)), keyEquivalent: "0")
            menu.addItem(withTitle: "Find in PDF…", action: #selector(PDFWindowController.find(_:)), keyEquivalent: "f")
            let full = menu.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            full.keyEquivalentModifierMask = [.command, .control]
        })

        add(bar, "Paper", dynamic {
            if !lib.marked.isEmpty { return [Entry(label: Menus.batchEntries().0, off: true), .sep] + Menus.batchEntries().1 }
            guard let (title, entries) = Menus.rowEntries(lib.selected) else { return [Entry(label: "no paper is highlighted", off: true)] }
            return [Entry(label: title.count > 60 ? String(title.prefix(59)) + "…" : title, off: true), .sep] + entries
        })

        add(bar, "Go", dynamic {
            let presets = lib.sidebar?["presets"] as? JSONDict ?? [:]
            func view(_ view: String, _ label: String) -> Entry? {
                guard let count = presets[view] as? Int ?? (view == "updates" ? 0 : nil) else { return nil }
                let here = lib.view == view && lib.collection == nil && lib.context == nil && lib.tag == nil
                return entry("\(label)  (\(count))", ticked: here) { lib.go(view: view) }
            }
            return [view("all", "All papers"), view("queue", "Queue"), view("unread", "Unread"), view("reading", "Reading"),
                    view("skimmed", "Skimmed"), view("read", "Read"), view("wanted", "No pdf yet"), .sep,
                    entry("First row", key: "g", off: lib.items.isEmpty) { Keys.run("g") },
                    entry("Last row", key: "G", off: lib.items.isEmpty) { Keys.run("G") }]
        })

        add(bar, "Triage", dynamic {
            let presets = lib.sidebar?["presets"] as? JSONDict ?? [:]
            func count(_ key: String) -> Int { presets[key] as? Int ?? 0 }
            func view(_ view: String, _ label: String, _ n: Int?) -> Entry? {
                guard let n else { return nil }
                let here = lib.view == view && lib.collection == nil && lib.context == nil && lib.tag == nil
                return entry("\(label)  (\(n))", ticked: here) { lib.go(view: view) }
            }
            return [view("triage", "Everything", count("review") + count("renames") + count("copies")), .sep,
                    view("review", "Needs review", count("review")), view("updates", "Published since", count("updates")),
                    view("renames", "Renames", count("renames")), view("copies", "Copies", count("copies")),
                    view("downloads", "Downloads", presets["downloads"] as? Int), view("inbox", "Inbox", presets["inbox"] as? Int),
                    count("unprocessed") > 0 ? view("unprocessed", "Not identified", count("unprocessed")) : nil]
        })

        let windowMenu = NSMenu()
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowMenu.addItem(.separator())
        windowMenu.addItem(ActionItem("Library") { (NSApp.delegate as? AppDelegate)?.showMain() }.with(key: "1", [.command]))
        add(bar, "Window", windowMenu)
        NSApp.windowsMenu = windowMenu

        add(bar, "Help", dynamic {[
            entry("Keys and search filters", key: "?") { HelpPanel.show() },
            entry("Bookmarklet…") { NSWorkspace.shared.open(Engine.shared.pageBase.appendingPathComponent("bookmarklet")) },
        ]})
        NSApp.mainMenu = bar
    }

    private func add(_ bar: NSMenu, _ title: String, _ menu: NSMenu) {
        menu.title = title
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.submenu = menu
        bar.addItem(item)
    }

    /// A menu rebuilt from `build` each time it opens; `before` and `extra`
    /// add fixed items (with real key equivalents) above and below.
    private func dynamic(_ build: @escaping () -> [Entry?]) -> NSMenu {
        let menu = NSMenu()
        menu.delegate = self
        builders[ObjectIdentifier(menu)] = build
        return menu
    }

    private var fixedBefore: [ObjectIdentifier: [NSMenuItem]] = [:]
    private var fixedAfter: [ObjectIdentifier: [NSMenuItem]] = [:]

    private func add(_ bar: NSMenu, _ title: String, _ menu: NSMenu, before: ((NSMenu) -> Void)? = nil, extra: ((NSMenu) -> Void)? = nil) {
        for (maker, keep) in [(before, true), (extra, false)] {
            guard let maker else { continue }
            let holder = NSMenu()
            maker(holder)
            let items = holder.items
            holder.removeAllItems()
            if keep { fixedBefore[ObjectIdentifier(menu)] = items } else { fixedAfter[ObjectIdentifier(menu)] = items }
        }
        rebuild(menu)
        add(bar, title, menu)
    }

    private func rebuild(_ menu: NSMenu) {
        let id = ObjectIdentifier(menu)
        guard let build = builders[id] else { return }
        Menus.fill(menu, build())
        for (n, item) in (fixedBefore[id] ?? []).enumerated() { menu.insertItem(item, at: n) }
        for item in fixedAfter[id] ?? [] { menu.addItem(item) }
        // Fixed items go through the responder chain, so they enable themselves.
        menu.autoenablesItems = true
        for item in menu.items where item is ActionItem { item.target = item }
    }

    func menuNeedsUpdate(_ menu: NSMenu) { rebuild(menu) }
}

extension NSMenuItem {
    /// A real key equivalent (with modifiers): these are bound by the menu.
    func with(key: String, _ modifiers: NSEvent.ModifierFlags) -> NSMenuItem {
        keyEquivalent = key
        keyEquivalentModifierMask = modifiers
        return self
    }
}
