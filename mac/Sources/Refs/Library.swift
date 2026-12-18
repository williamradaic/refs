import AppKit

/// A row of the list as drawn: a paper, or a heading between groups of papers
/// (a reading list's part, "★ up next").
enum ListRow {
    case topic(String)
    case item(Int)          // index into Library.items
}

/// The app's state and what it does with it: the counterpart of the web
/// page's app.js. One instance; the views read it and call back into it.
final class Library {
    static let shared = Library()

    // --- what is shown -----------------------------------------------------------
    var query = ""                  // what is typed in the search bar
    var view = "all"                // sidebar preset: all | queue | unread | reading | skimmed | read | review | wanted | unprocessed
    var context: String?            // selected folder key, e.g. "referee/econometrica"
    var collection: String?         // selected course or project, e.g. "220a" or "219a/public-economics"
    var collectionFilter = "all"    // the workspace's pill: all | queued | unread | reading | skimmed | read | wanted
    var tag: String?                // selected field tag
    var scope = "library"           // "library" = papers only, "all" = course material too

    var raw: [Item] = []            // the engine's answer, in its order
    var collectionAll: [Item]?      // every paper of the collection shown (for the pills' counts)
    var items: [Item] = []          // what the list shows, sorted
    var rows: [ListRow] = []        // items with their headings
    var selected = 0                // index of the highlighted item
    var asked = false               // Haiku chose this order: keep it
    var sortedSearch = false        // a column was chosen during a search: it wins over the ranking
    private var lastQuery = ""

    // Rows ticked for a batch action (⌘-click, ⇧-click, x), in the order ticked.
    private(set) var markedOrder: [String] = []
    private(set) var marked: [String: Item] = [:]

    // --- what the engine said about the library ------------------------------------
    var sidebar: JSONDict?
    var collectionInfo: [String: CollectionInfo] = [:]
    var collections: [CollectionInfo] = []
    var dump = "refs-library"       // the library folder's name (settings: `dump`)
    var proxy = ""                  // the library proxy, "" = none
    var libraryRoot: URL?           // where the engine's relative paths start (to open PDFs straight from disk)
    private var collectionList: [CollectionInfo]?     // /api/collections, dropped after any change
    private var folderList: [String]?                 // /api/folders, dropped after any filing

    /// The page shown in place of the list (a triage queue, Downloads, settings, …), if any.
    private(set) var page: Page?
    var lastBatch = 0               // how many files the last "rename" in triage renamed (u undoes them)
    var lastFiled = 0               // how many files the last file to… / copy to… moved (u undoes them)
    var adding = false              // the bar is in "add a paper" mode

    /// The column the list is sorted by (nil: the default order), remembered.
    var sort: (col: String, dir: String)? {
        didSet {
            if let sort { UserDefaults.standard.set("\(sort.col) \(sort.dir)", forKey: "sort") }
            else { UserDefaults.standard.removeObject(forKey: "sort") }
        }
    }

    weak var window: MainWindowController?
    private var listToken = 0
    private var searchTask: Task<Void, Never>?

    private init() {
        if let saved = UserDefaults.standard.string(forKey: "sort")?.split(separator: " "), saved.count == 2 {
            sort = (String(saved[0]), String(saved[1]))
        }
    }

    // --- small helpers -----------------------------------------------------------------

    /// The highlighted paper: a row of the list, or the paper a page's row stands for.
    var current: Item? {
        if let page { return page.currentItem }
        return items.indices.contains(selected) ? items[selected] : nil
    }

    func say(_ text: String, _ seconds: Double = 4) { window?.footer.say(text, seconds) }

    /// Words typed in the search bar (not just filters such as #220a or year:2019):
    /// then the list is ranked by match, not sorted.
    var searchWords: Bool {
        query.split(whereSeparator: \.isWhitespace).contains { !$0.contains(":") && !$0.hasPrefix("#") && $0 != "?" }
    }

    /// The views that are pages of their own rather than lists of papers.
    static func makePage(_ view: String) -> Page? {
        switch view {
        case "triage": return TriagePage(view: view, only: nil)
        case "review": return TriagePage(view: view, only: "review")
        case "renames": return TriagePage(view: view, only: "rename")
        case "copies": return TriagePage(view: view, only: "copies")
        case "downloads": return DownloadsPage()
        case "inbox": return InboxPage()
        case "updates": return UpdatesPage()
        case "import": return ImportPage.shared
        case "settings": return SettingsPage()
        case "sidebar": return SidebarPage()
        default: return nil
        }
    }

    // --- sidebar ----------------------------------------------------------------------

