import AppKit

/// What the pages with ticked rows share: a highlighted row moved with j / k,
/// and x (or a click) to tick it.
class TickPage {
    var picked = Set<String>()
    var at: Int?                            // the highlighted row of the page
    var takeable = Set<String>()            // the ids that can be ticked

    var library: Library { Library.shared }
    var paneView: PageView? { Library.shared.window?.list.page }

    func redraw() {}

    func toggle(_ id: String) {
        guard takeable.contains(id) else { return }
        if picked.contains(id) { picked.remove(id) } else { picked.insert(id) }
    }

    func tickKey(_ key: String) -> Bool {
        guard let pane = paneView else { return false }
        switch key {
        case "j", "down": at = pane.next(from: at, step: 1); pane.select(at)
        case "k", "up": at = pane.next(from: at, step: -1); pane.select(at)
        case "g": at = pane.firstItem; pane.select(at)
        case "G": at = pane.lastItem; pane.select(at)
        case "x":
            guard let index = at, pane.rows.indices.contains(index) else { return true }
            toggle(pane.rows[index].id)
            at = pane.next(from: index, step: 1)
            redraw()
        case "esc":
            guard !picked.isEmpty else { return false }
            picked.removeAll()
            redraw()
        default: return false
        }
        return true
    }

    /// Words typed after "put them in": collection names, with or without #.
    static func names(_ text: String) -> [String] {
        text.split(whereSeparator: { $0.isWhitespace || $0 == "," }).map { $0.hasPrefix("#") ? String($0.dropFirst()) : String($0) }.filter { !$0.isEmpty }
    }

    static func size(_ bytes: Int) -> String {
        bytes < 1_000_000 ? "\(max(1, Int((Double(bytes) / 1e3).rounded()))) kB" : String(format: "%.1f MB", Double(bytes) / 1e6)
    }

    static func day(_ t: Double) -> String {
        let format = DateFormatter()
        format.dateStyle = .medium
        return format.string(from: Date(timeIntervalSince1970: t))
    }
}

/// Downloads: the PDFs directly in ~/Downloads (the setting), newest first.
/// The engine sorts each into paper / maybe / other from what is printed in it
/// (downloads.py), on this Mac and for free; papers and maybes are listed, the
/// rest on request. Ticked files are moved (or copied) into the library folder
/// or a folder you pick, then read as one job. Files refs already has stay
/// where they are.
final class DownloadsPage: TickPage, Page {
    let view = "downloads"
    private var data: JSONDict = [:]
    private var others = false                  // also list the PDFs that do not look like papers
    private var mode = "move"                   // "move" out of Downloads, or "copy" (the original stays)
    private var queue = false                   // also put what is taken in on the reading queue
    private var into = ""                       // collections to put them in
    private var token = 0
    private static let kinds = ["paper": "paper", "maybe": "maybe", "other": "not a paper?", "unreadable": "unreadable", "incomplete": "downloading?"]

    private var items: [JSONDict] { data["items"] as? [JSONDict] ?? [] }

    func load() {
        token += 1
        let mine = token
        Task { @MainActor in
            guard let data = try? await Engine.shared.get("api/downloads"), mine == self.token, self.lib.page === self else { return }
            self.data = data
            self.redraw()
            self.showDetail()
        }
    }

