import AppKit

/// A column of the list: its heading, default width in characters (nil takes
/// the remaining space), and how its cells look.
struct ListColumn {
    let id: String
    let label: String
    let name: String
    let width: CGFloat?
    var fixed = false
    var align: NSTextAlignment = .left

    static let all: [ListColumn] = [
        ListColumn(id: "mt", label: "≈", name: "how it matched", width: 1, fixed: true, align: .center),
        ListColumn(id: "rd", label: "◐", name: "queue / reading", width: 1, fixed: true, align: .center),
        ListColumn(id: "st", label: "■", name: "status", width: 1, fixed: true, align: .center),
        ListColumn(id: "nt", label: "✎", name: "notes & highlights", width: 2, fixed: true, align: .center),
        ListColumn(id: "authors", label: "authors", name: "authors", width: 20),
        ListColumn(id: "year", label: "year", name: "year", width: 5, align: .right),
        ListColumn(id: "title", label: "title", name: "title", width: nil),
        ListColumn(id: "abbr", label: "journal", name: "journal (abbreviated when known)", width: 9),
        ListColumn(id: "venue", label: "publication", name: "publication", width: 22),
        ListColumn(id: "read_at", label: "read", name: "last read", width: 10),
        ListColumn(id: "added", label: "added", name: "added", width: 10),
        ListColumn(id: "in_refs", label: "in refs", name: "added to refs", width: 10),
        ListColumn(id: "modified", label: "modified", name: "modified", width: 10),
    ]
    static let byId = Dictionary(uniqueKeysWithValues: all.map { ($0.id, $0) })
    static let hiddenByDefault: Set<String> = ["venue", "read_at", "in_refs", "modified"]
}

// Record status: squares (filled = confirmed by a registry, framed = by you,
// half = transcribed only, empty = no PDF). Circles belong to your reading.
let statusGlyph = ["verified": "■", "confirmed": "▣", "imported": "◆", "extracted": "◧",
                   "needs-review": "!", "no-file": "□", "classified": "·"]

func statusColor(_ status: String) -> NSColor {
    switch status {
    case "extracted": return Theme.warn
    case "needs-review", "no-file": return Theme.bad
    case "classified": return Theme.faint
    default: return Theme.dim
    }
}

/// One cell of the list, drawn directly: a line of text in the middle of the
/// row, cut with an ellipsis where the column ends. A plain view rather than a
/// text field, because a list redraws hundreds of these at every keystroke of a
/// search; its tooltip is worked out only when the pointer asks for it.
final class TextCell: NSView {
    private var text = ""
    private var hint = ""               // a dimmer remark after the text (a queue reason, Haiku's why)
    private var color = Theme.fg
    private var tip: String?
    var alignment: NSTextAlignment = .left

    private static let styles: [NSTextAlignment: NSParagraphStyle] = {
        var made: [NSTextAlignment: NSParagraphStyle] = [:]
        for alignment in [NSTextAlignment.left, .right, .center] {
            let style = NSMutableParagraphStyle()
            style.lineBreakMode = .byTruncatingTail
            style.alignment = alignment
            made[alignment] = style
        }
        return made
    }()
    private static let lineHeight = ceil(("Ag" as NSString).size(withAttributes: [.font: Theme.font]).height)

    override var isFlipped: Bool { true }

    func set(_ text: String, _ color: NSColor, hint: String = "", tip: String? = nil) {
        self.tip = tip
        guard text != self.text || hint != self.hint || color !== self.color else { return }
        self.text = text
        self.hint = hint
        self.color = color
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        guard !text.isEmpty || !hint.isEmpty else { return }
        let style = TextCell.styles[alignment]!
        let line = NSRect(x: 2, y: floor((bounds.height - TextCell.lineHeight) / 2), width: max(0, bounds.width - 4), height: TextCell.lineHeight)
        let options: NSString.DrawingOptions = [.usesLineFragmentOrigin, .truncatesLastVisibleLine]
        if hint.isEmpty {
            (text as NSString).draw(with: line, options: options, attributes: [.font: Theme.font, .foregroundColor: color, .paragraphStyle: style])
        } else {
            let both = NSMutableAttributedString(string: text, attributes: [.font: Theme.font, .foregroundColor: color, .paragraphStyle: style])
            both.append(NSAttributedString(string: "  " + hint, attributes: [.font: Theme.font, .foregroundColor: Theme.dim, .paragraphStyle: style]))
            both.draw(with: line, options: options)
        }
    }