    func loadSidebar(then: (() -> Void)? = nil) {
        Task { @MainActor in
            defer { then?() }
            guard let data = try? await Engine.shared.get("api/sidebar") else { return }
            self.sidebar = data
            let (dumpWas, proxyWas) = (self.dump, self.proxy)
            self.dump = data["dump"] as? String ?? self.dump
            self.proxy = data["proxy"] as? String ?? ""
            // The detail pane names the library folder and the proxy: redraw it if it got there first.
            if dumpWas != self.dump || proxyWas != self.proxy { self.window?.detail.show() }
            self.collections = (data["collections"] as? [JSONDict] ?? []).map(CollectionInfo.init)
            self.collectionInfo = Dictionary(self.collections.map { ($0.name, $0) }, uniquingKeysWith: { a, _ in a })
            self.window?.sidebar.reload()
            self.window?.list.reloadWorkspaceBar()
            self.updateDockBadge()
        }
    }

    /// The Dock icon shows how many papers are on the reading queue.
    private func updateDockBadge() {
        let queue = (sidebar?["presets"] as? JSONDict)?["queue"] as? Int ?? 0
        NSApp.dockTile.badgeLabel = queue > 0 ? String(queue) : nil
    }

    /// The folder the engine's relative paths start from, so a PDF opens
    /// straight from disk instead of through the engine.
    private var offeredSetup = false

    func loadLibraryRoot() {
        Task { @MainActor in
            // A refs that was never set up: its first-run screens are the page's, shown in a window.
            if !self.offeredSetup, let state = try? await Engine.shared.get("api/onboarding"), state["needed"] as? Bool == true {
                self.offeredSetup = true
                WebWindowController.show(view: "all", title: "refs — set up")
            }
            guard let data = try? await Engine.shared.get("api/settings"),
                  let fields = data["fields"] as? [JSONDict],
                  let root = fields.first(where: { $0["kind"] as? String == "library" })?["value"] as? String,
                  !root.isEmpty else { return }
            self.libraryRoot = URL(fileURLWithPath: (root as NSString).expandingTildeInPath)
        }
    }

    /// Choose what the middle pane shows, as a click in the sidebar does: a
    /// list of papers, or one of the pages.
    func go(view: String = "all", collection: String? = nil, context: String? = nil, tag: String? = nil) {
        window?.detail.flushNote()
        page?.leave()
        self.view = view
        self.collection = collection
        self.collectionFilter = "all"
        self.context = context
        self.tag = tag
        let wanted = collection == nil && context == nil && tag == nil ? Library.makePage(view) : nil
        if let wanted {
            page = wanted
            items = []; rows = []; raw = []; collectionAll = nil; selected = 0
            listToken += 1                      // an answer still on its way belongs to the list that was left
            searchTask?.cancel()
            window?.list.show(page: true)
            window?.window?.makeFirstResponder(nil)       // the list is hidden: keys go to the page, not to a field
            window?.sidebar.mark()
            window?.header.setCount("")
            window?.detail.showPage(NSAttributedString())
            wanted.load()
            return
        }
        leavePage()
        window?.sidebar.mark()
        search(instant: true)
    }

    /// Back from a page to the list of papers.
    func leavePage() {
        guard page != nil else { return }
        page?.leave()
        page = nil
        window?.list.show(page: false)
        window?.window?.makeFirstResponder(window?.list.table)
        window?.footer.drawKeys()
    }

    func goHome() {
        query = ""
        collection = nil; context = nil; tag = nil; view = "all"
        leavePage()
        setAdding(false)
        window?.header.setQuery("")
        window?.sidebar.mark()
        search(instant: true)
    }

    // --- the list ----------------------------------------------------------------------

    // The last answers for the sidebar's views (nothing typed), so going back to
    // one paints at once; the engine is still asked, and the list redrawn only
    // if its answer differs.
    private var cache: [String: (items: [Item], digest: Int)] = [:]
    private var cacheOrder: [String] = []
    private var shownKey = ""
    private var shownDigest = 0

    private func remember(_ key: String, _ items: [Item], _ digest: Int) {
        cache[key] = (items, digest)
        cacheOrder.removeAll { $0 == key }
        cacheOrder.append(key)
        while cacheOrder.count > 8 { cache[cacheOrder.removeFirst()] = nil }
    }

    /// Put an answer on screen.
    private func show(_ found: [Item], asked: Bool, keep keepId: String?) {
        if collection != nil {
            collectionAll = found
            raw = filtered(found, collectionFilter)
        } else {
            collectionAll = nil
            raw = found
        }
        self.asked = asked
        sortItems()
        for item in items where marked[item.id] != nil { marked[item.id] = item }
        selected = keepId.flatMap { id in items.firstIndex { $0.id == id } } ?? 0
        let before = ProcessInfo.processInfo.systemUptime
        window?.list.reload()
        window?.detail.show()
        onListed?(found.count, (ProcessInfo.processInfo.systemUptime - before) * 1000)
    }

