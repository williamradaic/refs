import AppKit

/// A menu item that runs a closure.
final class ActionItem: NSMenuItem, NSMenuItemValidation {
    private var run: (() -> Void)?
    /// Whether the entry can be chosen (asked for by menus that enable their items themselves).
    var usable = true
    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool { usable }
    convenience init(_ title: String, _ run: @escaping () -> Void) {
        self.init(title: title, action: #selector(fire), keyEquivalent: "")
        self.run = run
        target = self
    }
    @objc private func fire() { run?() }
}

/// One entry of a menu as the builders describe it. `key` is the single key
/// that does the same from the list (shown, not bound: the key handler owns
/// it); `off` greys the entry out, `why` says why as a tooltip.
struct Entry {
    var label = ""
    var key = ""
    var off = false
    var why: String?
    var ticked = false
    var separator = false
    var run: () -> Void = {}

    static let sep = Entry(separator: true)
}

func entry(_ label: String, key: String = "", off: Bool = false, why: String? = nil, ticked: Bool = false,
           _ run: @escaping () -> Void) -> Entry {
    Entry(label: label, key: key, off: off || why != nil, why: why, ticked: ticked, run: run)
}

/// Every action has one home in the menu bar, and the home shows its key. An
/// entry that has a key runs the same code as the key, so a menu and its key
/// can never do different things; Paper is the same menu as right-click and ".".
enum Menus {
    /// Entries into a menu: nils are skipped (so a builder can write
    /// `condition ? entry(…) : nil`), and separators never double up.
    static func fill(_ menu: NSMenu, title: String? = nil, _ entries: [Entry?]) {
        menu.removeAllItems()
        menu.autoenablesItems = false
        if let title, !title.isEmpty {
            let shown = title.count > 70 ? String(title.prefix(69)) + "…" : title
            menu.addItem(NSMenuItem.sectionHeader(title: shown))
        }
        var pendingSeparator = false
        var any = false
        for case let entry? in entries {
            if entry.separator { pendingSeparator = any; continue }
            if pendingSeparator { menu.addItem(.separator()); pendingSeparator = false }
            let item = ActionItem(entry.label, entry.run)
            item.isEnabled = !entry.off
            item.usable = !entry.off
            item.toolTip = entry.why
            item.state = entry.ticked ? .on : .off
            if !entry.key.isEmpty { item.badge = NSMenuItemBadge(string: entry.key) }
            menu.addItem(item)
            any = true
        }
    }

    static func make(_ title: String? = nil, _ entries: [Entry?]) -> NSMenu? {
        let menu = NSMenu()
        fill(menu, title: title, entries)
        return menu.items.contains { !$0.isSeparatorItem && !$0.isSectionHeader } ? menu : nil
    }

    // --- a paper, and the selection -------------------------------------------------------

