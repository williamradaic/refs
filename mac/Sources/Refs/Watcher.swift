import AppKit

/// Following the engine's folder watcher: a PDF saved into the library folder
/// in Finder is read and renamed on its own. Every few seconds, ask whether
/// anything changed and reload the list if so, keeping the highlighted row.
/// Not while you are typing, so the list never shifts under you; it catches up
/// afterwards. Nothing is asked while the app is in the background.
final class Watcher {
    static let shared = Watcher()
    private(set) var status: JSONDict?
    private var seenGeneration: Int?
    private var noticeDismissed: Int?        // the size of the held batch you said "not now" to
    private var timer: Timer?
    private var asking = false

    func start() {
        check()
        schedule(5)
        NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
            self?.check()
        }
    }

    private func schedule(_ seconds: TimeInterval) {
        guard timer?.timeInterval != seconds else { return }
        timer?.invalidate()
        let made = Timer(timeInterval: seconds, repeats: true) { [weak self] _ in self?.check() }
        made.tolerance = seconds * 0.2
        RunLoop.main.add(made, forMode: .common)
        timer = made
    }

    func check() {
        // In the background nothing is asked, except the first time (so the chip never stays blank).
        guard NSApp.isActive || status == nil, !asking else { return }
        asking = true
        Task { @MainActor in
            defer { self.asking = false }
            let lib = Library.shared
            guard let status = try? await Engine.shared.get("api/changes"), !status.isEmpty else {
                self.status = nil
                lib.window?.header.setWatch(dot: "○", "no answer", dotColor: Theme.bad, textColor: Theme.bad, tip: "the refs engine does not answer", progress: nil, busy: false)
                WatcherPanel.refresh()
                return
            }
            self.status = status
            self.renderNotice(status)
            self.renderChip(status)
            WatcherPanel.refresh()
            // Every 5 s; every second while a pass runs or the panel is open.
            let busy = status["progress"] is JSONDict || status["pending"] as? Bool == true || WatcherPanel.isOpen
            self.schedule(busy ? 1 : 5)
            let generation = status["generation"] as? Int ?? 0
            guard let seen = self.seenGeneration else { self.seenGeneration = generation; return }
            guard generation != seen else { return }
            if let text = lib.window?.window?.firstResponder as? NSTextView, text.isEditable { return }
            guard Palette.current == nil else { return }
            self.seenGeneration = generation
            if let message = status["message"] as? String, !message.isEmpty { lib.say(message, 8) }
            lib.loadSidebar()
            lib.search(keep: lib.current?.id)
        }
    }

    /// A large batch of new PDFs waits for your OK; the monthly limit can stop
    /// reading. Both are said on the bottom line until dealt with.
    private func renderNotice(_ status: JSONDict) {
        let footer = Library.shared.window?.footer
        if let held = status["held"] as? JSONDict, let pdfs = held["pdfs"] as? Int, noticeDismissed != pdfs {
            let dollars = (held["dollars"] as? NSNumber)?.doubleValue ?? 0
            let cost = dollars < 0.01 ? "under $0.01" : String(format: "about $%.2f", dollars)
            footer?.setNotice("\(pdfs) new PDFs to read (\(cost)):", buttons: [
                ("read them", {
                    Task { @MainActor in
                        await Engine.shared.post("api/read/approve")
                        footer?.setNotice("", buttons: [])
                        Library.shared.say("reading the new PDFs in the background …", 8)
                    }
                }),
                ("not now", { [weak self] in
                    self?.noticeDismissed = pdfs
                    footer?.setNotice("", buttons: [])
                }),
            ])
        } else if status["limit_reached"] as? Bool == true {
            footer?.setNotice("this month's reading limit is reached; new PDFs wait.", buttons: [
                ("raise it", { Library.shared.go(view: "settings") }),
            ])
        } else {
            footer?.setNotice("", buttons: [])
        }
    }

    private func renderChip(_ status: JSONDict) {
        guard let header = Library.shared.window?.header else { return }
        if status["watching"] as? Bool != true {
            header.setWatch(dot: "○", "not watching", dotColor: Theme.faint,
                            tip: "this refs does not follow your folders (--no-watch, or another refs already does)", progress: nil, busy: false)
        } else if let p = status["progress"] as? JSONDict {
            let stage = p["stage"] as? String ?? ""
            let (done, total) = (p["done"] as? Int ?? 0, p["total"] as? Int ?? 0)
            let counted = total > 0 && ["scanning", "reading"].contains(stage)
            let file = (p["file"] as? String).map { ($0 as NSString).lastPathComponent + "\n" } ?? ""
            header.setWatch(dot: "◐", "\(stage)\(counted ? " \(done)/\(total)" : " …")", dotColor: Theme.accent, textColor: Theme.accent,
                            tip: file + "click for details (w)", progress: counted ? min(1, CGFloat(done) / CGFloat(total)) : nil, busy: true)
        } else if status["pending"] as? Bool == true {
            header.setWatch(dot: "◌", "changes seen", dotColor: Theme.ok, tip: "waiting for the folders to settle, then a pass runs", progress: nil, busy: false)
        } else {
            let roots = (status["roots"] as? [String] ?? []).joined(separator: ", ")
            let last = (status["last_pass"] as? String).map { "; last pass \(String($0.dropFirst(11).prefix(5)))" } ?? ""
            header.setWatch(dot: "●", "watching", dotColor: Theme.ok, tip: "following \(roots)\(last)\nclick for details (w)", progress: nil, busy: false)
        }
    }
}