    override func redraw() {
        guard let pane else { return }
        guard let folder = data["folder"] as? String, !folder.isEmpty else {
            lib.window?.header.setCount("downloads")
            let setting = data["setting"] as? String ?? ""
            pane.set(bar: nil, rows: [.rich(Rich().para(before: 28)
                .dim("no Downloads folder\(setting.isEmpty ? "" : " at \(setting)"). Set one under settings (Library → Downloads folder).").out)], top: true)
            return
        }
        func isPaper(_ i: JSONDict) -> Bool { ["paper", "maybe"].contains(i["kind"] as? String ?? "") }
        func inRefs(_ i: JSONDict) -> String? { (i["in_refs"] as? String).flatMap { $0.isEmpty ? nil : $0 } }
        let waiting = items.filter { inRefs($0) == nil }
        let shown = items.filter { others || isPaper($0) || inRefs($0) != nil }
        let had = items.filter { inRefs($0) != nil }
        takeable = Set(waiting.filter { $0["kind"] as? String != "incomplete" }.compactMap { $0["name"] as? String })
        picked = picked.intersection(takeable)
        lib.window?.header.setCount("\(waiting.filter(isPaper).count) papers in Downloads")

        let bar = Rich()
        bar.act("select all", "pick-all").add("   ").act("select none", "pick-none").add("   ").dim("\(picked.count) ticked").add("   ")
            .act(others ? "hide the other PDFs" : "show \(items.count - shown.count) other PDFs", "dl-others")
        if !had.isEmpty { bar.add("   ").act("trash the \(had.count) already in refs", "dl-trash:*") }

        var rows: [PageRow] = []
        if shown.isEmpty { rows.append(.rich(Rich().para(before: 28).dim("no PDFs that look like papers in \(folder).").out)) }
        for item in shown {
            let name = item["name"] as? String ?? ""
            let can = takeable.contains(name)
            var about = "\(TickPage.day((item["modified"] as? NSNumber)?.doubleValue ?? 0)) · \(TickPage.size(item["size"] as? Int ?? 0))"
            if let pages = item["pages"] as? Int, pages > 0 { about += " · \(pages) p." }
            let kind = item["kind"] as? String ?? ""
            let why = inRefs(item).map { "already in refs: \($0)" } ?? "\(DownloadsPage.kinds[kind] ?? kind): \(item["why"] as? String ?? "")"
            var cells = [PageCell(width: 2, check: picked.contains(name), enabled: can),
                         PageCell(text: name, color: can ? Theme.fg : Theme.faint),
                         PageCell(text: about, color: Theme.dim, width: 30, align: .right)]
            if inRefs(item) != nil { cells.append(PageCell(text: "trash", color: Theme.link, width: 5, action: "dl-trash")) }
            rows.append(PageRow(kind: .item, id: name, cells: cells, sub: why, subColor: kind == "paper" && can ? Theme.dim : Theme.faint, tip: name))
        }
        if let older = data["older"] as? Int, older > 0 { rows.append(.rich(Rich().dim("\(older) older PDFs are not listed.").out)) }

        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = { [weak self] row in
            guard let self, let pane = self.pane else { return }
            self.at = row
            self.toggle(pane.rows[row].id)
            self.redraw()
        }
        pane.onOpen = nil
        pane.editorHeight = 0
        pane.set(bar: bar.out, rows: rows, selected: at)
        showDetail()
    }

    private func showDetail() {
        let r = Rich()
        r.label("Downloads", first: true)
        r.add("PDFs saved in ").add(data["where"] as? String ?? "~/Downloads", Theme.fg, font: Theme.bold).add(", newest first. Tick the ones to bring into refs.").nl()
        r.para(before: 8).act("take into \(data["dump"] as? String ?? lib.dump) (\(picked.count))", "dl-take:dump").add("   ")
            .act("take into folder…", "dl-take:folder").nl().para(before: 6)
        r.check("move out of Downloads", "dl-mode:move", on: mode == "move").add("   ")
            .check("copy (the original stays)", "dl-mode:copy", on: mode == "copy").nl().para()
        r.check("also queue them", "dl-queue", on: queue).nl()
        r.para(before: 6).dim("and put them in: ").act(into.isEmpty ? "#220a #bets (optional)" : into, "dl-into", color: into.isEmpty ? Theme.faint : Theme.link).nl().para()
        r.para(before: 8).add("Each one is then read like any new paper (about $0.001 a PDF). A PDF refs already has, byte for byte, is left in Downloads.",
                              Theme.dim).nl()
        r.add("paper and maybe come from what is printed in the PDF (an identifier, an abstract, references, its length), read on this Mac; "
              + "nothing is sent anywhere before you take a file in. Receipts, tickets and statements are under show other PDFs.", Theme.dim).nl()
        detail?.showPage(r.trimmed())
    }

    private func act(_ name: String, _ argument: String) {
        switch name {
        case "pick-all": picked = takeable; redraw()
        case "pick-none": picked.removeAll(); redraw()
        case "dl-others": others.toggle(); redraw()
        case "dl-trash": trash(argument)
        case "dl-take": take(argument)
        case "dl-mode": mode = argument; showDetail()
        case "dl-queue": queue.toggle(); showDetail()
        case "dl-into":
            Palette.ask("and put them in: #220a #bets (empty for none)", initial: into, allowEmpty: true) { [weak self] text in
                self?.into = text
                self?.showDetail()
            }
        default: break
        }
    }

