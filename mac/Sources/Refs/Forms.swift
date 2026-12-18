import AppKit

/// A field of a form sheet.
enum FormField {
    case text(String, String, String, String)            // key, label, value, hint
    case choice(String, String, String, [String])        // key, label, value, options
    case check(String, String, Bool)                     // key, label, ticked ("1" or "")
}

/// A text field as the page's: no box, a thin line under it (the accent while typing).
final class LineField: NSTextField {
    convenience init(_ value: String, hint: String) {
        self.init(string: value)
        isBordered = false
        isBezeled = false
        drawsBackground = false
        focusRingType = .none
        font = Theme.font
        textColor = Theme.fg
        placeholderAttributedString = NSAttributedString(string: hint, attributes: [.font: Theme.font, .foregroundColor: Theme.faint])
        cell?.usesSingleLineMode = true
        cell?.isScrollable = true
    }
    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        (currentEditor() != nil ? Theme.accent : Theme.line).setFill()
        NSRect(x: 0, y: bounds.height - 1, width: bounds.width, height: 1).fill()
    }
    override func textDidBeginEditing(_ notification: Notification) { super.textDidBeginEditing(notification); needsDisplay = true }
    override func textDidEndEditing(_ notification: Notification) { super.textDidEndEditing(notification); needsDisplay = true }
    override func becomeFirstResponder() -> Bool { needsDisplay = true; return super.becomeFirstResponder() }
}

/// A check box and its label, drawn as the page's.
final class TickButton: NSButton {
    convenience init(_ label: String, on: Bool) {
        self.init(frame: .zero)
        setButtonType(.toggle)
        isBordered = false
        title = label
        state = on ? .on : .off
        focusRingType = .none
        sizeToFit()
    }
    private var words: NSAttributedString { NSAttributedString(string: title, attributes: [.font: Theme.font, .foregroundColor: Theme.fg]) }
    override var intrinsicContentSize: NSSize { NSSize(width: 20 + ceil(words.size().width), height: 20) }
    override func draw(_ dirtyRect: NSRect) {
        drawCheck(in: NSRect(x: 1, y: floor((bounds.height - 12) / 2), width: 12, height: 12), on: state == .on)
        let text = words
        text.draw(at: NSPoint(x: 20, y: floor((bounds.height - text.size().height) / 2)))
    }
    override var isFlipped: Bool { true }
}

/// One of a few choices, as a row of pills.
final class PillChoice: NSView {
    private(set) var value: String
    private let options: [String]
    private var boxes: [(String, NSRect)] = []

    init(_ options: [String], value: String) {
        self.options = options
        self.value = value
        super.init(frame: .zero)
    }
    required init?(coder: NSCoder) { fatalError() }
    override var isFlipped: Bool { true }

    private func label(_ option: String) -> NSAttributedString {
        NSAttributedString(string: option, attributes: [.font: Theme.small, .foregroundColor: option == value ? Theme.accent : Theme.dim])
    }
    override var intrinsicContentSize: NSSize {
        NSSize(width: options.reduce(CGFloat(0)) { $0 + ceil(label($1).size().width) + 10 + 6 }, height: 20)
    }
    override func draw(_ dirtyRect: NSRect) {
        boxes = []
        var x: CGFloat = 0
        for option in options {
            let text = label(option)
            let size = text.size()
            let box = NSRect(x: x + 0.5, y: 1.5, width: ceil(size.width) + 9, height: ceil(size.height) + 1)
            if option == value { Theme.sel.setFill(); box.fill() }
            (option == value ? Theme.accent : Theme.line).setStroke()
            NSBezierPath(rect: box).stroke()
            text.draw(at: NSPoint(x: x + 5, y: 2))
            boxes.append((option, box.insetBy(dx: -2, dy: -3)))
            x += box.width + 7
        }
    }
    override func mouseDown(with event: NSEvent) {
        let point = convert(event.locationInWindow, from: nil)
        if let hit = boxes.first(where: { $0.1.contains(point) }) { value = hit.0; needsDisplay = true }
    }
}