    // One tooltip area over the cell, whose words are asked for on hover.
    override func setFrameSize(_ newSize: NSSize) {
        super.setFrameSize(newSize)
        removeAllToolTips()
        addToolTip(bounds, owner: self, userData: nil)
    }
    @objc func view(_ view: NSView, stringForToolTip tag: NSView.ToolTipTag, point: NSPoint, userData: UnsafeMutableRawPointer?) -> String { tip ?? "" }

    // What VoiceOver reads.
    override func isAccessibilityElement() -> Bool { true }
    override func accessibilityRole() -> NSAccessibility.Role? { .staticText }
    override func accessibilityValue() -> Any? { tip.map { text.isEmpty ? $0 : "\(text), \($0)" } ?? text }
}

/// A column heading: small capitals in the chrome's tone, the sort arrow in the accent.
final class HeadCell: NSTableHeaderCell {
    var arrow = ""
    var glyphOnly = false

    override func draw(withFrame cellFrame: NSRect, in controlView: NSView) {
        Theme.bar.setFill()
        cellFrame.fill()
        Theme.line.setFill()
        NSRect(x: cellFrame.minX, y: cellFrame.maxY - 1, width: cellFrame.width, height: 1).fill()
        let label = NSMutableAttributedString()
        let text: [NSAttributedString.Key: Any] = [.font: Theme.small, .foregroundColor: Theme.dim, .kern: glyphOnly ? 0 : 1.1]
        let mark: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 8), .foregroundColor: Theme.accent, .baselineOffset: 1]
        // A one-glyph column has no room for both: the arrow replaces the glyph.
        if glyphOnly { label.append(NSAttributedString(string: arrow.isEmpty ? stringValue : arrow, attributes: arrow.isEmpty ? text : mark)) }
        else if alignment == .right {
            if !arrow.isEmpty { label.append(NSAttributedString(string: arrow + " ", attributes: mark)) }
            label.append(NSAttributedString(string: stringValue.uppercased(), attributes: text))
        } else {
            label.append(NSAttributedString(string: stringValue.uppercased(), attributes: text))
            if !arrow.isEmpty { label.append(NSAttributedString(string: " " + arrow, attributes: mark)) }
        }
        let size = label.size()
        let inset: CGFloat = 3
        var x = cellFrame.minX + inset
        if alignment == .center || glyphOnly { x = cellFrame.minX + floor((cellFrame.width - size.width) / 2) }
        else if alignment == .right { x = cellFrame.maxX - inset - size.width }
        let clip = NSGraphicsContext.current
        clip?.saveGraphicsState()
        cellFrame.clip()
        label.draw(at: NSPoint(x: x, y: cellFrame.minY + floor((cellFrame.height - size.height) / 2)))
        clip?.restoreGraphicsState()
    }

    override func highlight(_ flag: Bool, withFrame cellFrame: NSRect, in controlView: NSView) {
        draw(withFrame: cellFrame, in: controlView)
    }
}

/// The header's own background beyond the last column.
final class HeadView: NSTableHeaderView {
    override func draw(_ dirtyRect: NSRect) {
        Theme.bar.setFill()
        bounds.fill()
        Theme.line.setFill()
        NSRect(x: 0, y: bounds.height - 1, width: bounds.width, height: 1).fill()
        super.draw(dirtyRect)
    }
    override func menu(for event: NSEvent) -> NSMenu? {
        let at = column(at: convert(event.locationInWindow, from: nil))
        guard at >= 0, let table = tableView else { return nil }
        return Menus.column(table.tableColumns[at].identifier.rawValue)
    }
}

/// A row's background: the highlighted row in the selection tone with the
/// accent on its left edge; ticked rows in a tint of the accent.
final class PaperRowView: NSTableRowView {
    var isMarked = false { didSet { if isMarked != oldValue { needsDisplay = true } } }
    private var hovering = false
    private var tracking: NSTrackingArea?

    // The row and its cells share one layer (a list is many rows of many cells).
    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        canDrawSubviewsIntoLayer = true
    }
    required init?(coder: NSCoder) { fatalError() }

    override var interiorBackgroundStyle: NSView.BackgroundStyle { .normal }     // cell text keeps its own colours
    override var isEmphasized: Bool { get { false } set {} }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking { removeTrackingArea(tracking) }
        let area = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeInKeyWindow], owner: self)
        addTrackingArea(area)
        tracking = area
    }
    override func mouseEntered(with event: NSEvent) { hovering = true; needsDisplay = true }
    override func mouseExited(with event: NSEvent) { hovering = false; needsDisplay = true }

    override func drawBackground(in dirtyRect: NSRect) {
        Theme.bg.setFill()
        bounds.fill()
        if isMarked {
            Theme.marked.setFill()
            bounds.fill(using: .sourceOver)
        } else if hovering, !isSelected {
            Theme.sel.withAlphaComponent(0.55).setFill()
            bounds.fill(using: .sourceOver)
        }
        if isMarked { edge() }
    }

    override func drawSelection(in dirtyRect: NSRect) {
        Theme.sel.setFill()
        bounds.fill()
        if isMarked {
            Theme.markedSel.setFill()
            bounds.fill(using: .sourceOver)
        }
        edge()
    }

    private func edge() {
        Theme.accent.setFill()
        NSRect(x: 0, y: 0, width: 2, height: bounds.height).fill()
    }
}

