import AppKit

/// Splits an action's argument that carries several values.
let fieldSeparator = "\u{1F}"

/// Triage: one layout for every queue. Records that need review, files to
/// rename and papers stored twice are all proposals refs makes and you decide
/// on. They share one list (grouped by kind; "everything" or one kind) and one
/// panel: the highlighted proposal, what refs found, and the choices,
/// numbered. ⏎ or 1 takes the first choice, 2 and 3 the others, s skips, x
/// ticks, A does every ticked one, u undoes the last renames. A record to
/// review keeps the paper's usual tabs under its choices.
final class TriagePage: Page {
    let view: String
    private let only: String?

    private struct Proposal {
        let kind: String            // copies | review | rename
        let key: String
        let sub: String
        let prop: String
        let item: Item?             // a record to review
        let d: JSONDict             // a set of copies, or a rename
    }
    private static let kinds = ["copies": "copies", "review": "needs review", "rename": "renames"]

    private var list: [Proposal] = []
    private var kept: [JSONDict] = []
    private var protected = 0
    private var safe: [String] = []                // the work ids of the sets where nothing is lost
    private var ticks = Set<String>()
    private var at = 0
    private var rowOf: [Int] = []                  // a proposal's row in the page
    private var token = 0
    private var loaded = false

    init(view: String, only: String?) {
        self.view = view
        self.only = only
    }

    var keys: [(String, String)] {
        [("j k", "move"), ("⏎", "accept"), ("1–3", "choose"), ("s", "skip"), ("x", "tick"), ("A", "accept ticked"), ("u", "undo"),
         ("e", "edit"), ("?", "help")]
    }

    var currentItem: Item? { list.indices.contains(at) ? list[at].item : nil }
    private var current: Proposal? { list.indices.contains(at) ? list[at] : nil }

    // --- loading ---------------------------------------------------------------------------

    private static func who(authors: [String], year: Int?, title: String?) -> String {
        let names = authors.isEmpty ? "" : (authors.count > 3 ? "\(authors[0]) et al." : authors.joined(separator: ", ")) + " "
        return "\(names)(\(year.map(String.init) ?? "n.d.")) \(title ?? "")"
    }

    func load() {
        token += 1
        let mine = token
        func want(_ kind: String) -> Bool { only == nil || only == kind }
        Task { @MainActor in
            let review = want("review") ? (try? await Engine.shared.search(["q": "", "view": "review", "scope": self.lib.scope, "ask": "off"]))?.answer?.items ?? [] : []
            let renames = want("rename") ? (try? await Engine.shared.get("api/renames")) ?? [:] : [:]
            let copies = want("copies") ? (try? await Engine.shared.get("api/copies")) ?? [:] : [:]
            guard mine == self.token, self.lib.page === self else { return }
            // Copies that need a look first, then the ones where nothing is lost.
            let rank = ["merge": 0, "optional": 1, "keep": 2, "safe": 3]
            func verdict(_ c: JSONDict) -> String { (c["advice"] as? JSONDict)?["verdict"] as? String ?? "" }
            let sets = (copies["items"] as? [JSONDict] ?? []).enumerated()
                .sorted { a, b in
                    let (x, y) = (rank[verdict(a.element)] ?? 9, rank[verdict(b.element)] ?? 9)
                    return x != y ? x < y : a.offset < b.offset
                }.map(\.element)
            var built: [Proposal] = []
            for c in sets {
                let prop: String
                switch verdict(c) {
                case "safe": prop = "trash the extra copy: nothing is lost"
                case "merge": prop = "bring marks over, then trash"
                case "optional": prop = "keep the published version; another may go"
                default: prop = "keep all? refs has no advice"
                }
                let id = c["hash"] as? String ?? c["work_id"] as? String ?? ""
                built.append(Proposal(kind: "copies", key: "copies:\(id)",
                                      sub: TriagePage.who(authors: c["authors"] as? [String] ?? [], year: c["year"] as? Int, title: c["title"] as? String),
                                      prop: prop, item: nil, d: c))
            }
            for item in review {
                built.append(Proposal(kind: "review", key: "review:\(item.id)", sub: TriagePage.who(authors: item.authors, year: item.year, title: item.title),
                                      prop: "\(item.venueLabel ?? item.abbr ?? "no journal") · check the record", item: item, d: [:]))
            }
            for r in renames["proposals"] as? [JSONDict] ?? [] {
                let path = r["path"] as? String ?? ""
                built.append(Proposal(kind: "rename", key: "rename:\(path)", sub: (path as NSString).lastPathComponent,
                                      prop: "→ \(r["new_name"] as? String ?? "")", item: nil, d: r))
            }
            self.list = built
            self.kept = copies["kept"] as? [JSONDict] ?? []
            self.protected = renames["protected"] as? Int ?? 0
            self.safe = sets.filter { verdict($0) == "safe" }.compactMap { $0["work_id"] as? String }
            self.ticks = self.ticks.filter { key in built.contains { $0.key == key } }
            // After a decision the same queue comes back: stay at that place in
            // it. A queue just opened starts at the top.
            self.at = self.loaded ? min(self.at, max(0, built.count - 1)) : 0
            let first = !self.loaded
            self.loaded = true
            self.lib.window?.header.setCount("\(built.count) proposal\(built.count == 1 ? "" : "s")")
            self.lib.window?.footer.drawKeys()
            self.draw(top: first)
            self.showDetail()
        }
    }