    /// Load the list. `ask`: "off" while typing (local search only, instant);
    /// "auto" on Enter, which lets the engine ask Haiku when the query reads
    /// like a description and the local results look unsure, or starts with "?".
    /// `instant`: a move in the sidebar, which shows the view's last answer
    /// while the engine is asked again.
    func search(keep keepId: String? = nil, ask: String = "off", instant: Bool = false) {
        // On a page, "load the list again" means the page (after a change made from it).
        if let page { page.load(); return }
        listToken += 1
        let token = listToken
        searchTask?.cancel()
        if query != lastQuery {                // a new search: ranked again, ≈ shown or not
            lastQuery = query
            sortedSearch = false
        }
        // The sidebar selection becomes ordinary filters; the typed query goes
        // first, so a leading "?" (always ask Haiku) stays leading.
        var parts: [String] = []
        if !query.isEmpty { parts.append(query) }
        if let collection { parts.append("#\(collection)") }
        if let context { parts.append(context == "dump" ? "area:dump" : "in:\(context)") }
        if let tag { parts.append("tag:" + tag.split(whereSeparator: \.isWhitespace).joined(separator: "-")) }
        let params = ["q": parts.joined(separator: " "), "view": view, "scope": scope, "ask": ask]
        let key = "\(params["q"]!)\n\(view)\n\(scope)"
        let plain = query.isEmpty && ask == "off"          // a view of the sidebar: worth remembering

        var keepId = keepId
        var painted = false
        if instant, plain, let known = cache[key] {
            show(known.items, asked: false, keep: keepId)
            shownKey = key
            shownDigest = known.digest
            painted = true
        }
        let unless = plain && shownKey == key ? shownDigest : nil

        searchTask = Task { @MainActor in
            // Asking Haiku takes a few seconds: say so if the answer is slow to come.
            let waiting = ask == "off" ? nil : Task { @MainActor in
                try? await Task.sleep(nanoseconds: 400_000_000)
                if !Task.isCancelled { self.say("asking Haiku …", 0) }
            }
            let result = try? await Engine.shared.search(params, unless: unless)
            waiting?.cancel()
            guard token == self.listToken, !Task.isCancelled else { return }
            guard let result else { self.say("refs does not answer", 8); return }
            guard let answer = result.answer else {      // the list shown is what the engine has
                if let keepId, let at = self.items.firstIndex(where: { $0.id == keepId }), at != self.selected { self.select(at) }
                // A reload after a change: the paper's details may differ even where its row does not.
                else if !painted { self.window?.detail.show() }
                return
            }
            if let error = answer.error { self.say(error) }
            else if let message = answer.message, !message.isEmpty { self.say("✦ \(message)", 9) }
            else if ask != "off" { self.say("") }
            // The list was painted from memory a moment ago: stay on the row you are on.
            if keepId == nil, self.shownKey == key { keepId = self.current?.id }
            self.show(answer.items, asked: answer.asked, keep: keepId)
            self.shownKey = plain ? key : ""
            self.shownDigest = result.digest
            if plain { self.remember(key, answer.items, result.digest) }
        }
    }

    /// Called after each load of the list (the script runner times them).
    var onListed: ((Int, Double) -> Void)?        // how many rows, and the milliseconds drawing them took

    /// The workspace's filter pills.
    func filtered(_ all: [Item], _ filter: String) -> [Item] {
        switch filter {
        case "all", "": return all
        case "queued": return all.filter(\.isQueued)
        case "wanted": return all.filter { !$0.hasPDF }
        default: return all.filter { $0.readStatus == filter }
        }
    }

    func setCollectionFilter(_ filter: String) {
        collectionFilter = filter
        guard let all = collectionAll else { return }
        let keep = current?.id
        raw = filtered(all, filter)
        sortItems()
        selected = keep.flatMap { id in items.firstIndex { $0.id == id } } ?? 0
        window?.list.reload()
        window?.detail.show()
    }

    /// Where a paper sits in the reading list being shown. In a collection: the
    /// part it is in (219a/public-economics, ordered and labelled by the
    /// collection's details), else the readings/<topic> folder its PDF sits in,
    /// else "other", last. In a folder: the topic.
    private func group(of item: Item) -> (order: Double, label: String, heading: String) {
        func pad(_ n: Double?) -> String { n.map { String(format: "%02d ", Int($0)) } ?? "" }
        if let collection {
            if let part = item.collections.first(where: { $0.hasPrefix(collection + "/") }) {
                let info = collectionInfo[part]
                let label = info?.label ?? String(part.dropFirst(collection.count + 1)).replacingOccurrences(of: "-", with: " ")
                return (info?.order ?? 500, label, pad(info?.order) + label)
            }
            let top = collection.split(separator: "/").first.map(String.init) ?? collection
            if let loc = item.locations.first(where: { $0.topic != nil && ($0.slug ?? "").lowercased() == top }) {
                let order = loc.topicOrder.map(Double.init)
                return (order ?? 500, loc.topic!, pad(order) + loc.topic!)
            }
            return (999, "", "other")
        }
        let loc = item.locations.first { $0.context == context } ?? item.locations.first
        let label = loc?.topic ?? loc?.section ?? "unfiled"
        let order = loc?.topicOrder.map(Double.init)
        return (order ?? 999, label, pad(order) + label)
    }

