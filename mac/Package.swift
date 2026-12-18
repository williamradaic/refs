// swift-tools-version:5.9
// refs for macOS: a native AppKit front end on the refs engine (the Python
// package in ../src). Built with SwiftPM alone, so the Command Line Tools are
// enough; Xcode is not needed. No dependencies outside the macOS SDK.
import PackageDescription

let package = Package(
    name: "Refs",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "Refs", path: "Sources/Refs"),
    ]
)