/// A heading between groups of papers: the accent, then a rule to the edge.
final class TopicCell: NSView {
    var title = "" { didSet { needsDisplay = true } }
    override var isFlipped: Bool { true }
    override func draw(_ dirtyRect: NSRect) {
        let attrs: [NSAttributedString.Key: Any] = [.font: Theme.foot, .foregroundColor: Theme.accent]
        let size = (title as NSString).size(withAttributes: attrs)
        let y = bounds.height - size.height - 2
        (title as NSString).draw(at: NSPoint(x: Theme.ch, y: y), withAttributes: attrs)
        Theme.line.setFill()
        NSRect(x: 2 * Theme.ch + size.width, y: floor(y + size.height / 2), width: max(0, bounds.width - 4 * Theme.ch - size.width), height: 1).fill()
    }
}

/// The list's table: clicks with ⌘ or ⇧ tick rows, a right-click opens the
/// paper's menu, ⌘A ticks every row.
final class PaperTable: NSTableView {
    weak var owner: ListView?

    override func mouseDown(with event: NSEvent) {
        let lib = Library.shared
        let row = self.row(at: convert(event.locationInWindow, from: nil))
        guard let owner, let index = owner.itemIndex(forRow: row) else { super.mouseDown(with: event); return }
        let flags = event.modifierFlags
        if flags.contains(.command) {
            if lib.marked.isEmpty { lib.mark(lib.selected, on: true) }       // the row you were on counts too
            lib.mark(index)
        } else if flags.contains(.shift) {
            for n in min(lib.selected, index)...max(lib.selected, index) { lib.mark(n, on: true) }
        } else if !lib.marked.isEmpty {
            lib.clearMarks()
        }
        super.mouseDown(with: event)
        if flags.contains(.command) || flags.contains(.shift) { lib.paintMarks() }
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        let row = self.row(at: convert(event.locationInWindow, from: nil))
        guard let owner, let index = owner.itemIndex(forRow: row) else { return nil }
        return Menus.row(index)
    }

    @objc override func selectAll(_ sender: Any?) {
        let lib = Library.shared
        for n in lib.items.indices { lib.mark(n, on: true) }
        lib.paintMarks()
    }

    /// A link, DOI, arXiv id or NBER number pasted on the list opens the add
    /// bar with it filled in; Enter confirms.
    @objc func paste(_ sender: Any?) {
        let text = (NSPasteboard.general.string(forType: .string) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let addable = "^(https?://\\S+|10\\.\\d{4,9}/\\S+|(arxiv:)?\\d{4}\\.\\d{4,5}(v\\d+)?|w\\d{4,5})$"
        guard text.range(of: addable, options: [.regularExpression, .caseInsensitive]) != nil else { NSSound.beep(); return }
        Library.shared.setAdding(true, prefill: text)
        Library.shared.say("press Enter to add it")
    }

    // The app's own keys (j, k, r, …) are handled before they reach the table;
    // what still arrives must not start type-to-select.
    override func keyDown(with event: NSEvent) {
        let moves: Set<UInt16> = [115, 116, 119, 121]          // home, page up, end, page down
        if moves.contains(event.keyCode) { super.keyDown(with: event) }
    }
}

/// The middle pane: a collection's workspace bar when one is shown, then the papers.
final class ListView: NSView, NSTableViewDataSource, NSTableViewDelegate {
    let table = PaperTable()
    private let scroll = NSScrollView()
    private let workspace = RichView(inset: NSSize(width: Theme.ch, height: 7))
    private let workspaceBack = Fill(Theme.bg, rule: .maxY)
    private let empty = makeLabel("nothing here.", color: Theme.dim)
    private var syncing = false
    /// What takes the pane's place while a page (triage, settings, …) is shown.
    let page = PageView()

