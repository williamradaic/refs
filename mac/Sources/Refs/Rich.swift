import AppKit

/// JSON null for an absent value (the engine tells "not given" from "none").
func orNull(_ value: Any?) -> Any { value ?? NSNull() }

/// Builds the styled text the panes show: plain runs, clickable actions (the
/// page's blue text buttons), section labels with a rule, key hints. One
/// typeface throughout; an action is a link whose value names what to do.
final class Rich {
    let out = NSMutableAttributedString()
    private var style: NSParagraphStyle = Rich.body()

    static func body(indent: CGFloat = 0, before: CGFloat = 0, after: CGFloat = 0) -> NSParagraphStyle {
        let p = NSMutableParagraphStyle()
        p.minimumLineHeight = 20
        p.headIndent = indent
        p.paragraphSpacingBefore = before
        p.paragraphSpacing = after
        p.lineBreakMode = .byWordWrapping
        return p
    }

    /// The paragraph style of what follows (until changed again).
    @discardableResult
    func para(indent: CGFloat = 0, before: CGFloat = 0, after: CGFloat = 0) -> Rich {
        style = Rich.body(indent: indent, before: before, after: after)
        return self
    }

    @discardableResult
    func add(_ text: String, _ color: NSColor = Theme.fg, font: NSFont = Theme.font, bg: NSColor? = nil,
             tip: String? = nil) -> Rich {
        guard !text.isEmpty else { return self }
        var attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: color, .paragraphStyle: style]
        if let bg { attrs[.backgroundColor] = bg }
        if let tip { attrs[.toolTip] = tip }
        out.append(NSAttributedString(string: text, attributes: attrs))
        return self
    }

    @discardableResult func dim(_ text: String) -> Rich { add(text, Theme.dim) }
    @discardableResult func nl(_ count: Int = 1) -> Rich { add(String(repeating: "\n", count: count)) }

    /// Something to click. `action` is "name" or "name:argument"; the pane that
    /// shows the text decides what each name does.
    @discardableResult
    func act(_ label: String, _ action: String, color: NSColor = Theme.link, font: NSFont = Theme.font,
             bg: NSColor? = nil, tip: String? = nil) -> Rich {
        var attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: color, .paragraphStyle: style,
                                                    .link: action as NSString, .cursor: NSCursor.pointingHand]
        if let bg { attrs[.backgroundColor] = bg }
        if let tip { attrs[.toolTip] = tip }
        // An action's words stay on one line: its spaces do not break.
        out.append(NSAttributedString(string: label.replacingOccurrences(of: " ", with: "\u{00A0}"), attributes: attrs))
        return self
    }

    /// A key hint after an action, as the page's <kbd>.
    @discardableResult
    func kbd(_ key: String) -> Rich { add(" \(key) ", Theme.dim, font: Theme.small, bg: Theme.bar) }

    /// A section label: small capitals with a rule running to the edge, like a
    /// titled border in a terminal UI. The rule is a struck-through tab that
    /// runs past the right edge and is clipped there.
    @discardableResult
    func label(_ title: String, first: Bool = false) -> Rich {
        let p = NSMutableParagraphStyle()
        p.minimumLineHeight = 20
        p.paragraphSpacingBefore = first ? 2 : 12
        p.paragraphSpacing = 2
        p.lineBreakMode = .byClipping
        p.tabStops = [NSTextTab(textAlignment: .left, location: 6000)]
        out.append(NSAttributedString(string: title.uppercased() + " ", attributes: [
            .font: Theme.small, .foregroundColor: Theme.dim, .kern: 1.3, .paragraphStyle: p]))
        out.append(NSAttributedString(string: "\t", attributes: [
            .font: Theme.small, .paragraphStyle: p, .strikethroughStyle: NSUnderlineStyle.single.rawValue,
            .strikethroughColor: Theme.line]))
        out.append(NSAttributedString(string: "\n", attributes: [.font: Theme.small, .paragraphStyle: p]))
        return self
    }

    /// "name      value": starts a definition line, the name padded to a column
    /// and the value's wrapped lines indented under it. Call `para()` after the block.
    @discardableResult
    func field(_ name: String, width: Int = 10) -> Rich {
        style = Rich.body(indent: CGFloat(width) * Theme.ch)
        return add(name.padding(toLength: width, withPad: " ", startingAt: 0), Theme.dim)
    }

    var isEmpty: Bool { out.length == 0 }

    /// Drop a trailing line break, so a pane does not end with an empty line.
    func trimmed() -> NSAttributedString {
        let copy = NSMutableAttributedString(attributedString: out)
        while copy.string.hasSuffix("\n") { copy.deleteCharacters(in: NSRange(location: copy.length - 1, length: 1)) }
        return copy
    }
}

