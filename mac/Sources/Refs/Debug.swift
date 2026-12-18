import AppKit

/// A small script runner for checking the app without a person at it (and
/// without screen-recording permission): REFS_SCRIPT holds steps separated by
/// ";", run in order once the library has loaded.
///
///   wait:400            pause, in milliseconds
///   key:j               what pressing a key in the list does (Keys.run)
///   go:collection=bets  choose in the sidebar (view=, collection=, context=, tag=)
///   query:taxes         type in the search bar
///   shot:/tmp/a.png     save the main window's contents as a PNG
///   shotkey:/tmp/b.png  the same for the window that has the keyboard
///   shotframe:/tmp/c.png  the main window with its title bar buttons;  lights  prints where they sit
///   size:1400x900       resize the main window
///   press:j             a real key press, sent through the app's event queue
///                       (also press:return, press:esc, press:up, press:down, press:tab)
///   type:some words     text into whatever has the keyboard
///   menu:Go>Queue       choose a menu bar entry (matched by the start of its title)
///   state               print what is shown (for checking from a terminal)
///   activate            bring the app to the front (a background app is scheduled more lazily)
///   dump:row            print a menu's entries (also dump:side=bets, dump:column=title)
///   form:project        open the new-collection sheet;  web:settings  open a web screen (webstate prints it)
///   pdfs                print the PDF windows that are open
///   quit
enum DebugScript {
    static func runIfAsked() {
        guard let script = ProcessInfo.processInfo.environment["REFS_SCRIPT"], !script.isEmpty else { return }
        // How long each load of the list takes, from asking the engine to rows on screen.
        let started = ProcessInfo.processInfo.systemUptime
        var last = started
        Library.shared.onListed = { count, drawing in
            let now = ProcessInfo.processInfo.systemUptime
            print(String(format: "listed %d items in %.0f ms (drawing: %.1f ms)", count, (now - last) * 1000, drawing))
            last = now
        }
        let steps = script.split(separator: ";").map { $0.trimmingCharacters(in: .whitespaces) }
        Task { @MainActor in
            for step in steps {
                let parts = step.split(separator: ":", maxSplits: 1).map(String.init)
                let argument = parts.count > 1 ? parts[1] : ""
                let lib = Library.shared
                if parts[0] == "query" || parts[0] == "go" { last = ProcessInfo.processInfo.systemUptime }
                switch parts[0] {
                case "wait": try? await Task.sleep(nanoseconds: UInt64(Double(argument) ?? 300) * 1_000_000)
                case "key": Keys.run(argument)
                case "go":
                    let pair = argument.split(separator: "=", maxSplits: 1).map(String.init)
                    guard pair.count == 2 else { break }
                    switch pair[0] {
                    case "collection": lib.go(collection: pair[1])
                    case "context": lib.go(context: pair[1])
                    case "tag": lib.go(tag: pair[1])
                    default: lib.go(view: pair[1])
                    }
                case "query":
                    lib.query = argument
                    lib.window?.header.setQuery(argument)
                    lib.search()
                case "mark": lib.mark(Int(argument) ?? 0, on: true); lib.paintMarks()
                case "act": lib.act(argument)
                case "size":
                    let wh = argument.split(separator: "x").compactMap { Double($0) }
                    if wh.count == 2, let window = lib.window?.window {
                        window.setFrame(NSRect(x: window.frame.minX, y: window.frame.minY, width: wh[0], height: wh[1]), display: true)
                    }
                case "press": press(argument)
                case "type": (NSApp.keyWindow?.firstResponder as? NSTextView)?.insertText(argument, replacementRange: NSRange(location: NSNotFound, length: 0))
                case "menu": chooseMenu(argument.split(separator: ">").map(String.init))
                case "state":
                    let item = lib.current
                    print("state view=\(lib.view) collection=\(lib.collection ?? "-") query=[\(lib.query)] items=\(lib.items.count) "
                          + "selected=\(lib.selected) marked=\(lib.marked.count) current=\(item?.citekey ?? "-") read=\(item?.readStatus ?? "-") "
                          + "queued=\(item?.isQueued ?? false) tab=\(lib.window?.detail.currentTab ?? 0) adding=\(lib.adding) "
                          + "key=\(NSApp.keyWindow?.title ?? "-") responder=\(NSApp.keyWindow?.firstResponder.map { String(describing: type(of: $0)) } ?? "-")")
                case "dump":                // the entries of a menu: dump:row, dump:side=bets, dump:column=title
                    let pair = argument.split(separator: "=", maxSplits: 1).map(String.init)
                    var menu: NSMenu?
                    if pair[0] == "row" { menu = Menus.row(lib.selected) }
                    else if pair[0] == "column", pair.count > 1 { menu = Menus.column(pair[1]) }
                    else if pair[0] == "side", pair.count > 1, let side = lib.window?.sidebar {
                        let row = side.rows.first { if case let .nav(_, _, .collection(name, _), _, _, _) = $0 { return name == pair[1] } else { return false } }
                        menu = row.flatMap { Menus.sidebar($0, in: side) }
                    }
                    print("menu \(argument): " + (menu?.items.map { $0.isSeparatorItem ? "|" : ($0.isEnabled ? "" : "(off) ") + $0.title + ($0.badge.map { _ in " ⌨" } ?? "") }.joined(separator: " ; ") ?? "none"))
                case "activate": NSApp.activate(ignoringOtherApps: true)      // bring the app to the front, as in real use
                case "web": WebWindowController.show(view: argument)
                case "webstate": print("web \(await WebWindowController.describe())")
                case "form": CollectionForm.show(kind: argument.isEmpty ? "project" : argument)
                case "pdfs": print("pdfs \(PDFWindowController.summary)")
                case "dropplan": print("dropplan \(lib.window?.sidebar.dropPlan(argument) ?? "")")
                case "sidemove":            // sidemove:project=thesis@12 — as a drop of thesis at row 12 would
                    let pair = argument.split(separator: "=", maxSplits: 1).map(String.init)
                    let what = pair.count > 1 ? pair[1].split(separator: "@").map(String.init) : []
                    if what.count == 2, let row = Int(what[1]) { print("sidemove \(lib.window?.sidebar.move(what[0], in: pair[0], toRow: row) ?? false)") }
                case "sideorder": print("sideorder \(lib.window?.sidebar.groupOrder(argument) ?? [])")
                case "frames": print("frames \(lib.window?.detail.frames ?? "")")
                case "lights": print("lights \(lib.window?.trafficLights ?? "")")
                case "shotframe": snapshot(lib.window?.window, to: argument, frame: true)      // with the title bar's buttons
                case "shotsheet": snapshot(lib.window?.window?.attachedSheet, to: argument)
                case "shot": snapshot(lib.window?.window, to: argument)
                case "shotkey": snapshot(NSApp.keyWindow, to: argument)
                case "quit":                // a sheet left open would hold a normal quit back
                    fflush(stdout)
                    exit(0)
                default: break
                }
            }
        }
    }

