import AppKit
import UniformTypeIdentifiers

/// Batch import, in three stages: paste a .bib file, a list of DOIs, URLs,
/// arXiv or NBER ids, or a syllabus reading list; preview what the engine
/// makes of it (matched against the library and the registries first, so a
/// paper you have is only put in the collection); then import the ticked ones.
/// What you typed stays while you look elsewhere, so there is one of these.
final class ImportPage: TickPage, Page {
    static let shared = ImportPage()
    let view = "import"

    var collection = ""                     // the collection to put them in
    private var text = ""
    private var queue = false
    private var useLLM = false              // parse a plain-text syllabus with Claude
    private var downloadOA = true           // download open-access PDFs
    private var preview: JSONDict?
    private var busy = false

    private var found: [JSONDict] { preview?["items"] as? [JSONDict] ?? [] }
    private static let status: [String: (String, NSColor)] = [
        "existing": ("■ already in refs", Theme.ok), "new_oa": ("+ new (open PDF)", Theme.accent),
        "new_stub": ("□ new (stub, no OA PDF)", Theme.warn), "unresolved": ("! unresolved", Theme.bad),
    ]

    func load() {
        lib.window?.header.setCount("batch import")
        if let pane {
            pane.editor.string = text
            pane.editor.hint = "Paste a .bib file, one DOI/URL/arXiv/NBER id per line, or a syllabus reading list…"
            pane.editor.needsDisplay = true
        }
        redraw()
        let r = Rich()
        r.label("How resilient import works", first: true)
        r.add("1. Preview & match checks your library first so existing papers are simply tagged into your collection: zero duplicates.").nl()
        r.para(before: 8).add("2. New papers are added immediately with verified metadata. Only reliable open-access PDFs (arXiv, NBER, OpenAlex OA, "
                              + "direct PDF links) download in the background.", Theme.dim).nl()
        r.add("3. Paywalled papers become clean no pdf stubs in the collection: open that filter afterwards and use open next 5 via proxy "
              + "with your bookmarklet to grab them through your browser.", Theme.dim).nl()
        detail?.showPage(r.trimmed())
    }

    func leave() { keepText() }

    /// The text box's words, kept while the page is redrawn or left.
    private func keepText() {
        if let pane, lib.page === self { text = pane.editor.string }
    }

