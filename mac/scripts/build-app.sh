#!/bin/sh
# Build refs.app from the Swift package: a release binary, the bundle around
# it, the icon, and an ad-hoc signature (enough to run on this Mac).
#
#   scripts/build-app.sh            build mac/build/refs.app
#   scripts/build-app.sh --install  also copy it to /Applications
#
# Needs only the Command Line Tools (xcode-select --install); Xcode is not required.
set -eu
cd "$(dirname "$0")/.."

swift build -c release
bin="$(swift build -c release --show-bin-path)/Refs"

app="build/refs.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$bin" "$app/Contents/MacOS/refs"

# The icon, drawn from the favicon's outlines.
iconset="build/refs.iconset"
rm -rf "$iconset"
swift scripts/make-icon.swift "$iconset"
iconutil -c icns "$iconset" -o "$app/Contents/Resources/refs.icns"
rm -rf "$iconset"

version="$(sed -n 's/^version = "\(.*\)"/\1/p' ../pyproject.toml | head -1)"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>refs</string>
  <key>CFBundleDisplayName</key><string>refs</string>
  <key>CFBundleIdentifier</key><string>com.williamradaic.refs.mac</string>
  <key>CFBundleExecutable</key><string>refs</string>
  <key>CFBundleIconFile</key><string>refs</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${version:-0.1.0}</string>
  <key>CFBundleVersion</key><string>${version:-0.1.0}</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSSupportsAutomaticTermination</key><false/>
  <key>NSHumanReadableCopyright</key><string>MIT License</string>
  <!-- refs://search?q=… and refs://add?thing=… (Raycast, scripts). -->
  <key>CFBundleURLTypes</key>
  <array><dict>
    <key>CFBundleURLName</key><string>com.williamradaic.refs.mac</string>
    <key>CFBundleURLSchemes</key><array><string>refs</string></array>
  </dict></array>
  <!-- A PDF dropped on the Dock icon is added to the library. Never the default app for PDFs. -->
  <key>CFBundleDocumentTypes</key>
  <array><dict>
    <key>CFBundleTypeName</key><string>PDF</string>
    <key>CFBundleTypeRole</key><string>Viewer</string>
    <key>LSHandlerRank</key><string>None</string>
    <key>LSItemContentTypes</key><array><string>com.adobe.pdf</string></array>
  </dict></array>
  <!-- The engine is on this Mac, over plain HTTP. -->
  <key>NSAppTransportSecurity</key>
  <dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST

codesign --force --sign - "$app" >/dev/null 2>&1
echo "built $app ($(du -sh "$app" | cut -f1))"

if [ "${1:-}" = "--install" ]; then
  rm -rf /Applications/refs.app
  cp -R "$app" /Applications/refs.app
  echo "installed /Applications/refs.app"
fi
