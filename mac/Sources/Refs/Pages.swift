import AppKit

/// A screen that takes over the middle and right panes in place of the list
/// of papers: a triage queue, Downloads, the inbox, batch import, settings.
/// The page's own keys come first; `currentItem` is the paper its highlighted
/// row stands for, if any (then the detail pane shows that paper as usual,
/// under whatever `prefix` adds).
protocol Page: AnyObject {
    /// The sidebar view the page stands for ("renames", "settings", …).
    var view: String { get }
    /// The keys listed on the bottom line while the page is shown.
    var keys: [(String, String)] { get }
    /// Ask the engine and draw (again, after a change).
    func load()
    /// A key pressed in the list: "j", "x", "return", "esc", "up", "down", …; true when it was the page's.
    func key(_ key: String) -> Bool
    var currentItem: Item? { get }
    func prefix(for item: Item, into r: Rich)
    /// A click on an action in the detail pane; true when it was the page's.
    func detailAction(_ name: String, _ argument: String) -> Bool
    /// The page is about to be left (keep what was typed).
    func leave()
}

extension Page {
    var keys: [(String, String)] { [("j k", "move"), ("x", "tick"), ("/", "search"), ("a", "add"), (",", "settings"), ("w", "watcher"), ("?", "help")] }
    var currentItem: Item? { nil }
    func prefix(for item: Item, into r: Rich) {}
    func detailAction(_ name: String, _ argument: String) -> Bool { false }
    func key(_ key: String) -> Bool { false }
    func leave() {}

    var lib: Library { Library.shared }
    var pane: PageView? { Library.shared.window?.list.page }
    var detail: DetailView? { Library.shared.window?.detail }
}

/// One cell of a page's row.
struct PageCell {
    var text: String = ""
    var color: NSColor = Theme.fg
    var width: CGFloat? = nil            // in characters; nil shares the room that is left
    var align: NSTextAlignment = .left
    var action: String? = nil            // a click on this cell alone runs it (with the row's id)
    var check: Bool? = nil               // a check box instead of text
    var enabled = true
    var font: NSFont = Theme.font
}

/// One row of a page: a heading between groups, column headings, a line of
/// cells (with an optional second, fainter line), or a block of rich text.
struct PageRow {
    enum Kind { case heading, columns, item, rich }
    var kind: Kind = .item
    var id = ""
    var cells: [PageCell] = []
    var sub = ""
    var subColor: NSColor = Theme.faint
    var title = ""
    var action: (label: String, name: String)? = nil       // a heading's own action, after its title
    var rich: NSAttributedString? = nil
    var tip: String? = nil
    var selectable = true

    static func heading(_ title: String, action: (label: String, name: String)? = nil) -> PageRow {
        PageRow(kind: .heading, id: title, title: title, action: action, selectable: false)
    }
    static func rich(_ text: NSAttributedString, id: String = "") -> PageRow {
        PageRow(kind: .rich, id: id, rich: text, selectable: false)
    }
}

/// The middle pane while a page is shown: an optional introduction and text
/// box (batch import), a bar of actions, then the page's rows.
final class PageView: NSView, NSTableViewDataSource, NSTableViewDelegate {
    private let intro = RichView(inset: NSSize(width: Theme.ch, height: 6))
    let editor = NoteEditor()
    private let editorScroll = NSScrollView()
    private let editorFrame = Fill(Theme.line)
    private let bar = RichView(inset: NSSize(width: Theme.ch, height: 5))
    private let barBack = Fill(Theme.bg, rule: .maxY)
    private let table = NSTableView()
    private let scroll = NSScrollView()
    private let sizer = RichView(inset: NSSize(width: Theme.ch, height: 4))
    private var heights: [Int: CGFloat] = [:]
    private var heightsWidth: CGFloat = 0

    private(set) var rows: [PageRow] = []
    private(set) var selected: Int?
    var editorHeight: CGFloat = 0 { didSet { needsLayout = true } }
    /// A click on an action: its name, and the row's id (or the action's own argument).
    var onAction: ((String, String) -> Void)?
    var onSelect: ((Int) -> Void)?
    var onOpen: ((Int) -> Void)?