    // --- the list ------------------------------------------------------------------------------

    private func draw(top: Bool = false) {
        guard let pane else { return }
        let bar = Rich()
        bar.act("accept ticked (\(ticks.count))", "tri-accept").kbd("A")
        let renames = list.filter { $0.kind == "rename" }.count
        if renames > 0 { bar.add("   ").act("rename all \(renames)", "tri-rename-all") }
        if !safe.isEmpty { bar.add("   ").act("clear the \(safe.count) safe copy sets", "apply-safe", tip: "the sets where nothing is lost") }
        if lib.lastBatch > 0 { bar.add("   ").act("undo the last \(lib.lastBatch)", "undo").kbd("u") }

        var rows: [PageRow] = []
        rowOf = []
        if list.isEmpty {
            rows.append(.rich(Rich().para(before: 28).dim("nothing to decide\(only.map { " in \(TriagePage.kinds[$0] ?? $0)" } ?? "").").out))
        }
        var kind = ""
        for p in list {
            if p.kind != kind {
                kind = p.kind
                rows.append(.heading("\(TriagePage.kinds[kind] ?? kind) · \(list.filter { $0.kind == kind }.count)"))
            }
            let color = p.kind == "review" ? Theme.bad : p.kind == "copies" ? Theme.warn : Theme.dim
            rowOf.append(rows.count)
            rows.append(PageRow(kind: .item, id: p.key, cells: [
                PageCell(text: ticks.contains(p.key) ? "✓" : "", color: Theme.accent, width: 2, align: .center),
                PageCell(text: TriagePage.kinds[p.kind] ?? p.kind, color: color, width: 12),
                PageCell(text: p.sub),
                PageCell(text: p.prop, color: Theme.dim),
            ], tip: p.sub))
        }
        if !kept.isEmpty, only == nil || only == "copies" {
            rows.append(.heading("copies kept on purpose (\(kept.count))"))
            for set in kept {
                let r = Rich()
                copySet(set, kept: true, title: true, into: r)
                rows.append(.rich(r.trimmed()))
            }
        }
        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = { [weak self] row in
            guard let self, let index = self.rowOf.firstIndex(of: row) else { return }
            self.at = index
            self.pane?.select(row, scroll: false)
            self.showDetail()
        }
        pane.onOpen = { [weak self] _ in if self?.currentItem != nil { self?.lib.act("open") } }
        pane.editorHeight = 0
        pane.set(bar: bar.out, rows: rows, selected: rowOf.indices.contains(at) ? rowOf[at] : nil, top: top)
    }

    private func move(to index: Int) {
        guard !list.isEmpty else { return }
        at = max(0, min(list.count - 1, index))
        pane?.select(rowOf[at])
        showDetail()
    }

    // --- the panel -------------------------------------------------------------------------------

    /// The choices for a proposal; the first is what ⏎ does.
    private func options(_ p: Proposal) -> [(String, () -> Void)] {
        switch p.kind {
        case "copies":
            let verdict = (p.d["advice"] as? JSONDict)?["verdict"] as? String ?? ""
            var out: [(String, () -> Void)] = []
            if ["safe", "optional"].contains(verdict) {
                out.append(("do what refs suggests: trash the others, tidy the name", { [weak self] in self?.applyCopies([p]) }))
            }
            out.append(("keep every copy, on purpose", { [weak self] in
                self?.post("api/copies/keep", ["hash": p.d["hash"] as? String ?? ""]) { _ in "kept on purpose" }
            }))
            return out
        case "rename":
            return [("rename it", { [weak self] in self?.rename([p]) })]
        default:
            guard let item = p.item, let id = item.workId else { return [] }
            var out: [(String, () -> Void)] = [("accept the record as it is", { [weak self] in
                self?.post("api/work/\(id)/confirm", [:]) { _ in "accepted as is" }
            })]
            if let path = item.locations.first?.path {
                out.append(("re-read the PDF", { [weak self] in
                    self?.lib.reread(workIds: [id], label: item.citekey ?? (path as NSString).lastPathComponent, keep: item.id)
                }))
            }
            return out
        }
    }

