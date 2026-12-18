import AppKit

/// One line of a palette's list.
struct Choice {
    var title: String
    var detail = ""
    var value: String
    var create = false         // "+ new …": the value does not exist yet
}

final class KeyPanel: NSPanel {
    override var canBecomeKey: Bool { true }
}

/// A box that takes the keyboard over the window: type, ↑/↓ choose, Enter
/// takes, Esc leaves. It stands in for the page's inline pickers ("add to…",
/// "file to…", "merge into…") and its one-line inputs (a queue reason, a tag).
final class Palette: NSObject, NSTextFieldDelegate, NSTableViewDataSource, NSTableViewDelegate, NSWindowDelegate {
    private(set) static var current: Palette?

    private let panel: KeyPanel
    private let field = NSTextField()
    private let table = NSTableView()
    private let scroll = NSScrollView()
    private let hint = makeLabel(color: Theme.dim)
    private let frameView = Fill(Theme.bg)
    private var choices: [Choice] = []
    private var at = 0
    private var token = 0
    private let source: ((String) async -> [Choice])?
    private let emptyHint: String
    private let tab: ((Choice) -> String?)?
    private let onChoice: ((Choice) -> Void)?
    private let onText: ((String) -> Void)?
    private let allowEmpty: Bool
    private static let width: CGFloat = 640

    /// A one-line question; Enter gives the text typed.
    static func ask(_ prompt: String, initial: String = "", allowEmpty: Bool = false, _ done: @escaping (String) -> Void) {
        Palette(prompt: prompt, initial: initial, source: nil, emptyHint: "", tab: nil, allowEmpty: allowEmpty, onChoice: nil, onText: done).open()
    }

    /// A filter box over a list; `source` gives the choices for what is typed.
    /// `tab` (optional) turns the highlighted choice into new text for the box.
    static func pick(_ prompt: String, emptyHint: String = "nothing matches", source: @escaping (String) async -> [Choice],
                     tab: ((Choice) -> String?)? = nil, done: @escaping (Choice) -> Void) {
        Palette(prompt: prompt, initial: "", source: source, emptyHint: emptyHint, tab: tab, allowEmpty: false, onChoice: done, onText: nil).open()
    }