    init() {
        super.init(frame: .zero)
        let column = NSTableColumn(identifier: .init("page"))
        column.resizingMask = .autoresizingMask
        table.addTableColumn(column)
        table.headerView = nil
        table.intercellSpacing = .zero
        table.backgroundColor = Theme.bg
        table.selectionHighlightStyle = .none
        table.style = .plain
        table.focusRingType = .none
        table.dataSource = self
        table.delegate = self
        table.refusesFirstResponder = true
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = true
        scroll.backgroundColor = Theme.bg
        scroll.scrollerStyle = .overlay
        scroll.contentInsets = NSEdgeInsets(top: 0, left: 0, bottom: 24, right: 0)

        editor.isRichText = false
        editor.font = Theme.foot
        editor.textColor = Theme.fg
        editor.insertionPointColor = Theme.accent
        editor.backgroundColor = Theme.bg
        editor.textContainerInset = NSSize(width: 8, height: 6)
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
        editor.isAutomaticTextReplacementEnabled = false
        editor.isAutomaticSpellingCorrectionEnabled = false
        editor.isContinuousSpellCheckingEnabled = false
        editor.allowsUndo = true
        editor.isVerticallyResizable = true
        editor.autoresizingMask = [.width]
        editor.textContainer?.widthTracksTextView = true
        editor.selectedTextAttributes = [.backgroundColor: Theme.sel]
        editorScroll.documentView = editor
        editorScroll.hasVerticalScroller = true
        editorScroll.drawsBackground = false
        editorScroll.scrollerStyle = .overlay

        intro.onAction = { [weak self] name, argument in self?.onAction?(name, argument) }
        bar.onAction = { [weak self] name, argument in self?.onAction?(name, argument) }
        barBack.addSubview(bar)
        for view in [intro, editorFrame, editorScroll, barBack, scroll] as [NSView] { addSubview(view) }
    }
    required init?(coder: NSCoder) { fatalError() }

    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        Theme.bg.setFill()
        dirtyRect.fill()
    }

    override func layout() {
        super.layout()
        let width = bounds.width
        var y: CGFloat = 0
        let hasIntro = intro.textStorage?.length ?? 0 > 0
        intro.isHidden = !hasIntro
        if hasIntro {
            let height = intro.height(forWidth: width)
            intro.frame = NSRect(x: 0, y: y, width: width, height: height)
            y += height
        }
        let hasEditor = editorHeight > 0
        editorScroll.isHidden = !hasEditor
        editorFrame.isHidden = !hasEditor
        if hasEditor {
            let box = NSRect(x: Theme.ch, y: y, width: max(0, width - 3 * Theme.ch), height: editorHeight)
            editorFrame.frame = box
            editorScroll.frame = box.insetBy(dx: 1, dy: 1)
            y += editorHeight + 2
        }
        let hasBar = bar.textStorage?.length ?? 0 > 0
        barBack.isHidden = !hasBar
        if hasBar {
            let height = bar.height(forWidth: width) + 1
            barBack.frame = NSRect(x: 0, y: y, width: width, height: height)
            bar.frame = NSRect(x: 0, y: 0, width: width, height: height - 1)
            y += height
        }
        scroll.frame = NSRect(x: 0, y: y, width: width, height: max(0, bounds.height - y))
        if abs(heightsWidth - scroll.contentSize.width) > 0.5 {
            heightsWidth = scroll.contentSize.width
            heights = [:]
            table.noteHeightOfRows(withIndexesChanged: IndexSet(integersIn: 0..<rows.count))
        }
    }

    /// Draw the page. The list stays where it was scrolled to unless `top` is set.
    func set(intro introText: NSAttributedString? = nil, bar barText: NSAttributedString?, rows newRows: [PageRow], selected newSelected: Int? = nil,
             top: Bool = false) {
        intro.set(introText ?? NSAttributedString())
        bar.set(barText ?? NSAttributedString())
        let at = scroll.contentView.bounds.origin
        rows = newRows
        selected = newSelected
        heights = [:]
        table.reloadData()
        needsLayout = true
        layoutSubtreeIfNeeded()
        scroll.contentView.scroll(to: top ? .zero : at)
        if let newSelected, top || !table.rows(in: table.visibleRect).contains(newSelected) { table.scrollRowToVisible(newSelected) }
    }

    func select(_ index: Int?, scroll scrolling: Bool = true) {
        let before = selected
        selected = index
        for row in [before, index].compactMap({ $0 }) where row < rows.count {
            (table.view(atColumn: 0, row: row, makeIfNecessary: false) as? PageRowView)?.isOn = row == index
        }
        if scrolling, let index { table.scrollRowToVisible(index) }
    }

    /// The next row that can be highlighted, `step` rows away (skipping headings).
    func next(from index: Int?, step: Int) -> Int? {
        var at = (index ?? (step > 0 ? -1 : rows.count)) + step
        while rows.indices.contains(at) {
            if rows[at].kind == .item, rows[at].selectable { return at }
            at += step
        }
        return index
    }

    var firstItem: Int? { next(from: nil, step: 1) }
    var lastItem: Int? { next(from: nil, step: -1) }

    // --- the table ---------------------------------------------------------------------------

    func numberOfRows(in tableView: NSTableView) -> Int { rows.count }
    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { false }

    func tableView(_ tableView: NSTableView, heightOfRow row: Int) -> CGFloat {
        let r = rows[row]
        switch r.kind {
        case .heading: return Theme.listRow + 8
        case .columns: return 28
        case .item: return Theme.listRow + (r.sub.isEmpty ? 0 : 17)
        case .rich:
            if let known = heights[row] { return known }
            sizer.set(r.rich ?? NSAttributedString())
            let height = max(Theme.listRow, sizer.height(forWidth: max(120, scroll.contentSize.width)))
            heights[row] = height
            return height
        }
    }

    func tableView(_ tableView: NSTableView, rowViewForRow row: Int) -> NSTableRowView? {
        let id = NSUserInterfaceItemIdentifier("pagerow")
        if let reused = tableView.makeView(withIdentifier: id, owner: nil) as? FlatRowView { return reused }
        let view = FlatRowView()
        view.identifier = id
        return view
    }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let r = rows[row]
        if r.kind == .rich {
            let id = NSUserInterfaceItemIdentifier("rich")
            let view = tableView.makeView(withIdentifier: id, owner: nil) as? RichView ?? {
                let made = RichView(inset: NSSize(width: Theme.ch, height: 4))
                made.identifier = id
                made.isVerticallyResizable = false
                return made
            }()
            view.set(r.rich ?? NSAttributedString())
            view.onAction = { [weak self] name, argument in self?.onAction?(name, argument) }
            return view
        }
        let id = NSUserInterfaceItemIdentifier("row")
        let view = tableView.makeView(withIdentifier: id, owner: nil) as? PageRowView ?? PageRowView()
        view.identifier = id
        view.owner = self
        view.index = row
        view.row = r
        view.isOn = row == selected
        view.toolTip = r.tip
        return view
    }

    fileprivate func clicked(_ index: Int, action: String?, double: Bool) {
        guard rows.indices.contains(index) else { return }
        let r = rows[index]
        if r.kind == .heading {
            if let action = r.action { onAction?(action.name, r.title) }
            return
        }
        guard r.kind == .item else { return }
        if r.selectable { onSelect?(index) }
        if let action { onAction?(action, r.id) } else if double { onOpen?(index) }
    }
}

