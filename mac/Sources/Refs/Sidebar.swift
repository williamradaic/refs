import AppKit

/// What a sidebar row leads to.
enum SideTarget: Equatable {
    case view(String)
    case collection(String, group: String?)     // group: "pinned" or "project" when it can be moved there
    case context(String)
    case tag(String)
    case newCollection(String)                   // "+ new project" / "+ new course"
    case showHidden(String)                      // "N hidden" of a section
    case showOlder(String)                       // "N older terms" of a section
    case none
}

enum SideRow {
    case label(key: String, title: String, folded: Bool, sort: String)
    case nav(label: String, count: String, target: SideTarget, indent: CGFloat, dim: Bool, tip: String)
    case group(title: String, term: String?)
}

/// How each section looks on this Mac (like the column layout): its sort,
/// folded or not, hidden or not, and whether empty collections show. Pins and
/// hidden collections are different: they belong to the collections and are
/// saved with them (collections.json), so they follow you to your other Macs.
struct SidePrefs: Codable {
    var sort: [String: String] = ["pinned": "custom", "project": "custom", "course": "term"]
    var folded: [String: Bool] = [:]
    var hidden: [String] = []
    var empty: [String: Bool] = [:]
    var quiet = true

    static func load() -> SidePrefs {
        guard let data = UserDefaults.standard.data(forKey: "sidebar"),
              let saved = try? JSONDecoder().decode(SidePrefs.self, from: data) else { return SidePrefs() }
        return saved
    }
    func save() { UserDefaults.standard.set(try? JSONEncoder().encode(self), forKey: "sidebar") }
}

final class SidebarView: NSView, NSTableViewDataSource, NSTableViewDelegate {
    static let sorts = ["custom": "my order", "term": "by term", "az": "A–Z", "newest": "newest first",
                        "recent": "recently added to", "size": "most papers"]
    static let sortChoices = ["pinned": ["custom", "az", "newest", "recent", "size"],
                              "project": ["custom", "az", "newest", "recent", "size"],
                              "course": ["term", "az", "newest", "recent", "size"]]
    /// Sections that cannot be hidden: the way to everything else, and to settings.
    static let keepSections: Set<String> = ["library", "refs"]

    var prefs = SidePrefs.load()
    private var showHidden: [String: Bool] = [:]      // the "N hidden" lines, unfolded
    private var showOlder: [String: Bool] = [:]       // "N older terms" lines, unfolded
    private(set) var rows: [SideRow] = []
    private(set) var sections: [(key: String, title: String)] = []
    private let scroll = NSScrollView()
    let table = SideTable()
    private var sideCourse: String?                   // the course whose parts are listed

    init() {
        super.init(frame: .zero)
        let column = NSTableColumn(identifier: .init("side"))
        column.resizingMask = .autoresizingMask
        table.addTableColumn(column)
        table.headerView = nil
        table.rowHeight = Theme.rowHeight
        table.intercellSpacing = .zero
        table.backgroundColor = Theme.bg
        table.selectionHighlightStyle = .none
        table.style = .plain
        table.focusRingType = .none
        table.dataSource = self
        table.delegate = self
        table.target = self
        table.action = #selector(clicked)
        table.refusesFirstResponder = true
        table.owner = self
        // A project is dragged among the projects, a pin among the pins.
        table.registerForDraggedTypes([SidebarView.dragType])
        table.setDraggingSourceOperationMask(.move, forLocal: true)
        table.draggingDestinationFeedbackStyle = .regular
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = true
        scroll.backgroundColor = Theme.bg
        scroll.autoresizingMask = [.width, .height]
        scroll.scrollerStyle = .overlay
        scroll.contentInsets = NSEdgeInsets(top: 0, left: 0, bottom: 12, right: 0)
        addSubview(scroll)
    }
    required init?(coder: NSCoder) { fatalError() }

    override func layout() {
        super.layout()
        scroll.frame = bounds
    }

    func savePrefs() {
        prefs.save()
        reload()
    }

    // --- building the rows (drawSidebar on the page) -----------------------------------