    /// A key press as the keyboard would send it: through the app's event
    /// queue, so the key handler and the responders see it as they would a real one.
    private static func press(_ key: String) {
        let named: [String: (UInt16, String)] = ["return": (36, "\r"), "esc": (53, "\u{1b}"), "tab": (48, "\t"),
                                                 "up": (126, "\u{F700}"), "down": (125, "\u{F701}"), "space": (49, " ")]
        var flags: NSEvent.ModifierFlags = []
        var name = key
        if name.hasPrefix("cmd+") { flags.insert(.command); name.removeFirst(4) }
        if name.hasPrefix("shift+") { flags.insert(.shift); name.removeFirst(6) }
        let (code, characters) = named[name] ?? (0, name)
        // Another app may hold the keyboard (the app was started in the background): the main window then.
        guard let window = NSApp.keyWindow ?? Library.shared.window?.window else { print("press: no window"); return }
        for type in [NSEvent.EventType.keyDown, .keyUp] {
            if let event = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: flags, timestamp: ProcessInfo.processInfo.systemUptime,
                                            windowNumber: window.windowNumber, context: nil, characters: characters,
                                            charactersIgnoringModifiers: characters, isARepeat: false, keyCode: code) {
                NSApp.postEvent(event, atStart: false)
            }
        }
    }

    private static func chooseMenu(_ path: [String]) {
        var menu = NSApp.mainMenu
        for (depth, title) in path.enumerated() {
            menu?.update()
            if let delegate = menu?.delegate, let menu { delegate.menuNeedsUpdate?(menu) }
            guard let item = menu?.items.first(where: { $0.title.hasPrefix(title) }) else { print("menu: no \(title)"); return }
            if depth == path.count - 1 {
                print("menu: \(item.title) enabled=\(item.isEnabled)")
                if let at = menu?.index(of: item) { menu?.performActionForItem(at: at) }
            } else { menu = item.submenu }
        }
    }

    private static func snapshot(_ window: NSWindow?, to path: String, frame: Bool = false) {
        guard let view = frame ? window?.contentView?.superview : window?.contentView else { return }
        view.layoutSubtreeIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
        view.cacheDisplay(in: view.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
}