    func detailAction(_ name: String, _ argument: String) -> Bool {
        guard name.hasPrefix("dl-") else { return false }
        act(name, argument)
        return true
    }

    func key(_ key: String) -> Bool { tickKey(key) }

    private func take(_ where_: String) {
        let names = Array(picked)
        guard !names.isEmpty else { lib.say("tick the PDFs to take in first"); return }
        if where_ == "folder" {
            Pickers.folder(for: names, mode: mode) { [weak self] folder, create in self?.send(names, folder: folder, create: create) }
        } else { send(names, folder: nil, create: false) }
    }

    private func send(_ names: [String], folder: String?, create: Bool) {
        let copying = mode == "copy"
        lib.say("\(copying ? "copying" : "moving") \(names.count) PDFs …", 0)
        Task { @MainActor in
            let result = await Engine.shared.post("api/downloads/take", [
                "names": names, "folder": orNull(folder), "create": create, "mode": self.mode, "queue": self.queue,
                "collections": TickPage.names(self.into)])
            if !result.ok { self.lib.say(result.detail ?? "could not take them in", 9); return }
            self.picked.removeAll()
            let taken = result["taken"] as? [JSONDict] ?? [], known = result["known"] as? [JSONDict] ?? [], refused = result["refused"] as? [JSONDict] ?? []
            var parts: [String] = []
            if !taken.isEmpty { parts.append("\(copying ? "copied" : "moved") \(taken.count) into \(result["folder"] as? String ?? "")") }
            if !known.isEmpty { parts.append("\(known.count) already in refs (left in Downloads)") }
            if let first = refused.first { parts.append("\(refused.count) not taken (\(first["name"] as? String ?? ""): \(first["why"] as? String ?? ""))") }
            self.load()                                // the list without what left
            guard let job = result["job"] as? String else {
                self.lib.say(parts.isEmpty ? "nothing taken in" : parts.joined(separator: "; "), 12)
                self.lib.loadSidebar()
                return
            }
            self.lib.say(parts.joined(separator: "; ") + "; reading …", 0)
            let label = taken.count == 1 ? ((taken[0]["to"] as? String ?? "") as NSString).lastPathComponent : "\(taken.count) PDFs"
            self.lib.follow(label: label) { Reply(json: ["job": job], status: 200) }
        }
    }

    /// Downloads copies of PDFs refs already has, byte for byte: to the macOS
    /// Trash, from where they can be dragged back. The engine hashes each file
    /// again and refuses any that refs does not have.
    private func trash(_ which: String) {
        let names = which == "*" ? items.filter { ($0["in_refs"] as? String)?.isEmpty == false }.compactMap { $0["name"] as? String } : [which]
        guard !names.isEmpty else { return }
        guard lib.confirm("Move \(names.count == 1 ? names[0] : "these \(names.count) PDFs") from Downloads to the Trash?",
                          "refs has the same file\(names.count == 1 ? "" : "s"), so nothing is lost; drag back from the Trash to undo.",
                          button: "Move to Trash") else { return }
        Task { @MainActor in
            let result = await Engine.shared.post("api/downloads/trash", ["names": names])
            if !result.ok { self.lib.say(result.detail ?? "could not move them to the Trash", 9); return }
            let refused = result["refused"] as? [JSONDict] ?? []
            let left = refused.first.map { "; \(refused.count) kept (\($0["name"] as? String ?? ""): \($0["why"] as? String ?? ""))" } ?? ""
            self.lib.say("moved \((result["trashed"] as? [Any])?.count ?? 0) to the Trash\(left)", 9)
            self.load()
        }
    }
}

/// The inbox (inbox.py): papers outside the library folder that it lacks, in
/// inbox folders (course folders, a course site's sync folder; listed, not
/// indexed) and in shared folders (a coauthor's addition). Each row says the
/// collection it would go in; ticked rows are taken into the library (moved,
/// or copied from shared and managed folders), named like the library's other files.
final class InboxPage: TickPage, Page {
    let view = "inbox"
    private var data: JSONDict = [:]
    private var showHad = false
    private var into = ""
    private var token = 0