    init() {
        super.init(frame: .zero)
        let hidden = Set(UserDefaults.standard.stringArray(forKey: "hiddenColumns") ?? Array(ListColumn.hiddenByDefault))
        for spec in ListColumn.all {
            let column = NSTableColumn(identifier: .init(spec.id))
            let head = HeadCell(textCell: spec.label)
            head.alignment = spec.align
            head.glyphOnly = spec.fixed
            column.headerCell = head
            column.headerToolTip = spec.fixed ? "sort by \(spec.name); click to sort, drag to move" : "click to sort, drag to move"
            if let width = spec.width {
                let points = ceil(width * Theme.ch) + (spec.fixed ? 4 : 6)
                column.width = points
                column.minWidth = spec.fixed ? points : 3 * Theme.ch
                if spec.fixed { column.maxWidth = points }
                column.resizingMask = spec.fixed ? [] : .userResizingMask
            } else {
                column.width = 30 * Theme.ch
                column.minWidth = 12 * Theme.ch
                column.resizingMask = [.autoresizingMask, .userResizingMask]
            }
            column.isHidden = spec.id == "mt" || hidden.contains(spec.id)
            table.addTableColumn(column)
        }
        table.headerView = HeadView(frame: NSRect(x: 0, y: 0, width: 100, height: 28))
        table.rowHeight = Theme.listRow
        table.intercellSpacing = NSSize(width: Theme.ch, height: 0)
        table.backgroundColor = Theme.bg
        table.style = .plain
        table.gridStyleMask = []
        table.usesAlternatingRowBackgroundColors = false
        table.allowsMultipleSelection = false
        table.allowsEmptySelection = true
        table.allowsColumnReordering = true
        table.allowsColumnResizing = true
        table.columnAutoresizingStyle = .firstColumnOnlyAutoresizingStyle
        table.focusRingType = .none
        table.dataSource = self
        table.delegate = self
        table.owner = self
        table.target = self
        table.doubleAction = #selector(opened)
        restoreColumns()
        table.setDraggingSourceOperationMask(.copy, forLocal: false)

        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = false
        scroll.drawsBackground = true
        scroll.backgroundColor = Theme.bg
        scroll.scrollerStyle = .overlay
        workspace.onAction = { [weak self] name, argument in self?.workspaceAction(name, argument) }
        workspaceBack.addSubview(workspace)
        for view in [workspaceBack, scroll, empty, page] as [NSView] { addSubview(view) }
        page.isHidden = true
        workspaceBack.isHidden = true
        empty.isHidden = true
        // The flexible column (the title) takes the width the others leave.
        table.sizeLastColumnToFit()
    }
    required init?(coder: NSCoder) { fatalError() }

    override var isFlipped: Bool { true }

    /// Swap the list of papers for a page's view, or back.
    func show(page on: Bool) {
        page.isHidden = !on
        scroll.isHidden = on
        if on { workspaceBack.isHidden = true; empty.isHidden = true }
        needsLayout = true
    }

    override func layout() {
        super.layout()
        page.frame = bounds
        var y: CGFloat = 0
        if !workspaceBack.isHidden {
            let height = workspace.height(forWidth: bounds.width) + 1
            workspaceBack.frame = NSRect(x: 0, y: 0, width: bounds.width, height: height)
            workspace.frame = NSRect(x: 0, y: 0, width: bounds.width, height: height - 1)
            y = height
        }
        scroll.frame = NSRect(x: 0, y: y, width: bounds.width, height: max(0, bounds.height - y))
        let size = empty.fittingSize
        empty.frame = NSRect(x: Theme.ch, y: y + 28 + 3 * Theme.listRow, width: size.width, height: size.height)
        fitTitleColumn()
    }

    /// The title column takes the room the other columns leave.
    private func fitTitleColumn() {
        guard let title = table.tableColumn(withIdentifier: .init("title")), !title.isHidden else { return }
        let others = table.tableColumns.filter { !$0.isHidden && $0 !== title }.reduce(CGFloat(0)) { $0 + $1.width + table.intercellSpacing.width }
        let room = scroll.contentSize.width - others - table.intercellSpacing.width
        // With many columns shown in a narrow pane, the title gives way before a column is pushed out of view.
        let width = max(14 * Theme.ch, room)
        if abs(title.width - width) > 0.5 { title.width = width }
    }

    // --- rows ---------------------------------------------------------------------------

    func itemIndex(forRow row: Int) -> Int? {
        let rows = Library.shared.rows
        guard rows.indices.contains(row), case let .item(index) = rows[row] else { return nil }
        return index
    }

    func row(forItem index: Int) -> Int? {
        Library.shared.rows.firstIndex { if case let .item(n) = $0 { return n == index } else { return false } }
    }

