import AppKit

/// A field of a form sheet.
enum FormField {
    case text(String, String, String, String)            // key, label, value, hint
    case choice(String, String, String, [String])        // key, label, value, options
    case check(String, String, Bool)                     // key, label, ticked ("1" or "")
}

/// A small form shown as a sheet on the main window: labels in a narrow column,
/// fields beside them. `done(button, values)` returns a message to show (the
/// sheet stays open) or nil (it closes).
final class FormSheet: NSObject {
    private static var current: FormSheet?
    private let sheet: NSWindow
    private var controls: [(String, NSControl)] = []
    private let problem = makeLabel(color: Theme.bad)
    private let done: (Int, [String: String]) async -> String?

    static func show(title: String, note: String = "", fields: [FormField], buttons: [String], focus: String? = nil,
                     done: @escaping (Int, [String: String]) async -> String?) {
        guard let parent = Library.shared.window?.window, parent.attachedSheet == nil else { return }
        let form = FormSheet(title: title, note: note, fields: fields, buttons: buttons, focus: focus, done: done)
        current = form
        parent.beginSheet(form.sheet) { _ in current = nil }
    }

    private init(title: String, note: String, fields: [FormField], buttons: [String], focus: String?,
                 done: @escaping (Int, [String: String]) async -> String?) {
        self.done = done
        sheet = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 200), styleMask: [.titled], backing: .buffered, defer: false)
        super.init()
        sheet.backgroundColor = Theme.bg

        var rows: [[NSView]] = []
        let heading = makeLabel(title, font: Theme.title)
        rows.append([NSGridCell.emptyContentView, heading])
        if !note.isEmpty {
            let text = NSTextField(wrappingLabelWithString: note)
            text.font = Theme.font
            text.textColor = Theme.dim
            text.preferredMaxLayoutWidth = 440
            rows.append([NSGridCell.emptyContentView, text])
        }
        var first: NSControl?
        for field in fields {
            switch field {
            case let .text(key, label, value, hint):
                let input = NSTextField(string: value)
                input.font = Theme.font
                input.placeholderString = hint
                input.widthAnchor.constraint(equalToConstant: 440).isActive = true
                controls.append((key, input))
                rows.append([makeLabel(label, color: Theme.dim), input])
                if key == focus || first == nil { first = key == focus ? input : first ?? input }
            case let .choice(key, label, value, options):
                let popup = NSPopUpButton(frame: .zero, pullsDown: false)
                popup.addItems(withTitles: options)
                popup.selectItem(withTitle: value)
                popup.font = Theme.font
                controls.append((key, popup))
                rows.append([makeLabel(label, color: Theme.dim), popup])
            case let .check(key, label, on):
                let box = NSButton(checkboxWithTitle: label, target: nil, action: nil)
                box.font = Theme.font
                box.state = on ? .on : .off
                controls.append((key, box))
                rows.append([NSGridCell.emptyContentView, box])
            }
        }
        problem.lineBreakMode = .byWordWrapping
        problem.maximumNumberOfLines = 3
        problem.preferredMaxLayoutWidth = 440
        rows.append([NSGridCell.emptyContentView, problem])

        let bar = NSStackView()
        bar.orientation = .horizontal
        bar.spacing = 10
        let cancel = NSButton(title: "Cancel", target: self, action: #selector(cancelled))
        cancel.keyEquivalent = "\u{1b}"
        bar.addArrangedSubview(cancel)
        for (n, title) in buttons.enumerated().reversed() {
            let button = NSButton(title: title, target: self, action: #selector(pressed(_:)))
            button.tag = n
            if n == 0 { button.keyEquivalent = "\r" }
            bar.addArrangedSubview(button)
        }
        rows.append([NSGridCell.emptyContentView, bar])

        let grid = NSGridView(views: rows)
        grid.rowSpacing = 8
        grid.columnSpacing = 10
        grid.column(at: 0).xPlacement = .trailing
        grid.rowAlignment = .firstBaseline
        grid.cell(for: bar)?.xPlacement = .trailing
        grid.translatesAutoresizingMaskIntoConstraints = false
        let content = NSView()
        content.addSubview(grid)
        NSLayoutConstraint.activate([
            grid.topAnchor.constraint(equalTo: content.topAnchor, constant: 20),
            grid.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -18),
            grid.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 22),
            grid.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -22),
        ])
        sheet.contentView = content
        sheet.setContentSize(content.fittingSize)
        if let first { sheet.initialFirstResponder = first }
    }

    private var values: [String: String] {
        var out: [String: String] = [:]
        for (key, control) in controls {
            if let popup = control as? NSPopUpButton { out[key] = popup.titleOfSelectedItem ?? "" }
            else if let box = control as? NSButton { out[key] = box.state == .on ? "1" : "" }
            else { out[key] = control.stringValue }
        }
        return out
    }

    @objc private func pressed(_ sender: NSButton) {
        let tag = sender.tag
        let values = self.values
        Task { @MainActor in
            if let message = await self.done(tag, values) {
                self.problem.stringValue = message
            } else {
                self.finish()
            }
        }
    }

    @objc private func cancelled() { finish() }

    private func finish() {
        sheet.sheetParent?.endSheet(sheet)
    }
}