    private enum SortKey: Comparable {
        case number(Double), text(String)
        static func < (a: SortKey, b: SortKey) -> Bool {
            switch (a, b) {
            case let (.number(x), .number(y)): return x < y
            case let (.text(x), .text(y)): return x < y
            case (.number, .text): return true
            case (.text, .number): return false
            }
        }
    }

    private static let last = "\u{FFFF}"     // sorts after every real string: empty values go to the end
    private static let readRank = ["reading": "1", "skimmed": "2", "read": "3", "unread": "4"]
    private static let statusRank: [String: Double] = ["confirmed": 0, "verified": 1, "imported": 2, "extracted": 3,
                                                        "needs-review": 4, "no-file": 5, "confidential": 6, "classified": 7]

    private func sortKey(_ col: String, _ i: Item) -> SortKey {
        switch col {
        case "rd":
            if let queued = i.queued { return .text((i.queuePriority == "next" ? "00" : "01") + queued) }
            return .text(Library.readRank[i.readStatus ?? ""] ?? "9")
        case "st": return .number(Library.statusRank[i.status ?? ""] ?? 8)
        case "nt": return .text(i.hasNote ? "0" : i.marks > 0 ? "1" : "2")
        case "authors": return .text((i.authors.first ?? Library.last).lowercased())
        case "year": return .number(Double(i.year ?? 0))
        case "title": return .text((i.title ?? Library.last).lowercased())
        case "abbr": return .text((i.abbr ?? i.venueLabel ?? Library.last).lowercased())
        case "venue": return .text((i.venueLabel ?? Library.last).lowercased())
        case "read_at": return .text(i.readAt ?? "")
        case "added": return .number(i.addedAt ?? -.infinity)
        case "modified": return .number(i.modifiedAt ?? -.infinity)
        case "in_refs": return .number(i.inRefsAt ?? -.infinity)
        default: return .number(Double(i.rank))        // mt: the search's own ranking
        }
    }

    /// Order `raw` into `items`, and work out the headings between them.
    func sortItems() {
        let chosen = asked || (searchWords && !sortedSearch) ? nil : sort
        if let chosen {
            let keyed = raw.enumerated().map { (n, item) in (item, sortKey(chosen.col, item), n) }
            let down = chosen.dir == "desc"
            items = keyed.sorted { a, b in
                if a.1 != b.1 { return down ? b.1 < a.1 : a.1 < b.1 }
                return down ? b.2 < a.2 : a.2 < b.2
            }.map(\.0)
        } else if collection != nil, collectionFilter == "queued", query.isEmpty {
            items = raw.sorted { a, b in
                let (x, y) = (a.queuePriority != "next", b.queuePriority != "next")
                if x != y { return !x }
                return (a.queued ?? "") < (b.queued ?? "")
            }
        } else if collection != nil, query.isEmpty {
            // A collection: like a reading list, part by part, each part's
            // papers in the engine's order.
            let keyed = raw.enumerated().map { (n, item) in (item, group(of: item), n) }
            items = keyed.sorted { a, b in
                if a.1.order != b.1.order { return a.1.order < b.1.order }
                let byLabel = a.1.label.compare(b.1.label, locale: .current)
                if byLabel != .orderedSame { return byLabel == .orderedAscending }
                return a.2 < b.2
            }.map(\.0)
        } else if context == nil, query.isEmpty, view != "queue" {
            // No column chosen, no course, nothing typed: list like a bibliography.
            let keyed = raw.map { item in
                (item, "\((item.authors.first ?? Library.last).lowercased()) \(item.year ?? 9999)")
            }
            items = keyed.sorted { $0.1.compare($1.1, locale: .current) == .orderedAscending }.map(\.0)
        } else if view == "queue", query.isEmpty {     // up-next first, then oldest queued first (the engine's order)
            items = raw
        } else {
            items = raw
        }
        buildRows()
    }

    private func buildRows() {
        let noSort = sort == nil || asked || (searchWords && !sortedSearch)
        let inQueue = (view == "queue" || collectionFilter == "queued") && query.isEmpty && noSort
        let hasUpNext = inQueue && items.contains { $0.queuePriority == "next" }
        let grouped = !inQueue && (context != nil || collection != nil) && query.isEmpty && noSort
        var built: [ListRow] = []
        built.reserveCapacity(items.count + 8)
        var lastHeading: String?
        for (n, item) in items.enumerated() {
            if hasUpNext {
                let heading = item.queuePriority == "next" ? "★ up next" : "queue"
                if heading != lastHeading { lastHeading = heading; built.append(.topic(heading)) }
            } else if grouped {
                let heading = group(of: item).heading
                if heading != lastHeading { lastHeading = heading; built.append(.topic(heading)) }
            }
            built.append(.item(n))
        }
        rows = built
    }

