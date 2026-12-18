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
             bg: NSColor? = nil, tip: String? = nil, wraps: Bool = false) -> Rich {
        var attrs: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: color, .paragraphStyle: style,
                                                    .link: action as NSString, .cursor: NSCursor.pointingHand]
        if let bg { attrs[.backgroundColor] = bg }
        if let tip { attrs[.toolTip] = tip }
        // An action's words stay on one line (its spaces do not break), unless it is a sentence that `wraps`.
        out.append(NSAttributedString(string: wraps ? label : label.replacingOccurrences(of: " ", with: "\u{00A0}"), attributes: attrs))
        return self
    }

    private func attach(_ cell: NSTextAttachmentCell, action: String? = nil, tip: String? = nil) {
        let attachment = NSTextAttachment()
        attachment.attachmentCell = cell
        let text = NSMutableAttributedString(attachment: attachment)
        var attrs: [NSAttributedString.Key: Any] = [.paragraphStyle: style, .font: Theme.font]
        if let action { attrs[.link] = action as NSString; attrs[.cursor] = NSCursor.pointingHand }
        if let tip { attrs[.toolTip] = tip }
        text.addAttributes(attrs, range: NSRange(location: 0, length: text.length))
        out.append(text)
    }

    /// A key hint after an action, as the page's <kbd>: the key in a thin box.
    @discardableResult
    func kbd(_ key: String) -> Rich {
        add("\u{2009}")
        attach(BoxCell(NSAttributedString(string: key, attributes: [.font: Theme.small, .foregroundColor: Theme.fg]),
                       font: Theme.small, border: Theme.line, pad: 4))
        return self
    }

    /// A pill: a bordered choice, in the accent while it is the one chosen.
    /// `count` follows the label, fainter.
    @discardableResult
    func pill(_ label: String, _ action: String, on: Bool, count: String? = nil, tip: String? = nil) -> Rich {
        let text = NSMutableAttributedString(string: label, attributes: [.font: Theme.small, .foregroundColor: on ? Theme.accent : Theme.dim])
        if let count {
            text.append(NSAttributedString(string: " " + count, attributes: [.font: Theme.small, .foregroundColor: on ? Theme.accent : Theme.faint]))
        }
        attach(BoxCell(text, font: Theme.small, border: on ? Theme.accent : Theme.line, fill: on ? Theme.sel : nil), action: action, tip: tip)
        return self
    }

    /// A check box and its label; a click on either runs the action.
    @discardableResult
    func check(_ label: String, _ action: String, on: Bool, enabled: Bool = true, font: NSFont = Theme.font) -> Rich {
        attach(CheckCell(on: on, enabled: enabled), action: enabled ? action : nil)
        if enabled { act(" " + label, action, color: Theme.fg, font: font) } else { add(" " + label, Theme.faint, font: font) }
        return self
    }

    /// A chip: a name on a thin underline (a collection, a tag). `own` ones are
    /// yours; the others come from somewhere else (a folder, a built-in) and are dotted.
    @discardableResult
    func chip(_ label: String, _ action: String?, color: NSColor = Theme.link, line: NSColor = Theme.line, dotted: Bool = false,
              tip: String? = nil) -> Rich {
        var attrs: [NSAttributedString.Key: Any] = [
            .font: Theme.font, .foregroundColor: color, .paragraphStyle: style, .underlineColor: line,
            .underlineStyle: (dotted ? NSUnderlineStyle([.single, .patternDot]) : NSUnderlineStyle.single).rawValue]
        if let action { attrs[.link] = action as NSString; attrs[.cursor] = NSCursor.pointingHand }
        if let tip { attrs[.toolTip] = tip }
        out.append(NSAttributedString(string: label.replacingOccurrences(of: " ", with: "\u{00A0}"), attributes: attrs))
        return self
    }

    /// A rule across the pane (the page's thin borders between parts): the top
    /// edge of an otherwise empty block.
    @discardableResult
    func rule(before: CGFloat = 6, after: CGFloat = 4) -> Rich {
        let block = NSTextBlock()
        block.setContentWidth(100, type: .percentageValueType)
        block.setBorderColor(Theme.line)
        block.setWidth(1, type: .absoluteValueType, for: .border, edge: .minY)
        block.setWidth(before, type: .absoluteValueType, for: .margin, edge: .minY)
        block.setWidth(max(0, after - 2), type: .absoluteValueType, for: .margin, edge: .maxY)
        let p = NSMutableParagraphStyle()
        p.textBlocks = [block]
        p.minimumLineHeight = 1
        p.maximumLineHeight = 1
        out.append(NSAttributedString(string: "\n", attributes: [.font: NSFont.systemFont(ofSize: 1), .paragraphStyle: p]))
        return self
    }

    /// A bordered box around what `body` adds: a banner, a block of BibTeX.
    @discardableResult
    func box(border: NSColor = Theme.line, fill: NSColor? = nil, before: CGFloat = 6, _ body: (Rich) -> Void) -> Rich {
        let block = NSTextBlock()
        block.setContentWidth(100, type: .percentageValueType)
        block.setBorderColor(border)
        block.setWidth(1, type: .absoluteValueType, for: .border)
        block.setWidth(7, type: .absoluteValueType, for: .padding)
        block.setWidth(3, type: .absoluteValueType, for: .padding, edge: .minY)
        block.setWidth(4, type: .absoluteValueType, for: .padding, edge: .maxY)
        block.setWidth(before, type: .absoluteValueType, for: .margin, edge: .minY)
        block.backgroundColor = fill
        let inner = Rich()
        body(inner)
        let text = NSMutableAttributedString(attributedString: inner.trimmed())
        text.append(NSAttributedString(string: "\n", attributes: [.font: Theme.font]))
        // Every paragraph inside carries the block.
        text.enumerateAttribute(.paragraphStyle, in: NSRange(location: 0, length: text.length)) { value, range, _ in
            let p = ((value as? NSParagraphStyle)?.mutableCopy() as? NSMutableParagraphStyle) ?? NSMutableParagraphStyle()
            p.textBlocks = [block]
            text.addAttribute(.paragraphStyle, value: p, range: range)
        }
        out.append(text)
        return self
    }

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