/// A new project or course (`refs project new` in the terminal), or the
/// details of one that exists.
enum CollectionForm {
    static func show(kind: String, prefill: String = "", edit: CollectionInfo? = nil) {
        let lib = Library.shared
        let kind = edit?.kind ?? kind
        let course = kind == "course"
        var fields: [FormField] = []
        if edit != nil { fields.append(.choice("kind", "kind", kind, ["project", "course"])) }
        else { fields.append(.text("name", "name", prefill, course ? "220a, 219a/public-economics" : "bets, thesis")) }
        if course || edit != nil { fields.append(.text("term", "term", edit?.term ?? "", "2026-fall")) }
        fields.append(.text("folder", "folder", edit?.folder ?? "",
                            course ? "optional: phd/coursework/2026-fall/220a/readings" : "optional: phd/research/bets/readings"))
        fields.append(.check("make_folder", "make the folder", false))
        fields.append(.check("shared", "the folder is shared with coauthors", edit?.shared ?? false))
        fields.append(.text("bib_file", ".bib", edit?.bibFile ?? "",
                            course ? "optional: a .bib for the course" : "optional: ~/phd/research/bets/overleaf/refs.bib"))
        let note = edit != nil
            ? "Its details. Its papers stay as they are; rename it from its menu (right-click it in the sidebar)."
            : "A set of papers, whichever folders their PDFs are in. A paper can be in any number of courses and projects; a / makes a part (\(course ? "219a/public-economics" : "bets/lit"))."
        FormSheet.show(title: edit.map { "#\($0.name)" } ?? "New \(kind)", note: note, fields: fields,
                       buttons: [edit != nil ? "Save" : "Create"], focus: edit != nil ? "term" : "name") { _, values in
            let editing = edit != nil
            // Editing: an emptied field clears that detail (""); a new one leaves it out (null).
            func detail(_ key: String) -> Any {
                let text = (values[key] ?? "").trimmingCharacters(in: .whitespaces)
                return text.isEmpty ? (editing ? "" : NSNull()) : text
            }
            let name = edit?.name ?? (values["name"] ?? "").trimmingCharacters(in: .whitespaces)
            if name.isEmpty { return "give it a name" }
            let answer = await Engine.shared.post("api/collections/new", [
                "name": name, "kind": values["kind"] ?? kind, "term": detail("term"), "folder": detail("folder"),
                "bib_file": detail("bib_file"), "make_folder": values["make_folder"] == "1", "shared": values["shared"] == "1",
            ])
            if let problem = answer.detail { return problem }
            lib.dropCollectionCache()
            let entry = answer["entry"] as? JSONDict ?? [:]
            let made = answer["name"] as? String ?? name
            let unwatched = !((entry["folder"] as? String ?? "").isEmpty) && !(answer["watched"] as? Bool ?? false)
            let where_ = unwatched ? " (refs does not watch its folder)" : ""
            lib.say(editing ? "saved #\(made)\(where_)" : "new \(entry["kind"] as? String ?? kind) #\(made)\(where_). Add papers with #", 8)
            lib.loadSidebar()
            lib.go(collection: made)
            return nil
        }
    }
}