    /// The line above the list: how many, and how they are ordered.
    var countLine: String {
        let ranked = searchWords && !(sort != nil && sortedSearch)
        return "\(items.count) \(scope == "all" ? "items" : "works")" +
            (asked ? " · ✦ ranked by Haiku" : ranked ? " · ranked by match" : "")
    }

    /// Sort the list by a column, or nil for the default order.
    func setSort(_ new: (col: String, dir: String)?) {
        if searchWords { sortedSearch = new != nil }
        sort = new
        let keep = current?.id
        sortItems()
        selected = keep.flatMap { id in items.firstIndex { $0.id == id } } ?? 0
        window?.list.reload()
    }

    func select(_ index: Int, scroll: Bool = true) {
        guard page == nil, !items.isEmpty else { return }
        selected = max(0, min(items.count - 1, index))
        window?.list.showSelection(scroll: scroll)
        window?.detail.show()
    }

    // --- batch selection -----------------------------------------------------------------

    func mark(_ index: Int, on: Bool? = nil) {
        guard items.indices.contains(index) else { return }
        let item = items[index]
        if on ?? (marked[item.id] == nil) {
            if marked[item.id] == nil { markedOrder.append(item.id) }
            marked[item.id] = item
        } else {
            marked[item.id] = nil
            markedOrder.removeAll { $0 == item.id }
        }
    }

    var markedItems: [Item] { markedOrder.compactMap { marked[$0] } }

    func paintMarks() {
        window?.list.repaintRows()
        window?.detail.show()
        window?.footer.drawKeys()
    }

    func clearMarks() {
        marked.removeAll()
        markedOrder.removeAll()
        paintMarks()
    }

    /// The PDF a batch action moves for each paper: the copy in the library
    /// folder if there is one, else the one in the folder shown, else its first.
    func primaryPath(_ item: Item) -> String? {
        let locs = item.locations
        let inDump = locs.first { $0.path == dump || $0.path.hasPrefix(dump + "/") }
        return (inDump ?? locs.first { $0.context == context } ?? locs.first)?.path
    }

    // --- actions (shared by keys, menus and buttons) -----------------------------------------

    /// The key a project's own .bib uses for this paper, when the list shows
    /// that project; else refs' citekey.
    func preferredCitekey(_ item: Item, work: JSONDict? = nil) -> (key: String, alias: Bool, file: String) {
        guard let citekey = item.citekey else { return ("", false, "") }
        func clean(_ path: String) -> String {
            path.replacingOccurrences(of: "^(~|Dropbox)/", with: "", options: .regularExpression)
        }
        if let collection, let colBib = collectionInfo[collection]?.bibFile {
            let target = clean(colBib)
            let base = (target as NSString).lastPathComponent
            let keys = item.bibKeys.isEmpty ? (work?["bib_keys"] as? [String: String] ?? [:]) : item.bibKeys
            for (key, file) in keys.sorted(by: { $0.key < $1.key }) {
                let f = clean(file)
                if f == target || f.hasSuffix("/" + target) || (!base.isEmpty && f.hasSuffix("/" + base)) {
                    return (key, true, f)
                }
            }
        }
        return (citekey, false, "")
    }

    func copy(_ text: String, _ message: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        say(message)
    }

    func copyBibtex(_ ids: [String]) {
        Task { @MainActor in
            var entries: [String] = []
            for id in ids {
                if let data = try? await Engine.shared.get("api/work/\(id)"), let entry = data["bibtex"] as? String, !entry.isEmpty {
                    entries.append(entry)
                }
            }
            self.copy(entries.joined(separator: "\n"), "copied BibTeX for \(ids.count == 1 ? "1 paper" : "\(ids.count) papers")")
        }
    }

    static let readOrder = ["unread", "reading", "skimmed", "read"]