    private func choices(_ p: Proposal, into r: Rich) {
        r.label("Choose")
        for (n, option) in options(p).enumerated() {
            r.para(indent: 4 * Theme.ch)
            r.kbd(String(n + 1)).add(" ").act(option.0, "tri-option:\(n + 1)", bg: n == 0 ? Theme.sel : nil, wraps: true)
            if n == 0 { r.kbd("⏎") }
            r.nl()
        }
        if p.kind == "review" { r.kbd("e").add(" ").act("edit the fields", "tri-edit").nl() }
        let note = p.kind == "copies" ? "Trash means the macOS Trash: you can drag it back."
            : p.kind == "rename" ? "Files stay in their folders; old names stay searchable. u undoes the last renames."
            : "Citekey, notes, collections and file stay put whichever you pick."
        r.para(before: 6).add(note + " ", Theme.dim, font: Theme.foot).kbd("s").add(" skips to the next.", Theme.dim, font: Theme.foot).nl().para()
    }

    private func place(_ p: Proposal) -> String {
        let same = list.filter { $0.kind == p.kind }
        let n = (same.firstIndex { $0.key == p.key } ?? 0) + 1
        return "\(TriagePage.kinds[p.kind] ?? p.kind) · \(n) of \(same.count)"
    }

    /// A record to review: the paper's own detail, with its choices on top.
    func prefix(for item: Item, into r: Rich) {
        guard let p = current, p.kind == "review" else { return }
        r.add(place(p), Theme.dim, font: Theme.foot).nl()
        choices(p, into: r)
        r.rule(before: 8, after: 6)
    }

    private func showDetail() {
        guard let p = current else { detail?.showPage(Rich().label("Triage", first: true).dim("nothing to decide.").out); return }
        if p.kind == "review" { detail?.show(); return }
        let r = Rich()
        r.add(place(p), Theme.dim, font: Theme.foot).nl()
        let authors = p.d["authors"] as? [String] ?? []
        let names = authors.isEmpty ? "" : (authors.count > 3 ? "\(authors[0]) et al." : authors.joined(separator: ", ")) + " "
        r.para(before: 4, after: 4).add(p.d["title"] as? String ?? p.sub, font: Theme.title).nl().para()
        r.add("\(names)(\((p.d["year"] as? Int).map(String.init) ?? "n.d."))").nl()
        r.label("What refs found")
        if p.kind == "rename" {
            r.field("now").dim(p.sub).nl()
            r.field("becomes").add(p.d["new_name"] as? String ?? "").nl()
            r.field("folder").add(p.d["folder"] as? String ?? "").nl().para()
            if protected > 0 { r.para(before: 6).dim("\(protected) more files sit in folders refs never renames.").nl().para() }
        } else {
            copySet(p.d, kept: false, title: false, into: r)
        }
        choices(p, into: r)
        detail?.showPage(r.trimmed())
    }