/// Text that is read and clicked, not edited: a pane of the detail view, the
/// workspace bar. Clicking an action calls `onAction(name, argument)`; a
/// right-click on one asks `menuFor` for its menu.
final class RichView: NSTextView, NSTextViewDelegate {
    var onAction: ((String, String) -> Void)?
    var menuFor: ((String, String) -> NSMenu?)?

    // The text system is built by hand (storage, layout manager, container),
    // so the view measures its text with the same layout manager from the
    // first moment; the storage is kept here because the view does not own it.
    private var ownedStorage: NSTextStorage?

    convenience init(inset: NSSize = NSSize(width: 12, height: 8)) {
        let storage = NSTextStorage()
        let manager = NSLayoutManager()
        storage.addLayoutManager(manager)
        let container = NSTextContainer(size: NSSize(width: 300, height: CGFloat.greatestFiniteMagnitude))
        manager.addTextContainer(container)
        self.init(frame: NSRect(x: 0, y: 0, width: 300, height: 100), textContainer: container)
        ownedStorage = storage
        isEditable = false
        isSelectable = true
        isRichText = true
        drawsBackground = false
        textContainerInset = inset
        textContainer?.lineFragmentPadding = 0
        textContainer?.widthTracksTextView = true
        isVerticallyResizable = true
        isHorizontallyResizable = false
        autoresizingMask = [.width]
        linkTextAttributes = [.cursor: NSCursor.pointingHand]     // colours come from the text itself
        isAutomaticLinkDetectionEnabled = false
        displaysLinkToolTips = false
        delegate = self
        selectedTextAttributes = [.backgroundColor: Theme.accent, .foregroundColor: Theme.bg]
    }

    func set(_ text: NSAttributedString) {
        textStorage?.setAttributedString(text)
    }

    /// The height the text needs at a width.
    func height(forWidth width: CGFloat) -> CGFloat {
        guard let container = textContainer, let manager = layoutManager else { return 0 }
        container.containerSize = NSSize(width: max(40, width - 2 * textContainerInset.width), height: .greatestFiniteMagnitude)
        manager.ensureLayout(for: container)
        return ceil(manager.usedRect(for: container).height) + 2 * textContainerInset.height
    }

    private static func split(_ link: Any) -> (String, String) {
        let text = (link as? String) ?? (link as? URL)?.absoluteString ?? ""
        guard let colon = text.firstIndex(of: ":") else { return (text, "") }
        return (String(text[..<colon]), String(text[text.index(after: colon)...]))
    }

    func textView(_ textView: NSTextView, clickedOnLink link: Any, at charIndex: Int) -> Bool {
        let (name, argument) = RichView.split(link)
        onAction?(name, argument)
        return true
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        // Selected text keeps the standard menu (copy what you selected).
        if selectedRange().length == 0, let manager = layoutManager, let container = textContainer, let storage = textStorage {
            var point = convert(event.locationInWindow, from: nil)
            point.x -= textContainerOrigin.x
            point.y -= textContainerOrigin.y
            var fraction: CGFloat = 0
            let glyph = manager.glyphIndex(for: point, in: container, fractionOfDistanceThroughGlyph: &fraction)
            let index = manager.characterIndexForGlyph(at: glyph)
            let box = manager.boundingRect(forGlyphRange: NSRange(location: glyph, length: 1), in: container)
            if index < storage.length, box.contains(point), let link = storage.attribute(.link, at: index, effectiveRange: nil) {
                let (name, argument) = RichView.split(link)
                if let menu = menuFor?(name, argument) { return menu }
            }
        }
        return super.menu(for: event)
    }
}