/// A small form shown as a sheet on the main window, in the page's manner:
/// labels in a narrow column, underlined fields, text buttons. ⏎ takes the
/// first button, esc cancels. `done(button, values)` returns a message to show
/// (the sheet stays open) or nil (it closes).
final class FormSheet: NSObject, NSWindowDelegate {
    private static var current: FormSheet?
    private let sheet: NSWindow
    private var values: [(String, () -> String)] = []
    private let problem = makeLabel(color: Theme.bad)
    private let done: (Int, [String: String]) async -> String?
    private lazy var fieldEditor: NSTextView = {
        let editor = NSTextView()
        editor.isFieldEditor = true
        editor.insertionPointColor = Theme.accent
        return editor
    }()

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
        sheet.delegate = self

        var rows: [[NSView]] = []
        rows.append([NSGridCell.emptyContentView, makeLabel(title, font: Theme.title)])
        if !note.isEmpty {
            let text = NSTextField(wrappingLabelWithString: note)
            text.font = Theme.font
            text.textColor = Theme.dim
            text.preferredMaxLayoutWidth = 460
            rows.append([NSGridCell.emptyContentView, text])
        }
        var first: NSView?
        for field in fields {
            switch field {
            case let .text(key, label, value, hint):
                let input = LineField(value, hint: hint)
                input.widthAnchor.constraint(equalToConstant: 460).isActive = true
                values.append((key, { input.stringValue }))
                rows.append([makeLabel(label, color: Theme.dim), input])
                if key == focus || first == nil { first = input }
            case let .choice(key, label, value, options):
                let pills = PillChoice(options, value: value)
                values.append((key, { pills.value }))
                rows.append([makeLabel(label, color: Theme.dim), pills])
            case let .check(key, label, on):
                let box = TickButton(label, on: on)
                values.append((key, { box.state == .on ? "1" : "" }))
                rows.append([NSGridCell.emptyContentView, box])
            }
        }
        problem.lineBreakMode = .byWordWrapping
        problem.maximumNumberOfLines = 3
        problem.preferredMaxLayoutWidth = 460
        rows.append([NSGridCell.emptyContentView, problem])

        let bar = NSStackView()
        bar.orientation = .horizontal
        bar.spacing = 2 * Theme.ch
        for (n, title) in buttons.enumerated() {
            let button = LinkButton(title.lowercased()) { [weak self] in self?.pressed(n) }
            if n == 0 { button.keyEquivalent = "\r" }
            bar.addArrangedSubview(button)
        }
        let cancel = LinkButton("cancel") { [weak self] in self?.finish() }
        cancel.keyEquivalent = "\u{1b}"
        bar.addArrangedSubview(cancel)
        rows.append([NSGridCell.emptyContentView, bar])

        let grid = NSGridView(views: rows)
        grid.rowSpacing = 9
        grid.columnSpacing = Theme.ch
        grid.column(at: 0).xPlacement = .leading
        grid.rowAlignment = .firstBaseline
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

    func windowWillReturnFieldEditor(_ sender: NSWindow, to client: Any?) -> Any? { fieldEditor }

    private func pressed(_ button: Int) {
        var typed: [String: String] = [:]
        for (key, read) in values { typed[key] = read() }
        Task { @MainActor in
            if let message = await self.done(button, typed) {
                self.problem.stringValue = message
            } else {
                self.finish()
            }
        }
    }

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

    triage (the sidebar's Triage section)

      j / k  ⏎  1 2 3      move; take the first choice; take a numbered one
      s                    skip to the next       x   tick       A   accept the ticked ones
      u                    undo the last renames  e   edit a record's fields
      renames              tidy names for files (surname-year-title.pdf)
      copies               the same PDF in several places: trash a copy or keep all
      downloads / inbox    x or a click ticks; take the ticked ones into the library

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