    private init(prompt: String, initial: String, source: ((String) async -> [Choice])?, emptyHint: String, tab: ((Choice) -> String?)?,
                 allowEmpty: Bool, onChoice: ((Choice) -> Void)?, onText: ((String) -> Void)?) {
        self.source = source
        self.emptyHint = emptyHint
        self.tab = tab
        self.allowEmpty = allowEmpty
        self.onChoice = onChoice
        self.onText = onText
        panel = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: Palette.width, height: 40), styleMask: [.borderless], backing: .buffered, defer: false)
        super.init()
        panel.isFloatingPanel = false
        panel.hasShadow = true
        panel.backgroundColor = Theme.fg                       // a 1px frame in the text colour, as the page's menus have
        panel.delegate = self
        panel.contentView = NSView()
        panel.contentView?.addSubview(frameView)

        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.font = Theme.font
        field.textColor = Theme.fg
        field.stringValue = initial
        field.placeholderAttributedString = NSAttributedString(string: prompt, attributes: [.font: Theme.font, .foregroundColor: Theme.faint])
        field.delegate = self
        field.cell?.usesSingleLineMode = true
        field.cell?.isScrollable = true

        let column = NSTableColumn(identifier: .init("choice"))
        column.resizingMask = .autoresizingMask
        table.addTableColumn(column)
        table.headerView = nil
        table.rowHeight = Theme.rowHeight
        table.intercellSpacing = .zero
        table.backgroundColor = Theme.bg
        table.selectionHighlightStyle = .none
        table.style = .plain
        table.dataSource = self
        table.delegate = self
        table.target = self
        table.action = #selector(clicked)
        table.refusesFirstResponder = true
        scroll.documentView = table
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = false
        for view in [field, scroll, hint] as [NSView] { frameView.addSubview(view) }
    }

    private func open() {
        Palette.current?.close()
        guard let parent = Library.shared.window?.window else { return }
        Palette.current = self
        layout()
        let frame = parent.frame
        panel.setFrameTopLeftPoint(NSPoint(x: frame.midX - Palette.width / 2, y: frame.maxY - min(140, frame.height * 0.2)))
        parent.addChildWindow(panel, ordered: .above)
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(field)
        if !field.stringValue.isEmpty { field.currentEditor()?.selectAll(nil) }
        refresh()
    }

    func close() {
        guard Palette.current === self || panel.isVisible else { return }
        if Palette.current === self { Palette.current = nil }
        panel.delegate = nil
        panel.parent?.removeChildWindow(panel)
        panel.orderOut(nil)
        Library.shared.window?.window?.makeKey()
    }

    func windowDidResignKey(_ notification: Notification) { close() }

    private lazy var fieldEditor: NSTextView = {
        let editor = NSTextView()
        editor.isFieldEditor = true
        editor.insertionPointColor = Theme.accent
        return editor
    }()
    func windowWillReturnFieldEditor(_ sender: NSWindow, to client: Any?) -> Any? { fieldEditor }

    private func layout() {
        let rows = min(choices.count, 14)
        let showHint = source != nil && choices.isEmpty
        let listHeight = CGFloat(rows) * Theme.rowHeight + (showHint ? Theme.rowHeight : 0)
        let height = 38 + (listHeight > 0 ? listHeight + 8 : 0)
        let top = panel.frame.maxY
        panel.setFrame(NSRect(x: panel.frame.minX, y: top - height, width: Palette.width, height: height), display: true)
        frameView.frame = NSRect(x: 1, y: 1, width: Palette.width - 2, height: height - 2)
        let inner = frameView.bounds
        let fieldHeight = field.fittingSize.height
        field.frame = NSRect(x: 2 * Theme.ch, y: 9, width: inner.width - 4 * Theme.ch, height: fieldHeight)
        scroll.frame = NSRect(x: 0, y: 36, width: inner.width, height: CGFloat(rows) * Theme.rowHeight)
        hint.isHidden = !showHint
        hint.frame = NSRect(x: 2 * Theme.ch, y: 38, width: inner.width - 4 * Theme.ch, height: Theme.rowHeight)
    }

    private func refresh() {
        guard let source else { return }
        token += 1
        let mine = token
        let typed = field.stringValue
        Task { @MainActor in
            let found = await source(typed)
            guard mine == self.token else { return }
            self.choices = found
            self.at = min(self.at, max(0, found.count - 1))
            self.hint.stringValue = self.emptyHint
            self.table.reloadData()
            self.layout()
        }
    }

    func controlTextDidChange(_ note: Notification) {
        at = 0
        refresh()
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        switch selector {
        case #selector(NSResponder.moveDown(_:)), #selector(NSResponder.moveUp(_:)):
            guard !choices.isEmpty else { return true }
            at = max(0, min(choices.count - 1, at + (selector == #selector(NSResponder.moveDown(_:)) ? 1 : -1)))
            table.reloadData()
            table.scrollRowToVisible(at)
            return true
        case #selector(NSResponder.insertTab(_:)):
            if choices.indices.contains(at), let text = tab?(choices[at]) {
                field.stringValue = text
                field.currentEditor()?.selectedRange = NSRange(location: (text as NSString).length, length: 0)
                at = 0
                refresh()
            }
            return true
        case #selector(NSResponder.insertNewline(_:)):
            take(at)
            return true
        case #selector(NSResponder.cancelOperation(_:)):
            close()
            return true
        default:
            return false
        }
    }

    private func take(_ index: Int) {
        if source != nil {
            guard choices.indices.contains(index) else { return }
            let choice = choices[index]
            close()
            onChoice?(choice)
        } else {
            let text = field.stringValue.trimmingCharacters(in: .whitespaces)
            guard allowEmpty || !text.isEmpty else { return }
            close()
            onText?(text)
        }
    }

    @objc private func clicked() { if table.clickedRow >= 0 { take(table.clickedRow) } }

    func numberOfRows(in tableView: NSTableView) -> Int { choices.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("choice")
        let cell = tableView.makeView(withIdentifier: id, owner: nil) as? ChoiceCell ?? ChoiceCell()
        cell.identifier = id
        cell.choice = choices[row]
        cell.on = row == at
        return cell
    }
}

final class ChoiceCell: NSView {
    var choice = Choice(title: "", value: "") { didSet { needsDisplay = true } }
    var on = false { didSet { needsDisplay = true } }
    override var isFlipped: Bool { true }
    override func draw(_ dirtyRect: NSRect) {
        if on {
            Theme.sel.setFill()
            bounds.fill()
            Theme.accent.setFill()
            NSRect(x: 0, y: 0, width: 2, height: bounds.height).fill()
        }
        let detailAttrs: [NSAttributedString.Key: Any] = [.font: Theme.font, .foregroundColor: Theme.dim]
        let detailSize = (choice.detail as NSString).size(withAttributes: detailAttrs)
        let right = bounds.width - 2 * Theme.ch
        (choice.detail as NSString).draw(at: NSPoint(x: right - detailSize.width, y: 2), withAttributes: detailAttrs)
        let style = NSMutableParagraphStyle()
        style.lineBreakMode = .byTruncatingMiddle
        (choice.title as NSString).draw(
            in: NSRect(x: 2 * Theme.ch, y: 2, width: max(0, right - detailSize.width - 4 * Theme.ch), height: bounds.height - 2),
            withAttributes: [.font: Theme.font, .foregroundColor: choice.create ? Theme.link : on ? Theme.accent : Theme.fg, .paragraphStyle: style])
    }
}

/// The pickers built on the palette.
enum Pickers {
    private static func words(_ typed: String) -> [String] {
        typed.lowercased().split(whereSeparator: \.isWhitespace).map(String.init)
    }

    /// "add to…" (#): every collection, this term's courses first; a new name makes one.
    static func collection(for ids: [String]) {
        guard !ids.isEmpty else { return }
        let lib = Library.shared
        let what = ids.count > 1 ? "\(ids.count) papers" : "it"
        Palette.pick("put \(what) in… a course or project (a new name makes one; a/b for a part)",
                     emptyHint: "letters, digits and - only; a / makes a part (219a/public-economics)") { typed in
            let list = await lib.allCollections()
            var text = typed.trimmingCharacters(in: .whitespaces).lowercased()
            if text.hasPrefix("#") { text.removeFirst() }
            let wanted = words(text)
            var rows = lib.collectionOrder(list).filter { c in wanted.allSatisfy { c.name.contains($0) } }.prefix(14).map { c in
                Choice(title: "#\(c.name)",
                       detail: [c.isCourse ? (c.term ?? "course") : "project", c.shared ? "shared" : "", "\(c.works) \(c.works == 1 ? "paper" : "papers")"]
                           .filter { !$0.isEmpty }.joined(separator: " · "),
                       value: c.name)
            }
            // A name no collection has yet: offered last, so Enter on a near
            // match ("220" while 220a exists) never makes one by accident.
            let fresh = text.replacingOccurrences(of: "\\s*/\\s*", with: "/", options: .regularExpression)
                .replacingOccurrences(of: "\\s+", with: "-", options: .regularExpression)
            let valid = fresh.range(of: "^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$", options: .regularExpression) != nil
            if valid, !list.contains(where: { $0.name == fresh }) {
                rows.append(Choice(title: "+ new collection #\(fresh)", value: fresh, create: true))
            }
            return Array(rows)
        } done: { choice in
            lib.collect(ids, choice.value)
        }
    }

    /// "file to…" / "copy to…": every folder refs knows. Tab fills in the
    /// highlighted folder's path; a name typed after it is a new folder.
    /// `onPick(folder, create)`: what choosing a folder does when it is not
    /// filing library PDFs (Downloads takes files in from outside the library).
    static func folder(for paths: [String], mode: String, onPick: ((String, Bool) -> Void)? = nil) {
        guard !paths.isEmpty else { return }
        let lib = Library.shared
        let what = paths.count > 1 ? "\(paths.count) PDFs " : ""
        Palette.pick("\(mode == "copy" ? "copy" : "file") \(what)into… a folder (Tab, then a name, for a new one)",
                     emptyHint: "no folder matches (for a new one: Tab on a folder, or type a path with /)") { typed in
            let all = await lib.folders()
            let text = typed.trimmingCharacters(in: .whitespaces)
            let wanted = words(text)
            // A first folder every choice shares ("phd/") says nothing: leave it out.
            let first = all.first?.split(separator: "/").first.map(String.init)
            let shared = first != nil && all.allSatisfy({ $0.hasPrefix(first! + "/") }) ? first!.count + 1 : 0
            var rows: [Choice] = []
            // A path with a slash that is not a folder yet can be created (the
            // engine checks it: inside the scanned folders, not a managed one).
            var asPath = text
            while asPath.hasSuffix("/") { asPath.removeLast() }
            let parts = asPath.split(separator: "/", omittingEmptySubsequences: false)
            if text.contains("/"), !asPath.isEmpty, !asPath.contains(where: \.isWhitespace), !all.contains(asPath),
               !parts.contains(where: { $0.isEmpty || $0.hasPrefix(".") }) {
                rows.append(Choice(title: "+ new folder \(asPath)", value: asPath, create: true))
            }
            for folder in all where wanted.allSatisfy({ folder.lowercased().contains($0) }) {
                rows.append(Choice(title: String(folder.dropFirst(shared)), value: folder))
                if rows.count >= 15 { break }
            }
            return rows
        } tab: { choice in
            choice.create ? nil : choice.value + "/"
        } done: { choice in
            if let onPick { onPick(choice.value, choice.create); return }
            lib.file(paths, into: choice.value, mode: mode, create: choice.create)
        }
    }

    /// "merge into…": find the duplicate work that this one absorbs.
    static func merge(into id: String, citekey: String) {
        let lib = Library.shared
        Palette.pick("merge INTO @\(citekey): search the duplicate paper to absorb…", emptyHint: "no matching works") { typed in
            let q = typed.trimmingCharacters(in: .whitespaces)
            guard !q.isEmpty, let found = try? await Engine.shared.search(["q": q, "view": "all", "scope": "library", "ask": "off"]).answer
            else { return [] }
            return found.items.filter { $0.workId != nil && $0.workId != id }.prefix(8).map { hit in
                Choice(title: hit.title ?? hit.citekey ?? "", detail: "\(hit.authors.first ?? "") \(hit.year.map(String.init) ?? "") · @\(hit.citekey ?? "")",
                       value: hit.workId!)
            }
        } done: { choice in
            guard lib.confirm("Merge the selected duplicate work INTO @\(citekey)?",
                              "Its files, collections, tags and reading history move here; its old citekey becomes an alias.", button: "Merge") else { return }
            Task { @MainActor in
                let res = await Engine.shared.post("api/work/\(id)/merge", ["other_id": choice.value])
                if let detail = res.detail { lib.say(detail, 9); return }
                lib.say("merged @\(res["dropped_citekey"] as? String ?? "it") into @\(citekey)", 9)
                lib.loadSidebar()
                lib.search(keep: id)
            }
        }
    }
}
