import AppKit

/// The reading note's editor: plain Markdown, with a hint while it is empty.
final class NoteEditor: NSTextView {
    var hint = ""
    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard string.isEmpty, !hint.isEmpty else { return }
        let inset = textContainerInset
        (hint as NSString).draw(in: bounds.insetBy(dx: inset.width, dy: inset.height),
                                withAttributes: [.font: Theme.font, .foregroundColor: Theme.faint])
    }
    override func becomeFirstResponder() -> Bool {
        let ok = super.becomeFirstResponder()
        Library.shared.window?.footer.drawKeys()
        return ok
    }
}

/// The right pane: what the highlighted paper is, your reading of it, and four
/// tabs (1 overview, 2 note, 3 highlights, 4 record). With rows ticked, the
/// selection and what can be done with all of it.
final class DetailView: NSView, NSTextViewDelegate {
    private let head = RichView(inset: NSSize(width: 14, height: 8))
    private let body = RichView(inset: NSSize(width: 14, height: 4))
    private let bodyScroll = NSScrollView()
    private let editor = NoteEditor()
    private let editorScroll = NSScrollView()
    private let noteBar = RichView(inset: NSSize(width: 14, height: 4))
    private let editorFrame = Fill(Theme.line)
    private let tabs = TabStrip()
    /// A page's own text is shown (not a paper): no header, no tabs.
    private var pageMode = false

    private(set) var shownId: String?            // the list item shown
    private(set) var work: JSONDict?
    private(set) var bibtex = ""
    private var noteData: JSONDict?
    private var copies: [JSONDict] = []
    private var highlights: [JSONDict] = []
    private var backlinks: [JSONDict] = []
    private var token = 0
    private var usable: [Int] = [1]
    /// The open tab, kept from paper to paper and across launches.
    private var tab = max(1, UserDefaults.standard.integer(forKey: "detailTab"))
    var currentTab: Int { tab }

    // Notes: every save names the version of the file it started from; if the
    // file changed in Obsidian meanwhile, the engine refuses and the box keeps
    // your text until you choose what to do.
    private var noteSaved: [String: (version: String, body: String)] = [:]
    private var noteConflict: Set<String> = []
    private var editorWork: String?              // whose note the editor holds
    private var noteTimer: DispatchWorkItem?
    private var noteState = ""
    private var saving: Task<Void, Never>?

    init() {
        super.init(frame: .zero)
        for scroll in [bodyScroll, editorScroll] {
            scroll.hasVerticalScroller = true
            scroll.drawsBackground = false
            scroll.scrollerStyle = .overlay
        }
        bodyScroll.documentView = body
        editor.isRichText = false
        editor.font = Theme.font
        editor.textColor = Theme.fg
        editor.insertionPointColor = Theme.accent
        editor.drawsBackground = true
        editor.backgroundColor = Theme.bg
        editor.textContainerInset = NSSize(width: 8, height: 8)
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
        editor.isAutomaticTextReplacementEnabled = false
        editor.isContinuousSpellCheckingEnabled = true
        editor.allowsUndo = true
        editor.isVerticallyResizable = true
        editor.autoresizingMask = [.width]
        editor.textContainer?.widthTracksTextView = true
        editor.delegate = self
        editor.selectedTextAttributes = [.backgroundColor: Theme.sel]
        editorScroll.documentView = editor
        head.onAction = { [weak self] name, argument in self?.handle(name, argument) }
        body.onAction = { [weak self] name, argument in self?.handle(name, argument) }
        noteBar.onAction = { [weak self] name, argument in self?.handle(name, argument) }
        body.menuFor = { name, argument in Menus.detail(name, argument) }
        head.menuFor = { name, argument in Menus.detail(name, argument) }
        tabs.onPick = { [weak self] n in self?.showTab(n) }
        for view in [head, tabs, bodyScroll, editorFrame, editorScroll, noteBar] as [NSView] { addSubview(view) }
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
        let headHeight = pageMode ? 0 : min(head.height(forWidth: width), bounds.height * 0.7)
        head.frame = NSRect(x: 0, y: 0, width: width, height: headHeight)
        head.isHidden = pageMode
        let showTabs = !pageMode && usable.count > 1 && Library.shared.marked.isEmpty
        tabs.isHidden = !showTabs
        tabs.frame = NSRect(x: 0, y: headHeight, width: width, height: showTabs ? TabStrip.height : 0)
        let top = headHeight + (showTabs ? TabStrip.height : 0)
        let rest = NSRect(x: 0, y: top, width: width, height: max(0, bounds.height - top))
        let onNote = showTabs && tab == 2 && usable.contains(2) && noteAvailable
        bodyScroll.isHidden = onNote
        for view in [editorScroll, editorFrame, noteBar] as [NSView] { view.isHidden = !onNote }
        if onNote {
            let barHeight = min(noteBar.height(forWidth: width), rest.height * 0.4)
            let box = NSRect(x: 14, y: rest.minY + 6, width: max(0, width - 28), height: max(40, rest.height - barHeight - 12))
            editorFrame.frame = box
            editorScroll.frame = box.insetBy(dx: 1, dy: 1)
            noteBar.frame = NSRect(x: 0, y: box.maxY + 2, width: width, height: barHeight)
        } else {
            bodyScroll.frame = rest
            body.frame.size.width = bodyScroll.contentSize.width
            // The text starts at the top of its pane (AppKit can leave it lower after the pane above changes height).
            if body.frame.origin != .zero { body.setFrameOrigin(.zero) }
        }
    }

    /// Where the pane's parts sit, for the script runner.
    var frames: String {
        "head \(head.frame) tabs \(tabs.frame) scroll \(bodyScroll.frame) clip \(bodyScroll.contentView.bounds) body \(body.frame) origin \(body.textContainerOrigin)"
    }

