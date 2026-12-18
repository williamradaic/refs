// Draws the refs app icon ("r/", the favicon's mark) into an .iconset folder.
// Run by build-app.sh:  swift scripts/make-icon.swift <out.iconset>
// The two glyphs are JetBrains Mono Bold outlines, copied from
// src/refs/web/static/favicon.svg, so the font need not be installed.
import AppKit

/// A path from SVG path data that uses only absolute M, L, H, V, Q and Z.
func path(_ d: String) -> NSBezierPath {
    let path = NSBezierPath()
    var numbers: [CGFloat] = [], command: Character = "M", at = NSPoint.zero
    func flush() {
        switch command {
        case "M", "L":
            // After a move, further pairs are lines to (as SVG reads them).
            var i = 0
            while i + 1 < numbers.count {
                at = NSPoint(x: numbers[i], y: numbers[i + 1])
                if command == "M" && i == 0 { path.move(to: at) } else { path.line(to: at) }
                i += 2
            }
        case "H": for x in numbers { at.x = x; path.line(to: at) }
        case "V": for y in numbers { at.y = y; path.line(to: at) }
        case "Q":
            var i = 0
            while i + 3 < numbers.count {
                let control = NSPoint(x: numbers[i], y: numbers[i + 1]), end = NSPoint(x: numbers[i + 2], y: numbers[i + 3])
                // A quadratic curve as the cubic AppKit draws.
                path.curve(to: end,
                           controlPoint1: NSPoint(x: at.x + 2 / 3 * (control.x - at.x), y: at.y + 2 / 3 * (control.y - at.y)),
                           controlPoint2: NSPoint(x: end.x + 2 / 3 * (control.x - end.x), y: end.y + 2 / 3 * (control.y - end.y)))
                at = end
                i += 4
            }
        case "Z": path.close()
        default: break
        }
        numbers = []
    }
    var token = ""
    func number() { if let value = Double(token) { numbers.append(CGFloat(value)) }; token = "" }
    for c in d {
        if c.isLetter { number(); flush(); command = c; if c == "Z" { flush() } }
        else if c == " " || c == "," { number() }
        else if c == "-" && !token.isEmpty { number(); token = "-" }
        else { token.append(c) }
    }
    number(); flush()
    return path
}

let r = "M97 0V550H219V443Q229 497 268.5 528.5Q308 560 371 560Q455 560 502.0 506.0Q549 452 549 355V303H424V349Q424 399 398.0 425.5Q372 452 324 452Q274 452 248.0 422.0Q222 392 222 337V0Z"
let slash = "M60 -110 410 830H540L190 -110Z"

func draw(_ pixels: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(pixels) / 1024
    // The macOS icon shape: a rounded square inset from the canvas.
    let plate = NSRect(x: 100 * s, y: 100 * s, width: 824 * s, height: 824 * s)
    NSColor(srgbRed: 0x10 / 255, green: 0x12 / 255, blue: 0x11 / 255, alpha: 1).setFill()
    NSBezierPath(roundedRect: plate, xRadius: 185 * s, yRadius: 185 * s).fill()
    // The favicon's geometry (a 64-unit square, y down) scaled onto the plate (y up).
    let unit = plate.width / 64
    func place(_ glyph: String, x: CGFloat, scale: CGFloat, color: NSColor) {
        let shape = path(glyph)
        var transform = AffineTransform(translationByX: plate.minX + x * unit, byY: plate.maxY - 48.56 * unit)
        transform.scale(scale * unit)
        shape.transform(using: transform)
        color.setFill()
        shape.fill()
    }
    place(r, x: 3.262, scale: 0.054, color: NSColor(srgbRed: 0xf5 / 255, green: 0xf3 / 255, blue: 0xec / 255, alpha: 1))
    place(slash, x: 31.648, scale: 0.046, color: NSColor(srgbRed: 0xe3 / 255, green: 0xa7 / 255, blue: 0x50 / 255, alpha: 1))
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

let out = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "refs.iconset")
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    try draw(size).write(to: out.appendingPathComponent("icon_\(size)x\(size).png"))
    try draw(size * 2).write(to: out.appendingPathComponent("icon_\(size)x\(size)@2x.png"))
}