    private var items: [JSONDict] { data["items"] as? [JSONDict] ?? [] }

    func load() {
        token += 1
        let mine = token
        Task { @MainActor in
            guard let data = try? await Engine.shared.get("api/inbox"), mine == self.token, self.lib.page === self else { return }
            self.data = data
            self.redraw()
        }
    }

    override func redraw() {
        guard let pane else { return }
        let waiting = items.filter { !($0["in_library"] as? Bool ?? false) }
        let shown = showHad ? items : waiting
        takeable = Set(waiting.compactMap { $0["path"] as? String })
        picked = picked.intersection(takeable)
        lib.window?.header.setCount("\(waiting.count) in the inbox")
        let had = items.count - waiting.count
        let inboxes = data["inboxes"] as? [String] ?? []

        let bar = Rich()
        bar.act("select all", "pick-all").add("   ").act("select none", "pick-none").add("   ").dim("\(picked.count) ticked")
        if had > 0 { bar.add("   ").act("\(showHad ? "hide" : "show") the \(had) already in the library", "inbox-had") }
        if let unseen = data["unseen"] as? Int, unseen > 0 { bar.add("   ").dim("looking at \(unseen) more PDFs …") }

        var rows: [PageRow] = []
        if shown.isEmpty {
            rows.append(.rich(Rich().para(before: 28).dim("nothing waiting. " + (inboxes.isEmpty
                ? "Inbox folders (course folders, a course site's sync folder) are set under settings." : "")).out))
        }
        var folder: String?
        for item in shown {
            let path = item["path"] as? String ?? ""
            if item["folder"] as? String != folder {
                folder = item["folder"] as? String
                rows.append(.heading(folder ?? "", action: ("tick all", "pick-folder")))
            }
            let can = takeable.contains(path)
            let authors = item["authors"] as? [String] ?? []
            let names = authors.isEmpty ? "" : (authors.count > 3 ? "\(authors[0]) et al." : authors.joined(separator: ", "))
            let title = item["title"] as? String
            let who = title.map { "\(names)\((item["year"] as? Int).map { " (\($0))" } ?? "") \($0)".trimmingCharacters(in: .whitespaces) } ?? item["name"] as? String ?? ""
            let target = (item["suggested"] as? String).flatMap { $0.isEmpty ? nil : "→ #\($0)" } ?? "→ library"
            let how = item["in_library"] as? Bool == true ? "already in the library"
                : "\(item["mode"] as? String == "copy" ? "copy" : "move") · \(item["why"] as? String ?? "")"
            rows.append(PageRow(kind: .item, id: path, cells: [
                PageCell(width: 2, check: picked.contains(path), enabled: can),
                PageCell(text: who, color: can ? Theme.fg : Theme.faint),
                PageCell(text: target, color: Theme.dim, width: 26, align: .right),
            ], sub: how, tip: item["name"] as? String))
        }
        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = { [weak self] row in
            guard let self, let pane = self.pane else { return }
            self.at = row
            self.toggle(pane.rows[row].id)
            self.redraw()
        }
        pane.onOpen = nil
        pane.editorHeight = 0
        pane.set(bar: bar.out, rows: rows, selected: at)
        showDetail()
    }

    private func showDetail() {
        let inboxes = data["inboxes"] as? [String] ?? []
        let r = Rich()
        r.label("Inbox", first: true)
        r.add("Papers the library lacks, in \(inboxes.isEmpty ? "no inbox folders yet" : "your inbox folders (\(inboxes.joined(separator: ", ")))") "
              + "and in folders shared with coauthors. Each goes into the collection shown after the arrow.").nl()
        r.para(before: 8).act("take into the library (\(picked.count))", "inbox-take").nl()
        r.para(before: 6).dim("and also put them in: ").act(into.isEmpty ? "#bets (optional)" : into, "inbox-into", color: into.isEmpty ? Theme.faint : Theme.link).nl()
        r.para(before: 8).add("A PDF is moved into the library, except from a folder shared with coauthors or managed by another tool "
            + "(a course site's sync folder): those are copied, so the original stays. Named like the library's other files when its record is checked. ",
            Theme.dim).kbd("u").add(" undoes. A PDF refs never read is read first (about $0.001), then filed.", Theme.dim).nl()
        detail?.showPage(r.trimmed())
    }