    private var noteAvailable: Bool { noteData?["available"] as? Bool ?? false }
    var isEditingNote: Bool { window?.firstResponder === editor }

    // --- loading ------------------------------------------------------------------------

    /// Show the highlighted paper (or the selection). Full metadata, the note,
    /// highlights and backlinks exist only for works, and are fetched here.
    func show() {
        let lib = Library.shared
        // A page draws the pane itself (showPage), except for a row that is a paper.
        if lib.page != nil, lib.current == nil { return }
        if !lib.marked.isEmpty, lib.page == nil { token += 1; flushNote(); pageMode = false; renderBatch(); return }
        guard let item = lib.current else { token += 1; flushNote(); clear(); return }
        pageMode = false
        body.textContainerInset = NSSize(width: 14, height: 4)
        if item.id != shownId { flushNote() }
        token += 1
        let mine = token
        guard let id = item.workId else {
            work = nil; bibtex = ""; noteData = nil; copies = []; highlights = []; backlinks = []
            render(item)
            return
        }
        Task { @MainActor in
            guard let data = try? await Engine.shared.get("api/work/\(id)"), mine == self.token else { return }
            self.work = data["work"] as? JSONDict
            self.bibtex = data["bibtex"] as? String ?? ""
            self.noteData = data["note"] as? JSONDict
            self.copies = data["copies"] as? [JSONDict] ?? []
            self.highlights = data["highlights"] as? [JSONDict] ?? []
            self.backlinks = data["backlinks"] as? [JSONDict] ?? []
            self.render(item)
        }
    }

    /// A page's own text in the pane (what a queue is, its choices, its options).
    func showPage(_ text: NSAttributedString) {
        token += 1
        flushNote()
        shownId = nil; work = nil; bibtex = ""
        usable = [1]
        pageMode = true
        body.textContainerInset = NSSize(width: 14, height: 10)
        let at = bodyScroll.contentView.bounds.origin
        body.set(text)
        needsLayout = true
        layoutSubtreeIfNeeded()
        bodyScroll.contentView.scroll(to: at)
    }

    private func clear() {
        shownId = nil; work = nil; bibtex = ""
        pageMode = false
        usable = [1]
        head.set(NSAttributedString())
        body.set(NSAttributedString())
        needsLayout = true
    }

    // --- drawing -----------------------------------------------------------------------------