    /// Redraw the whole list from the library's state.
    func reload() {
        let lib = Library.shared
        lib.window?.header.setCount(lib.countLine)
        // "How it matched" is listed only while you search with words.
        let match = table.tableColumn(withIdentifier: .init("mt"))
        let wanted = !lib.searchWords
        if match?.isHidden != wanted { match?.isHidden = wanted }
        updateHeadings()
        reloadWorkspaceBar()
        syncing = true
        table.reloadData()
        syncing = false
        empty.isHidden = !lib.items.isEmpty
        showSelection(scroll: true)
        needsLayout = true
    }

    /// Repaint the rows in view (after a change to their papers, or the ticks).
    func repaintRows() {
        let visible = table.rows(in: table.visibleRect)
        guard visible.length > 0 else { return }
        table.reloadData(forRowIndexes: IndexSet(integersIn: visible.location..<(visible.location + visible.length)),
                         columnIndexes: IndexSet(integersIn: 0..<table.numberOfColumns))
        let lib = Library.shared
        table.enumerateAvailableRowViews { view, row in
            if let index = self.itemIndex(forRow: row) { (view as? PaperRowView)?.isMarked = lib.marked[lib.items[index].id] != nil }
        }
    }

    func showSelection(scroll scrolling: Bool) {
        let lib = Library.shared
        guard let row = row(forItem: lib.selected) else { return }
        syncing = true
        table.selectRowIndexes([row], byExtendingSelection: false)
        syncing = false
        if scrolling {
            // Keep a heading just above the row in view too.
            if row > 0, itemIndex(forRow: row - 1) == nil { table.scrollRowToVisible(row - 1) }
            table.scrollRowToVisible(row)
        }
    }

    private func updateHeadings() {
        let lib = Library.shared
        let shown = lib.asked || (lib.searchWords && !lib.sortedSearch) ? nil : lib.sort
        for column in table.tableColumns {
            guard let head = column.headerCell as? HeadCell else { continue }
            head.arrow = shown?.col == column.identifier.rawValue ? (shown?.dir == "desc" ? "▼" : "▲") : ""
        }
        table.headerView?.needsDisplay = true
    }

    func numberOfRows(in tableView: NSTableView) -> Int { Library.shared.rows.count }

    func tableView(_ tableView: NSTableView, isGroupRow row: Int) -> Bool { itemIndex(forRow: row) == nil }
    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { itemIndex(forRow: row) != nil }
    func tableView(_ tableView: NSTableView, heightOfRow row: Int) -> CGFloat {
        itemIndex(forRow: row) == nil ? Theme.listRow + 8 : Theme.listRow
    }

    func tableView(_ tableView: NSTableView, rowViewForRow row: Int) -> NSTableRowView? {
        let lib = Library.shared
        let view = PaperRowView()
        if let index = itemIndex(forRow: row) { view.isMarked = lib.marked[lib.items[index].id] != nil }
        return view
    }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let lib = Library.shared
        guard lib.rows.indices.contains(row) else { return nil }
        guard case let .item(index) = lib.rows[row] else {
            guard case let .topic(title) = lib.rows[row] else { return nil }
            let id = NSUserInterfaceItemIdentifier("topic")
            let cell = tableView.makeView(withIdentifier: id, owner: nil) as? TopicCell ?? TopicCell()
            cell.identifier = id
            cell.title = title
            return cell
        }
        guard let column = tableColumn, let spec = ListColumn.byId[column.identifier.rawValue] else { return nil }
        let cell = tableView.makeView(withIdentifier: column.identifier, owner: nil) as? TextCell ?? {
            let made = TextCell()
            made.identifier = column.identifier
            made.alignment = spec.align
            return made
        }()
        fill(cell, column: spec.id, item: lib.items[index])
        return cell
    }

