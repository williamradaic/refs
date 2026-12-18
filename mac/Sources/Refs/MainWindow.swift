import AppKit

/// A text button in the page's manner: blue words, no chrome.
final class LinkButton: NSButton {
    private var handler: (() -> Void)?

    convenience init(_ title: String, color: NSColor = Theme.link, font: NSFont = Theme.font, _ handler: @escaping () -> Void) {
        self.init(frame: .zero)
        self.handler = handler
        isBordered = false
        setButtonType(.momentaryChange)
        focusRingType = .none
        target = self
        action = #selector(fire)
        set(title, color: color, font: font)
    }

    func set(_ title: String, color: NSColor = Theme.link, font: NSFont = Theme.font) {
        attributedTitle = NSAttributedString(string: title, attributes: [.font: font, .foregroundColor: color])
        sizeToFit()
    }

    func set(_ title: NSAttributedString) {
        attributedTitle = title
        sizeToFit()
    }

    @objc private func fire() { handler?() }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .pointingHand) }
}

/// A one-line label in the app's typeface.
func makeLabel(_ text: String = "", color: NSColor = Theme.fg, font: NSFont = Theme.font) -> NSTextField {
    let label = NSTextField(labelWithString: text)
    label.font = font
    label.textColor = color
    label.lineBreakMode = .byTruncatingTail
    label.cell?.usesSingleLineMode = true
    return label
}

// --- the top bar: brand, prompt, search, count, the watcher ------------------------------

final class HeaderBar: Fill, NSTextFieldDelegate {
    static let height: CGFloat = 36
    /// Where the bar's own contents start, past the traffic lights.
    static let lightsWidth: CGFloat = 84
    private let brand = LinkButton("refs", color: Theme.fg, font: Theme.bold) { Library.shared.goHome() }
    private let prompt = makeLabel("/", color: Theme.accent, font: Theme.bold)
    let field = NSTextField()
    private let count = makeLabel(color: Theme.dim)
    private var watch: LinkButton!
    private let progress = Fill(Theme.ok)
    private var typing: DispatchWorkItem?
    private var progressShare: CGFloat? = nil
    private var progressShown = false

    private static let searchHint = "search   #220a   author:smith   tag:theory   year:2019"
    private static let addHint = "add a paper: a URL, DOI, arXiv id or NBER number, then Enter; #220a puts it in a course (Tab completes)"

    init() {
        super.init(Theme.bar, rule: .maxY)
        watch = LinkButton("○ …", color: Theme.dim) { WatcherPanel.toggle(from: self.watch) }
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.font = Theme.font
        field.textColor = Theme.fg
        field.delegate = self
        field.cell?.usesSingleLineMode = true
        field.cell?.isScrollable = true
        setHint(HeaderBar.searchHint)
        for view in [brand, prompt, field, count, watch!, progress] as [NSView] { addSubview(view) }
        progress.isHidden = true
        brand.toolTip = "all papers"
    }
    required init?(coder: NSCoder) { fatalError() }

    private func setHint(_ text: String) {
        field.placeholderAttributedString = NSAttributedString(string: text, attributes: [.font: Theme.font, .foregroundColor: Theme.faint])
    }

    // The bar is the window's title bar too: empty parts of it drag the window.
    override var mouseDownCanMoveWindow: Bool { true }

    override func layout() {
        super.layout()
        let h = bounds.height
        func place(_ view: NSView, x: CGFloat, width: CGFloat) {
            let size = view.fittingSize
            view.frame = NSRect(x: x, y: floor((h - size.height) / 2), width: width, height: size.height)
        }
        // Room for the window's close, minimise and zoom buttons; in full screen there are none.
        var x: CGFloat = window?.styleMask.contains(.fullScreen) == true ? 2 * Theme.ch : HeaderBar.lightsWidth
        place(brand, x: x, width: brand.fittingSize.width); x += brand.frame.width + Theme.ch
        place(prompt, x: x, width: prompt.fittingSize.width); x += prompt.frame.width + Theme.ch
        var right = bounds.width - 2 * Theme.ch
        let watchWidth = watch.fittingSize.width
        place(watch, x: right - watchWidth, width: watchWidth); right -= watchWidth + 2 * Theme.ch
        let countWidth = count.fittingSize.width
        place(count, x: right - countWidth, width: countWidth); right -= countWidth + 2 * Theme.ch
        place(field, x: x, width: max(60, right - x))
        let share = progressShare ?? 1
        progress.frame = NSRect(x: 0, y: h - 2, width: bounds.width * share, height: 2)
    }