    private func render(_ item: Item) {
        let lib = Library.shared
        let fresh = shownId != item.id
        shownId = item.id
        let meta = work?["meta"] as? JSONDict ?? [:]
        let user = work?["user"] as? JSONDict ?? [:]
        let status = item.status ?? "classified"

        // The header: what the paper is, its keys, your reading.
        let h = Rich()
        lib.page?.prefix(for: item, into: h)
        if let why = item.why { h.add("✦ \(why)", Theme.accent, font: Theme.foot).nl() }
        h.para(after: 4).add(item.title ?? "untitled", font: Theme.title).nl().para()
        let people = meta["authors"] as? [JSONDict] ?? []
        let authors = people.isEmpty ? item.authors.joined(separator: ", ")
            : people.map { [$0["given"] as? String, $0["family"] as? String].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ") }
                .joined(separator: ", ")
        if !authors.isEmpty { h.add(authors).nl() }
        let issue = [meta["volume"] as? String, (meta["issue"] as? String).map { "(\($0))" }].compactMap { $0 }.joined()
        let place = [item.venue, item.year.map(String.init), issue.isEmpty ? nil : issue, meta["pages"] as? String]
            .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        if !place.isEmpty { h.dim(place).nl() }
        h.para(before: 4)
        if item.citekey != nil {
            h.act(lib.preferredCitekey(item, work: work).key, "citekey", color: Theme.fg, tip: "copy the citekey").kbd("y").add("   ")
        }
        if !bibtex.isEmpty { h.act("bibtex", "bibtex").kbd("b").add("   ") }
        if item.hasPDF { h.act("pdf", "open").kbd("⏎") } else { h.add("no pdf", Theme.faint) }
        h.nl().para()
        if work != nil { readingStrip(h, item, user) }
        // A record that wants a decision says so above the tabs, whichever is open.
        if status == "needs-review" {
            h.box(border: Theme.bad, fill: Theme.bad.withAlphaComponent(0.07), before: 8) { b in
                b.add("! needs review · the PDF's metadata and the best registry match disagree  ", Theme.bad, font: Theme.foot)
                    .act("see the record", "tab:4", font: Theme.foot).kbd("4")
            }
        }
        head.set(h.trimmed())

        let hasNote = !((noteData?["body"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        usable = [1] + (work != nil && noteData != nil ? [2] : []) + (work != nil ? [3] : []) + [4]
        if !usable.contains(tab) { tab = 1 }
        tabs.tabs = usable.map { n in
            switch n {
            case 2: return TabStrip.Tab(n: 2, label: "note", mark: hasNote ? "✎" : "")
            case 3: return TabStrip.Tab(n: 3, label: "highlights", mark: highlights.isEmpty ? "" : String(highlights.count))
            case 4: return TabStrip.Tab(n: 4, label: "record", mark: status == "needs-review" ? "!" : "", markColor: Theme.bad)
            default: return TabStrip.Tab(n: 1, label: "overview")
            }
        }
        tabs.on = tab

        let at = bodyScroll.contentView.bounds.origin
        switch tab {
        case 3: body.set(highlightsTab(item).trimmed())
        case 4: body.set(recordTab(item, meta, user, status).trimmed())
        default: body.set(overviewTab(item, meta, user, status).trimmed())
        }
        loadNote()
        needsLayout = true
        layoutSubtreeIfNeeded()
        // The same paper redrawn (a tag added, a status changed) stays where it was scrolled to.
        bodyScroll.contentView.scroll(to: fresh ? .zero : at)
    }

    /// Your reading: the four states, the queue, the log, between two rules.
    private func readingStrip(_ h: Rich, _ item: Item, _ user: JSONDict) {
        let current = item.readStatus ?? "unread"
        let glyphs = ["unread": "○", "reading": "◐", "skimmed": "◔", "read": "●"]
        h.rule(before: 8, after: 5)
        for state in Library.readOrder {
            h.pill("\(glyphs[state]!) \(state)", "setread:\(state)", on: current == state, tip: "set status: \(state)").add(" ")
        }
        if item.readSource == "detected", let auto = work?["read_auto"] as? JSONDict {
            h.add(" · markup on \(auto["pages"] as? Int ?? 0)/\(auto["of"] as? Int ?? 0)p", Theme.dim, font: Theme.foot)
        }
        h.nl().para(before: 4)
        let small = Theme.foot
        if item.isQueued {
            let next = item.queuePriority == "next"
            h.act("▸ queued", "queue", color: Theme.accent, font: small, tip: "take off the queue (q)").add("  ")
                .act(next ? "★ up next" : "☆ up next", "qpin", color: next ? Theme.accent : Theme.link, font: next ? Theme.bold : small,
                     tip: "pin to 'up next' at the top of the queue").add("  ")
            if let forName = item.queueFor { h.add("#\(forName)  ", Theme.dim, font: small) }
            if let note = item.queueNote { h.act("— \(note)", "qnote", color: Theme.dim, font: small, tip: "edit the reason (Q)", wraps: true) }
            else { h.act("why did I queue this?", "qnote", color: Theme.faint, font: small, tip: "a 1-line reason (Q)") }
            h.add("  ").act("+ log read", "logread", font: small).nl()
        } else {
            h.act("+ queue", "queue", font: small, tip: "put on the reading queue (q; Q to add a reason)").add("  ")
                .act("+ log read", "logread", font: small).nl()
        }
        h.para()
        for read in (user["reads"] as? [JSONDict] ?? []).reversed().prefix(6) {
            h.add(read["at"] as? String ?? "", Theme.dim, font: small).add(" \(read["status"] as? String ?? "")", Theme.dim, font: small)
            if let context = read["context"] as? String, !context.isEmpty { h.add(" ", font: small).act("#\(context)", "coll-show:\(context)", font: small) }
            if let note = read["note"] as? String, !note.isEmpty { h.add(" — \(note)", Theme.dim, font: small) }
            h.nl()
        }
    }

    /// 1 overview: where it belongs, what it is about, its files, and one line of record.
    private func overviewTab(_ item: Item, _ meta: JSONDict, _ user: JSONDict, _ status: String) -> Rich {
        let lib = Library.shared
        let r = Rich()
        if item.workId != nil {
            r.label("Collections", first: true)
            let own = Set(item.ownCollections)
            for name in item.collections {
                if own.contains(name) {
                    r.chip("#\(name)", "coll-show:\(name)").chip(" ×", "coll-out:\(name)", color: Theme.dim, tip: "take it out of \(name)")
                } else {
                    r.chip("#\(name)", "coll-show:\(name)", color: Theme.dim, dotted: true,
                           tip: "its PDF is in \(name)'s folder: moving the file changes this")
                }
                r.add("  ")
            }
            r.act("add to…", "coll-add", tip: "key: #").nl()
        }
        r.label("Tags", first: item.workId == nil)
        let userTags = user["tags"] as? [String] ?? item.userTags
        let autoTags = work != nil ? (work?["tags"] as? [String] ?? []) : item.tags
        for tag in userTags {
            r.chip(tag, "tag:\(tag)", line: Theme.accent).chip(" ×", "utag-del:\(tag)", color: Theme.dim, line: Theme.accent, tip: "remove personal tag").add("  ")
        }
        for tag in autoTags {
            r.chip(tag, "tag:\(tag)")
            if work != nil { r.chip(" ×", "atag-hide:\(tag)", color: Theme.line, tip: "hide auto tag") }
            r.add("  ")
        }
        if userTags.isEmpty && autoTags.isEmpty { r.dim("none") }
        r.nl()
        if work != nil {
            r.act("+ personal tag", "utag-add", color: Theme.faint)
            let hidden = (user["hidden_tags"] as? [Any])?.count ?? 0
            if hidden > 0 { r.add("  ").act("restore \(hidden) hidden", "atag-restore") }
            r.nl()
        }
        if let about = (work?["description"] as? String) ?? item.about, !about.isEmpty { r.label("About").add(about).nl() }
        if let zotero = user["notes"] as? String, !zotero.isEmpty { r.label("From Zotero").dim(zotero).nl() }

        // Files: one compact line for a single library copy; each copy with its
        // marks when the paper is in several places.
        let locations = item.locations
        if item.status == nil, let first = locations.first {
            r.para(before: 8).dim("This PDF is on disk but has not been read yet.  ").act("identify it now", "identify:\(first.path)").nl().para()
        }
        r.label("Files")
        let copyAt = Dictionary(copies.compactMap { c in (c["path"] as? String).map { ($0, c) } }, uniquingKeysWith: { a, _ in a })
        if locations.isEmpty {
            r.dim("no pdf yet. Save it into \(lib.dump) and it attaches itself.").nl()
            let page = (user["source_url"] as? String) ?? (meta["doi"] as? String).map { "https://doi.org/\($0)" } ?? ""
            if !lib.proxy.isEmpty, !page.isEmpty { r.act("through the library", "url:\(proxyURL(lib.proxy, page))").nl() }
        } else if locations.count == 1, copyAt[locations[0].path]?["where"] as? String == "library" {
            let path = locations[0].path
            r.act("open", "file-open:\(path)").add("  ").act("preview.app", "file-preview:\(path)").add("  ")
                .act("finder", "file-reveal:\(path)").add("  ").act(locations[0].fileName, "file:\(path)", color: Theme.dim, font: Theme.foot, tip: path).nl()
        } else {
            for loc in locations {
                let copy = copyAt[loc.path]
                let where_ = copy?["where"] as? String == "library" ? "library copy"
                    : (copy?["shared"] as? String).map { "#\($0) copy · shared with coauthors" }
                    ?? [loc.context, loc.topic ?? loc.section].compactMap { $0 }.joined(separator: " · ")
                r.para(before: 4).add(where_).nl().para()
                r.act(loc.fileName, "file:\(loc.path)", color: Theme.dim, tip: loc.path).nl()
                if let copy, locations.count > 1 { marksLine(r, copy) }
                r.act("open", "file-open:\(loc.path)").add("  ").act("preview.app", "file-preview:\(loc.path)").add("  ")
                    .act("finder", "file-reveal:\(loc.path)").nl()
            }
        }
        // The overview ends with the record in one line, under a rule.
        let source = (meta["source"] as? String).map { $0 == "pdf" ? "read from the pdf" : "via \($0)" }
        let quiet = status == "verified" || status == "confirmed"
        r.rule(before: 12, after: 4)
        if !quiet { r.add("\(statusGlyph[status] ?? "·") ", statusColor(status)) }
        r.dim([status, source, item.added.map { "added \($0)" }].compactMap { $0 }.joined(separator: " · ") + " · ")
            .act("full record", "tab:4").kbd("4")
        return r
    }

    /// One copy's marks: yours, then others' by name, and the newest mark's date.
    private func marksLine(_ r: Rich, _ copy: JSONDict) {
        var parts: [String] = []
        if let pages = copy["your_pages"] as? Int, pages > 0 { parts.append("your marks on \(pages) page\(pages == 1 ? "" : "s")") }
        for (name, n) in (copy["others"] as? [String: Any] ?? [:]).sorted(by: { $0.key < $1.key }) {
            parts.append("\(n) by \(name.isEmpty ? "no name" : name)")
        }
        if parts.isEmpty { parts.append("no marks") }
        if let latest = copy["latest"] as? String, !latest.isEmpty { parts.append("last \(String(latest.prefix(10)))") }
        let flag = copy["flag"] as? String
        r.add(parts.joined(separator: " · "), flag != nil ? Theme.warn : Theme.dim, font: Theme.foot)
        if let flag, let path = copy["path"] as? String {
            r.add("  ⚑ \(flag)  ", Theme.warn, font: Theme.foot).act("bring them into the library copy", "pull:\(path)", font: Theme.foot)
        }
        r.nl()
    }

    /// 3 highlights: what you marked in the PDF, with page numbers.
    private func highlightsTab(_ item: Item) -> Rich {
        let r = Rich()
        guard !highlights.isEmpty else {
            return r.dim("No highlights or comments in \(item.hasPDF ? "the PDF" : "a PDF") yet.")
        }
        r.label("Highlights (\(highlights.count))", first: true)
        if noteAvailable { r.act("pull into note", "hl-pull", font: Theme.foot).nl() }
        let small = Theme.foot
        let indent = 8 * ("0" as NSString).size(withAttributes: [.font: small]).width
        for h in highlights {
            r.para(indent: indent, before: 5)
            r.add("p.\(h["page"] as? Int ?? 0)".padding(toLength: 6, withPad: " ", startingAt: 0), Theme.dim, font: small)
            let color = (h["color"] as? String).flatMap { NSColor(css: $0) }
            r.add("■ ", color ?? Theme.faint, font: small)
            if let quote = h["quote"] as? String, !quote.isEmpty { r.add("“\(quote)”", font: small) }
            r.nl()
            if let comment = h["comment"] as? String, !comment.isEmpty {
                r.para(indent: indent).add("        ", font: small).add(comment, Theme.accent, font: small).nl()
            }
        }
        return r.para()
    }

    /// 4 record: metadata and lifecycle actions, then BibTeX.
    private func recordTab(_ item: Item, _ meta: JSONDict, _ user: JSONDict, _ status: String) -> Rich {
        let lib = Library.shared
        let r = Rich()
        r.label("Record", first: true)
        r.field("status").add("\(statusGlyph[status] ?? "·") ", statusColor(status)).add(status)
        if let source = meta["source"] as? String { r.dim(" · \(source == "pdf" ? "read from the pdf" : "from \(source)")") }
        r.nl()
        if let citekey = item.citekey { r.field("citekey").add(citekey).nl() }
        for (key, file) in (work?["bib_keys"] as? [String: String] ?? [:]).sorted(by: { $0.key < $1.key }) {
            r.field("also").add(key).dim(" · " + file.replacingOccurrences(of: "^(~|Dropbox)/", with: "", options: .regularExpression)).nl()
        }
        if let doi = meta["doi"] as? String, !doi.isEmpty { r.field("doi").act(doi, "url:https://doi.org/\(doi)").nl() }
        r.field("kind").add(item.kind ?? "").nl()
        func when(_ name: String, _ day: String?, _ at: Double?) {
            guard let day else { return }
            r.field(name).add(day)
            if let at {
                let clock = DateFormatter()
                clock.dateFormat = "HH:mm"
                r.dim(" " + clock.string(from: Date(timeIntervalSince1970: at)))
            }
            r.nl()
        }
        when("added", item.added, item.addedAt)
        when("in refs", item.inRefs, item.inRefsAt)
        when("modified", item.modified, item.modifiedAt)
        r.para(before: 6)
        if work != nil {
            r.act("edit", "edit").add("  ")
            if item.hasPDF { r.act("re-read pdf", "reread", tip: "Re-scan the PDF with Claude and refresh registry metadata").add("  ") }
            if ["needs-review", "extracted", "imported"].contains(status) { r.act("accept as is", "confirm").add("  ") }
            if let overrides = user["overrides"] as? JSONDict, !overrides.isEmpty { r.act("undo my edits", "revert").add("  ") }
            r.act("copy link", "copy-link").add("  ").act("merge into…", "merge").add("  ").act("remove…", "remove", color: Theme.bad).nl()
        } else if item.status != nil, item.hasPDF {
            r.act("re-read pdf", "reread").nl()
        }
        r.para()
        if let former = user["former_names"] as? [String], !former.isEmpty {
            r.label("Former file names")
            for name in former { r.dim(name).nl() }
        }
        if !bibtex.isEmpty {
            r.label("BibTeX")
            r.box(before: 2) { b in b.add(self.bibtex.trimmingCharacters(in: .newlines), Theme.dim, font: Theme.foot) }
            r.para(before: 6).act("copy \(lib.preferredCitekey(item, work: work).key)", "citekey").add("  ").act("copy bibtex", "bibtex")
            if let target = appendBibTarget(item) { r.add("  ").act("append to #\(target) .bib", "append-bib:\(target)") }
        }
        return r
    }

    /// The collection whose .bib "append" writes to: the one shown, else one of the paper's.
    private func appendBibTarget(_ item: Item) -> String? {
        let lib = Library.shared
        for name in [lib.collection].compactMap({ $0 }) + item.collections {
            if lib.collectionInfo[name]?.bibFile != nil { return name }
            let top = name.split(separator: "/").first.map(String.init) ?? name
            if top != name, lib.collectionInfo[top]?.bibFile != nil { return top }
        }
        return nil
    }

    /// The selection: what can be done with all of it, and what is in it.
    private func renderBatch() {
        let lib = Library.shared
        let items = lib.markedItems
        shownId = nil; work = nil; bibtex = ""
        usable = [1]
        let h = Rich()
        h.para(after: 4).add("\(items.count) selected", font: Theme.title).nl().para()
        h.add("⌘-click or ", Theme.dim).kbd("x").add(" adds or removes a row, ⇧-click a range, ", Theme.dim).kbd("esc")
            .add(" clears. The selection stays while you search, so you can gather papers from several searches.", Theme.dim).nl()
        h.para(before: 6).act("add to collection…", "batch:collect").add("  ")
        if let collection = lib.collection {
            h.act("take out of #\(collection)", "batch:uncollect").add("  ")
            if lib.collectionInfo[collection]?.bibFile != nil { h.act("append to #\(collection) .bib", "batch:append-bib").add("  ") }
        }
        let withPDF = items.filter { lib.primaryPath($0) != nil }.count
        h.act("queue all", "batch:queue").add("  ").act("mark read", "batch:read").add("  ")
        if withPDF > 0 { h.act("re-read pdfs\(withPDF < items.count ? " (\(withPDF))" : "")", "batch:reread").add("  ") }
        h.act("file to…", "batch:move").add("  ").act("copy to…", "batch:copy").add("  ").act("clear", "batch:clear")
        head.set(h.trimmed())
        let r = Rich()
        r.label("Selected", first: true)
        for item in items {
            r.para(before: 4).add(item.shortTitle).nl().para()
            let path = lib.primaryPath(item)
            r.dim(item.collections.isEmpty ? (path != nil ? "in library" : "no pdf") : item.collections.map { "#" + $0 }.joined(separator: " ")).nl()
        }
        body.set(r.trimmed())
        needsLayout = true
    }

    // --- tabs --------------------------------------------------------------------------------

    @discardableResult
    func showTab(_ n: Int) -> Bool {
        guard !pageMode, usable.contains(n), Library.shared.marked.isEmpty || Library.shared.page != nil else { return false }
        if tab == 2, n != 2 { flushNote() }
        tab = n
        UserDefaults.standard.set(n, forKey: "detailTab")
        if let item = Library.shared.current, item.id == shownId { render(item) }
        return true
    }

    /// n: the note tab, with the cursor in the note.
    func focusNote() {
        guard showTab(2), noteAvailable else { return }
        window?.makeFirstResponder(editor)
    }

    // --- the reading note ------------------------------------------------------------------------

    private func loadNote() {
        guard let work, let id = work["id"] as? String, let data = noteData else { editorWork = nil; return }
        let bodyText = data["body"] as? String ?? ""
        let version = data["version"] as? String ?? ""
        let dirty = editorWork == id && editor.string != noteSaved[id]?.body
        // Typing in this paper's note: keep the text as it is.
        if !(dirty && isEditingNote) {
            if editorWork != id || editor.string != bodyText {
                editor.string = bodyText
                editor.undoManager?.removeAllActions()
            }
            editorWork = id
            noteSaved[id] = (version, bodyText)
            noteConflict.remove(id)           // freshly read: saves can go ahead again
            noteState = (data["exists"] as? Bool ?? false) ? (data["file"] as? String ?? "") : ""
        }
        editor.hint = "Notes on this paper (Markdown). Saved to Obsidian as \(data["file"] as? String ?? "")"
        editor.needsDisplay = true
        drawNoteBar()
    }

    private func drawNoteBar() {
        let r = Rich()
        let small = Theme.foot
        if noteAvailable {
            if let uri = noteData?["uri"] as? String { r.act("open in obsidian", "url:\(uri)").add("  ") }
            r.act("sync properties", "note-sync", tip: "refresh refs-managed YAML properties without touching your own").add("  ")
            if let id = editorWork, noteConflict.contains(id) {
                r.add("changed in Obsidian, not saved.  ", Theme.bad).act("discard mine, load Obsidian's", "note-reload")
            } else { r.dim(noteState) }
            if !backlinks.isEmpty {
                r.nl().add("referenced in: ", Theme.dim, font: small)
                for (n, link) in backlinks.enumerated() {
                    if n > 0 { r.add(" · ", Theme.dim, font: small) }
                    r.act("[[\(link["title"] as? String ?? "")]]", "url:\(link["uri"] as? String ?? "")", font: small, tip: link["file"] as? String)
                }
            }
        } else {
            r.dim("Notes are off: no Obsidian vault is set (or it was not found). Set one under settings (Notes → Obsidian vault).")
        }
        noteBar.set(r.trimmed())
        needsLayout = true
    }

    private func setNoteState(_ text: String) { noteState = text; drawNoteBar() }

    func textDidChange(_ notification: Notification) {
        guard let id = editorWork, !noteConflict.contains(id) else { return }
        if noteState != "editing" { setNoteState("editing") }
        noteTimer?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.saveNote() }      // save after a pause in typing
        noteTimer = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2, execute: work)
    }

    func textDidEndEditing(_ notification: Notification) {
        saveNote()
        // The editor is still giving up the keyboard at this point: redraw the keys once it has.
        DispatchQueue.main.async { Library.shared.window?.footer.drawKeys() }
    }

    /// Esc leaves the note (which saves it).
    func textView(_ textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        guard textView === editor, selector == #selector(NSResponder.cancelOperation(_:)) else { return false }
        window?.makeFirstResponder(Library.shared.window?.list.table)
        return true
    }

    /// Save now if the editor holds text the engine has not got.
    func flushNote() { if editorWork != nil { saveNote() } }

    @discardableResult
    func saveNote() -> Task<Void, Never>? {
        noteTimer?.cancel()
        // Read the text now: by the time the save runs, the box may show another paper.
        guard let id = editorWork, let saved = noteSaved[id] else { return saving }
        let text = editor.string
        guard saved.body != text, !noteConflict.contains(id) else { return saving }
        let before = saving
        saving = Task { @MainActor in
            await before?.value                      // one save at a time, so versions follow in order
            guard let latest = self.noteSaved[id], latest.body != text else { return }
            if self.editorWork == id { self.setNoteState("saving …") }
            let reply = await Engine.shared.post("api/work/\(id)/note", ["body": text, "version": latest.version])
            if !reply.ok {
                if reply.status == 409 {
                    self.noteConflict.insert(id)
                    if self.editorWork == id { self.drawNoteBar() }
                } else { Library.shared.say(reply.detail ?? "the note was not saved", 8) }
                return
            }
            let note = reply["note"] as? JSONDict ?? [:]
            self.noteSaved[id] = (note["version"] as? String ?? latest.version, text)
            if self.editorWork == id { self.setNoteState("saved · \(note["file"] as? String ?? "")") }
            if let item = Library.shared.items.first(where: { $0.workId == id }), !item.hasNote, !text.isEmpty {
                item.apply(["has_note": true])
                Library.shared.window?.list.repaintRows()
            }
        }
        return saving
    }

    /// Coming back from Obsidian: show what was written there, unless the box
    /// has unsaved text of its own.
    func refreshNoteIfClean() {
        guard let id = editorWork, !isEditingNote, editor.string == noteSaved[id]?.body, Library.shared.current?.workId == id else { return }
        Task { @MainActor in
            guard let data = try? await Engine.shared.get("api/work/\(id)"), let note = data["note"] as? JSONDict,
                  self.editorWork == id, self.editor.string == self.noteSaved[id]?.body,
                  let version = note["version"] as? String, version != self.noteSaved[id]?.version else { return }
            let text = note["body"] as? String ?? ""
            self.editor.string = text
            self.noteSaved[id] = (version, text)
            self.noteData = note
            self.setNoteState("updated from Obsidian · \(note["file"] as? String ?? "")")
        }
    }

    // --- what a click does -----------------------------------------------------------------------

    private func handle(_ name: String, _ argument: String) {
        let lib = Library.shared
        if let page = lib.page, page.detailAction(name, argument) { return }
        let item = lib.current
        let id = work?["id"] as? String
        /// Change the record (edit, confirm, a DOI), then reload the paper where it is.
        func change(_ path: String, _ body: JSONDict, _ message: String) {
            guard let id else { return }
            Task { @MainActor in
                let reply = await Engine.shared.post("api/work/\(id)/\(path)", body)
                if let detail = reply.detail { lib.say(detail, 8); return }
                lib.say(message)
                lib.loadSidebar()
                lib.search(keep: id)
            }
        }
        /// Change the paper's tags and redraw with the answer.
        func tags(_ body: JSONDict, _ message: String? = nil) {
            guard let id else { return }
            Task { @MainActor in
                let reply = await Engine.shared.post("api/work/\(id)/tags", body)
                if let detail = reply.detail { lib.say(detail, 8); return }
                item?.apply(["tags": reply["tags"] ?? [String](), "user_tags": reply["user_tags"] ?? [String]()])
                if let message { lib.say(message) }
                self.show()
            }
        }
        switch name {
        case "tab": showTab(Int(argument) ?? 1)
        case "citekey", "bibtex", "open", "queue": lib.act(name)
        case "setread": if let item { lib.setRead(item, argument) }
        case "url": if let url = URL(string: argument) { NSWorkspace.shared.open(url) }
        case "coll-show": lib.go(collection: argument)
        case "coll-out": if let id = item?.workId { lib.collect([id], argument, add: false) }
        case "coll-add": if let id = item?.workId { Pickers.collection(for: [id]) }
        case "tag": lib.go(tag: argument)
        case "utag-del": tags(["remove_user": [argument]])
        case "atag-hide": tags(["hide_auto": [argument]])
        case "atag-restore": tags(["restore_auto": true], "restored hidden auto tags")
        case "utag-add":
            Palette.ask("a personal tag for this paper") { text in tags(["add_user": [text]], "tagged \"\(text)\"") }
        case "identify": lib.identify(argument)
        case "file-open": lib.openPDF(argument, title: item?.shortTitle ?? (argument as NSString).lastPathComponent)
        case "file-preview": Task { await Engine.shared.post("api/open", ["path": argument]) }
        case "file-reveal", "file": Task { await Engine.shared.post("api/open", ["path": argument, "reveal": true]) }
        case "pull": pullMarks(argument)
        case "qpin":
            guard let id, let item else { return }
            let next = item.queuePriority == "next" ? "" : "next"
            Task { @MainActor in
                let reply = await Engine.shared.post("api/work/\(id)/queue", ["on": NSNull(), "priority": next])
                if let detail = reply.detail { lib.say(detail); return }
                item.apply(reply.json)
                lib.say(next.isEmpty ? "unpinned from Up next" : "pinned to Up next")
                let keep = item.id
                lib.sortItems()
                lib.selected = lib.items.firstIndex { $0.id == keep } ?? 0
                lib.window?.list.reload()
                self.show()
            }
        case "qnote": editQueueNote()
        case "logread": logRead()
        case "hl-pull":
            guard let id else { return }
            Task { @MainActor in
                await self.saveNote()?.value
                let reply = await Engine.shared.post("api/work/\(id)/highlights/pull", ["version": self.noteSaved[id]?.version ?? ""])
                if let detail = reply.detail { lib.say(detail, 9); return }
                lib.say("pulled \(reply["count"] as? Int ?? 0) highlights into \((reply["note"] as? JSONDict)?["file"] as? String ?? "the note")", 7)
                item?.apply(["has_note": true])
                self.editorWork = nil                 // the note changed on disk: read it again
                lib.window?.list.repaintRows()
                self.show()
            }
        case "note-sync":
            guard let id else { return }
            Task { @MainActor in
                await self.saveNote()?.value
                let reply = await Engine.shared.post("api/work/\(id)/note/sync")
                if let detail = reply.detail { lib.say(detail, 9); return }
                lib.say("synced properties on \((reply["note"] as? JSONDict)?["file"] as? String ?? "the note")")
                self.editorWork = nil
                self.show()
            }
        case "note-reload":
            if let id { noteConflict.remove(id) }
            editorWork = nil
            show()
        case "append-bib":
            guard let id else { return }
            Task { @MainActor in
                let res = await Engine.shared.post("api/collections/append-bib", ["name": argument, "work_ids": [id]])
                if let detail = res.detail { lib.say(detail, 9); return }
                let file = res["bib_file"] as? String ?? ".bib"
                if let added = (res["added"] as? [String])?.first { lib.say("appended @\(added) to \(file)", 8) }
                else {
                    let key = ((res["present"] as? [JSONDict])?.first?["key"] as? String) ?? item?.citekey ?? ""
                    lib.say("already in \(file) as @\(key)", 8)
                }
                self.show()
            }
        case "edit": editRecord()
        case "reread":
            if let id {
                let overrides = (work?["user"] as? JSONDict)?["overrides"] as? JSONDict ?? [:]
                lib.reread(workIds: [id], hasOverrides: !overrides.isEmpty, label: item?.citekey, keep: item?.id)
            } else if let item, let path = lib.primaryPath(item) {
                lib.reread(paths: [path], label: (path as NSString).lastPathComponent, keep: item.id)
            }
        case "confirm": change("confirm", [:], "accepted as is")
        case "revert": change("edit", ["fields": JSONDict()], "back to the automatic record")
        case "copy-link":
            guard let id else { return }
            var parts: [String] = []
            if let collection = lib.collection { parts.append("c=\(collection.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? collection)") }
            parts.append("w=\(id)")
            lib.copy("\(Engine.shared.pageBase.absoluteString)/#\(parts.joined(separator: "&"))".replacingOccurrences(of: "//#", with: "/#"),
                     "copied direct link to this paper")
        case "merge": if let id { Pickers.merge(into: id, citekey: work?["citekey"] as? String ?? "") }
        case "remove":
            guard let id else { return }
            let citekey = work?["citekey"] as? String ?? ""
            let hasFiles = item?.hasPDF ?? false
            guard lib.confirm(hasFiles ? "Remove @\(citekey) from refs and move its PDF to the Trash?" : "Delete this stub (@\(citekey)) from refs?",
                              hasFiles ? "Its record is archived under .refs/trash/ and the PDF can be dragged back from the Trash." : "",
                              button: "Remove") else { return }
            Task { @MainActor in
                let res = await Engine.shared.post("api/work/\(id)/remove", ["trash_files": hasFiles])
                if let detail = res.detail { lib.say(detail, 9); return }
                lib.say("removed @\(res["citekey"] as? String ?? citekey)", 7)
                lib.loadSidebar()
                lib.search()
            }
        case "batch": Actions.batch(argument)
        default: break
        }
    }

    func pullMarks(_ path: String) {
        let lib = Library.shared
        guard let id = lib.current?.workId else { return }
        guard lib.confirm("Bring the marks in \((path as NSString).lastPathComponent) into the library copy?",
                          "Only the library copy changes; refs keeps a copy of it as it was. Marks deleted in one copy are not deleted in the other.",
                          button: "Bring them over") else { return }
        lib.say("bringing the marks over …", 0)
        Task { @MainActor in
            let answer = await Engine.shared.post("api/work/\(id)/pull", ["path": path])
            if let detail = answer.detail { lib.say(detail, 12); return }
            let added = answer["added"] as? Int ?? 0, skipped = answer["skipped"] as? Int ?? 0
            lib.say(added > 0 ? "brought \(added) marks into the library copy" + (skipped > 0 ? " (\(skipped) of a kind refs cannot redraw)" : "")
                    + "; the previous version is in \(answer["backup"] as? String ?? ".refs")" : "the library copy has every mark already", 12)
            self.show()
        }
    }

    /// Q: why did I queue this?
    func editQueueNote() {
        let lib = Library.shared
        guard let item = lib.current, let id = item.workId else { return }
        Palette.ask("why did I queue this? (Enter saves; empty clears)", initial: item.queueNote ?? "", allowEmpty: true) { text in
            Task { @MainActor in
                let reply = await Engine.shared.post("api/work/\(id)/queue", ["on": NSNull(), "note": text])
                if let detail = reply.detail { lib.say(detail, 8); return }
                item.apply(reply.json)
                lib.say(text.trimmingCharacters(in: .whitespaces).isEmpty ? "cleared queue note" : "saved queue note")
                lib.window?.list.repaintRows()
                self.show()
            }
        }
    }

    /// "+ log read": a read or re-read, with its date, depth, context and a takeaway.
    private func logRead() {
        let lib = Library.shared
        guard let id = work?["id"] as? String, let item = lib.current else { return }
        let today = ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withFullDate, .withDashSeparatorInDate])
        FormSheet.show(title: "Log a reading", fields: [
            .text("at", "date", today, "YYYY-MM-DD"),
            .choice("status", "depth", "read", ["read", "skimmed", "reading"]),
            .text("context", "for", lib.collection ?? "", "project or course (optional)"),
            .text("note", "note", "", "1-line takeaway (optional)"),
        ], buttons: ["Log"], focus: "note") { _, values in
            func clean(_ key: String) -> Any { orNull((values[key] ?? "").isEmpty ? nil : values[key]) }
            Task { @MainActor in
                let reply = await Engine.shared.post("api/work/\(id)/reads", ["at": clean("at"), "status": values["status"] ?? "read",
                                                                               "context": clean("context"), "note": clean("note")])
                if let detail = reply.detail { lib.say(detail, 8); return }
                item.apply(reply.json)
                lib.say("logged reading")
                lib.loadSidebar()
                lib.window?.list.repaintRows()
                self.show()
            }
            return nil
        }
    }