    private func sorter(_ mode: String, pinned: Bool = false) -> (CollectionInfo, CollectionInfo) -> Bool {
        func az(_ a: CollectionInfo, _ b: CollectionInfo) -> Bool { a.name < b.name }
        func desc(_ key: @escaping (CollectionInfo) -> Double?) -> (CollectionInfo, CollectionInfo) -> Bool {
            return { a, b in
                let (x, y) = (key(a) ?? -.infinity, key(b) ?? -.infinity)
                return x != y ? x > y : az(a, b)
            }
        }
        switch mode {
        case "custom":
            return { a, b in
                let x = (pinned ? a.pinnedOrder : a.order) ?? .infinity
                let y = (pinned ? b.pinnedOrder : b.order) ?? .infinity
                return x != y ? x < y : az(a, b)
            }
        case "term": return { a, b in termRank(a.term) != termRank(b.term) ? termRank(a.term) > termRank(b.term) : az(a, b) }
        case "newest": return desc { $0.createdAt }
        case "recent": return desc { $0.usedAt }
        case "size": return { a, b in a.works != b.works ? a.works > b.works : az(a, b) }
        default: return az
        }
    }

    /// The top-level collections of a section, in the order shown (hidden ones too).
    func sectionTops(_ kind: String) -> [CollectionInfo] {
        Library.shared.collections.filter { !$0.name.contains("/") && (kind == "course") == $0.isCourse }
            .sorted(by: sorter(prefs.sort[kind] ?? "az"))
    }

    /// The names in a movable group (projects, or pins), in the order shown.
    func groupOrder(_ group: String) -> [String] {
        group == "pinned"
            ? Library.shared.collections.filter(\.pinned).sorted(by: sorter(prefs.sort["pinned"] ?? "custom", pinned: true)).map(\.name)
            : sectionTops("project").map(\.name)
    }

    /// Left out of a section unless its "N hidden" line is unfolded.
    func tucked(_ c: CollectionInfo, _ kind: String) -> Bool { c.hidden || ((prefs.empty[kind] ?? false) && c.works == 0) }
    func isShowingHidden(_ kind: String) -> Bool { showHidden[kind] ?? false }

    private func newestTerm(_ terms: [String?]) -> String? {
        terms.compactMap { $0 }.max { termRank($0) < termRank($1) }
    }

    private func olderLine(_ key: String, terms: Int, works: Int) -> SideRow {
        .nav(label: "\(showOlder[key] ?? false ? "▾" : "▸") \(terms) older term\(terms == 1 ? "" : "s")", count: String(works),
             target: .showOlder(key), indent: 2, dim: true, tip: "courses and folders of earlier terms")
    }