    /// A set of copies with refs' recommendation (keep.py): which copy to keep
    /// (★) and, for each other one, trash (nothing is lost), trash? (another
    /// version you may still want), merge (has marks the kept copy lacks) or keep.
    private func copySet(_ d: JSONDict, kept: Bool, title: Bool, into r: Rich) {
        let advice = d["advice"] as? JSONDict
        let verdict = advice?["verdict"] as? String ?? ""
        let hash = d["hash"] as? String ?? ""
        let work = d["work_id"] as? String ?? ""
        let locations = d["locations"] as? [JSONDict] ?? []
        if title {
            let name = d["title"] as? String ?? ((locations.first?["path"] as? String ?? "") as NSString).lastPathComponent
            let authors = d["authors"] as? [String] ?? []
            let names = authors.isEmpty ? "" : (authors.count > 3 ? "\(authors[0]) et al." : authors.joined(separator: ", ")) + " (\((d["year"] as? Int).map(String.init) ?? "n.d.")) "
            r.para(before: 6).add(names + name, Theme.accent, font: Theme.foot).add("  ")
            if kept { r.act("un-keep", "unkeep:\(hash)", font: Theme.foot) } else {
                if ["safe", "optional"].contains(verdict) { r.act("do it", "apply:\(work)", font: Theme.foot, tip: "trash what it says, then tidy the name").add("  ") }
                r.act("keep all", "keep:\(hash)", font: Theme.foot)
            }
            r.nl().para()
        }
        if let summary = advice?["summary"] as? String, !summary.isEmpty {
            r.dim(summary)
            if let name = advice?["rename_to"] as? String, !name.isEmpty { r.dim(" Then the kept copy takes the name ").add(name).dim(".") }
            r.nl()
        }
        let keep = advice?["keep"] as? String
        let copies = (advice?["copies"] as? [JSONDict]).flatMap { $0.isEmpty ? nil : $0 } ?? locations.map { ["path": $0["path"] as? String ?? ""] }
        let labels = ["": "★ keep", "keep": "keep", "trash": "trash", "trash?": "trash?", "merge": "merge"]
        let small = Theme.foot
        for copy in copies {
            let path = copy["path"] as? String ?? ""
            let action: String? = advice == nil ? nil : (path == keep ? "" : copy["action"] as? String ?? "")
            let indent = 9 * Theme.ch
            r.para(indent: indent, before: 5)
            if let action {
                let color = action.isEmpty ? Theme.ok : action == "trash" ? Theme.dim : action == "trash?" ? Theme.warn : Theme.link
                r.add((labels[action] ?? action).padding(toLength: 9, withPad: " ", startingAt: 0), color)
            } else { r.add(String(repeating: " ", count: 9)) }
            r.dim((path as NSString).lastPathComponent).nl().para(indent: indent)
            var about = [(path as NSString).deletingLastPathComponent]
            if let pages = copy["pages"] as? Int {
                about.append("\(pages) p.")
                if let yours = copy["your_pages"] as? Int, yours > 0 { about.append("your marks on \(yours) p.") }
                for (name, n) in (copy["others"] as? [String: Any] ?? [:]).sorted(by: { $0.key < $1.key }) { about.append("\(n) by \(name.isEmpty ? "no name" : name)") }
                if let latest = copy["latest"] as? String, !latest.isEmpty { about.append("last \(String(latest.prefix(10)))") }
            }
            r.add(String(repeating: " ", count: 9)).add(about.joined(separator: " · "), Theme.dim, font: small).nl()
            if let why = copy["why"] as? String, !why.isEmpty, let action, !action.isEmpty {
                r.add(String(repeating: " ", count: 9)).add(why, Theme.faint, font: small).nl()
            }
            r.add(String(repeating: " ", count: 9))
            if action == "merge", let keep {
                r.act("bring its marks over", "merge:\(work)\(fieldSeparator)\(keep)\(fieldSeparator)\(path)", font: small).add("  ", font: small)
            }
            r.act("open", "open:\(path)", font: small).add("  ", font: small).act("finder", "reveal:\(path)", font: small)
            if !kept { r.add("  ", font: small).act("trash", "trash:\(path)", font: small) }
            r.nl()
        }
        r.para()
    }

    // --- deciding ----------------------------------------------------------------------------------

    private func done() {
        lib.loadSidebar()
        load()
    }

    /// A change that is one request: say what happened, then show the queue again.
    private func post(_ path: String, _ body: JSONDict, say message: @escaping (Reply) -> String) {
        Task { @MainActor in
            let reply = await Engine.shared.post(path, body)
            if let problem = reply.detail { self.lib.say(problem, 9); return }
            self.lib.say(message(reply), 9)
            self.done()
        }
    }

    private func rename(_ proposals: [Proposal]) {
        guard !proposals.isEmpty else { return }
        lib.say("renaming \(proposals.count) …", 0)
        Task { @MainActor in
            let result = await Engine.shared.post("api/renames/apply", ["paths": proposals.compactMap { $0.d["path"] as? String }])
            if let problem = result.detail { self.lib.say(problem, 9); return }
            let n = result["done"] as? Int ?? 0
            self.lib.lastBatch = n
            self.lib.lastFiled = 0
            proposals.forEach { self.ticks.remove($0.key) }
            self.lib.say("renamed \(n) file\(n == 1 ? "" : "s") · u undoes")
            self.done()
        }
    }