    /// What a cell shows (COLUMNS on the page).
    private func fill(_ cell: TextCell, column: String, item i: Item) {
        func plain(_ text: String, _ color: NSColor, tip: String? = nil) { cell.set(text, color, tip: tip) }
        let lib = Library.shared
        switch column {
        case "mt":
            if let why = i.why { plain("✦", Theme.accent, tip: "Haiku: \(why)") }
            else if i.match == "meaning" { plain("≈", Theme.faint, tip: "found by meaning: none of your words is in it") }
            else if i.match == "both" { plain("=", Theme.faint, tip: "matched your words, and by meaning") }
            else if i.match == "words" { plain("=", Theme.faint, tip: "matched your words") }
            else { plain("", Theme.dim) }
        case "rd":
            let status = i.readStatus
            let how = i.readSource == "detected" ? " (from your markup)" : ""
            if i.isQueued {
                let star = i.queuePriority == "next"
                let tip = "\(star ? "up next · " : "")queued\(status != "unread" && status != nil ? ", \(status!)" : "")\(i.queueNote.map { ": \($0)" } ?? "")"
                plain(star ? "★" : "▸", Theme.accent, tip: tip)
            } else if status == "reading" { plain("◐", Theme.dim, tip: "reading\(how)") }
            else if status == "skimmed" { plain("◔", Theme.dim, tip: "skimmed") }
            else if status == "read" { plain("●", Theme.ok, tip: "read\(how)") }
            else { plain("", Theme.dim) }
        case "st":
            // A record in good order (verified, confirmed) gets no mark: the
            // column shows only what wants a look. The tooltip still names the status.
            let status = i.status ?? "classified"
            let quiet = status == "verified" || status == "confirmed"
            plain(quiet ? "" : statusGlyph[status] ?? "·", statusColor(status), tip: status)
        case "nt":
            var bits: [String] = []
            if i.hasNote { bits.append("has reading note") }
            if i.marks > 0 { bits.append("\(i.marks) marks on \(i.markedPages)p") }
            plain(bits.isEmpty ? "" : i.hasNote ? "✎" : "·", i.hasNote ? Theme.accent : Theme.dim, tip: bits.isEmpty ? nil : bits.joined(separator: " · "))
        case "authors": plain(i.authorsShort, Theme.fg)
        case "year": plain(i.year.map(String.init) ?? "", Theme.dim)
        case "title":
            let text = i.title ?? i.locations.first?.fileName ?? ""
            let queueHint = (lib.view == "queue" || lib.collectionFilter == "queued") && (i.queueNote != nil || i.queueFor != nil)
            var hint = ""
            if queueHint { hint = "— " + [i.queueNote, i.queueFor.map { "#\($0)" }].compactMap { $0 }.joined(separator: " · ") }
            else if let why = i.why { hint = "✦ \(why)" }
            cell.set(text, Theme.fg, hint: hint, tip: text)
        case "abbr": plain(i.abbr ?? i.venueLabel ?? "", Theme.dim)
        case "venue": plain(i.venueLabel ?? "", Theme.dim)
        case "read_at": plain(i.readAt ?? "", Theme.dim)
        case "added": plain(i.added ?? "", Theme.dim)
        case "modified": plain(i.modified ?? "", Theme.dim)
        case "in_refs": plain(i.inRefs ?? "", Theme.dim)
        default: plain("", Theme.dim)
        }
    }

    // --- selection, sorting, dragging ---------------------------------------------------------

    func tableViewSelectionDidChange(_ notification: Notification) {
        guard !syncing, let index = itemIndex(forRow: table.selectedRow) else { return }
        let lib = Library.shared
        guard index != lib.selected else { return }
        lib.selected = index
        lib.window?.detail.show()
    }

    @objc private func opened() {
        if itemIndex(forRow: table.clickedRow) != nil { Library.shared.act("open") }
    }

    /// A click on a heading cycles: ascending, descending, back to the default order.
    func tableView(_ tableView: NSTableView, didClick tableColumn: NSTableColumn) {
        let lib = Library.shared
        let id = tableColumn.identifier.rawValue
        let shown = lib.asked || (lib.searchWords && !lib.sortedSearch) ? nil : lib.sort
        if shown?.col != id { lib.setSort((id, "asc")) }
        else if shown?.dir == "asc" { lib.setSort((id, "desc")) }
        else { lib.setSort(nil) }
    }

    func tableViewColumnDidResize(_ notification: Notification) {
        guard (notification.userInfo?["NSTableColumn"] as? NSTableColumn)?.identifier.rawValue != "title" else { return }
        fitTitleColumn()
        saveColumnsSoon()
    }
    func tableViewColumnDidMove(_ notification: Notification) { fitTitleColumn(); saveColumnsSoon() }

    // Column order and widths are remembered on this Mac (as the page keeps
    // them in the browser). The app keeps them itself, so showing or hiding
    // the "how it matched" column during a search writes nothing to disk.
    private var columnSave: DispatchWorkItem?