    override func redraw() {
        guard let pane else { return }
        let intro = Rich().label("Batch import (.bib · DOIs/URLs · syllabus)", first: true)
        let bar = Rich()
        bar.dim("into ").act(collection.isEmpty ? "#… (e.g. 220a or bets)" : "#\(collection)", "imp-coll", color: collection.isEmpty ? Theme.faint : Theme.link).add("   ")
            .check("add to queue", "imp-queue", on: queue).add("   ")
            .check("parse plain-text syllabus with Claude", "imp-llm", on: useLLM).add("   ")
            .check("download open-access PDFs", "imp-oa", on: downloadOA).nl()
        bar.para(before: 6)
        if busy { bar.dim("resolving …") } else { bar.act("preview & match", "imp-preview") }
        bar.add("   ").act("load .bib file…", "imp-file")
        if preview != nil { bar.add("   ").act("clear preview", "imp-clear") }
        var rows: [PageRow] = []
        takeable = Set(found.filter { $0["status"] as? String != "unresolved" }.compactMap { ($0["idx"] as? Int).map(String.init) })
        picked = picked.intersection(takeable)
        if let preview {
            let counts = preview["counts"] as? JSONDict ?? [:]
            func n(_ key: String) -> Int { counts[key] as? Int ?? 0 }
            bar.nl().para(before: 8)
            if !picked.isEmpty && !busy { bar.act("import \(picked.count) selected", "imp-commit") } else { bar.add("import \(picked.count) selected", Theme.faint) }
            bar.add("   ").act("select valid", "pick-all").add("   ").act("none", "pick-none").add("   ")
                .dim("\(n("existing")) in refs · \(n("new_oa")) open PDF · \(n("new_stub")) stubs · \(n("unresolved")) unresolved")
            if found.isEmpty {
                rows.append(.rich(Rich().para(before: 20).dim("Nothing parseable found in that text. Try ticking \"parse plain-text syllabus with Claude\" for free-form syllabi.").out))
            }
            for item in found {
                let id = (item["idx"] as? Int).map(String.init) ?? ""
                let state = item["status"] as? String ?? ""
                let (badge, color) = ImportPage.status[state] ?? (state, Theme.dim)
                let can = takeable.contains(id)
                let authors = item["authors"] as? [String] ?? []
                let who = authors.isEmpty ? nil : authors.prefix(3).joined(separator: ", ") + (authors.count > 3 ? " et al." : "")
                let sub = [who, (item["year"] as? Int).map(String.init), item["venue"] as? String, (item["topic"] as? String).flatMap { $0.isEmpty ? nil : "→ /\($0)" }]
                    .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
                rows.append(PageRow(kind: .item, id: id, cells: [
                    PageCell(width: 2, check: picked.contains(id), enabled: can),
                    PageCell(text: (item["title"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "(untitled)", color: can ? Theme.fg : Theme.faint),
                    PageCell(text: badge, color: color, width: 25, align: .right),
                ], sub: sub.isEmpty ? item["source_url"] as? String ?? "" : sub))
            }
        }
        pane.onAction = { [weak self] name, argument in self?.act(name, argument) }
        pane.onSelect = { [weak self] row in
            guard let self, let pane = self.pane else { return }
            self.at = row
            self.toggle(pane.rows[row].id)
            self.redraw()
        }
        pane.onOpen = nil
        pane.editorHeight = preview == nil ? 220 : 130
        pane.set(intro: intro.trimmed(), bar: bar.out, rows: rows, selected: at)
    }

    func key(_ key: String) -> Bool { tickKey(key) }

    private func act(_ name: String, _ argument: String) {
        keepText()
        switch name {
        case "imp-coll":
            Palette.ask("put them in: a course or project (empty for none)", initial: collection, allowEmpty: true) { [weak self] typed in
                var name = typed.trimmingCharacters(in: .whitespaces)
                if name.hasPrefix("#") { name.removeFirst() }
                self?.collection = name
                self?.redraw()
            }
        case "imp-queue": queue.toggle(); redraw()
        case "imp-llm": useLLM.toggle(); redraw()
        case "imp-oa": downloadOA.toggle(); redraw()
        case "pick-all": picked = takeable; redraw()
        case "pick-none": picked.removeAll(); redraw()
        case "imp-clear": preview = nil; picked.removeAll(); at = nil; redraw()
        case "imp-file":
            let panel = NSOpenPanel()
            panel.allowedContentTypes = ["bib", "txt", "md"].compactMap { UTType(filenameExtension: $0) }
            panel.allowsOtherFileTypes = true
            guard panel.runModal() == .OK, let url = panel.url, let loaded = try? String(contentsOf: url, encoding: .utf8) else { return }
            text = loaded
            pane?.editor.string = loaded
        case "imp-preview": runPreview()
        case "imp-commit": commit()
        default: break
        }
    }

    private func runPreview() {
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { lib.say("paste a .bib, DOIs/URLs, or a reading list first"); return }
        busy = true
        redraw()
        lib.say("reconciling against your library and registries …", 0)
        let body: JSONDict = ["text": text, "use_llm": useLLM, "resolve_online": true]
        Task { @MainActor in
            let res = await Engine.shared.post("api/import/preview", body)
            self.busy = false
            if let problem = res.detail { self.lib.say("preview failed: \(problem)", 8) } else {
                self.preview = res.json
                self.picked = Set(self.found.filter { $0["status"] as? String != "unresolved" }.compactMap { ($0["idx"] as? Int).map(String.init) })
                self.lib.say("found \(self.found.count) entries")
            }
            if self.lib.page === self { self.redraw() }
        }
    }

    private func commit() {
        let chosen = found.filter { item in (item["idx"] as? Int).map { picked.contains(String($0)) } ?? false }
        guard !chosen.isEmpty else { return }
        busy = true
        redraw()
        let target = collection
        Task { @MainActor in
            let res = await Engine.shared.post("api/import/commit", [
                "items": chosen, "collection_name": target.isEmpty ? NSNull() : target as Any, "queue": self.queue, "download_oa": self.downloadOA])
            self.busy = false
            if let problem = res.detail { self.lib.say(problem, 9); self.redraw(); return }
            self.preview = nil
            self.picked.removeAll()
            self.text = ""
            self.at = nil
            let queued = res["oa_queued"] as? Int ?? 0
            self.lib.say("imported: \(res["tagged"] as? Int ?? 0) existing tagged, \(res["created"] as? Int ?? 0) new works added"
                         + (queued > 0 ? " (downloading \(queued) open PDFs …)" : ""), 10)
            self.lib.dropCollectionCache()
            self.lib.loadSidebar()
            if target.isEmpty { if self.lib.page === self { self.load() } } else { self.lib.go(collection: target) }
            if let job = res["job"] as? String { self.lib.follow(label: "open-access PDFs") { Reply(json: ["job": job], status: 200) } }
        }
    }
}