    private func act(_ name: String, _ argument: String) {
        switch name {
        case "pick-all": picked = takeable; redraw()
        case "pick-none": picked.removeAll(); redraw()
        case "pick-folder":                      // toggles the folder
            let inFolder = Set(items.filter { $0["folder"] as? String == argument }.compactMap { $0["path"] as? String }).intersection(takeable)
            if inFolder.isSubset(of: picked) { picked.subtract(inFolder) } else { picked.formUnion(inFolder) }
            redraw()
        case "inbox-had": showHad.toggle(); redraw()
        case "inbox-take": take()
        case "inbox-into":
            Palette.ask("and also put them in: #bets (empty for none)", initial: into, allowEmpty: true) { [weak self] text in
                self?.into = text
                self?.showDetail()
            }
        default: break
        }
    }

    func detailAction(_ name: String, _ argument: String) -> Bool {
        guard name.hasPrefix("inbox-") else { return false }
        act(name, argument)
        return true
    }

    func key(_ key: String) -> Bool { tickKey(key) }

    private func take() {
        let byPath = Dictionary(items.compactMap { i in (i["path"] as? String).map { ($0, i) } }, uniquingKeysWith: { a, _ in a })
        let choices: [JSONDict] = picked.filter { byPath[$0] != nil }.sorted().map { path in
            let suggested = byPath[path]?["suggested"] as? String ?? ""
            return ["path": path, "collections": suggested.isEmpty ? [String]() : [suggested]]
        }
        guard !choices.isEmpty else { lib.say("tick the papers to take in first"); return }
        lib.say("taking \(choices.count) into the library …", 0)
        Task { @MainActor in
            let answer = await Engine.shared.post("api/inbox/take", ["choices": choices, "extra": TickPage.names(self.into)])
            if let problem = answer.detail { self.lib.say(problem, 9); return }
            self.picked.removeAll()
            let taken = (answer["taken"] as? [Any])?.count ?? 0
            let refused = answer["refused"] as? [JSONDict] ?? []
            let jobs = answer["jobs"] as? [String] ?? []
            self.lib.lastFiled = taken                   // u undoes them (the journal)
            self.lib.lastBatch = 0
            var parts: [String] = []
            if taken > 0 { parts.append("took \(taken) into the library") }
            if let first = refused.first { parts.append("\(refused.count) not taken (\(first["why"] as? String ?? "?"))") }
            self.lib.say(parts.joined(separator: "; ") + (jobs.isEmpty ? "" : "; reading the new ones …") + ". u: undo", 12)
            self.lib.loadSidebar()
            self.load()
            for job in jobs { self.lib.follow(label: "the new PDFs") { Reply(json: ["job": job], status: 200) } }
        }
    }
}

/// Published: working papers checked against Crossref and OpenAlex for a
/// journal version. Accepting upgrades venue, year, volume, pages and DOI
/// while keeping citekey, collections, reading log, notes and PDF.
final class UpdatesPage: Page {
    let view = "updates"
    private var data: JSONDict = [:]
    private var token = 0
    var keys: [(String, String)] { [("/", "search"), ("a", "add"), (",", "settings"), ("w", "watcher"), ("?", "help")] }

    private var items: [JSONDict] { data["items"] as? [JSONDict] ?? [] }

    func load() {
        token += 1
        let mine = token
        Task { @MainActor in
            guard let data = try? await Engine.shared.get("api/updates"), mine == self.token, self.lib.page === self else { return }
            self.data = data
            self.draw()
        }
    }

