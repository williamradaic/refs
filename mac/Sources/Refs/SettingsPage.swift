import AppKit

/// Settings: what is in ~/.config/refs/config.toml, edited through the engine
/// (settings.py checks every change before it is written, and keeps the
/// comments in the file). Changes collect in a draft until "save changes".
final class SettingsPage: Page {
    let view = "settings"
    private var data: JSONDict = [:]
    private var draft: [String: Any] = [:]
    private var problem: (key: String?, message: String)?
    private var authors: [JSONDict]?                 // names found in your PDFs' annotations
    private var token = 0
    private static let lists: Set<String> = ["folders", "names", "globs", "rules", "authors"]

    var keys: [(String, String)] { [("/", "search"), ("a", "add"), ("⌘S", "save"), ("w", "watcher"), ("?", "help")] }

    private var fields: [JSONDict] { data["fields"] as? [JSONDict] ?? [] }
    private func field(_ key: String) -> JSONDict? { fields.first { $0["key"] as? String == key } }
    private func value(_ f: JSONDict) -> Any? { draft[f["key"] as? String ?? ""] ?? f["value"] }
    private func strings(_ f: JSONDict) -> [String] { value(f) as? [String] ?? [] }

    func load() {
        token += 1
        let mine = token
        Task { @MainActor in
            guard let data = try? await Engine.shared.get("api/settings"), mine == self.token, self.lib.page === self else { return }
            self.data = data
            self.lib.window?.header.setCount("settings")
            self.draw(top: true)
        }
    }

    private func set(_ key: String, _ new: Any) {
        guard let f = field(key) else { return }
        if (new as AnyObject).isEqual(f["value"] as AnyObject) { draft[key] = nil } else { draft[key] = new }
        if problem?.key == key { problem = nil }
        draw()
    }

    // --- drawing -----------------------------------------------------------------------------

    private func draw(top: Bool = false) {
        guard let pane else { return }
        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = nil
        pane.onOpen = nil
        pane.editorHeight = 0
        if let mistake = data["error"] as? String {
            pane.set(bar: nil, rows: [.rich(Rich().para(before: 28).add("The settings file has a mistake: \(mistake) Fix it in a text editor, then open settings again.", Theme.bad).out)], top: true)
            return
        }
        let bar = Rich()
        if draft.isEmpty { bar.add("save changes", Theme.faint) } else {
            bar.act("save changes (\(draft.count))", "s-save").kbd("⌘S").add("   ").act("discard", "s-discard")
        }
        if let problem, problem.key == nil { bar.add("   ").add(problem.message, Theme.bad) }
        var rows: [PageRow] = []
        if let setup = data["not_set_up"] as? String, !setup.isEmpty { rows.append(.rich(Rich().para(before: 8).add(setup, Theme.warn).out)) }
        var group = ""
        for f in fields {
            if let g = f["group"] as? String, g != group { group = g; rows.append(.heading(g)) }
            rows.append(.rich(row(f), id: f["key"] as? String ?? ""))
        }
        pane.set(bar: bar.out, rows: rows, top: top)
        showDetail()
    }