    private func collectionSection(_ kind: String) -> [SideRow] {
        let lib = Library.shared
        let list = lib.collections
        var parts: [String: [CollectionInfo]] = [:]            // parent name -> its parts
        for c in list where c.name.contains("/") {
            let parent = String(c.name[..<c.name.lastIndex(of: "/")!])
            parts[parent, default: []].append(c)
        }
        let open = showHidden[kind] ?? false
        let onTop = lib.collection?.split(separator: "/").first.map(String.init) ?? ""
        // A course's parts (its topics) are listed only while you are on that
        // course; a project's always are.
        func withParts(_ c: CollectionInfo) -> [CollectionInfo] {
            let shown = kind != "course" || c.top == onTop
            let below = (shown ? parts[c.name] ?? [] : []).sorted { a, b in
                let (x, y) = (a.order ?? .infinity, b.order ?? .infinity)
                return x != y ? x < y : a.name < b.name
            }.filter { open || !tucked($0, kind) }
            return [c] + below.flatMap(withParts)
        }
        let tops = sectionTops(kind)
        func entry(_ c: CollectionInfo, _ top: CollectionInfo) -> SideRow {
            let depth = c.name.split(separator: "/").count - 1
            let label = String(c.name.split(separator: "/").last ?? "") + (c.shared ? " ⇄" : "")
            let away = tucked(top, kind) || tucked(c, kind)
            let about = [c.kind, c.term ?? "", c.shared ? "shared with coauthors" : "", c.implicit ? "from its folder" : "",
                         c.folder.map { "folder \($0)" } ?? "", c.pinned ? "pinned" : "", away ? "hidden" : ""]
                .filter { !$0.isEmpty }.joined(separator: " · ")
            let movable = c.name == top.name && kind == "project"
            return .nav(label: label, count: String(c.works), target: .collection(c.name, group: movable ? "project" : nil),
                        indent: CGFloat(4 + 2 * depth), dim: away, tip: "#\(c.name): \(about)\(movable ? "; drag to move, right-click for more" : "; right-click for more")")
        }
        var out: [SideRow] = []
        let away = list.filter { c in
            let top = lib.collectionInfo[c.top] ?? c
            return (kind == "course") == top.isCourse && (tucked(c, kind) || tucked(top, kind))
        }.count
        // By term, only the newest term's courses (and those with no term) are
        // open; the earlier ones wait behind one line at the end.
        let byTerm = kind == "course" && prefs.sort["course"] == "term"
        let latest = byTerm ? newestTerm(tops.filter { open || !tucked($0, kind) }.map(\.term)) : nil
        func isOlder(_ c: CollectionInfo) -> Bool { latest != nil && c.term != nil && c.term != latest }
        let older = tops.filter { isOlder($0) && (open || !tucked($0, kind)) }
        var term: String?? = .none
        for top in tops {
            if tucked(top, kind) && !open { continue }
            // An older course stays in view while it is the one you are on.
            if isOlder(top) && !(showOlder["course"] ?? false) && onTop != top.name { continue }
            // Courses by term: a heading per term (right-click it to hide the term's courses).
            if byTerm, term == nil || term! != top.term {
                term = .some(top.term)
                out.append(.group(title: top.term ?? "no term", term: top.term))
            }
            for c in withParts(top) { out.append(entry(c, top)) }
        }
        if !older.isEmpty {
            out.append(olderLine("course", terms: Set(older.compactMap(\.term)).count, works: older.reduce(0) { $0 + $1.works }))
        }
        if away > 0 {
            out.append(.nav(label: "\(open ? "▾" : "▸") \(away) hidden", count: "", target: .showHidden(kind), indent: 2, dim: true,
                            tip: "hidden collections\(prefs.empty[kind] ?? false ? " and empty ones" : ""): click to show them"))
        }
        // The section ends with its own "+ new", which makes one of that kind.
        out.append(.nav(label: "+ new \(kind)", count: "", target: .newCollection(kind), indent: 4, dim: false, tip: ""))
        return out
    }