    func setCount(_ text: String) { count.stringValue = text; needsLayout = true }
    func setQuery(_ text: String) { field.stringValue = text }
    func focus() { window?.makeFirstResponder(field); field.currentEditor()?.selectAll(nil) }

    func setAdding(_ on: Bool, prefill: String = "") {
        prompt.stringValue = on ? "+" : "/"
        field.stringValue = on ? prefill : Library.shared.query
        setHint(on ? HeaderBar.addHint : HeaderBar.searchHint)
        if on {
            window?.makeFirstResponder(field)
            // A prefilled "#name " waits for the link in front of it.
            if prefill.hasPrefix("#") { field.currentEditor()?.selectedRange = NSRange(location: 0, length: 0) }
            else { field.currentEditor()?.selectedRange = NSRange(location: (prefill as NSString).length, length: 0) }
        }
        needsLayout = true
    }

    /// The watcher's chip: a dot that carries the colour, then a few quiet
    /// words; a thin bar along the bottom edge while a pass runs.
    func setWatch(dot: String, _ text: String, dotColor: NSColor, textColor: NSColor = Theme.dim, tip: String, progress share: CGFloat?, busy: Bool) {
        let title = NSMutableAttributedString(string: dot + " ", attributes: [.font: Theme.font, .foregroundColor: dotColor])
        title.append(NSAttributedString(string: text, attributes: [.font: Theme.font, .foregroundColor: textColor]))
        watch.set(title)
        watch.toolTip = tip
        progressShare = share
        progress.isHidden = !busy
        needsLayout = true
    }

    private func blur() { window?.makeFirstResponder(Library.shared.window?.list.table) }

    func controlTextDidChange(_ note: Notification) {
        let lib = Library.shared
        guard !lib.adding else { return }
        lib.query = field.stringValue.trimmingCharacters(in: .whitespaces)
        // A search typed on a page (settings, a triage queue) is a search of the papers.
        if lib.page != nil, !lib.query.isEmpty { lib.view = "all"; lib.leavePage(); lib.window?.sidebar.mark() }
        typing?.cancel()
        // Wait for a short pause in typing (the page waits 120 ms; the app redraws
        // faster, so it can afford to ask sooner).
        let work = DispatchWorkItem { lib.search() }
        typing = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.07, execute: work)
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        let lib = Library.shared
        switch selector {
        case #selector(NSResponder.cancelOperation(_:)):
            if lib.adding { lib.setAdding(false) }
            else if !field.stringValue.isEmpty { field.stringValue = ""; lib.query = ""; lib.search() }
            blur()
            return true
        case #selector(NSResponder.insertNewline(_:)):
            if !lib.adding {
                typing?.cancel()
                lib.query = field.stringValue.trimmingCharacters(in: .whitespaces)
                blur()
                if !lib.query.isEmpty { lib.search(ask: "auto") } else { lib.search() }
                return true
            }
            let queue = NSApp.currentEvent?.modifierFlags.contains(.shift) ?? false
            let typed = field.stringValue
            blur()
            lib.add(typed, queue: queue)
            return true
        case #selector(NSResponder.insertTab(_:)):
            guard lib.adding else { blur(); return true }
            completeCollection(textView)
            return true
        case #selector(NSResponder.moveDown(_:)):
            blur()
            return true
        default:
            return false
        }
    }

    /// Tab after "#22" completes a collection: this term's courses first.
    private func completeCollection(_ editor: NSTextView) {
        let value = field.stringValue
        guard let hash = value.lastIndex(of: "#") else { return }
        let fragment = String(value[value.index(after: hash)...])
        guard !fragment.contains(where: \.isWhitespace) else { return }
        Task { @MainActor in
            let lib = Library.shared
            let hits = lib.collectionOrder(await lib.allCollections()).filter { $0.name.hasPrefix(fragment.lowercased()) }
            guard let first = hits.first else {
                lib.say("no collection starts with \(fragment); a new name makes one")
                return
            }
            self.field.stringValue = String(value[...hash]) + first.name + " "
            self.field.currentEditor()?.selectedRange = NSRange(location: (self.field.stringValue as NSString).length, length: 0)
            if hits.count > 1 { lib.say("also: " + hits.dropFirst().prefix(5).map { "#" + $0.name }.joined(separator: " ")) }
        }
    }
}

