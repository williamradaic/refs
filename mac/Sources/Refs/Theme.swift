import AppKit

/// The look refs has on the web, carried over: one typeface, thin rules, and
/// colour used only to carry meaning, one role per colour (app.css):
///   accent (orange)  state: where you are, what is selected, the queue, messages
///   link   (blue)    every action you can click
///   ok     (green)   read, done, healthy
///   warn   (ochre)   worth a look, not wrong
///   bad    (red)     wrong or missing
enum Theme {
    /// A colour with a light and a dark value, following the window's appearance.
    private static func dyn(_ light: UInt32, _ dark: UInt32) -> NSColor {
        NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            return NSColor(hex: isDark ? dark : light)
        }
    }

    static let bg = dyn(0xf5f3ec, 0x141311)
    static let bar = dyn(0xebe7dc, 0x1b1a17)      // chrome: top bar, column headings, bottom line
    static let fg = dyn(0x1e1d1a, 0xdcd7ca)
    static let dim = dyn(0x655f54, 0x9a9486)
    static let faint = dyn(0x8e887b, 0x6f6a60)
    static let line = dyn(0xd3cdbd, 0x34312b)
    static let sel = dyn(0xe5dfcd, 0x28251f)
    static let accent = dyn(0x9a4807, 0xe3a750)
    static let ok = dyn(0x356b30, 0x93c283)
    static let warn = dyn(0x7d5a00, 0xd7c46a)
    static let bad = dyn(0xab3324, 0xe9806a)
    static let link = dyn(0x2b5a85, 0x8db5d6)

    /// A marked (ticked) row: a tint of the accent over the background.
    static let marked = NSColor(name: nil) { appearance in
        let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        return NSColor(hex: isDark ? 0xe3a750 : 0x9a4807).withAlphaComponent(isDark ? 0.18 : 0.14)
    }
    static let markedSel = NSColor(name: nil) { appearance in
        let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        return NSColor(hex: isDark ? 0xe3a750 : 0x9a4807).withAlphaComponent(isDark ? 0.30 : 0.26)
    }

    // --- type ------------------------------------------------------------------
    // JetBrains Mono when it is installed (the web page's face), else the
    // system's monospaced font. Ligatures are off: this is data, not code.
    private static func mono(_ size: CGFloat, _ weight: NSFont.Weight) -> NSFont {
        let name = weight >= .bold ? "JetBrainsMono-Bold" : weight >= .medium ? "JetBrainsMono-Medium" : "JetBrainsMono-Regular"
        let base = NSFont(name: name, size: size) ?? NSFont.monospacedSystemFont(ofSize: size, weight: weight)
        let noLigatures = base.fontDescriptor.addingAttributes([
            .featureSettings: [[NSFontDescriptor.FeatureKey.typeIdentifier: kLigaturesType,
                                NSFontDescriptor.FeatureKey.selectorIdentifier: kContextualLigaturesOffSelector]],
        ])
        return NSFont(descriptor: noLigatures, size: size) ?? base
    }

    static let font = mono(13, .regular)
    static let bold = mono(13, .bold)
    static let small = mono(11, .regular)        // section labels, column headings
    static let foot = mono(12, .regular)         // the bottom line, BibTeX
    static let title = mono(15, .bold)           // a paper's title in the detail pane

    /// Width of one character: columns and indents are sized in characters, as on the page.
    static let ch: CGFloat = ("0" as NSString).size(withAttributes: [.font: font]).width
    static let rowHeight: CGFloat = 21           // a sidebar entry, a line of a picker
    static let listRow: CGFloat = 23             // a paper in the list (the page's 1.6 line plus a pixel above and below)

    // --- light / dark ---------------------------------------------------------
    // nil follows the system; `t` flips to the other one and remembers it.
    static func applySavedAppearance() {
        switch UserDefaults.standard.string(forKey: "theme") {
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        default: NSApp.appearance = nil
        }
    }

    static var isDark: Bool {
        NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
    }

    static func toggle() {
        UserDefaults.standard.set(isDark ? "light" : "dark", forKey: "theme")
        applySavedAppearance()
    }
}

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
                  blue: CGFloat(hex & 0xff) / 255, alpha: 1)
    }

    /// "#rrggbb" as the engine sends highlight colours; nil if it is not one.
    convenience init?(css: String) {
        var text = css.trimmingCharacters(in: .whitespaces)
        guard text.hasPrefix("#") else { return nil }
        text.removeFirst()
        guard text.count == 6, let value = UInt32(text, radix: 16) else { return nil }
        self.init(hex: value)
    }
}

/// A view that fills itself with a theme colour (and redraws when light/dark flips).
class Fill: NSView {
    var color: NSColor { didSet { needsDisplay = true } }
    /// Edges that get a 1px rule in the line colour.
    var rules: NSRectEdge? = nil
    init(_ color: NSColor, rule: NSRectEdge? = nil) {
        self.color = color
        self.rules = rule
        super.init(frame: .zero)
    }
    required init?(coder: NSCoder) { fatalError() }
    override var isFlipped: Bool { true }
    override func draw(_ dirtyRect: NSRect) {
        color.setFill()
        bounds.fill()
        guard let edge = rules else { return }
        Theme.line.setFill()
        switch edge {
        case .minY: NSRect(x: 0, y: 0, width: bounds.width, height: 1).fill()
        case .maxY: NSRect(x: 0, y: bounds.height - 1, width: bounds.width, height: 1).fill()
        case .minX: NSRect(x: 0, y: 0, width: 1, height: bounds.height).fill()
        default: NSRect(x: bounds.width - 1, y: 0, width: 1, height: bounds.height).fill()
        }
    }
}