    static func rowEntries(_ index: Int) -> (String, [Entry?])? {
        let lib = Library.shared
        guard lib.items.indices.contains(index) else { return nil }
        let item = lib.items[index]
        if lib.marked[item.id] != nil { return batchEntries() }
        if lib.selected != index { lib.select(index, scroll: false) }
        let w = item.workId, has = item.hasPDF, marks = !lib.marked.isEmpty
        let path = item.locations.first?.path
        let here = lib.collection.map { c in item.ownCollections.contains { $0 == c || $0.hasPrefix(c + "/") } } ?? false
        let detail = lib.window?.detail
        return (item.shortTitle, [
            has ? entry("open", key: "⏎") { lib.act("open") } : nil,
            has ? entry("open in Preview", key: "p") { lib.act("preview") } : nil,
            has ? entry("show in Finder", key: "f") { lib.act("reveal") } : nil,
            has && item.status == nil ? entry("identify it now") { lib.identify(path!) } : nil,
            .sep,
            w != nil ? entry(item.isQueued ? "take off the queue" : "put on the queue", key: "q") { lib.act("queue") } : nil,
            w != nil ? entry("cycle read status", key: "r") { lib.act("read") } : nil,
            w != nil && item.readStatus != "reading" ? entry("mark reading") { lib.setRead(item, "reading") } : nil,
            w != nil && item.readStatus != "skimmed" ? entry("mark skimmed") { lib.setRead(item, "skimmed") } : nil,
            w != nil && item.readStatus != "read" ? entry("mark read") { lib.setRead(item, "read") } : nil,
            .sep,
            item.citekey != nil ? entry("copy \(lib.preferredCitekey(item).key)", key: "y") { lib.act("citekey") } : nil,
            item.citekey != nil ? entry("copy \\cite{…}") {
                let key = lib.preferredCitekey(item).key
                lib.copy("\\cite{\(key)}", "copied \\cite{\(key)}")
            } : nil,
            w != nil ? entry("copy BibTeX", key: "b") { lib.copyBibtex([w!]) } : nil,
            .sep,
            w != nil ? entry("add to collection…", key: "#") { Pickers.collection(for: [w!]) } : nil,
            here ? entry("take out of #\(lib.collection!)") { lib.collect([w!], lib.collection!, add: false) } : nil,
            has ? entry("file to…", key: "F") { Pickers.folder(for: [path!], mode: "move") } : nil,
            has ? entry("copy to…", key: "C") { Pickers.folder(for: [path!], mode: "copy") } : nil,
            .sep,
            w != nil && !marks ? entry("write a note", key: "n") { detail?.focusNote() } : nil,
            w != nil && !marks ? entry("edit the record") { detail?.editRecord() } : nil,
            has && (w != nil || item.status != nil) ? entry("re-read PDF") {
                if let w {
                    let overrides = (detail?.work?["user"] as? JSONDict)?["overrides"] as? JSONDict ?? [:]
                    lib.reread(workIds: [w], hasOverrides: detail?.work?["id"] as? String == w && !overrides.isEmpty,
                               label: item.citekey ?? (path! as NSString).lastPathComponent, keep: item.id)
                } else {
                    lib.reread(paths: [path!], label: (path! as NSString).lastPathComponent, keep: item.id)
                }
            } : nil,
            w != nil && !marks && ["needs-review", "extracted", "imported"].contains(item.status ?? "") ? entry("accept the record as is") {
                Task { @MainActor in
                    let reply = await Engine.shared.post("api/work/\(w!)/confirm")
                    if let problem = reply.detail { lib.say(problem, 8); return }
                    lib.say("accepted as is")
                    lib.loadSidebar(); lib.search(keep: w)
                }
            } : nil,
            .sep,
            entry(marks ? "add to the selection" : "select", key: "x") { lib.mark(index, on: true); lib.paintMarks() },
        ])
    }

    /// The selection's menu: the batch actions, plus copying.
    static func batchEntries() -> (String, [Entry?]) {
        let lib = Library.shared
        let items = lib.markedItems
        let ids = items.compactMap(\.workId)
        let keys = items.compactMap(\.citekey)
        let none: String? = items.contains { lib.primaryPath($0) != nil } ? nil : "none of them has a PDF yet"
        return ("\(items.count) selected", [
            entry("file to…", key: "F", why: none) { Actions.batch("move") },
            entry("copy to…", key: "C", why: none) { Actions.batch("copy") },
            entry("add to collection…", key: "#") { Actions.batch("collect") },
            lib.collection != nil ? entry("take out of #\(lib.collection!)") { Actions.batch("uncollect") } : nil,
            .sep,
            entry("queue all") { Actions.batch("queue") },
            entry("mark all read") { Actions.batch("read") },
            entry("re-read PDFs…", why: none) { Actions.batch("reread") },
            .sep,
            keys.isEmpty ? nil : entry("copy citekeys") { lib.copy(keys.joined(separator: ", "), "copied \(keys.count) citekeys") },
            keys.isEmpty ? nil : entry("copy \\cite{…}") { lib.copy("\\cite{\(keys.joined(separator: ", "))}", "copied \\cite with \(keys.count) keys") },
            ids.isEmpty ? nil : entry("copy BibTeX") { lib.copyBibtex(ids) },
            .sep,
            entry("clear the selection", key: "esc") { lib.clearMarks() },
        ])
    }

    static func row(_ index: Int) -> NSMenu? {
        guard let (title, entries) = rowEntries(index) else { return nil }
        return make(title, entries)
    }

    // --- the sidebar ---------------------------------------------------------------------------

