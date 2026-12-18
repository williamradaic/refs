import AppKit
import PDFKit

/// refs' own PDF viewer: where ⏎ opens a paper (the page opened a browser
/// tab). For reading and searching; marking up stays in Preview (p), whose
/// highlights the engine reads back into your reading status.
final class PDFWindowController: NSWindowController, NSWindowDelegate, NSSearchFieldDelegate {
    private static var open: [String: PDFWindowController] = [:]

    private let path: String
    private let pdfView = PDFView()
    private let search = NSSearchField()
    private let status = makeLabel(color: Theme.dim, font: Theme.foot)
    private var matches: [PDFSelection] = []
    private var matchAt = 0

    /// Show a PDF the index knows (a path relative to the library folder). A
    /// second ⏎ on the same paper brings its window forward.
    static func open(path: String, title: String) {
        if let shown = open[path] {
            shown.window?.makeKeyAndOrderFront(nil)
            return
        }
        let controller = PDFWindowController(path: path, title: title)
        open[path] = controller
        controller.window?.makeKeyAndOrderFront(nil)
        controller.load()
    }

    /// What is open, for the script runner.
    static var summary: String {
        open.values.map { "\(($0.path as NSString).lastPathComponent):\($0.pdfView.document?.pageCount ?? 0)p" }.sorted().joined(separator: ",")
    }

    private init(path: String, title: String) {
        self.path = path
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 900, height: 1000),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = title
        window.subtitle = (path as NSString).lastPathComponent
        window.isReleasedWhenClosed = false
        window.tabbingMode = .preferred          // several papers open as tabs of one window
        window.tabbingIdentifier = "refs-pdf"
        window.backgroundColor = Theme.bg
        window.minSize = NSSize(width: 420, height: 320)
        super.init(window: window)
        window.delegate = self

        pdfView.autoScales = true
        pdfView.displayMode = .singlePageContinuous
        pdfView.displaysPageBreaks = true
        pdfView.backgroundColor = Theme.bar
        pdfView.autoresizingMask = [.width, .height]
        pdfView.frame = window.contentView!.bounds
        window.contentView?.addSubview(pdfView)

        // The title bar: find in the PDF, and the way out to Preview and Finder.
        let bar = NSStackView()
        bar.orientation = .horizontal
        bar.spacing = 10
        bar.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 10)
        search.placeholderString = "find in this PDF"
        search.font = Theme.foot
        search.delegate = self
        search.sendsSearchStringImmediately = false
        search.target = self
        search.action = #selector(searched)
        search.widthAnchor.constraint(equalToConstant: 220).isActive = true
        bar.addArrangedSubview(status)
        bar.addArrangedSubview(search)
        bar.addArrangedSubview(LinkButton("preview", font: Theme.foot) { [weak self] in
            guard let self else { return }
            Task { await Engine.shared.post("api/open", ["path": self.path]) }
        })
        bar.addArrangedSubview(LinkButton("finder", font: Theme.foot) { [weak self] in
            guard let self else { return }
            Task { await Engine.shared.post("api/open", ["path": self.path, "reveal": true]) }
        })
        let accessory = NSTitlebarAccessoryViewController()
        accessory.layoutAttribute = .right
        bar.frame = NSRect(x: 0, y: 0, width: 470, height: 28)
        accessory.view = bar
        window.addTitlebarAccessoryViewController(accessory)

        window.setFrameAutosaveName("pdf")
        if window.frame.width < 420 { window.setContentSize(NSSize(width: 900, height: 1000)); window.center() }
        NotificationCenter.default.addObserver(self, selector: #selector(pageChanged), name: .PDFViewPageChanged, object: pdfView)
    }
    required init?(coder: NSCoder) { fatalError() }

    /// Straight from disk when the file is where the engine says (fast, and
    /// nothing is copied); through the engine otherwise.
    private func load() {
        if let root = Library.shared.libraryRoot {
            let url = root.appendingPathComponent(path)
            if let document = PDFDocument(url: url) { show(document); return }
        }
        status.stringValue = "loading …"
        Task { @MainActor in
            if let data = try? await Engine.shared.file(self.path), let document = PDFDocument(data: data) { self.show(document) }
            else { self.status.stringValue = "could not open this PDF" }
        }
    }

    private func show(_ document: PDFDocument) {
        pdfView.document = document
        pageChanged()
        window?.makeFirstResponder(pdfView)
    }

    @objc private func pageChanged() {
        guard matches.isEmpty, let document = pdfView.document, let page = pdfView.currentPage else { return }
        status.stringValue = "p. \(document.index(for: page) + 1) of \(document.pageCount)"
    }

    func windowWillClose(_ notification: Notification) {
        PDFWindowController.open[path] = nil
        NotificationCenter.default.removeObserver(self)
    }

    // --- finding ---------------------------------------------------------------------------------

    @objc func find(_ sender: Any?) { window?.makeFirstResponder(search) }

    @objc private func searched() {
        let text = search.stringValue.trimmingCharacters(in: .whitespaces)
        guard let document = pdfView.document else { return }
        if text.isEmpty {
            matches = []
            pdfView.highlightedSelections = nil
            pdfView.clearSelection()
            pageChanged()
            return
        }
        let found = document.findString(text, withOptions: [.caseInsensitive, .diacriticInsensitive])
        // Enter on the same words again: on to the next match.
        if !matches.isEmpty, found.count == matches.count, pdfView.highlightedSelections != nil {
            step(NSApp.currentEvent?.modifierFlags.contains(.shift) == true ? -1 : 1)
            return
        }
        matches = found
        for match in matches { match.color = NSColor.systemYellow.withAlphaComponent(0.5) }
        pdfView.highlightedSelections = matches.isEmpty ? nil : matches
        matchAt = 0
        if matches.isEmpty { status.stringValue = "no match" } else { step(0) }
    }

    private func step(_ by: Int) {
        guard !matches.isEmpty else { return }
        matchAt = (matchAt + by + matches.count) % matches.count
        let match = matches[matchAt]
        pdfView.setCurrentSelection(match, animate: true)
        pdfView.go(to: match)
        status.stringValue = "\(matchAt + 1) of \(matches.count)"
    }

    /// Esc in the find box: clear it and go back to the pages.
    func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        guard selector == #selector(NSResponder.cancelOperation(_:)) else { return false }
        search.stringValue = ""
        searched()
        window?.makeFirstResponder(pdfView)
        return true
    }

    // --- zoom (View menu) ---------------------------------------------------------------------------

    @objc func zoomIn(_ sender: Any?) { pdfView.autoScales = false; pdfView.zoomIn(sender) }
    @objc func zoomOut(_ sender: Any?) { pdfView.autoScales = false; pdfView.zoomOut(sender) }
    @objc func fitWidth(_ sender: Any?) { pdfView.autoScales = true }
}