// --- the bottom line: the keys that work where you are, messages, notices ----------------

final class FooterBar: Fill {
    static let height: CGFloat = 30
    private let keys = KeyHints()
    private let message = makeLabel(color: Theme.accent, font: Theme.foot)
    private let notice = makeLabel(color: Theme.dim, font: Theme.foot)
    private var noticeButtons: [LinkButton] = []
    private var clear: DispatchWorkItem?
    private var keySet = ""

    static let keySets: [String: [(String, String)]] = [
        "list": [("j k", "move"), ("/", "search"), ("⏎", "open"), ("q Q", "queue"), ("r", "status"), ("n", "note"),
                 ("1–4", "tabs"), ("y", "citekey"), ("b", "bibtex"), ("a", "add"), (".", "menu"), ("?", "help")],
        "ticked": [("#", "add to collection"), ("F", "file to"), ("C", "copy to"), ("x", "tick"), ("⌘A", "tick all"),
                   ("esc", "clear ticks"), (".", "menu")],
        "note": [("esc", "save and leave"), ("⌘S", "save")],
    ]

    init() {
        super.init(Theme.bar, rule: .minY)
        for view in [keys, message, notice] as [NSView] { addSubview(view) }
        message.alignment = .right
        drawKeys()
    }
    required init?(coder: NSCoder) { fatalError() }

    override func layout() {
        super.layout()
        let h = bounds.height, pad = 2 * Theme.ch
        var right = bounds.width - pad
        for button in noticeButtons.reversed() {
            let size = button.fittingSize
            button.frame = NSRect(x: right - size.width, y: floor((h - size.height) / 2), width: size.width, height: size.height)
            right -= size.width + 1.5 * Theme.ch
        }
        if !notice.stringValue.isEmpty {
            let size = notice.fittingSize
            notice.frame = NSRect(x: right - size.width, y: floor((h - size.height) / 2), width: size.width, height: size.height)
            right -= size.width + pad
        } else { notice.frame = .zero }
        // The message takes what it needs; the key hints get the rest and are clipped.
        let messageWidth = min(message.fittingSize.width, max(0, right - pad - 120))
        let size = message.fittingSize
        message.frame = NSRect(x: right - messageWidth, y: floor((h - size.height) / 2), width: messageWidth, height: size.height)
        let keysRight = message.stringValue.isEmpty ? right : right - messageWidth - pad
        keys.frame = NSRect(x: pad, y: 0, width: max(0, keysRight - pad), height: h)
    }

    /// Say something on the bottom line; it clears itself after `seconds` (0: stays).
    func say(_ text: String, _ seconds: Double = 4) {
        message.stringValue = text
        message.toolTip = text.isEmpty ? nil : text
        clear?.cancel()
        if seconds > 0, !text.isEmpty {
            let work = DispatchWorkItem { [weak self] in self?.message.stringValue = ""; self?.needsLayout = true }
            clear = work
            DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: work)
        }
        needsLayout = true
    }

    /// The keys that work where you are: the list's everyday keys, the batch
    /// keys while rows are ticked, the note's while you write.
    func drawKeys() {
        let lib = Library.shared
        let editingNote = lib.window?.detail.isEditingNote ?? false
        let set = editingNote ? "note" : lib.page != nil ? "page:\(lib.page!.view)" : lib.marked.isEmpty ? "list" : "ticked"
        guard set != keySet else { return }
        keySet = set
        keys.hints = lib.page != nil && !editingNote ? lib.page!.keys : FooterBar.keySets[set] ?? []
    }

    /// Reading that waits for you: a large batch, or the monthly limit.
    func setNotice(_ text: String, buttons: [(String, () -> Void)]) {
        noticeButtons.forEach { $0.removeFromSuperview() }
        notice.stringValue = text
        noticeButtons = buttons.map { title, run in LinkButton(title, font: Theme.foot, run) }
        noticeButtons.forEach(addSubview)
        needsLayout = true
    }
}

