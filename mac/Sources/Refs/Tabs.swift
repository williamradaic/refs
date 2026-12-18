import AppKit

/// The detail pane's tabs: each label with its key, on a thin rule; the open
/// one in the accent, with the accent under it.
final class TabStrip: NSView {
    struct Tab {
        let n: Int
        let label: String
        var mark = ""                    // a count or a glyph after the label
        var markColor = Theme.accent
    }
    static let height: CGFloat = 28
    var tabs: [Tab] = [] { didSet { needsDisplay = true } }
    var on = 1 { didSet { needsDisplay = true } }
    var onPick: ((Int) -> Void)?
    var inset: CGFloat = 14
    private var boxes: [(Int, NSRect)] = []

    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        boxes = []
        let baseline = bounds.height - 4          // the rule the tabs sit on
        Theme.line.setFill()
        NSRect(x: inset, y: baseline, width: max(0, bounds.width - 2 * inset), height: 1).fill()
        var x = inset
        for tab in tabs {
            let active = tab.n == on
            let text = NSMutableAttributedString(string: "\(tab.n) ", attributes: [.font: Theme.font, .foregroundColor: active ? Theme.accent : Theme.faint])
            text.append(NSAttributedString(string: tab.label, attributes: [.font: Theme.font, .foregroundColor: active ? Theme.accent : Theme.dim]))
            if !tab.mark.isEmpty {
                text.append(NSAttributedString(string: " " + tab.mark, attributes: [.font: Theme.font, .foregroundColor: tab.markColor]))
            }
            let size = text.size()
            guard x + size.width <= bounds.width - 2 else { break }
            text.draw(at: NSPoint(x: x, y: baseline - size.height - 3))
            if active {
                Theme.accent.setFill()
                NSRect(x: x, y: baseline - 1, width: size.width, height: 2).fill()
            }
            boxes.append((tab.n, NSRect(x: x - 4, y: 0, width: size.width + 8, height: bounds.height)))
            x += size.width + 1.5 * Theme.ch
        }
    }

    override func mouseDown(with event: NSEvent) {
        let point = convert(event.locationInWindow, from: nil)
        if let hit = boxes.first(where: { $0.1.contains(point) }) { onPick?(hit.0) }
    }

    override func resetCursorRects() {
        for (_, box) in boxes { addCursorRect(box, cursor: .pointingHand) }
    }
}