    /// One setting: its name, the way to change it, and what it is for.
    private func row(_ f: JSONDict) -> NSAttributedString {
        let key = f["key"] as? String ?? ""
        let kind = f["kind"] as? String ?? "text"
        let bad = problem?.key == key
        let r = Rich()
        r.para(before: 6)
        r.add(f["label"] as? String ?? key, bad ? Theme.bad : Theme.fg, font: Theme.bold)
        if draft[key] != nil { r.dim(" · changed") }
        r.nl().para(indent: 2 * Theme.ch)
        r.add("  ")
        if kind == "choice" {
            let now = value(f) as? String ?? ""
            for choice in f["choices"] as? [String] ?? [] { r.pill(choice, "s-set:\(key)\(fieldSeparator)\(choice)", on: choice == now).add(" ") }
        } else if kind == "vault" {
            let now = value(f) as? String ?? ""
            var options = [""] + (data["vaults"] as? [String] ?? [])
            if !options.contains(now) { options.append(now) }
            for option in options {
                r.pill(option.isEmpty ? "none: notes are off" : option, "s-set:\(key)\(fieldSeparator)\(option)", on: option == now).add(" ")
            }
            r.add(" ").act("choose…", "s-choose:\(key)\(fieldSeparator)vault")
        } else if SettingsPage.lists.contains(kind) {
            let builtin = f["builtin"] as? [String] ?? []
            let own = strings(f)
            for name in builtin { r.chip(name, nil, color: Theme.dim, dotted: true, tip: "built in: always on").add("  ") }
            for (n, name) in own.enumerated() {
                r.chip(name.isEmpty ? "(no name)" : name, nil, color: Theme.fg).chip(" ×", "s-remove:\(key)\(fieldSeparator)\(n)", color: Theme.dim, tip: "remove").add("  ")
            }
            if builtin.isEmpty && own.isEmpty { r.dim("none  ") }
            let hint = (f["placeholder"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "add…"
            r.act("+ \(hint)", "s-add:\(key)", color: Theme.faint)
            if kind == "folders" { r.add("  ").act("choose…", "s-choose:\(key)\(fieldSeparator)folders") }
            if kind == "authors" {
                r.add("  ").act("find names in my PDFs", "s-authors")
                if let authors {
                    r.nl()
                    if authors.isEmpty { r.add("  ").dim("no highlights or notes found in your PDFs.") }
                    for a in authors.prefix(12) {
                        let name = a["name"] as? String ?? ""
                        r.add("  ").check(name.isEmpty ? "(no name)" : name, "s-author:\(name)", on: own.contains(name))
                            .dim(" · \(a["files"] as? Int ?? 0) files, \(a["marks"] as? Int ?? 0) marks").nl()
                    }
                }
            }
        } else {
            let now = (value(f) as? String) ?? (value(f) as? NSNumber).map { kind == "number" ? String(format: "%g", $0.doubleValue) : $0.stringValue } ?? ""
            let hint = (f["placeholder"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "not set"
            r.chip(now.isEmpty ? hint : now, "s-edit:\(key)", color: now.isEmpty ? Theme.faint : Theme.fg, tip: "click to change")
            if kind == "library" || kind == "folder" { r.add("  ").act("choose…", "s-choose:\(key)\(fieldSeparator)\(kind)") }
        }
        r.nl()
        if let help = f["help"] as? String, !help.isEmpty { r.add("  ").add(help, Theme.dim, font: Theme.foot).nl() }
        if bad, let message = problem?.message { r.add("  ").add(message, Theme.bad, font: Theme.foot).nl() }
        return r.trimmed()
    }

    private func showDetail() {
        let state = data["api_key"] as? String ?? ""
        let words = ["set": "stored in the macOS Keychain", "environment": "from ANTHROPIC_API_KEY", "missing": "not set: refs cannot read new PDFs"][state] ?? state
        let r = Rich()
        r.label("Settings", first: true)
        r.add("Saved in ").add(data["file"] as? String ?? "~/.config/refs/config.toml", font: Theme.bold)
            .add(". Comments you write there are kept; the previous version is kept as config.toml.bak.").nl()
        r.para(before: 8).add("Saving applies the changes at once and rescans the watched folders. Folders are inside the library folder; "
                              + "\"choose…\" opens the Finder dialog.", Theme.dim).nl().para()
        r.label("Anthropic API key")
        r.add(words, state == "missing" ? Theme.bad : Theme.dim).nl()
        r.act(state == "missing" ? "save key…" : "replace key…", "s-key").nl()
        r.para(before: 6).add("refs uses it to read new PDFs (about $0.001 each) and, when a search is unsure, to ask (about $0.0005). "
                              + "The key is never shown again or written to a file.", Theme.dim).nl()
        detail?.showPage(r.trimmed())
    }

    // --- changing ----------------------------------------------------------------------------------

    private func act(_ name: String, _ argument: String) {
        let parts = argument.components(separatedBy: fieldSeparator)
        let key = parts[0]
        switch name {
        case "s-save": save()
        case "s-discard": draft = [:]; problem = nil; draw()
        case "s-set": if parts.count > 1 { set(key, parts[1]) }
        case "s-edit":
            guard let f = field(key) else { return }
            let number = f["kind"] as? String == "number"
            let now = (value(f) as? String) ?? (value(f) as? NSNumber).map { String(format: "%g", $0.doubleValue) } ?? ""
            Palette.ask("\(f["label"] as? String ?? key)\(number ? " (a number)" : "")", initial: now, allowEmpty: !number) { [weak self] typed in
                if number {
                    guard let amount = Double(typed), amount >= 0 else { self?.lib.say("that is not a number"); return }
                    self?.set(key, amount)
                } else { self?.set(key, typed) }
            }
        case "s-add":
            guard let f = field(key) else { return }
            Palette.ask("add to \(f["label"] as? String ?? key)") { [weak self] typed in
                guard let self else { return }
                self.set(key, self.strings(f).filter { $0 != typed } + [typed])
            }
        case "s-remove":
            guard let f = field(key), parts.count > 1, let index = Int(parts[1]) else { return }
            var now = strings(f)
            if now.indices.contains(index) { now.remove(at: index) }
            set(key, now)
        case "s-choose":
            guard let f = field(key), parts.count > 1 else { return }
            let kind = parts[1]
            lib.say("choose a folder in the Finder dialog …", 0)
            Task { @MainActor in
                let answer = await Engine.shared.post("api/settings/folder", ["prompt": "refs: \(f["label"] as? String ?? key)", "kind": kind])
                let path = answer["path"] as? String ?? ""
                self.lib.say(answer["error"] as? String ?? (path.isEmpty ? "nothing chosen" : ""))
                guard !path.isEmpty else { return }
                if kind == "folders" { self.set(key, self.strings(f).filter { $0 != path } + [path]) } else { self.set(key, path) }
            }
        case "s-authors":
            lib.say("reading the highlights in your PDFs …", 0)
            Task { @MainActor in
                let found = (try? await Engine.shared.get("api/settings/authors"))?["authors"] as? [JSONDict] ?? []
                self.authors = found
                self.lib.say("\(found.count) names found")
                self.draw()
            }
        case "s-author":
            guard let f = fields.first(where: { $0["kind"] as? String == "authors" }), let fieldKey = f["key"] as? String else { return }
            let now = strings(f)
            set(fieldKey, now.contains(argument) ? now.filter { $0 != argument } : now + [argument])
        default: break
        }
    }

    func detailAction(_ name: String, _ argument: String) -> Bool {
        guard name == "s-key" else { return false }
        askKey()
        return true
    }

    /// The API key is typed into a secure field and handed straight to the
    /// engine, which keeps it in the Keychain.
    private func askKey() {
        let alert = NSAlert()
        alert.messageText = "Anthropic API key"
        alert.informativeText = "Stored in the macOS Keychain. It is never shown again or written to a file."
        let input = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 340, height: 24))
        input.placeholderString = "sk-ant-…"
        alert.accessoryView = input
        alert.addButton(withTitle: "Save")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = input
        guard alert.runModal() == .alertFirstButtonReturn, !input.stringValue.isEmpty else { return }
        let typed = input.stringValue
        input.stringValue = ""
        Task { @MainActor in
            let answer = await Engine.shared.post("api/settings/key", ["key": typed])
            if !answer.ok { self.lib.say(answer["error"] as? String ?? answer.detail ?? "the key was not saved", 8); return }
            self.data["api_key"] = answer["api_key"]
            self.lib.say("API key saved in the Keychain")
            self.showDetail()
        }
    }

    func save() {
        guard !draft.isEmpty else { return }
        lib.say("saving …", 0)
        let changes = draft
        Task { @MainActor in
            let answer = await Engine.shared.post("api/settings", ["changes": changes])
            if !answer.ok {
                let message = answer["error"] as? String ?? answer.detail ?? "could not save"
                self.problem = (answer["key"] as? String, message)
                self.lib.say(message, 8)
                self.draw()
                return
            }
            self.data = answer.json
            self.draft = [:]
            self.problem = nil
            self.draw()
            self.lib.say("saved. Rescanning with the new settings …")
            self.lib.loadLibraryRoot()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { self.lib.loadSidebar() }
        }
    }

    func key(_ key: String) -> Bool { false }
}

/// The sidebar page: every course and project in one table, to pin and hide
/// many at once (and in bulk: empty ones, past terms' courses), and every
/// section's options: shown, folded, sort, what it lists.
final class SidebarPage: Page {
    let view = "sidebar"
    private var filter = ""
    var keys: [(String, String)] { [("/", "search"), ("a", "add"), (",", "settings"), ("w", "watcher"), ("?", "help")] }

    private var side: SidebarView? { lib.window?.sidebar }

    func load() {
        lib.loadSidebar { [weak self] in
            guard let self, self.lib.page === self else { return }
            self.draw()
        }
    }

    private func day(_ t: Double?) -> String {
        guard let t else { return "" }
        let format = DateFormatter()
        format.dateStyle = .medium
        return format.string(from: Date(timeIntervalSince1970: t))
    }

    private func draw() {
        guard let pane, let side else { return }
        let list = lib.collections
        let typed = filter.lowercased()
        func parts(of top: CollectionInfo) -> [CollectionInfo] {
            list.filter { $0.name.hasPrefix(top.name + "/") }.sorted { a, b in
                let (x, y) = (a.order ?? .infinity, b.order ?? .infinity)
                return x != y ? x < y : a.name < b.name
            }
        }
        // Projects in the sidebar's order, then courses newest term first; parts under their parent.
        let courses = side.sectionTops("course").sorted { a, b in termRank(a.term) != termRank(b.term) ? termRank(a.term) > termRank(b.term) : a.name < b.name }
        let shown = (side.sectionTops("project") + courses).flatMap { [$0] + parts(of: $0) }.filter { typed.isEmpty || $0.name.contains(typed) }
        let newest = list.filter { $0.isCourse && $0.term != nil }.compactMap(\.term).max { termRank($0) < termRank($1) }
        let past = list.filter { !$0.name.contains("/") && $0.isCourse && !$0.hidden && $0.term != nil && $0.term != newest }
        let empty = list.filter { !$0.hidden && $0.works == 0 }
        lib.window?.header.setCount("\(list.count) collections")

        let bar = Rich()
        bar.dim("filter: ").act(filter.isEmpty ? "type a name…" : filter, "sb-filter", color: filter.isEmpty ? Theme.faint : Theme.link).add("   ")
        if empty.isEmpty { bar.add("hide the 0 empty", Theme.faint) } else { bar.act("hide the \(empty.count) empty", "sb-bulk:empty") }
        bar.add("   ")
        if past.isEmpty { bar.add("hide past terms' courses (0)", Theme.faint) } else {
            bar.act("hide past terms' courses (\(past.count))", "sb-bulk:past", tip: "every course of a term before \(newest ?? "the newest")")
        }
        bar.add("   ")
        if list.contains(where: \.hidden) { bar.act("show all", "sb-bulk:show") } else { bar.add("show all", Theme.faint) }

        var rows: [PageRow] = [PageRow(kind: .columns, cells: [
            PageCell(text: "pin", width: 4), PageCell(text: "hide", width: 5), PageCell(text: "name"), PageCell(text: "kind", width: 12),
            PageCell(text: "papers", width: 7, align: .right), PageCell(text: "made", width: 13), PageCell(text: "last added to", width: 14),
        ], selectable: false)]
        if shown.isEmpty { rows.append(.rich(Rich().para(before: 20).dim("no collection\(typed.isEmpty ? " yet" : " matches \(typed)").").out)) }
        for c in shown {
            let depth = c.name.split(separator: "/").count - 1
            let top = lib.collectionInfo[c.top] ?? c
            let label = String(repeating: "  ", count: depth) + (depth > 0 ? String(c.name.split(separator: "/").last ?? "") : c.name)
            rows.append(PageRow(kind: .item, id: c.name, cells: [
                PageCell(width: 4, action: "sb-pin", check: c.pinned),
                PageCell(width: 5, action: "sb-hide", check: c.hidden),
                PageCell(text: label, color: c.hidden ? Theme.faint : Theme.link, action: "sb-show"),
                PageCell(text: top.isCourse ? (top.term ?? "course") : "project", color: Theme.dim, width: 12),
                PageCell(text: String(c.works), width: 7, align: .right),
                PageCell(text: day(c.createdAt), color: Theme.dim, width: 13),
                PageCell(text: day(c.usedAt), color: Theme.dim, width: 14),
            ], selectable: false))
        }
        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = nil
        pane.onOpen = nil
        pane.editorHeight = 0
        pane.set(bar: bar.out, rows: rows)
        showDetail()
    }

    /// The right pane: each section's options.
    private func showDetail() {
        guard let side else { return }
        let r = Rich()
        r.para(after: 4).add("Sidebar", font: Theme.title).nl().para()
        r.dim("Pins and hidden collections are saved with your collections, so they follow you to your other Macs. How each section looks is "
              + "kept on this Mac. A hidden collection keeps its papers and is still found by #name. Right-click a section's heading for the same options.").nl()
        r.label("Sections")
        for (key, title) in side.sections {
            r.para(before: 6).add(title, font: Theme.bold).nl().para()
            r.check("shown", "side-shown:\(key)", on: !side.prefs.hidden.contains(key), enabled: !SidebarView.keepSections.contains(key)).add("   ")
                .check("folded", "side-fold:\(key)", on: side.prefs.folded[key] ?? false)
            if key == "project" || key == "course" { r.add("   ").check("hide empty ones", "side-empty:\(key)", on: side.prefs.empty[key] ?? false) }
            if key == "review" { r.add("   ").check("only what needs a decision", "side-quiet", on: side.prefs.quiet) }
            r.nl()
            if let choices = SidebarView.sortChoices[key] {
                r.dim("sort ")
                for mode in choices { r.pill(SidebarView.sorts[mode] ?? mode, "side-sort:\(key)\(fieldSeparator)\(mode)", on: side.prefs.sort[key] == mode).add(" ") }
                r.nl()
            }
        }
        r.para(before: 10).act("reset sections to the defaults", "side-reset").nl()
        detail?.showPage(r.trimmed())
    }

    private func bulk(_ names: [String], hidden: Bool) {
        guard !names.isEmpty else { return }
        Task { @MainActor in
            let reply = await Engine.shared.post("api/collections/hide", ["names": names, "hidden": hidden])
            if let problem = reply.detail { self.lib.say(problem, 8); return }
            self.lib.say(hidden ? "hid \(names.count) from the sidebar (their papers stay)" : "\(names.count) back in the sidebar", 6)
            self.lib.dropCollectionCache()
            self.load()
        }
    }

    private func act(_ name: String, _ argument: String) {
        let list = lib.collections
        switch name {
        case "sb-filter":
            Palette.ask("filter the collections by name (empty for all)", initial: filter, allowEmpty: true) { [weak self] typed in
                self?.filter = typed
                self?.draw()
            }
        case "sb-bulk":
            let newest = list.filter { $0.isCourse && $0.term != nil }.compactMap(\.term).max { termRank($0) < termRank($1) }
            switch argument {
            case "show": bulk(list.filter(\.hidden).map(\.name), hidden: false)
            case "empty": bulk(list.filter { !$0.hidden && $0.works == 0 }.map(\.name), hidden: true)
            default: bulk(list.filter { !$0.name.contains("/") && $0.isCourse && !$0.hidden && $0.term != nil && $0.term != newest }.map(\.name), hidden: true)
            }
        case "sb-show": lib.go(collection: argument)
        case "sb-pin", "sb-hide":
            guard let c = lib.collectionInfo[argument] else { return }
            Task { @MainActor in
                let reply = name == "sb-pin"
                    ? await Engine.shared.post("api/collections/pin", ["names": [argument], "pinned": !c.pinned])
                    : await Engine.shared.post("api/collections/hide", ["names": [argument], "hidden": !c.hidden])
                if let problem = reply.detail { self.lib.say(problem, 8); return }
                self.lib.dropCollectionCache()
                self.load()
            }
        default: break
        }
    }

    func detailAction(_ name: String, _ argument: String) -> Bool {
        guard name.hasPrefix("side-"), let side else { return false }
        let parts = argument.components(separatedBy: fieldSeparator)
        let key = parts[0]
        switch name {
        case "side-shown":
            if side.prefs.hidden.contains(key) { side.prefs.hidden.removeAll { $0 == key } } else { side.prefs.hidden.append(key) }
        case "side-fold": side.prefs.folded[key] = !(side.prefs.folded[key] ?? false)
        case "side-empty": side.prefs.empty[key] = !(side.prefs.empty[key] ?? false)
        case "side-quiet": side.prefs.quiet.toggle()
        case "side-sort": if parts.count > 1 { side.prefs.sort[key] = parts[1] }
        case "side-reset":
            side.prefs = SidePrefs()
            lib.say("sidebar sections back to the defaults (pins and hidden collections stay)")
        default: return false
        }
        side.savePrefs()
        draw()
        return true
    }
}