/// The key hints: each key in a thin box, then what it does.
final class KeyHints: NSView {
    var hints: [(String, String)] = [] { didSet { needsDisplay = true } }
    override var isFlipped: Bool { true }
    override func draw(_ dirtyRect: NSRect) {
        var x: CGFloat = 0
        let keyAttrs: [NSAttributedString.Key: Any] = [.font: Theme.foot, .foregroundColor: Theme.fg]
        let textAttrs: [NSAttributedString.Key: Any] = [.font: Theme.foot, .foregroundColor: Theme.dim]
        let lineHeight = ("j" as NSString).size(withAttributes: keyAttrs).height
        let y = floor((bounds.height - lineHeight) / 2)
        let cw = ("0" as NSString).size(withAttributes: keyAttrs).width
        for (keysText, what) in hints {
            for key in keysText.split(separator: " ") {
                let text = String(key) as NSString
                let width = text.size(withAttributes: keyAttrs).width + 1.2 * cw
                let box = NSRect(x: x + 0.5, y: y - 0.5, width: width, height: lineHeight + 1)
                if box.maxX > bounds.width { return }
                Theme.line.setStroke()
                NSBezierPath(rect: box).stroke()
                text.draw(at: NSPoint(x: x + 0.6 * cw, y: y), withAttributes: keyAttrs)
                x += width + 0.3 * cw
            }
            let label = " \(what)" as NSString
            label.draw(at: NSPoint(x: x, y: y), withAttributes: textAttrs)
            x += label.size(withAttributes: textAttrs).width + 1.5 * cw
        }
    }
}

// --- the window ------------------------------------------------------------------------------

final class ThinSplit: NSSplitView {
    override var dividerColor: NSColor { Theme.line }
    override var dividerThickness: CGFloat { 1 }
}

/// The window's content: catches PDFs dropped anywhere on it.
final class RootView: NSView {
    private let overlay = makeLabel("drop the PDF to add it", color: Theme.accent, font: Theme.title)
    private let veil = Fill(Theme.bg.withAlphaComponent(0.88))
    override var isFlipped: Bool { true }

    func prepareDrop() {
        registerForDraggedTypes([.fileURL])
        veil.isHidden = true
        overlay.alignment = .center
        veil.addSubview(overlay)
    }

    private func pdfs(_ info: NSDraggingInfo) -> [URL] {
        let urls = info.draggingPasteboard.readObjects(forClasses: [NSURL.self],
                                                        options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        return urls.filter { $0.pathExtension.lowercased() == "pdf" }
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        // A row dragged out of the list (its own PDF) is not something to add.
        if sender.draggingSource != nil || pdfs(sender).isEmpty { return [] }
        if veil.superview == nil { addSubview(veil) }
        veil.frame = bounds.insetBy(dx: 10, dy: 10)
        let size = overlay.fittingSize
        overlay.frame = NSRect(x: 0, y: (veil.bounds.height - size.height) / 2, width: veil.bounds.width, height: size.height)
        veil.isHidden = false
        return .copy
    }
    override func draggingExited(_ sender: NSDraggingInfo?) { veil.isHidden = true }
    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        veil.isHidden = true
        let files = pdfs(sender)
        guard !files.isEmpty else { return false }
        Library.shared.addFiles(files)
        return true
    }
}

final class MainWindowController: NSWindowController, NSWindowDelegate, NSSplitViewDelegate {
    let header = HeaderBar()
    let footer = FooterBar()
    let sidebar = SidebarView()
    let list = ListView()
    let detail = DetailView()
    private let split = ThinSplit()
    private let root = RootView()