    /// Correct the record by hand, or replace it from the registry by DOI.
    func editRecord() {
        let lib = Library.shared
        guard let work, let id = work["id"] as? String, let meta = work["meta"] as? JSONDict else { return }
        let authors = (meta["authors"] as? [JSONDict] ?? []).map {
            [$0["given"] as? String, $0["family"] as? String].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
        }.joined(separator: "; ")
        func text(_ key: String) -> String { (meta[key] as? String) ?? (meta[key] as? Int).map(String.init) ?? "" }
        FormSheet.show(title: "Edit the record", fields: [
            .text("title", "title", text("title"), ""),
            .text("authors", "authors", authors, "Given Family; Given Family"),
            .text("year", "year", text("year"), ""),
            .text("venue", "venue", text("venue"), "journal, book title or series"),
            .choice("kind", "kind", text("kind").isEmpty ? "paper" : text("kind"), ["paper", "book", "chapter"]),
            .text("volume", "volume", text("volume"), ""), .text("issue", "issue", text("issue"), ""),
            .text("pages", "pages", text("pages"), ""),
            .text("doi", "doi", text("doi"), "paste a DOI, then “Fetch record”"),
        ], buttons: ["Save", "Fetch record for this DOI"], focus: "title") { button, values in
            if button == 1 {
                let doi = (values["doi"] ?? "").trimmingCharacters(in: .whitespaces)
                if doi.isEmpty { return "type a DOI in the doi field first" }
                Task { @MainActor in
                    let reply = await Engine.shared.post("api/work/\(id)/doi", ["doi": doi])
                    if let detail = reply.detail { lib.say(detail, 8); return }
                    lib.say("record replaced from the registry")
                    lib.loadSidebar(); lib.search(keep: id)
                }
                return nil
            }
            var fields: JSONDict = [:]
            for (key, value) in values where key != "authors" { fields[key] = value.trimmingCharacters(in: .whitespaces) }
            // "Given Family; Given Family" or "Family, Given; Family, Given"
            let people: [JSONDict] = (values["authors"] ?? "").split(separator: ";").map { $0.trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty }.map { part in
                    if part.contains(",") {
                        let bits = part.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
                        return ["given": bits.count > 1 ? bits[1] : "", "family": bits[0]]
                    }
                    let words = part.split(whereSeparator: \.isWhitespace).map(String.init)
                    return ["given": words.dropLast().joined(separator: " "), "family": words.last ?? ""]
                }
            if !people.isEmpty { fields["authors"] = people }
            if fields["kind"] as? String == "paper" {
                fields["type"] = (fields["venue"] as? String ?? "").isEmpty ? "posted-content" : "journal-article"
            }
            Task { @MainActor in
                let reply = await Engine.shared.post("api/work/\(id)/edit", ["fields": fields])
                if let detail = reply.detail { lib.say(detail, 8); return }
                lib.say("saved your corrections")
                lib.loadSidebar(); lib.search(keep: id)
            }
            return nil
        }
    }
}