/// Keys and search filters: the page's help.
enum HelpPanel {
    private static var window: NSWindow?

    static let text = """
    keys

      j / k  or  ↓ / ↑     move
      g / G                top / bottom
      /                    search          esc   clear
      .                    this paper's menu (or the selection's): everything you can do with it
      right-click          a menu for whatever is under the pointer: a paper, a course or project,
                           a term, a column heading, a file, a tag
      enter  or  o         open the pdf in refs' own viewer
      p                    open in Preview
      f                    show in Finder
      F                    file to… (move the PDF into a course or project folder)
      C                    copy to… (same, but the original stays where it is)
                           in the box: ↑/↓ choose, Tab then a name = new folder
      u                    undo the last file to… / copy to…
      #                    add to a collection (a course or project; a new name makes one)
                           × on a collection takes the paper out

    selecting many

      x                    select / unselect this row (and move down)
      ⌘-click  ⇧-click     add one row / a range
      ⌘A                   select every row in the list
      esc                  clear the selection
      F  C  #              file / copy / collect the whole selection
      y                    copy citekey (prefers the active project's .bib key)
      b                    copy BibTeX
      r                    cycle reading status (unread → reading → skimmed → read)
      q / Q                toggle queue / queue with a 1-line reason
      n                    write a note (saved to Obsidian; esc leaves the box)
      1 2 3 4              the paper's tabs: overview, note, highlights, record
      a                    add a paper (URL, DOI, arXiv id, NBER number); shift+Enter also queues it
      m                    show course material too
      R                    rescan the folders
      w                    the folder watcher: what it is reading now, and what it did
      ,                    settings (folders, notes, AI, API key)
      t                    light / dark

    sidebar

      click a heading      fold or unfold the section
      right-click          a heading: sort, hide empty ones, fold, hide the section;
                           a course or project: pin, hide, move, rename, edit, delete;
                           a term: hide its courses. "N hidden" shows the hidden ones

    search filters

      #220a   #219a/public-economics   (a collection; a parent includes its parts)
      author:smith   year:2019   course:101   project:thesis
      tag:theory    kind:book   status:needs-review   topic:demand
      read:read     read:skimmed   read:reading   read:unread   queued:yes

      with words typed, the list is ranked by match (a column click sorts instead):
      =  matched your words    ≈  found by meaning    ✦  Haiku's pick, its reason under the title

    reading

      your highlights and notes in a PDF count: marks on 30% of its pages (at
      least 5) make it read (●), marks on 2 or more pages make it reading (◐).
      What you set with r (unread → reading → skimmed ◔ → read) always wins.
      ▸ = on the queue (★ = pinned to Up next).

    still the web page

      triage (renames, copies, downloads, inbox, published), batch import, the
      sidebar page, settings and the first-run screens open the web page in a
      window of their own.
    """

    static func show() {
        if let window { window.makeKeyAndOrderFront(nil); return }
        let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 760, height: 640),
                            styleMask: [.titled, .closable, .resizable, .utilityWindow], backing: .buffered, defer: false)
        panel.title = "refs — keys and search filters"
        panel.isReleasedWhenClosed = false
        panel.backgroundColor = Theme.bg
        let view = RichView(inset: NSSize(width: 18, height: 14))
        view.set(Rich().add(text).out)
        let scroll = NSScrollView(frame: panel.contentView!.bounds)
        scroll.autoresizingMask = [.width, .height]
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.documentView = view
        panel.contentView?.addSubview(scroll)
        panel.center()
        panel.makeKeyAndOrderFront(nil)
        window = panel
    }
}