    func reload() {
        let lib = Library.shared
        guard let data = lib.sidebar else { return }
        let presets = data["presets"] as? JSONDict ?? [:]
        func count(_ key: String) -> Int? { presets[key] as? Int }
        func nav(_ label: String, _ count: Int?, _ target: SideTarget, indent: CGFloat = 2, tip: String = "") -> SideRow {
            .nav(label: label, count: count.map(String.init) ?? "", target: target, indent: indent, dim: false, tip: tip)
        }
        var built: [(String, String, [SideRow])] = []          // key, title, rows

        var body: [SideRow] = [nav("all papers", count("all"), .view("all")), nav("queue", count("queue"), .view("queue")),
                               nav("unread", count("unread"), .view("unread")), nav("reading", count("reading"), .view("reading"))]
        if count("skimmed") != nil { body.append(nav("skimmed", count("skimmed"), .view("skimmed"))) }
        body.append(nav("read", count("read"), .view("read")))
        body.append(nav("no pdf yet", count("wanted"), .view("wanted")))
        body.append(.nav(label: "batch import", count: "+", target: .view("import"), indent: 2, dim: false,
                         tip: "import a .bib, list of DOIs/URLs, or syllabus"))
        built.append(("library", "Library", body))

        built.append(("pinned", "Pinned", lib.collections.filter(\.pinned)
            .sorted(by: sorter(prefs.sort["pinned"] ?? "custom", pinned: true)).map { c in
                .nav(label: c.name + (c.shared ? " ⇄" : ""), count: String(c.works), target: .collection(c.name, group: "pinned"),
                     indent: 2, dim: c.hidden, tip: "#\(c.name) (pinned): drag to move, right-click for more")
            }))

        // Things that want a decision from you. "Only what needs a decision"
        // (the section's menu) leaves out the ones at 0, except the one you are on.
        body = []
        func review(_ view: String, _ label: String, _ n: Int?) {
            guard let n, !(prefs.quiet && n == 0 && lib.view != view) else { return }
            body.append(nav(label, n, .view(view)))
        }
        review("triage", "everything", (count("review") ?? 0) + (count("renames") ?? 0) + (count("copies") ?? 0))
        review("review", "needs review", count("review"))
        review("updates", "published", count("updates") ?? 0)
        review("renames", "renames", count("renames"))
        review("copies", "copies", count("copies"))
        review("downloads", "downloads", count("downloads"))
        review("inbox", "inbox", count("inbox"))
        if let n = count("unprocessed"), n > 0 { body.append(nav("not identified", n, .view("unprocessed"))) }
        if body.isEmpty { body.append(.nav(label: "nothing to decide", count: "", target: .none, indent: 2, dim: true, tip: "")) }
        built.append(("review", "Triage", body))

        built.append(("project", "Projects", collectionSection("project")))
        built.append(("course", "Courses", collectionSection("course")))

        // Folders that are not collections arrive as keys like
        // "referee/econometrica", each with its area and term. The layout says
        // which areas get a heading of their own, in order; within an area that
        // has terms, group by term, newest first.
        struct Entry { let key: String; let rest: [String]; let count: Int; let term: String? }
        var areas: [String: [Entry]] = [:]
        var areaOrder: [String] = []
        for c in data["contexts"] as? [JSONDict] ?? [] {
            if let stands = c["collection"] as? String, !stands.isEmpty { continue }     // listed above, as a collection
            let key = c["key"] as? String ?? ""
            let name = c["area"] as? String ?? String(key.split(separator: "/").first ?? "")
            let rest = key.split(separator: "/").dropFirst().map(String.init)
            if areas[name] == nil { areaOrder.append(name) }
            areas[name, default: []].append(Entry(key: key, rest: rest, count: c["count"] as? Int ?? 0, term: c["term"] as? String))
        }
        let listed = ["dump"] + (data["areas"] as? [String] ?? [])
        for area in listed where area != "dump" {
            guard var entries = areas[area] else { continue }
            body = []
            let termed = entries.contains { $0.term != nil }
            if termed { entries = entries.enumerated().sorted { a, b in
                termRank(a.element.term) != termRank(b.element.term) ? termRank(a.element.term) > termRank(b.element.term) : a.offset < b.offset
            }.map(\.element) }
            let latest = termed ? newestTerm(entries.map(\.term)) : nil
            let older = entries.filter { latest != nil && $0.term != nil && $0.term != latest }
            let sectionKey = "area:\(area)"
            var term: String?
            for e in entries {
                if latest != nil, let t = e.term, t != latest, !(showOlder[sectionKey] ?? false), lib.context != e.key { continue }
                let grouped = e.term != nil && e.rest.count > 1
                if grouped, e.term != term {
                    term = e.term
                    body.append(.group(title: term ?? "", term: nil))
                }
                body.append(nav(e.rest.last ?? area, e.count, .context(e.key), indent: grouped ? 4 : 2))
            }
            if !older.isEmpty {
                body.append(olderLine(sectionKey, terms: Set(older.compactMap(\.term)).count, works: older.reduce(0) { $0 + $1.count }))
            }
            built.append((sectionKey, area, body))
        }
        body = []
        for area in areaOrder where !listed.contains(area) {
            for e in areas[area] ?? [] { body.append(nav(e.key, e.count, .context(e.key))) }
        }
        built.append(("other", "Other", body))
        built.append(("fields", "Fields", (data["fields"] as? [[Any]] ?? []).compactMap { pair in
            guard let tag = pair.first as? String else { return nil }
            return nav(tag, pair.last as? Int, .tag(tag))
        }))
        built.append(("refs", "refs", [
            .nav(label: "sidebar", count: "", target: .view("sidebar"), indent: 2, dim: false, tip: "every collection, to pin or hide many at once; every section's options"),
            .nav(label: "settings", count: ",", target: .view("settings"), indent: 2, dim: false, tip: "folders, notes, AI, API key"),
        ]))

        // Each section: a heading (click folds it, right-click has its options),
        // then its entries. A section with nothing in it is left out.
        sections = built.filter { !$0.2.isEmpty }.map { ($0.0, $0.1) }
        var all: [SideRow] = []
        for (key, title, body) in built where !body.isEmpty && !prefs.hidden.contains(key) {
            let folded = prefs.folded[key] ?? false
            let choices = SidebarView.sortChoices[key]
            let mode = prefs.sort[key] ?? ""
            let sortName = choices != nil && mode != choices![0] ? " · \(SidebarView.sorts[mode] ?? mode)" : ""
            all.append(.label(key: key, title: title, folded: folded, sort: sortName))
            if !folded { all.append(contentsOf: body) }
        }
        rows = all
        sideCourse = currentCourse()
        let visible = scroll.contentView.bounds.origin
        table.reloadData()
        scroll.contentView.scroll(to: visible)
    }