/// Draws a check box as the page's: a small square, filled with the accent when on.
func drawCheck(in box: NSRect, on: Bool, enabled: Bool = true) {
    let square = NSRect(x: floor(box.minX) + 0.5, y: floor(box.minY) + 0.5, width: 11, height: 11)
    if on {
        (enabled ? Theme.accent : Theme.faint).setFill()
        NSBezierPath(rect: square.insetBy(dx: -0.5, dy: -0.5)).fill()
        let tick = NSBezierPath()
        tick.move(to: NSPoint(x: square.minX + 2.5, y: square.midY + 0.5))
        tick.line(to: NSPoint(x: square.minX + 4.5, y: square.maxY - 3))
        tick.line(to: NSPoint(x: square.maxX - 2.5, y: square.minY + 2.5))
        tick.lineWidth = 1.5
        Theme.bg.setStroke()
        tick.stroke()
    } else {
        (enabled ? Theme.dim : Theme.line).setStroke()
        NSBezierPath(rect: square).stroke()
    }
}

/// Something drawn in a line of text that can be clicked: its link (an action)
/// is on the character that holds it, and a click runs it.
class InlineCell: NSTextAttachmentCell {
    override func wantsToTrackMouse() -> Bool { true }
    override func trackMouse(with theEvent: NSEvent, in cellFrame: NSRect, of controlView: NSView?, atCharacterIndex charIndex: Int,
                             untilMouseUp flag: Bool) -> Bool {
        guard let view = controlView as? RichView, let storage = view.textStorage, charIndex < storage.length,
              let link = storage.attribute(.link, at: charIndex, effectiveRange: nil) else { return true }
        view.fire(link)
        return true
    }
}

/// A small bordered box of text in a line: a pill (a filter, a reading state)
/// or a key hint.
final class BoxCell: InlineCell {
    private let label: NSAttributedString
    private let border: NSColor
    private let fill: NSColor?
    private let face: NSFont
    private let pad: CGFloat

    init(_ label: NSAttributedString, font: NSFont, border: NSColor, fill: NSColor? = nil, pad: CGFloat = 5) {
        self.label = label
        self.face = font
        self.border = border
        self.fill = fill
        self.pad = pad
        super.init(textCell: "")
    }
    required init(coder: NSCoder) { fatalError() }

    private var textSize: NSSize { label.size() }
    override func cellSize() -> NSSize { NSSize(width: ceil(textSize.width) + 2 * pad, height: ceil(textSize.height) + 2) }
    // The box's text sits on the line's baseline.
    override func cellBaselineOffset() -> NSPoint { NSPoint(x: 0, y: face.descender - 1) }

    override func draw(withFrame cellFrame: NSRect, in controlView: NSView?) {
        let box = NSRect(x: floor(cellFrame.minX) + 0.5, y: floor(cellFrame.minY) + 0.5, width: floor(cellFrame.width) - 1, height: floor(cellFrame.height) - 1)
        if let fill { fill.setFill(); box.fill() }
        border.setStroke()
        NSBezierPath(rect: box).stroke()
        label.draw(at: NSPoint(x: cellFrame.minX + pad, y: cellFrame.minY + 1))
    }
}

/// A check box in a line of text.
final class CheckCell: InlineCell {
    private let on: Bool
    private let usable: Bool
    init(on: Bool, enabled: Bool = true) {
        self.on = on
        self.usable = enabled
        super.init(textCell: "")
    }
    required init(coder: NSCoder) { fatalError() }
    override func cellSize() -> NSSize { NSSize(width: 13, height: 12) }
    override func cellBaselineOffset() -> NSPoint { NSPoint(x: 0, y: -1.5) }
    override func draw(withFrame cellFrame: NSRect, in controlView: NSView?) {
        drawCheck(in: cellFrame, on: on, enabled: usable)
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
        // Lay the new text out now and repaint: text with blocks in it (rules,
        // boxes) is otherwise laid out lazily, and the pane keeps showing the last one.
        if let container = textContainer { layoutManager?.ensureLayout(for: container) }
        needsDisplay = true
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
        fire(link)
        return true
    }

    /// Run a link's action (also called by the boxes drawn in the text).
    func fire(_ link: Any) {
        let (name, argument) = RichView.split(link)
        onAction?(name, argument)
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