    static func sidebar(_ row: SideRow, in side: SidebarView) -> NSMenu? {
        switch row {
        case let .label(key, title, _, _): return section(key, title, side)
        case let .group(title, term): return term == nil && title != "no term" ? nil : termMenu(term, side)
        case let .nav(_, _, target, _, _, _):
            switch target {
            case let .collection(name, group): return collection(name, group: group, side)
            case let .tag(tag): return tagMenu(tag)
            case let .newCollection(kind), let .showHidden(kind): return section(kind, kind == "course" ? "Courses" : "Projects", side)
            default: return nil
            }
        }
    }

    private static func hide(_ names: [String], _ hidden: Bool = true) {
        let lib = Library.shared
        guard !names.isEmpty else { return }
        Task { @MainActor in
            let reply = await Engine.shared.post("api/collections/hide", ["names": names, "hidden": hidden])
            if let problem = reply.detail { lib.say(problem, 8); return }
            let what = names.count == 1 ? "#\(names[0])" : "\(names.count) collections"
            lib.say(hidden ? "hid \(what) from the sidebar (its papers stay; \"N hidden\" shows it)" : "\(what) back in the sidebar", 7)
            lib.dropCollectionCache()
            lib.loadSidebar()
        }
    }

    private static func pin(_ names: [String], _ pinned: Bool = true) {
        let lib = Library.shared
        guard !names.isEmpty else { return }
        Task { @MainActor in
            let reply = await Engine.shared.post("api/collections/pin", ["names": names, "pinned": pinned])
            if let problem = reply.detail { lib.say(problem, 8); return }
            lib.say(pinned ? "pinned \(names.count == 1 ? "#\(names[0])" : "\(names.count) collections")" : "unpinned", 5)
            lib.dropCollectionCache()
            lib.loadSidebar()
        }
    }

    /// Move a project among the projects, or a pin among the pins; the section
    /// switches to "my order".
    private static func step(_ group: String, _ name: String, _ how: String, _ side: SidebarView) {
        let lib = Library.shared
        var order = side.groupOrder(group)
        guard let at = order.firstIndex(of: name) else { return }
        order.remove(at: at)
        switch how {
        case "up": order.insert(name, at: max(0, at - 1))
        case "down": order.insert(name, at: min(order.count, at + 1))
        default: order.insert(name, at: 0)
        }
        side.prefs.sort[group] = "custom"
        side.prefs.save()
        Task { @MainActor in
            let reply = await Engine.shared.post("api/collections/arrange", ["names": order, "field": group == "pinned" ? "pinned" : "order"])
            if let problem = reply.detail { lib.say(problem, 8) }
            lib.loadSidebar()
        }
    }

    private static func collection(_ name: String, group: String?, _ side: SidebarView) -> NSMenu? {
        let lib = Library.shared
        guard let c = lib.collectionInfo[name] else { return nil }
        let top = !name.contains("/")
        // Moving: among the pins when opened on a pin, else among the projects.
        let group = group ?? (top && !c.isCourse ? "project" : nil)
        let shown = group.map { g in side.groupOrder(g).filter { n in
            g == "pinned" || side.isShowingHidden("project") || !(lib.collectionInfo[n].map { side.tucked($0, "project") } ?? false)
        } } ?? []
        let at = shown.firstIndex(of: name)
        let folderOnly: String? = c.implicit ? "its papers are in it because of their folder: rename or move the folder instead" : nil
        let papers = "\(c.works) \(c.works == 1 ? "paper" : "papers")"
        return make("#\(name)", [
            entry("show its papers") { lib.go(collection: name) },
            entry("new part…") { CollectionForm.show(kind: lib.collectionInfo[c.top]?.kind ?? c.kind, prefill: name + "/") },
            .sep,
            entry("copy BibTeX (\(papers))", off: c.works == 0) {
                Task { @MainActor in
                    let data = try? await Engine.shared.get("api/collections/bibtex", ["name": name])
                    lib.copy(data?["bibtex"] as? String ?? "", "copied BibTeX for #\(name)'s \(papers)")
                }
            },
            entry("copy #\(name)") { lib.copy("#\(name)", "copied #\(name)") },
            .sep,
            c.folder != nil ? entry("show its folder in Finder") { openPlace(name, "folder") } : nil,
            c.bibFile != nil ? entry("show its .bib in Finder") { openPlace(name, "bib") } : nil,
            .sep,
            entry(c.pinned ? "unpin" : "pin to the top") { pin([name], !c.pinned) },
            group != nil ? entry("move up", off: (at ?? 0) <= 0) { step(group!, name, "up", side) } : nil,
            group != nil ? entry("move down", off: at == nil || at! >= shown.count - 1) { step(group!, name, "down", side) } : nil,
            group != nil ? entry("move to the top", off: (at ?? 0) <= 0) { step(group!, name, "top", side) } : nil,
            entry(c.hidden ? "show in the sidebar" : "hide from the sidebar") { hide([name], !c.hidden) },
            .sep,
            entry("edit details…") { CollectionForm.show(kind: c.kind, edit: c) },
            entry("rename…", why: folderOnly) { rename(c) },
            entry("delete…", why: folderOnly) { delete(c) },
        ])
    }

    private static func openPlace(_ name: String, _ what: String) {
        Task { @MainActor in
            let answer = await Engine.shared.post("api/collections/open", ["name": name, "what": what])
            if let problem = answer.detail { Library.shared.say(problem, 8) }
        }
    }

    private static func rename(_ c: CollectionInfo) {
        let lib = Library.shared
        Palette.ask("rename #\(c.name) (its parts follow) to:", initial: c.name) { typed in
            guard typed != c.name else { return }
            Task { @MainActor in
                let answer = await Engine.shared.post("api/collections/rename", ["old": c.name, "new": typed])
                if let problem = answer.detail { lib.say(problem, 8); return }
                lib.dropCollectionCache()
                let (old, new) = (answer["old"] as? String ?? c.name, answer["name"] as? String ?? typed)
                let stays = c.fromFolders ? "; papers in it because of their folder keep the old name" : ""
                lib.say("renamed #\(old) to #\(new) (\(answer["papers"] as? Int ?? 0) papers)\(stays)", 9)
                if let shown = lib.collection, shown == old || shown.hasPrefix(old + "/") {
                    lib.collection = new + shown.dropFirst(old.count)
                }
                lib.loadSidebar()
                lib.search()
            }
        }
    }

    private static func delete(_ c: CollectionInfo) {
        let lib = Library.shared
        let papers = c.works == 1 ? "1 paper" : "\(c.works) papers"
        guard lib.confirm("Delete #\(c.name)\(c.name.contains("/") ? "" : " and its parts")?",
                          "\(c.works > 0 ? "Its \(papers) leave it but stay in the library" : "It has no papers")"
                          + "\(c.fromFolders ? " (papers in it because of their folder stay in it)" : ""). "
                          + "Its details (term, folder, .bib) are forgotten; no file is touched.", button: "Delete") else { return }
        Task { @MainActor in
            let answer = await Engine.shared.post("api/collections/delete", ["name": c.name])
            if let problem = answer.detail { lib.say(problem, 8); return }
            lib.dropCollectionCache()
            let name = answer["name"] as? String ?? c.name
            lib.say("deleted #\(name) (\(answer["papers"] as? Int ?? 0) papers taken out)", 8)
            if let shown = lib.collection, shown == name || shown.hasPrefix(name + "/") { lib.collection = nil; lib.view = "all" }
            lib.loadSidebar()
            lib.search()
        }
    }

    /// A term heading: hide or show all its courses at once.
    private static func termMenu(_ term: String?, _ side: SidebarView) -> NSMenu? {
        let courses = Library.shared.collections.filter { !$0.name.contains("/") && $0.isCourse && $0.term == term }
        let shown = courses.filter { !$0.hidden }.map(\.name), hidden = courses.filter(\.hidden).map(\.name)
        func n(_ k: Int) -> String { "\(k) \(k == 1 ? "course" : "courses")" }
        return make(term ?? "no term", [
            shown.isEmpty ? nil : entry("hide its \(n(shown.count))") { hide(shown) },
            hidden.isEmpty ? nil : entry("show its \(n(hidden.count)) hidden") { hide(hidden, false) },
        ])
    }

    /// A sidebar section's options: sort, fold, hide, and what it lists.
    private static func section(_ key: String, _ title: String, _ side: SidebarView) -> NSMenu? {
        let lib = Library.shared
        let kind: String? = key == "project" || key == "course" ? key : nil
        let tops = kind.map { side.sectionTops($0) } ?? []
        let away = kind.map { k in tops.filter { side.tucked($0, k) }.count } ?? 0
        let hidden = tops.filter(\.hidden).map(\.name)
        let pinned = key == "pinned" ? lib.collections.filter(\.pinned).map(\.name) : []
        var entries: [Entry?] = [kind != nil ? entry("new \(kind!)…") { CollectionForm.show(kind: kind!) } : nil, .sep]
        for mode in SidebarView.sortChoices[key] ?? [] {
            entries.append(entry("sort \(SidebarView.sorts[mode] ?? mode)", ticked: side.prefs.sort[key] == mode) {
                side.prefs.sort[key] = mode
                side.savePrefs()
            })
        }
        entries += [
            .sep,
            kind != nil ? entry("hide empty ones", ticked: side.prefs.empty[kind!] ?? false) {
                side.prefs.empty[kind!] = !(side.prefs.empty[kind!] ?? false)
                side.savePrefs()
            } : nil,
            key == "review" ? entry("only what needs a decision", ticked: side.prefs.quiet) {
                side.prefs.quiet.toggle()
                side.savePrefs()
            } : nil,
            kind != nil && away > 0 ? entry(side.isShowingHidden(kind!) ? "fold the \(away) hidden" : "show the \(away) hidden") {
                side.toggleShowHidden(kind!)
            } : nil,
            hidden.isEmpty ? nil : entry("bring all \(hidden.count) hidden back") { hide(hidden, false) },
            pinned.isEmpty ? nil : entry("unpin all \(pinned.count)") { pin(pinned, false) },
            .sep,
            entry(side.prefs.folded[key] ?? false ? "unfold" : "fold") {
                side.prefs.folded[key] = !(side.prefs.folded[key] ?? false)
                side.savePrefs()
            },
            SidebarView.keepSections.contains(key) ? nil : entry("hide this section") {
                side.prefs.hidden.append(key)
                side.savePrefs()
            },
            side.prefs.hidden.isEmpty ? nil : entry("show the \(side.prefs.hidden.count) hidden \(side.prefs.hidden.count == 1 ? "section" : "sections")") {
                side.prefs.hidden = []
                side.savePrefs()
            },
            entry("manage the sidebar… (web)") { WebWindowController.show(view: "sidebar") },
        ]
        return make(title, entries)
    }

    // --- a column heading ------------------------------------------------------------------------

    static func column(_ id: String) -> NSMenu? {
        let lib = Library.shared
        guard let spec = ListColumn.byId[id], let list = lib.window?.list else { return nil }
        let sorted = lib.sort?.col == id ? lib.sort?.dir : nil
        let visible = list.table.tableColumns.filter { !$0.isHidden }.count
        var entries: [Entry?] = [
            entry("sort ascending", off: sorted == "asc") { lib.setSort((id, "asc")) },
            entry("sort descending", off: sorted == "desc") { lib.setSort((id, "desc")) },
            lib.sort != nil ? entry("default order") { lib.setSort(nil) } : nil,
            .sep,
            id == "mt" ? nil : entry("hide this column", off: visible <= 1) {
                list.setHidden(id, true)
                if lib.sort?.col == id { lib.setSort(nil) }
            },
            .sep,
        ]
        entries += columnToggles()
        entries += [.sep, entry("reset all columns") { list.resetColumns(); lib.setSort(nil) }]
        return make(spec.name, entries)
    }

    /// Show or hide each column (View › Columns).
    static func columnToggles() -> [Entry?] {
        guard let list = Library.shared.window?.list else { return [] }
        return ListColumn.all.filter { $0.id != "mt" }.map { spec in
            let hidden = list.isHidden(spec.id)
            return entry(spec.name, ticked: !hidden) { list.setHidden(spec.id, !hidden) }
        }
    }

    // --- things in the detail pane ---------------------------------------------------------------

    static func detail(_ name: String, _ argument: String) -> NSMenu? {
        let lib = Library.shared
        switch name {
        case "file", "file-open", "file-preview", "file-reveal":           // one PDF of the paper
            let path = argument
            let file = (path as NSString).lastPathComponent
            let several = (lib.current?.locations.count ?? 0) > 1
            return make(file, [
                entry("open") { lib.openPDF(path, title: lib.current?.shortTitle ?? file) },
                entry("open in Preview") { Task { await Engine.shared.post("api/open", ["path": path]) } },
                entry("show in Finder") { Task { await Engine.shared.post("api/open", ["path": path, "reveal": true]) } },
                .sep,
                entry("file to…") { Pickers.folder(for: [path], mode: "move") },
                entry("copy to…") { Pickers.folder(for: [path], mode: "copy") },
                .sep,
                entry("copy the file name") { lib.copy(file, "copied \(file)") },
                .sep,
                entry("move this copy to the Trash…", why: several ? nil : "the only copy: refs never trashes the last one") { lib.trashCopy(path) },
            ])
        case "pull":
            return make((argument as NSString).lastPathComponent, [
                entry("bring its marks into the library copy") { lib.window?.detail.pullMarks(argument) },
            ])
        case "coll-show", "coll-out":                                       // a collection chip
            let own = lib.current?.ownCollections.contains(argument) ?? false
            let w = lib.current?.workId
            return make("#\(argument)", [
                entry("show its papers") { lib.go(collection: argument) },
                w != nil ? entry("take this paper out", why: own ? nil : "it is in it because of its folder") {
                    lib.collect([w!], argument, add: false)
                } : nil,
            ])
        case "tag", "utag-del", "atag-hide": return tagMenu(argument)
        default: return nil
        }
    }

    static func tagMenu(_ tag: String) -> NSMenu? {
        let lib = Library.shared
        let term = "tag:" + tag.split(whereSeparator: \.isWhitespace).joined(separator: "-")
        return make(tag, [
            entry("show papers with this tag") { lib.go(tag: tag) },
            entry("add to the search") {
                lib.query = [lib.query, term].filter { !$0.isEmpty }.joined(separator: " ")
                lib.setAdding(false)
                lib.window?.header.setQuery(lib.query)
                lib.search()
            },
        ])
    }
}

/// What the batch buttons and keys do with the ticked rows.
enum Actions {
    static func batch(_ name: String) {
        let lib = Library.shared
        let items = lib.markedItems
        let ids = items.compactMap(\.workId)
        switch name {
        case "clear": lib.clearMarks()
        case "move", "copy": Pickers.folder(for: items.compactMap { lib.primaryPath($0) }, mode: name)
        case "collect": Pickers.collection(for: ids)
        case "uncollect": if let collection = lib.collection { lib.collect(ids, collection, add: false) }
        case "append-bib":
            guard let collection = lib.collection else { return }
            Task { @MainActor in
                let res = await Engine.shared.post("api/collections/append-bib", ["name": collection, "work_ids": ids])
                if let problem = res.detail { lib.say(problem, 9); return }
                lib.say("appended \((res["added"] as? [Any])?.count ?? 0) entries to \(res["bib_file"] as? String ?? ".bib") (\((res["present"] as? [Any])?.count ?? 0) already present)", 9)
            }
        case "reread":
            let withPDF = items.filter { lib.primaryPath($0) != nil }
            let workIds = withPDF.compactMap(\.workId)
            let paths = withPDF.filter { $0.workId == nil }.compactMap { lib.primaryPath($0) }
            let total = workIds.count + paths.count
            let label = total == 1 ? (withPDF[0].citekey ?? (lib.primaryPath(withPDF[0])! as NSString).lastPathComponent) : "\(total) PDFs"
            lib.reread(workIds: workIds, paths: paths, label: label, skipped: items.count - total)
        case "queue", "read":
            let works = items.filter { $0.workId != nil }
            Task { @MainActor in
                for item in works {
                    let done = name == "queue"
                        ? await Engine.shared.post("api/work/\(item.workId!)/queue", ["on": true, "for_collection": orNull(lib.collection)])
                        : await Engine.shared.post("api/work/\(item.workId!)/read", ["status": "read", "context": orNull(lib.collection)])
                    if done.detail == nil { item.apply(done.json) }
                }
                lib.say("\(name == "queue" ? "queued" : "marked read"): \(works.count) papers")
                lib.loadSidebar()
                lib.search(keep: lib.current?.id)
            }
        default: break
        }
    }
}