    private func currentCourse() -> String? {
        let lib = Library.shared
        guard let name = lib.collection else { return nil }
        let top = name.split(separator: "/").first.map(String.init) ?? name
        return lib.collectionInfo[top]?.isCourse == true ? top : nil
    }

    /// The selection moved: repaint, or rebuild when another course's parts are due.
    func mark() {
        if currentCourse() != sideCourse { reload() } else { table.enumerateAvailableRowViews { view, _ in
            (view.view(atColumn: 0) as? SideCell)?.needsDisplay = true
        } }
        Library.shared.window?.footer.drawKeys()
    }

    func isOn(_ target: SideTarget) -> Bool {
        let lib = Library.shared
        switch target {
        case let .collection(name, _): return name == lib.collection
        case let .context(key): return key == lib.context
        case let .tag(tag): return tag == lib.tag
        case let .view(view): return lib.context == nil && lib.tag == nil && lib.collection == nil && view == lib.view
        default: return false
        }
    }

    // --- the table -------------------------------------------------------------------------

    func numberOfRows(in tableView: NSTableView) -> Int { rows.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("side")
        let cell = tableView.makeView(withIdentifier: id, owner: nil) as? SideCell ?? SideCell()
        cell.identifier = id
        cell.owner = self
        cell.row = rows[row]
        if case let .nav(_, _, _, _, _, tip) = rows[row] { cell.toolTip = tip.isEmpty ? nil : tip }
        else if case .label = rows[row] { cell.toolTip = "click to fold or unfold; right-click for its options" }
        else { cell.toolTip = nil }
        return cell
    }

    func tableView(_ tableView: NSTableView, heightOfRow row: Int) -> CGFloat {
        if case .label = rows[row] { return Theme.rowHeight + 12 }       // room above a section's heading
        return Theme.rowHeight
    }

    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { false }

    // --- moving: drag a project among the projects, a pin among the pins --------------------

    private static let dragType = NSPasteboard.PasteboardType("me.radaic.refs.sidebar-row")

    /// The group ("project" or "pinned") and name of a row that can be moved.
    private func movable(_ row: Int) -> (group: String, name: String)? {
        guard rows.indices.contains(row), case let .nav(_, _, .collection(name, group?), _, _, _) = rows[row] else { return nil }
        return (group, name)
    }

    func tableView(_ tableView: NSTableView, pasteboardWriterForRow row: Int) -> NSPasteboardWriting? {
        guard let (group, name) = movable(row) else { return nil }
        let item = NSPasteboardItem()
        item.setString("\(group)\t\(name)", forType: SidebarView.dragType)
        return item
    }

