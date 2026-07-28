#!/usr/bin/env bash
# Build StockRatings.app — a double-clickable macOS wrapper around the app.
# Re-run this after moving the project directory.
set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$PROJECT_DIR/StockRatings.app"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>              <string>Stock Ratings</string>
    <key>CFBundleDisplayName</key>       <string>Stock Ratings</string>
    <key>CFBundleIdentifier</key>        <string>com.alarkins.stockratings</string>
    <key>CFBundleExecutable</key>        <string>StockRatings</string>
    <key>CFBundleIconFile</key>          <string>AppIcon</string>
    <key>CFBundlePackageType</key>       <string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>CFBundleVersion</key>           <string>1</string>
    <key>LSMinimumSystemVersion</key>    <string>11.0</string>
    <key>NSHighResolutionCapable</key>   <true/>
</dict>
</plist>
PLIST

# Launcher: points back at this project's venv
cat > "$APP/Contents/MacOS/StockRatings" <<LAUNCHER
#!/bin/bash
PROJECT_DIR="$PROJECT_DIR"
cd "\$PROJECT_DIR"
exec "\$PROJECT_DIR/.venv/bin/python" "\$PROJECT_DIR/desktop.py"
LAUNCHER
chmod +x "$APP/Contents/MacOS/StockRatings"

if [ -f "$PROJECT_DIR/assets/AppIcon.icns" ]; then
    cp "$PROJECT_DIR/assets/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
fi

# Ad-hoc sign so macOS treats it as a stable, consistent app
codesign --force --deep --sign - "$APP" 2>/dev/null || true

echo "Built $APP"
echo "Install with: cp -R \"$APP\" /Applications/"