    init() {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 820),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                              backing: .buffered, defer: false)
        window.title = "refs"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 760, height: 420)
        window.backgroundColor = Theme.bg
        window.tabbingMode = .disallowed
        super.init(window: window)
        window.delegate = self

        split.isVertical = true
        split.delegate = self
        split.addArrangedSubview(sidebar)
        split.addArrangedSubview(list)
        split.addArrangedSubview(detail)
        // The list takes the room a resize gives or takes; the side panes keep their width.
        split.setHoldingPriority(.init(260), forSubviewAt: 0)
        split.setHoldingPriority(.init(240), forSubviewAt: 1)
        split.setHoldingPriority(.init(260), forSubviewAt: 2)

        for view in [header, split, footer] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            root.addSubview(view)
        }
        NSLayoutConstraint.activate([
            header.topAnchor.constraint(equalTo: root.topAnchor),
            header.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            header.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            header.heightAnchor.constraint(equalToConstant: HeaderBar.height),
            footer.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            footer.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            footer.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            footer.heightAnchor.constraint(equalToConstant: FooterBar.height),
            split.topAnchor.constraint(equalTo: header.bottomAnchor),
            split.bottomAnchor.constraint(equalTo: footer.topAnchor),
            split.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            split.trailingAnchor.constraint(equalTo: root.trailingAnchor),
        ])
        window.contentView = root
        root.prepareDrop()

        window.center()
        window.setFrameAutosaveName("main")
        // Pane widths: 27 and 50 characters, about as on the page, until dragged (then remembered).
        window.layoutIfNeeded()
        split.setPosition(27 * Theme.ch, ofDividerAt: 0)
        split.setPosition(split.bounds.width - 50 * Theme.ch, ofDividerAt: 1)
        split.autosaveName = "panes"
        placeTrafficLights()
    }
    required init?(coder: NSCoder) { fatalError() }

    func splitView(_ splitView: NSSplitView, constrainMinCoordinate proposed: CGFloat, ofSubviewAt index: Int) -> CGFloat {
        index == 0 ? 14 * Theme.ch : proposed + 30 * Theme.ch
    }
    func splitView(_ splitView: NSSplitView, constrainMaxCoordinate proposed: CGFloat, ofSubviewAt index: Int) -> CGFloat {
        index == 0 ? 60 * Theme.ch : proposed - 24 * Theme.ch
    }
    func splitView(_ splitView: NSSplitView, canCollapseSubview subview: NSView) -> Bool { false }

    /// Every text field of the window types with the accent's caret, as the page's do.
    private lazy var fieldEditor: NSTextView = {
        let editor = NSTextView()
        editor.isFieldEditor = true
        editor.insertionPointColor = Theme.accent
        return editor
    }()
    func windowWillReturnFieldEditor(_ sender: NSWindow, to client: Any?) -> Any? { fieldEditor }

    /// The close, minimise and zoom buttons, centred in the top bar. The bar is
    /// taller than a standard title bar, where AppKit centres them, so they
    /// would sit a few points high. The title bar's own container is made as
    /// tall as the bar and the buttons centred in it, with the same margin on
    /// the left as above and below. AppKit lays the title bar out again when
    /// the window is resized or leaves full screen: this is run again then.
    func placeTrafficLights() {
        guard let window, !window.styleMask.contains(.fullScreen),
              let close = window.standardWindowButton(.closeButton),
              let container = close.superview?.superview else { return }
        let height = HeaderBar.height
        var frame = container.frame
        frame.size.height = height
        frame.origin.y = window.frame.height - height
        container.frame = frame
        close.superview?.frame = container.bounds
        let margin = round((height - close.frame.height) / 2)
        let pitch: CGFloat = 20                      // the system's distance from one button to the next
        for (n, kind) in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton].enumerated() {
            guard let button = window.standardWindowButton(kind) else { continue }
            button.setFrameOrigin(NSPoint(x: margin + 2 + CGFloat(n) * pitch, y: margin))
        }
    }

    func windowDidResize(_ notification: Notification) { placeTrafficLights() }
    func windowDidEnterFullScreen(_ notification: Notification) { header.needsLayout = true }
    func windowDidExitFullScreen(_ notification: Notification) { header.needsLayout = true; placeTrafficLights() }
    func windowDidBecomeMain(_ notification: Notification) { placeTrafficLights() }

    /// The buttons' frames from the top of the window, for the script runner.
    var trafficLights: String {
        guard let window else { return "" }
        return [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton].compactMap { kind -> String? in
            guard let button = window.standardWindowButton(kind) else { return nil }
            let box = button.convert(button.bounds, to: nil)
            return String(format: "x %.0f–%.0f, centre %.1f from the top", box.minX, box.maxX, window.frame.height - box.midY)
        }.joined(separator: " | ") + String(format: " (bar centre %.1f)", HeaderBar.height / 2)
    }

    /// ⌘F in the library is the search bar.
    @objc func find(_ sender: Any?) { Keys.run("/") }

    /// Coming back to the window (from Obsidian, say): show what changed meanwhile.
    func windowDidBecomeKey(_ notification: Notification) {
        placeTrafficLights()
        detail.refreshNoteIfClean()
        Watcher.shared.check()
        if Library.shared.sidebar != nil { Library.shared.loadSidebar() }     // counts that were worked out meanwhile (downloads, inbox)
    }
}