    private func draw() {
        guard let pane else { return }
        lib.window?.header.setCount("\(items.count) published updates")
        let candidates = data["candidates"] as? Int ?? 0
        let checked = (data["checked_at"] as? String).map { "last checked \($0.prefix(10))" } ?? "never checked yet"
        let bar = Rich().act("check \(candidates) working papers now", "upd-check").add("   ").dim(checked)
        var rows: [PageRow] = []
        if items.isEmpty {
            rows.append(.rich(Rich().para(before: 28).dim("No published versions waiting for review."
                + (candidates > 0 ? " Click check \(candidates) working papers now to query Crossref and OpenAlex." : "")).out))
        }
        let small = Theme.foot
        for item in items {
            let current = item["current"] as? JSONDict ?? [:], proposed = item["proposed"] as? JSONDict ?? [:]
            let id = item["work_id"] as? String ?? ""
            func text(_ d: JSONDict, _ key: String) -> String? {
                (d[key] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (d[key] as? Int).map(String.init)
            }
            let issue = [text(proposed, "volume"), text(proposed, "issue").map { "(\($0))" }].compactMap { $0 }.joined()
            let found = [text(proposed, "venue"), text(proposed, "year"), issue.isEmpty ? nil : issue, text(proposed, "pages")].compactMap { $0 }.joined(separator: " · ")
            let now = [text(current, "venue") ?? "working paper", text(current, "year"), text(current, "doi")].compactMap { $0 }.joined(separator: " · ")
            let r = Rich()
            r.para(before: 8).add(item["title"] as? String ?? "", Theme.accent, font: small)
                .add("  @\(item["citekey"] as? String ?? "") · \(item["similarity"].map { "\($0)" } ?? "?")%", Theme.dim, font: small).nl().para(indent: 10 * Theme.ch)
            r.add("   now    ", Theme.dim, font: small).add(now, Theme.dim, font: small).nl()
            r.add("   found  ", Theme.dim, font: small).add(found, Theme.ok, font: small)
            if let doi = text(proposed, "doi") { r.add(" · ", Theme.dim, font: small).act(doi, "url:https://doi.org/\(doi)", font: small) }
            r.nl().para()
            r.add("   ", font: small).act("accept upgrade", "upd-apply:\(id)", font: small).add("   ", font: small)
                .act("ignore", "upd-ignore:\(id)\(fieldSeparator)\(item["key"] as? String ?? "")", font: small)
            if let open = item["open_url"] as? String, !open.isEmpty {
                r.add("   ", font: small).act(lib.proxy.isEmpty ? "open journal" : "journal via proxy",
                                              "url:\(lib.proxy.isEmpty ? open : proxyURL(lib.proxy, open))", font: small)
            }
            rows.append(.rich(r.out, id: id))
        }
        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = nil
        pane.onOpen = nil
        pane.editorHeight = 0
        pane.set(bar: bar.out, rows: rows)
        let d = Rich()
        d.label("Published updates", first: true)
        d.add("Re-checks your working papers, drafts, NBER/arXiv/SSRN postings against Crossref and OpenAlex (bypassing old cached misses).").nl()
        d.para(before: 8).add("accept upgrade updates venue, year, volume, pages and DOI while keeping your citekey, collections, reading log, notes "
                              + "and PDF intact (the original working-paper info stays saved on the record).", Theme.dim).nl()
        detail?.showPage(d.trimmed())
    }

    private func act(_ name: String, _ argument: String) {
        switch name {
        case "url": if let url = URL(string: argument) { NSWorkspace.shared.open(url) }
        case "upd-check":
            lib.say("checking working papers against Crossref & OpenAlex …", 0)
            lib.follow(label: "published updates", verb: "checking") { await Engine.shared.post("api/updates/check") }
        case "upd-apply":
            let proposed = items.first { $0["work_id"] as? String == argument }?["proposed"]
            Task { @MainActor in
                let res = await Engine.shared.post("api/updates/apply", ["work_id": argument, "proposed": orNull(proposed)])
                if let problem = res.detail { self.lib.say(problem, 9); return }
                let work = res["work"] as? JSONDict ?? [:], meta = work["meta"] as? JSONDict ?? [:]
                self.lib.say("upgraded @\(work["citekey"] as? String ?? "") to \(meta["venue"] as? String ?? "") (\((meta["year"] as? Int).map(String.init) ?? ""))", 8)
                self.lib.loadSidebar()
                self.load()
            }
        case "upd-ignore":
            let parts = argument.components(separatedBy: fieldSeparator)
            Task { @MainActor in
                await Engine.shared.post("api/updates/ignore", ["work_id": parts[0], "key": parts.count > 1 ? parts[1] : ""])
                self.lib.say("dismissed update")
                self.lib.loadSidebar()
                self.load()
            }
        default: break
        }
    }
}