    /// `then` runs once a read or queue change has gone through.
    func act(_ name: String, then: (() -> Void)? = nil) {
        guard let item = current else { return }
        let path = item.locations.first?.path
        switch name {
        case "open": if let path { openPDF(path, title: item.shortTitle) }
        case "preview": if let path { Task { await Engine.shared.post("api/open", ["path": path]) } }
        case "reveal": if let path { Task { await Engine.shared.post("api/open", ["path": path, "reveal": true]) } }
        case "citekey":
            guard item.citekey != nil else { return }
            let pref = preferredCitekey(item, work: window?.detail.work)
            copy(pref.key, pref.alias ? "copied \(pref.key) (from \(pref.file))" : "copied \(pref.key)")
        case "bibtex":
            if let bibtex = window?.detail.bibtex, !bibtex.isEmpty, window?.detail.shownId == item.id {
                copy(bibtex, "copied bibtex for \(item.citekey ?? "")")
            } else if let id = item.workId { copyBibtex([id]) }
        case "read", "queue":
            guard let id = item.workId else { return }
            Task { @MainActor in
                let wasQueued = item.isQueued
                let reply: Reply
                if name == "read" {
                    let at = Library.readOrder.firstIndex(of: item.readStatus ?? "unread") ?? 0
                    let next = Library.readOrder[(at + 1) % Library.readOrder.count]
                    reply = await Engine.shared.post("api/work/\(id)/read", ["status": next, "context": orNull(self.collection)])
                } else {
                    reply = await Engine.shared.post("api/work/\(id)/queue",
                        ["on": !wasQueued, "for_collection": orNull(!wasQueued ? self.collection : nil)])
                }
                if let detail = reply.detail { self.say(detail); return }
                item.apply(reply.json)
                let leftQueue = wasQueued && !item.isQueued
                let key = item.citekey ?? "it"
                if name == "queue" { self.say(item.isQueued ? "queued \(key)" : "\(key) off the queue") }
                else { self.say("\(key): \(item.readStatus ?? "")\(leftQueue ? " (off queue)" : "")") }
                self.afterReadingChange(item, leftQueue: leftQueue)
                then?()
            }
        default: break
        }
    }

    func setRead(_ item: Item, _ status: String) {
        guard let id = item.workId else { return }
        Task { @MainActor in
            let reply = await Engine.shared.post("api/work/\(id)/read", ["status": status, "context": orNull(self.collection)])
            if let detail = reply.detail { self.say(detail); return }
            item.apply(reply.json)
            self.say("\(item.citekey ?? "it"): \(status)")
            self.afterReadingChange(item, leftQueue: false)
        }
    }

    /// A paper's read status or queue changed: redraw in place, or reload the
    /// list when the change takes the paper out of the view shown.
    private func afterReadingChange(_ item: Item, leftQueue: Bool) {
        loadSidebar()
        if (view == "queue" && leftQueue) || (Library.readOrder.contains(view) && item.readStatus != view) {
            search()
            return
        }
        if collection != nil, let all = collectionAll {
            raw = filtered(all, collectionFilter)
            sortItems()
        }
        let keep = selected
        window?.list.reload()
        select(min(keep, max(0, items.count - 1)), scroll: false)
    }

    func openPDF(_ path: String, title: String) {
        PDFWindowController.open(path: path, title: title)
    }

    func toggleScope() {
        scope = scope == "all" ? "library" : "all"
        say(scope == "all" ? "showing course material too" : "papers only")
        search()
    }

    func rescan() {
        say("scanning …", 0)
        Task { @MainActor in
            let reply = await Engine.shared.post("api/scan")
            if let detail = reply.detail { self.say(detail, 8); return }
            self.say("scanned \(reply["seen"] as? Int ?? 0) pdfs, \(reply["changes"] as? Int ?? 0) changes")
            self.loadSidebar()
            self.search()
        }
    }

    // --- adding a paper ---------------------------------------------------------------------

    func setAdding(_ on: Bool, prefill: String = "") {
        adding = on
        window?.header.setAdding(on, prefill: prefill)
    }