    private func saveColumnsSoon() {
        guard !restoring else { return }
        columnSave?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self else { return }
            UserDefaults.standard.set(self.table.tableColumns.map(\.identifier.rawValue), forKey: "columnOrder")
            var widths: [String: Double] = [:]
            for column in self.table.tableColumns where column.identifier.rawValue != "title" && column.resizingMask.contains(.userResizingMask) {
                widths[column.identifier.rawValue] = Double(column.width)
            }
            UserDefaults.standard.set(widths, forKey: "columnWidths")
        }
        columnSave = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4, execute: work)
    }

    private var restoring = false

    private func restoreColumns() {
        restoring = true
        defer { restoring = false }
        let widths = UserDefaults.standard.dictionary(forKey: "columnWidths") as? [String: Double] ?? [:]
        for (id, width) in widths {
            if let column = table.tableColumn(withIdentifier: .init(id)), column.resizingMask.contains(.userResizingMask) { column.width = CGFloat(width) }
        }
        // The saved order, with any column added since put where it goes by default.
        guard let saved = UserDefaults.standard.stringArray(forKey: "columnOrder") else { return }
        var order = saved.filter { ListColumn.byId[$0] != nil }
        for (at, spec) in ListColumn.all.enumerated() where !order.contains(spec.id) {
            let before = ListColumn.all[..<at].last { order.contains($0.id) }
            order.insert(spec.id, at: before.flatMap { order.firstIndex(of: $0.id) }.map { $0 + 1 } ?? 0)
        }
        for (at, id) in order.enumerated() {
            let now = table.column(withIdentifier: .init(id))
            if now >= 0, now != at { table.moveColumn(now, toColumn: at) }
        }
    }

    /// A row dragged out of the list carries its PDF (to Finder, Mail, a chat).
    func tableView(_ tableView: NSTableView, pasteboardWriterForRow row: Int) -> NSPasteboardWriting? {
        let lib = Library.shared
        guard let index = itemIndex(forRow: row), let path = lib.primaryPath(lib.items[index]), let root = lib.libraryRoot else { return nil }
        let url = root.appendingPathComponent(path)
        return FileManager.default.fileExists(atPath: url.path) ? url as NSURL : nil
    }

    // --- columns ---------------------------------------------------------------------------------

    func setHidden(_ id: String, _ hidden: Bool) {
        table.tableColumn(withIdentifier: .init(id))?.isHidden = hidden
        let now = table.tableColumns.filter { $0.isHidden && $0.identifier.rawValue != "mt" }.map(\.identifier.rawValue)
        UserDefaults.standard.set(now, forKey: "hiddenColumns")
        needsLayout = true
    }

    func isHidden(_ id: String) -> Bool { table.tableColumn(withIdentifier: .init(id))?.isHidden ?? true }

    func resetColumns() {
        for (at, spec) in ListColumn.all.enumerated() {
            guard let column = table.tableColumn(withIdentifier: .init(spec.id)) else { continue }
            let now = table.column(withIdentifier: column.identifier)
            if now != at, now >= 0 { table.moveColumn(now, toColumn: at) }
            if let width = spec.width { column.width = ceil(width * Theme.ch) + (spec.fixed ? 4 : 6) }
            column.isHidden = spec.id == "mt" ? !Library.shared.searchWords : ListColumn.hiddenByDefault.contains(spec.id)
        }
        UserDefaults.standard.set(Array(ListColumn.hiddenByDefault), forKey: "hiddenColumns")
        saveColumnsSoon()
        needsLayout = true
    }

    // --- a collection's workspace bar (workspace.js) -------------------------------------------

    func reloadWorkspaceBar() {
        let lib = Library.shared
        guard let name = lib.collection else {
            if !workspaceBack.isHidden { workspaceBack.isHidden = true; needsLayout = true }
            return
        }
        let info = lib.collectionInfo[name]
        let all = lib.collectionAll ?? lib.raw
        let counts: [String: Int] = [
            "all": all.count, "queued": all.filter(\.isQueued).count,
            "unread": all.filter { $0.readStatus == "unread" }.count, "reading": all.filter { $0.readStatus == "reading" }.count,
            "skimmed": all.filter { $0.readStatus == "skimmed" }.count, "read": all.filter { $0.readStatus == "read" }.count,
            "wanted": all.filter { !$0.hasPDF }.count,
        ]
        let r = Rich()
        // The name, what it is, and reading progress at the right edge.
        let top = NSMutableParagraphStyle()
        top.minimumLineHeight = 20
        top.tabStops = [NSTextTab(textAlignment: .right, location: max(120, bounds.width - 3 * Theme.ch))]
        top.lineBreakMode = .byTruncatingTail
        let badges = [info?.term, info?.shared == true ? "shared ⇄" : nil, info?.bibFile.map { ($0 as NSString).lastPathComponent }]
            .compactMap { $0 }.joined(separator: " · ")
        let total = counts["all"]!
        let progress = total == 0 ? "no papers yet"
            : "\(counts["read"]!)/\(total) read" + (counts["skimmed"]! > 0 ? " · \(counts["skimmed"]!) skimmed" : "")
              + (counts["queued"]! > 0 ? " · \(counts["queued"]!) queued" : "")
        let line = NSMutableAttributedString(string: "#\(name)", attributes: [.font: NSFont(descriptor: Theme.bold.fontDescriptor, size: 14) ?? Theme.bold,
                                                                                .foregroundColor: Theme.fg])
        if !badges.isEmpty { line.append(NSAttributedString(string: "  " + badges, attributes: [.font: Theme.font, .foregroundColor: Theme.dim])) }
        line.append(NSAttributedString(string: "\t" + progress + "\n", attributes: [.font: Theme.foot, .foregroundColor: Theme.dim]))
        line.addAttribute(.paragraphStyle, value: top, range: NSRange(location: 0, length: line.length))
        r.out.append(line)
        let small = Theme.foot
        r.act("+ add to #\(name)", "ws:add", font: small).add("  ", font: small).act("import list/.bib", "ws:import", font: small)
        if let bib = info?.bibFile { r.add("  ", font: small).act("append to .bib", "ws:append-bib", font: small, tip: "append all papers in #\(name) to \(bib)") }
        if total > 0 { r.add("  ", font: small).act("copy BibTeX", "ws:bibtex", font: small) }
        if info?.folder != nil { r.add("  ", font: small).act("open folder", "ws:folder", font: small) }
        if lib.collectionFilter == "wanted", counts["wanted"]! > 0, !lib.proxy.isEmpty {
            r.add("  ", font: small).act("open next \(min(5, counts["wanted"]!)) via proxy", "ws:proxy5", font: small,
                                        tip: "open up to 5 papers without PDFs through your library proxy")
        }
        r.nl().para(before: 5)
        let pills = [("all", "all"), ("queued", "queued"), ("unread", "unread"), ("reading", "reading"), ("skimmed", "skimmed"),
                     ("read", "read"), ("wanted", "no pdf")]
        for (key, label) in pills where key == "all" || counts[key]! > 0 || lib.collectionFilter == key {
            r.pill(label, "filter:\(key)", on: lib.collectionFilter == key, count: String(counts[key]!)).add(" ")
        }
        workspace.set(r.trimmed())
        workspaceBack.isHidden = false
        needsLayout = true
    }

    private func workspaceAction(_ name: String, _ argument: String) {
        let lib = Library.shared
        guard let collection = lib.collection else { return }
        if name == "filter" { lib.setCollectionFilter(argument); return }
        switch argument {
        case "add":
            lib.setAdding(true, prefill: "#\(collection) ")
            lib.say("paste a link, DOI, arXiv or NBER id before #\(collection)")
        case "import":
            ImportPage.shared.collection = collection
            lib.go(view: "import")
        case "bibtex":
            Task { @MainActor in
                let data = try? await Engine.shared.get("api/collections/bibtex", ["name": collection])
                lib.copy(data?["bibtex"] as? String ?? "", "copied BibTeX for #\(collection)")
            }
        case "append-bib":
            lib.say("appending #\(collection) to its .bib …", 0)
            Task { @MainActor in
                let res = await Engine.shared.post("api/collections/append-bib", ["name": collection, "work_ids": [String]()])
                if let detail = res.detail { lib.say(detail, 9); return }
                let added = (res["added"] as? [Any])?.count ?? 0, present = (res["present"] as? [Any])?.count ?? 0
                let file = res["bib_file"] as? String ?? ".bib"
                lib.say(added > 0 ? "appended \(added) new \(added == 1 ? "entry" : "entries") to \(file)\(present > 0 ? " (\(present) already there)" : "")"
                                  : "all \(present) papers are already in \(file)", 9)
            }
        case "folder":
            Task { @MainActor in
                let res = await Engine.shared.post("api/collections/open", ["name": collection, "what": "folder"])
                if let detail = res.detail { lib.say(detail, 8) }
            }
        case "proxy5":
            let stubs = (lib.collectionAll ?? lib.raw).filter { !$0.hasPDF }.prefix(5)
            Task { @MainActor in
                var opened = 0
                for item in stubs {
                    guard let id = item.workId, let data = try? await Engine.shared.get("api/work/\(id)"),
                          let work = data["work"] as? JSONDict else { continue }
                    let source = (work["user"] as? JSONDict)?["source_url"] as? String
                    let doi = (work["meta"] as? JSONDict)?["doi"] as? String
                    let page = source ?? doi.map { "https://doi.org/\($0)" } ?? ""
                    if !page.isEmpty, let url = URL(string: proxyURL(lib.proxy, page)) { NSWorkspace.shared.open(url); opened += 1 }
                }
                lib.say(opened > 0 ? "opened \(opened) papers through your library proxy" : "none of these stubs have a DOI or URL yet", 7)
            }
        default: break
        }
    }
}