    /// Do what refs suggests for some sets of copies. One set you looked at:
    /// its "trash?" go too. Every safe set at once: only its "trash".
    private func applyCopies(_ proposals: [Proposal], workIds: [String]? = nil, optional: Bool = true) {
        let ids = workIds ?? proposals.compactMap { $0.d["work_id"] as? String }
        guard !ids.isEmpty else { return }
        Task { @MainActor in
            let answer = await Engine.shared.post("api/copies/apply", ["work_ids": ids, "optional": optional])
            if let problem = answer.detail { self.lib.say(problem, 9); return }
            proposals.forEach { self.ticks.remove($0.key) }
            let trashed = (answer["trashed"] as? [Any])?.count ?? 0
            var parts = ["moved \(trashed) \(trashed == 1 ? "copy" : "copies") to the Trash"]
            if let renamed = (answer["renamed"] as? [Any])?.count, renamed > 0 { parts.append("renamed \(renamed)") }
            if let refused = answer["refused"] as? [JSONDict], !refused.isEmpty { parts.append("\(refused.count) refused (\(refused[0]["why"] as? String ?? "?"))") }
            self.lib.say(parts.joined(separator: "; "), 9)
            self.done()
        }
    }

    private func acceptTicked() {
        let chosen = list.filter { ticks.contains($0.key) }
        guard !chosen.isEmpty else { lib.say("tick proposals with x first"); return }
        let copies = chosen.filter { $0.kind == "copies" }
        if !copies.isEmpty { applyCopies(copies) }
        rename(chosen.filter { $0.kind == "rename" })
    }

    private func choose(_ n: Int) {
        guard let p = current else { return }
        let all = options(p)
        if all.indices.contains(n - 1) { all[n - 1].1() }
    }

    private func act(_ name: String, _ argument: String) {
        switch name {
        case "tri-accept": acceptTicked()
        case "tri-rename-all": rename(list.filter { $0.kind == "rename" })
        case "apply-safe": applyCopies([], workIds: safe, optional: false)
        case "undo": lib.undoFiling()
        case "tri-option": choose(Int(argument) ?? 1)
        case "tri-edit": detail?.showTab(4); detail?.editRecord()
        case "apply": applyCopies(list.filter { $0.d["work_id"] as? String == argument })
        case "keep": post("api/copies/keep", ["hash": argument]) { _ in "kept: these copies are on purpose (un-keep under \"kept on purpose\")" }
        case "unkeep": post("api/copies/unkeep", ["hash": argument]) { _ in "back in the list to review" }
        case "open": lib.openPDF(argument, title: (argument as NSString).lastPathComponent)
        case "reveal": Task { await Engine.shared.post("api/open", ["path": argument, "reveal": true]) }
        case "trash": lib.trashCopy(argument)
        case "merge":
            let parts = argument.components(separatedBy: fieldSeparator)
            guard parts.count == 3, lib.confirm("Bring this copy's marks into the kept copy?",
                                                "Only the kept copy changes; refs keeps a copy of it as it was.", button: "Bring them over") else { return }
            post("api/work/\(parts[0])/pull", ["path": parts[2], "into": parts[1]]) { reply in
                "brought \(reply["added"] as? Int ?? 0) marks into the kept copy; now it can go"
            }
        default: break
        }
    }

    func detailAction(_ name: String, _ argument: String) -> Bool {
        let own: Set<String> = ["tri-option", "tri-edit", "apply", "keep", "unkeep", "reveal", "trash", "merge"]
        // "open" on a paper is the detail pane's; on a copy in the panel it is the page's.
        guard own.contains(name) || (name == "open" && !argument.isEmpty) else { return false }
        act(name, argument)
        return true
    }

    func key(_ key: String) -> Bool {
        switch key {
        case "j", "down": move(to: at + 1)
        case "k", "up": move(to: at - 1)
        case "g": move(to: 0)
        case "G": move(to: list.count - 1)
        case "return", "1", "2", "3":
            guard current != nil else { return key == "return" }
            choose(key == "return" ? 1 : Int(key)!)
        case "s": move(to: at + 1)
        case "x":
            guard let p = current else { return true }
            if p.kind == "review" { lib.say("a record to review wants a look: choose with 1–2 or e"); return true }
            if ticks.contains(p.key) { ticks.remove(p.key) } else { ticks.insert(p.key) }
            at = min(list.count - 1, at + 1)
            draw()
            showDetail()
        case "A": acceptTicked()
        case "u":
            guard lib.lastBatch > 0 else { return false }
            lib.undoFiling()
        case "e":
            guard current?.kind == "review" else { return true }
            detail?.showTab(4)
            detail?.editRecord()
        case "esc":
            guard !ticks.isEmpty else { return false }
            ticks.removeAll()
            draw()
        default: return false
        }
        return true
    }
}