/// The watcher's details: what it follows, what it is doing now, what it did.
enum WatcherPanel {
    private static var popover: NSPopover?
    private static let view = RichView(inset: NSSize(width: 16, height: 12))

    static var isOpen: Bool { popover?.isShown ?? false }

    static func toggle(from anchor: NSView?) {
        if isOpen { close(); return }
        guard let anchor = anchor ?? Library.shared.window?.header else { return }
        let made = NSPopover()
        made.behavior = .transient
        let controller = NSViewController()
        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 520, height: 360))
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.documentView = view
        controller.view = scroll
        made.contentViewController = controller
        made.contentSize = scroll.frame.size
        popover = made
        refresh()
        made.show(relativeTo: anchor.bounds, of: anchor, preferredEdge: .maxY)
        Watcher.shared.check()
    }

    static func close() { popover?.close() }

    private static func span(_ seconds: Double) -> String {
        if seconds < 1 { return "under 1 s" }
        let s = Int(seconds.rounded())
        if s < 60 { return "\(s) s" }
        if s < 3600 { return "\(s / 60) min\(s % 60 > 0 ? " \(s % 60) s" : "")" }
        return "\(s / 3600) h \(Int((Double(s % 3600) / 60).rounded())) min"
    }

    private static func clock(_ at: Double) -> String {
        let format = DateFormatter()
        format.dateFormat = "HH:mm"
        return format.string(from: Date(timeIntervalSince1970: at))
    }

    static func refresh() {
        guard isOpen || popover != nil else { return }
        let r = Rich()
        defer { view.set(r.trimmed()) }
        guard let s = Watcher.shared.status else { r.add("The refs engine does not answer."); return }
        r.label("Watcher", first: true)
        guard s["watching"] as? Bool == true else {
            r.add("Not watching. This refs was started with --no-watch, or another refs (the login service) already follows your folders. R rescans by hand.")
            return
        }
        let reads = ["all": "reads every new PDF", "dump": "reads new PDFs in \(Library.shared.dump)", "none": "reads nothing on its own"][s["auto_process"] as? String ?? ""] ?? ""
        r.add("following \((s["roots"] as? [String] ?? []).joined(separator: ", ")); \(reads)").nl()
        r.label("Now")
        let now = (s["now"] as? NSNumber)?.doubleValue ?? Date().timeIntervalSince1970
        if let p = s["progress"] as? JSONDict {
            let stage = p["stage"] as? String ?? ""
            let names = ["scanning": "scanning folders", "indexing": "updating the search index", "reading": "reading with Claude", "filing": "filing and renaming"]
            let (done, total) = (p["done"] as? Int ?? 0, p["total"] as? Int ?? 0)
            let counted = total > 0 && ["scanning", "reading"].contains(stage)
            let took = (p["since"] as? NSNumber).map { now - $0.doubleValue } ?? 0
            var timing = "\(span(took)) so far"
            if counted, done >= 2 { timing += ", about \(span(took / Double(done) * Double(total - done))) left" }
            r.add("\(names[stage] ?? stage)\(counted ? ": \(done) of \(total)" : " …") ").dim("· \(timing)").nl()
            if let file = p["file"] as? String { r.add((file as NSString).lastPathComponent, Theme.accent).nl().dim(file).nl() }
            if let began = (s["pass_started"] as? NSNumber)?.doubleValue { r.dim("this pass began at \(clock(began))").nl() }
        } else if s["pending"] as? Bool == true {
            r.add("changes seen; a pass starts once the folders are quiet for a few seconds").nl()
        } else {
            var line = "idle"
            if let last = s["last_pass"] as? String {
                line += "; last pass at \(String(last.dropFirst(11).prefix(5)))"
                if let took = (s["last_pass_seconds"] as? NSNumber)?.doubleValue { line += ", took \(span(took))" }
            }
            r.add(line).nl()
        }
        r.label("Recent")
        let recent = s["recent"] as? [JSONDict] ?? []
        if recent.isEmpty { r.dim("nothing yet since refs started"); return }
        let outcomes = ["read": ("■", "read"), "review": ("◧", "review"), "failed": ("✗", "failed"), "skipped": ("·", "skipped"), "scan": ("~", "folders")]
        for e in recent {
            let outcome = e["outcome"] as? String ?? ""
            let (glyph, word) = outcomes[outcome] ?? ("·", outcome)
            let color = outcome == "failed" ? Theme.bad : outcome == "review" ? Theme.warn : outcome == "read" ? Theme.ok : Theme.dim
            r.para(indent: 17 * Theme.ch)
            r.dim(((e["at"] as? NSNumber).map { clock($0.doubleValue) } ?? "").padding(toLength: 6, withPad: " ", startingAt: 0))
            r.add("\(glyph) \(word)".padding(toLength: 11, withPad: " ", startingAt: 0), color)
            r.add(e["text"] as? String ?? "").nl()
            if let path = e["path"] as? String { r.dim(path).nl() }
            if let from = e["renamed_from"] as? String { r.dim("renamed from \((from as NSString).lastPathComponent)").nl() }
            if let issues = e["issues"] as? [String], !issues.isEmpty { r.add("! " + issues.joined(separator: "; "), Theme.warn).nl() }
        }
    }
}