    /// A drag that ends anywhere (dropped, or let go outside) leaves the rows as they are drawn from the data.
    func tableView(_ tableView: NSTableView, draggingSession session: NSDraggingSession, endedAt screenPoint: NSPoint, operation: NSDragOperation) {
        tableView.reloadData()
    }

    private func dragged(_ info: NSDraggingInfo) -> (group: String, name: String)? {
        guard let parts = info.draggingPasteboard.string(forType: SidebarView.dragType)?.components(separatedBy: "\t"), parts.count == 2 else { return nil }
        return (parts[0], parts[1])
    }

    /// Where a drop at `row` would put it: before the next movable row of the
    /// same group at or after `row`, or at the end when dropped just under the last one.
    private func target(_ group: String, at row: Int) -> (before: String?, valid: Bool) {
        let mine = rows.indices.filter { movable($0)?.group == group }
        guard let first = mine.first, let last = mine.last else { return (nil, false) }
        // A project's parts sit under it: the group reaches down to the row before the section's "+ new" line or its end.
        var end = last
        while end + 1 < rows.count, case let .nav(_, _, .collection(_, nil), _, _, _) = rows[end + 1] { end += 1 }
        guard row >= first, row <= end + 1 else { return (nil, false) }
        return (mine.first { $0 >= row }.flatMap { movable($0)?.name }, true)
    }

    func tableView(_ tableView: NSTableView, validateDrop info: NSDraggingInfo, proposedRow row: Int,
                   proposedDropOperation dropOperation: NSTableView.DropOperation) -> NSDragOperation {
        guard let (group, _) = dragged(info) else { return [] }
        let row = dropOperation == .on ? row + 1 : row
        guard target(group, at: row).valid else { return [] }
        tableView.setDropRow(row, dropOperation: .above)
        return .move
    }

    func tableView(_ tableView: NSTableView, acceptDrop info: NSDraggingInfo, row: Int, dropOperation: NSTableView.DropOperation) -> Bool {
        guard let (group, name) = dragged(info) else { return false }
        return move(name, in: group, toRow: row)
    }

    /// Where each row would take a dragged project, for the script runner.
    func dropPlan(_ group: String) -> String {
        rows.indices.map { row -> String in
            let place = target(group, at: row)
            return "\(row):\(place.valid ? "before \(place.before ?? "(end)")" : "-")"
        }.joined(separator: " ")
    }

    /// Put a project (or a pin) where a drop at `row` would: the engine keeps the order.
    @discardableResult
    func move(_ name: String, in group: String, toRow row: Int) -> Bool {
        let place = target(group, at: row)
        guard place.valid, place.before != name else { return false }
        var order = groupOrder(group).filter { $0 != name }
        if let before = place.before, let at = order.firstIndex(of: before) { order.insert(name, at: at) } else { order.append(name) }
        prefs.sort[group] = "custom"              // the section switches to "my order"
        prefs.save()
        Task { @MainActor in
            let reply = await Engine.shared.post("api/collections/arrange", ["names": order, "field": group == "pinned" ? "pinned" : "order"])
            if let problem = reply.detail { Library.shared.say(problem, 8) }
            Library.shared.dropCollectionCache()
            Library.shared.loadSidebar()
        }
        return true
    }

    func tableView(_ tableView: NSTableView, rowViewForRow row: Int) -> NSTableRowView? {
        let id = NSUserInterfaceItemIdentifier("siderow")
        if let reused = tableView.makeView(withIdentifier: id, owner: nil) as? FlatRowView { return reused }
        let view = FlatRowView()
        view.identifier = id
        return view
    }

    @objc private func clicked() {
        let row = table.clickedRow
        guard rows.indices.contains(row) else { return }
        let lib = Library.shared
        switch rows[row] {
        case let .label(key, _, folded, _):
            prefs.folded[key] = !folded
            savePrefs()
        case let .nav(_, _, target, _, _, _):
            switch target {
            case let .view(view): lib.go(view: view)
            case let .collection(name, _): lib.go(collection: name)
            case let .context(key): lib.go(context: key)
            case let .tag(tag): lib.go(tag: tag)
            case let .newCollection(kind): CollectionForm.show(kind: kind)
            case let .showHidden(kind): showHidden[kind] = !(showHidden[kind] ?? false); reload()
            case let .showOlder(key): showOlder[key] = !(showOlder[key] ?? false); reload()
            case .none: break
            }
        case .group: break
        }
    }