/// A page's row, drawn directly.
final class PageRowView: NSView {
    weak var owner: PageView?
    var index = 0
    var row = PageRow() { didSet { needsDisplay = true } }
    var isOn = false { didSet { if isOn != oldValue { needsDisplay = true } } }
    private var hits: [(NSRect, String)] = []
    private var hovering = false
    private var tracking: NSTrackingArea?

    override var isFlipped: Bool { true }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking { removeTrackingArea(tracking) }
        let area = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeInKeyWindow], owner: self)
        addTrackingArea(area)
        tracking = area
    }
    override func mouseEntered(with event: NSEvent) { hovering = true; needsDisplay = true }
    override func mouseExited(with event: NSEvent) { hovering = false; needsDisplay = true }
    override func prepareForReuse() { super.prepareForReuse(); hovering = false }

    override func draw(_ dirtyRect: NSRect) {
        hits = []
        let ch = Theme.ch
        switch row.kind {
        case .heading:
            // The accent, then a rule to the edge (a list's topic heading).
            let attrs: [NSAttributedString.Key: Any] = [.font: Theme.foot, .foregroundColor: Theme.accent]
            let size = (row.title as NSString).size(withAttributes: attrs)
            let y = bounds.height - size.height - 2
            (row.title as NSString).draw(at: NSPoint(x: ch, y: y), withAttributes: attrs)
            var x = 2 * ch + size.width
            if let action = row.action {
                let linkAttrs: [NSAttributedString.Key: Any] = [.font: Theme.foot, .foregroundColor: Theme.link]
                let width = (action.label as NSString).size(withAttributes: linkAttrs).width
                (action.label as NSString).draw(at: NSPoint(x: x, y: y), withAttributes: linkAttrs)
                hits.append((NSRect(x: x - 4, y: 0, width: width + 8, height: bounds.height), action.name))
                x += width + ch
            }
            Theme.line.setFill()
            NSRect(x: x, y: floor(y + size.height / 2), width: max(0, bounds.width - 2 * ch - x), height: 1).fill()
            return
        case .columns:
            Theme.bar.setFill()
            bounds.fill()
            Theme.line.setFill()
            NSRect(x: 0, y: bounds.height - 1, width: bounds.width, height: 1).fill()
        case .item:
            if isOn {
                Theme.sel.setFill()
                bounds.fill()
                Theme.accent.setFill()
                NSRect(x: 0, y: 0, width: 2, height: bounds.height).fill()
            } else if hovering, row.selectable || row.cells.contains(where: { $0.action != nil }) {
                Theme.sel.withAlphaComponent(0.55).setFill()
                bounds.fill()
            }
        case .rich: return
        }
        // Cells: fixed widths in characters, the rest shared by the flexible ones.
        let gap = ch
        let left = ch, right = bounds.width - 2 * ch
        let fixed = row.cells.reduce(CGFloat(0)) { $0 + ($1.width.map { $0 * ch } ?? 0) }
        let flexible = row.cells.filter { $0.width == nil }.count
        let room = max(0, right - left - fixed - gap * CGFloat(max(0, row.cells.count - 1)))
        let share = flexible > 0 ? room / CGFloat(flexible) : 0
        var x = left
        var subX: CGFloat?
        let lineHeight: CGFloat = row.kind == .columns ? 28 : Theme.listRow
        for cell in row.cells {
            let width = cell.width.map { $0 * ch } ?? share
            let box = NSRect(x: x, y: 0, width: width, height: lineHeight)
            if cell.width == nil, subX == nil { subX = x }
            if let on = cell.check {
                drawCheck(in: NSRect(x: x + 1, y: floor((lineHeight - 12) / 2), width: 12, height: 12), on: on, enabled: cell.enabled)
            } else if !cell.text.isEmpty {
                let style = NSMutableParagraphStyle()
                style.lineBreakMode = .byTruncatingTail
                style.alignment = cell.align
                let font = row.kind == .columns ? Theme.small : cell.font
                var attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: row.kind == .columns ? Theme.dim : cell.color, .paragraphStyle: style]
                if row.kind == .columns { attrs[.kern] = 1.1 }
                let text = row.kind == .columns ? cell.text.uppercased() : cell.text
                let height = ceil(("Ag" as NSString).size(withAttributes: [.font: font]).height)
                (text as NSString).draw(with: NSRect(x: x, y: floor((lineHeight - height) / 2), width: width, height: height),
                                        options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine], attributes: attrs)
            }
            if let action = cell.action, cell.enabled { hits.append((box, action)) }
            x += width + gap
        }
        if !row.sub.isEmpty {
            let style = NSMutableParagraphStyle()
            style.lineBreakMode = .byTruncatingTail
            let from = subX ?? left
            (row.sub as NSString).draw(with: NSRect(x: from, y: Theme.listRow - 2, width: max(0, right - from), height: 16),
                                       options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                                       attributes: [.font: Theme.foot, .foregroundColor: row.subColor, .paragraphStyle: style])
        }
    }

    override func mouseDown(with event: NSEvent) {
        let point = convert(event.locationInWindow, from: nil)
        let action = hits.first { $0.0.contains(point) }?.1
        owner?.clicked(index, action: action, double: event.clickCount == 2)
    }
}