    /// Enter in the add bar: #names are collections to put the paper in; the
    /// rest is what to add (a URL, DOI, arXiv id or NBER number).
    func add(_ typed: String, queue: Bool) {
        let words = typed.split(whereSeparator: \.isWhitespace).map(String.init)
        let into = words.filter { $0.count > 1 && $0.hasPrefix("#") }.map { String($0.dropFirst()) }
        let thing = words.filter { !$0.hasPrefix("#") }.joined(separator: " ")
        guard !thing.isEmpty else { return }
        setAdding(false)
        say("adding \(thing)\(queue ? " to the queue" : "")\(into.isEmpty ? "" : " into #" + into.joined(separator: " #")) …", 0)
        follow(label: thing) { await Engine.shared.post("api/add", ["thing": thing, "queue": queue, "collections": into]) }
    }

    /// Adding and re-reading run in the background in the engine. Show the
    /// time while a job runs, its outcome when it ends, and say so plainly if
    /// contact is lost.
    func follow(label: String, verb: String = "adding", keep keepId: String? = nil, start: @escaping () async -> Reply) {
        Task { @MainActor in
            let begun = await start()
            if let message = begun["message"] as? String, !message.isEmpty {       // e.g. already in the library
                self.say(message.components(separatedBy: "\n")[0], 9)
            } else if let job = begun["job"] as? String {
                while true {
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    guard let status = try? await Engine.shared.get("api/job/\(job)") else {
                        self.say(verb == "adding"
                            ? "lost contact with refs while adding \(label). The file, if saved, is in \(self.dump)."
                            : "lost contact with refs while \(verb) \(label).", 0)
                        break
                    }
                    let message = status["message"] as? String ?? ""
                    let state = status["state"] as? String ?? ""
                    if state == "running" {
                        self.say("\(verb) \(label) … \(message.isEmpty ? "" : message + " · ")\(status["seconds"] as? Int ?? 0)s", 0)
                        continue
                    }
                    let first = message.components(separatedBy: "\n")[0]
                    self.say((state == "failed" ? "failed: " : "") + (first.isEmpty ? state : first), 12)
                    if state != "failed" { NSApp.requestUserAttention(.informationalRequest) }
                    break
                }
            } else {
                self.say(begun.detail ?? "could not start", 9)
            }
            self.loadSidebar()
            self.search(keep: keepId ?? self.current?.id)
        }
    }

    /// PDFs dropped on the window: each is saved into the library folder and
    /// added, one at a time so progress stays readable.
    func addFiles(_ urls: [URL]) {
        let pdfs = urls.filter { $0.pathExtension.lowercased() == "pdf" }
        guard !pdfs.isEmpty else { say("only PDF files can be added"); return }
        for url in pdfs {
            let name = url.lastPathComponent
            say("adding \(name) …", 0)
            let into = collection
            follow(label: name) {
                guard let data = try? Data(contentsOf: url) else {
                    return Reply(json: ["detail": "could not read \(name)"], status: 0)
                }
                return await Engine.shared.upload(pdf: data, name: name, into: into)
            }
        }
    }

    func identify(_ path: String) {
        let name = (path as NSString).lastPathComponent
        say("adding \(name) …", 0)
        follow(label: name) { await Engine.shared.post("api/identify", ["path": path]) }
    }

    func reread(workIds: [String] = [], paths: [String] = [], hasOverrides: Bool = false, label: String? = nil,
                keep keepId: String? = nil, skipped: Int = 0) {
        let total = workIds.count + paths.count
        guard total > 0 else { say("none of the selected papers has a PDF on disk"); return }
        var clear = false
        if total == 1, hasOverrides {
            guard confirm("Re-read the PDF and replace your manual edits?",
                          "This paper has manual edits, which normally override automatic metadata. Re-reading replaces them with freshly scanned metadata.",
                          button: "Re-read") else { return }
            clear = true
        } else if total > 1 {
            let cost = String(format: "%.2f", max(0.01, Double(total) * 0.002))
            let skip = skipped > 0 ? "\n\n(\(skipped) selected \(skipped == 1 ? "paper has" : "papers have") no PDF and will be skipped.)" : ""
            guard confirm("Re-read \(total) PDFs with Claude and the registries (about $\(cost))?",
                          "Their metadata is repopulated. Citekeys, collections, reading log, notes and any manual edits are kept.\(skip)",
                          button: "Re-read") else { return }
        }
        let what = label ?? (total == 1 ? "PDF" : "\(total) PDFs")
        say("re-reading \(what) …", 0)
        follow(label: what, verb: "re-reading", keep: keepId) {
            await Engine.shared.post("api/reread", ["work_ids": workIds, "paths": paths, "clear_overrides": clear])
        }
    }

    // --- collections ----------------------------------------------------------------------------

    func dropCollectionCache() { collectionList = nil }

    func allCollections() async -> [CollectionInfo] {
        if let collectionList { return collectionList }
        let data = try? await Engine.shared.get("api/collections")
        let list = (data?["collections"] as? [JSONDict] ?? []).map(CollectionInfo.init)
        collectionList = list
        return list
    }

    /// The order the "add to…" box lists collections in: this term's courses,
    /// then projects, then older courses; hidden ones last.
    func collectionOrder(_ list: [CollectionInfo]) -> [CollectionInfo] {
        let now = list.filter { $0.isCourse && $0.term != nil }.map { $0.term! }.max { termRank($0) < termRank($1) }
        let hidden = Set(list.filter(\.hidden).map(\.name))
        func rank(_ c: CollectionInfo) -> Int {
            if hidden.contains(c.top) { return 3 }
            if c.isCourse { return c.term == now ? 0 : 2 }
            return 1
        }
        return list.sorted { a, b in
            let (x, y) = (rank(a), rank(b))
            if x != y { return x < y }
            if x == 2, termRank(a.term) != termRank(b.term) { return termRank(a.term) > termRank(b.term) }
            return a.name < b.name
        }
    }

    /// Put works into a collection (add) or take them out, then update the rows
    /// in place: no new search, so the list keeps its place.
    func collect(_ ids: [String], _ name: String, add: Bool = true) {
        guard !ids.isEmpty, !name.isEmpty else { return }
        Task { @MainActor in
            let answer = await Engine.shared.post("api/collections/change", ["work_ids": ids, "name": name, "add": add])
            if let detail = answer.detail { self.say(detail, 8); return }
            self.collectionList = nil
            let after = answer["works"] as? [String: JSONDict] ?? [:]
            for item in self.items + self.markedItems {
                if let id = item.workId, let patch = after[id] { item.apply(patch) }
            }
            let changed = (answer["changed"] as? [Any])?.count ?? 0
            let papers = changed == 1 ? "1 paper" : "\(changed) papers"
            let named = answer["name"] as? String ?? name
            let stays = !add && changed < ids.count ? " (a paper in it by its folder stays in it)" : ""
            let copiedCount = (answer["copied"] as? [Any])?.count ?? 0
            let notCopied = answer["not_copied"] as? [JSONDict] ?? []
            let copied = copiedCount > 0 ? "; copied \(copiedCount) into the shared folder" : ""
            let refused = notCopied.isEmpty ? "" : "; \(notCopied.count) not copied (\(notCopied[0]["why"] as? String ?? "?"))"
            if add {
                self.say(changed > 0 ? "put \(papers) in #\(named)\(copied)\(refused)" : "already in #\(named)\(copied)\(refused)", 8)
            } else {
                self.say(changed > 0 ? "took \(papers) out of #\(named)\(stays)" : "not taken out of #\(named)\(stays)", 8)
            }
            // A shared collection: offer to trash the copies a paper taken out
            // leaves behind in the coauthors' folder (never without asking).
            let left = answer["shared_copies"] as? [String] ?? []
            if !left.isEmpty, self.confirm(
                "Move \(left.count == 1 ? "its copy" : "the \(left.count) copies") in the shared folder to the Trash?",
                "#\(named) is shared with coauthors, who would no longer see \(left.count == 1 ? "it" : "them").\n\n" + left.joined(separator: "\n"),
                button: "Move to Trash") {
                var trashed = 0
                for path in left {
                    let done = await Engine.shared.post("api/trash", ["path": path])
                    if let detail = done.detail { self.say("\((path as NSString).lastPathComponent): \(detail)", 9) } else { trashed += 1 }
                }
                if trashed > 0 { self.say("moved \(trashed) shared \(trashed == 1 ? "copy" : "copies") to the Trash", 6) }
            }
            self.loadSidebar()
            // Taken out of the collection the list shows: it leaves the list.
            if !add, self.collection != nil, changed > 0 { self.search(keep: self.current?.id) }
            else { self.window?.list.repaintRows(); self.window?.detail.show() }
        }
    }

    // --- filing -----------------------------------------------------------------------------------

    func folders() async -> [String] {
        if let folderList { return folderList }
        let data = try? await Engine.shared.get("api/folders")
        let list = data?["folders"] as? [String] ?? []
        folderList = list
        return list
    }

    /// File (move) or copy PDFs into a folder; `create` makes the folder first.
    func file(_ paths: [String], into folder: String, mode: String, create: Bool) {
        let copying = mode == "copy"
        Task { @MainActor in
            let result = await Engine.shared.post("api/file-many", ["paths": paths, "folder": folder, "mode": mode, "create": create])
            if !result.ok { self.say(result.detail ?? (copying ? "could not copy" : "could not move")); return }
            self.folderList = nil                    // a new folder, or the new location, may add one
            let done = result["done"] as? [JSONDict] ?? []
            let refused = result["refused"] as? [JSONDict] ?? []
            guard !done.isEmpty else {
                self.say("nothing \(copying ? "copied" : "filed"): \(refused.first?["why"] as? String ?? "?")", 9)
                return
            }
            self.lastFiled = done.count
            let what = done.count == 1 ? ((done[0]["to"] as? String ?? "") as NSString).lastPathComponent : "\(done.count) PDFs"
            let left = refused.isEmpty ? "" : "; \(refused.count) left where they were (\(refused[0]["why"] as? String ?? "?"))"
            self.say("\(copying ? "copied" : "filed") \(what) into \(result["folder"] as? String ?? folder)\(left). u: undo"
                     + (copying ? " (trashes the copies)" : ""), 12)
            self.loadSidebar()
            self.search(keep: self.current?.id)
        }
    }

    /// u: undo the last filing, or the last renames made in triage.
    func undoFiling() {
        let count = lastFiled > 0 ? lastFiled : lastBatch
        guard count > 0 else { return }
        Task { @MainActor in
            let reply = await Engine.shared.post("api/undo", ["count": count])
            if let detail = reply.detail { self.say(detail, 8); return }
            self.lastFiled = 0
            self.lastBatch = 0
            self.say("undone: \(reply["restored"] as? Int ?? 0) of \(count)")
            self.loadSidebar()
            self.search(keep: self.current?.id)
        }
    }

    func trashCopy(_ path: String) {
        guard confirm("Move this copy to the Trash?", path, button: "Move to Trash") else { return }
        Task { @MainActor in
            let reply = await Engine.shared.post("api/trash", ["path": path])
            self.say(reply.detail ?? "moved to the Trash")
            self.loadSidebar()
            self.search(keep: self.current?.id)
        }
    }

    // --- asking ------------------------------------------------------------------------------------

    func confirm(_ title: String, _ text: String, button: String = "OK") -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: button)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }
}