    func toggleShowHidden(_ kind: String) {
        showHidden[kind] = !(showHidden[kind] ?? false)
        reload()
    }
}

/// A row that draws its cell into its own layer (one layer per row, not two).
final class FlatRowView: NSTableRowView {
    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        canDrawSubviewsIntoLayer = true
    }
    required init?(coder: NSCoder) { fatalError() }
    override func drawBackground(in dirtyRect: NSRect) {
        Theme.bg.setFill()
        dirtyRect.fill()
    }
}

/// The sidebar's table: a right-click opens the menu of the row under it.
final class SideTable: NSTableView {
    weak var owner: SidebarView?
    override func menu(for event: NSEvent) -> NSMenu? {
        let row = self.row(at: convert(event.locationInWindow, from: nil))
        guard let owner, owner.rows.indices.contains(row) else { return nil }
        return Menus.sidebar(owner.rows[row], in: owner)
    }
}

/// One sidebar row, drawn directly: a section heading with its rule, a term
/// heading, or an entry with its count.
final class SideCell: NSView {
    weak var owner: SidebarView?
    var row: SideRow = .group(title: "", term: nil) { didSet { needsDisplay = true } }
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
        let ch = Theme.ch
        switch row {
        case let .label(_, title, folded, sort):
            // Small capitals, then a rule to the edge.
            let attrs: [NSAttributedString.Key: Any] = [.font: Theme.small, .foregroundColor: Theme.dim, .kern: 1.3]
            // The fold mark shows while folded, or under the pointer.
            if folded || hovering {
                ((folded ? "▸" : "▾") as NSString).draw(at: NSPoint(x: 0.6 * ch, y: bounds.height - 18), withAttributes: [.font: Theme.small, .foregroundColor: Theme.dim])
            }
            let text = NSMutableAttributedString(string: title.uppercased(), attributes: attrs)
            text.append(NSAttributedString(string: sort, attributes: [.font: Theme.small, .foregroundColor: Theme.faint]))
            let size = text.size()
            let y = bounds.height - size.height - 4
            text.draw(at: NSPoint(x: 2 * ch, y: y))
            Theme.line.setFill()
            NSRect(x: 2 * ch + size.width + ch, y: floor(y + size.height / 2), width: max(0, bounds.width - 3 * ch - size.width), height: 1).fill()
        case let .group(title, _):
            (title as NSString).draw(at: NSPoint(x: 2 * ch, y: 2), withAttributes: [.font: Theme.font, .foregroundColor: Theme.dim])
        case let .nav(label, count, target, indent, dim, _):
            let on = owner?.isOn(target) ?? false
            let clickable = target != .none
            if on || (hovering && clickable) {
                Theme.sel.setFill()
                bounds.fill()
            }
            if on {
                Theme.accent.setFill()
                NSRect(x: 0, y: 0, width: 2, height: bounds.height).fill()
            }
            let color = on ? Theme.accent : dim ? Theme.faint : Theme.fg
            let countAttrs: [NSAttributedString.Key: Any] = [.font: Theme.font, .foregroundColor: on ? Theme.accent : Theme.faint]
            let countSize = (count as NSString).size(withAttributes: countAttrs)
            let right = bounds.width - 2 * ch
            (count as NSString).draw(at: NSPoint(x: right - countSize.width, y: 2), withAttributes: countAttrs)
            let style = NSMutableParagraphStyle()
            style.lineBreakMode = .byTruncatingTail
            let x = indent * ch
            let room = max(0, right - countSize.width - ch - x)
            (label as NSString).draw(in: NSRect(x: x, y: 2, width: room, height: bounds.height - 2),
                                     withAttributes: [.font: Theme.font, .foregroundColor: color, .paragraphStyle: style])
        }
    }
}
