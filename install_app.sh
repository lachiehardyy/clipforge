#!/bin/bash
# Creates ~/Applications/ClipForge.app: a normal Mac app that starts ClipForge (if needed) and opens it.
# Usage: bash install_app.sh <path to ClipForge folder> <port>
APPDIR="$1"; PORT="${2:-8765}"
DEST="${APP_DEST:-$HOME/Applications}/ClipForge.app"
rm -rf "$DEST"
mkdir -p "$DEST/Contents/MacOS" "$DEST/Contents/Resources" || exit 1

cat > "$DEST/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>ClipForge</string>
  <key>CFBundleDisplayName</key><string>ClipForge</string>
  <key>CFBundleIdentifier</key><string>local.clipforge.launcher</string>
  <key>CFBundleExecutable</key><string>ClipForge</string>
  <key>CFBundleIconFile</key><string>ClipForge</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST

cat > "$DEST/Contents/MacOS/ClipForge" <<LAUNCHER
#!/bin/bash
# launcher-v2: hands off to launch.sh and returns at once, so macOS never reports the app as "not responding"
nohup /bin/bash "$APPDIR/launch.sh" "$PORT" >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
LAUNCHER
chmod +x "$DEST/Contents/MacOS/ClipForge"

# icon (Mac only; harmless if it fails)
if [ -f "$APPDIR/icon.png" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  SET="$(mktemp -d)/ClipForge.iconset"; mkdir -p "$SET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$APPDIR/icon.png" --out "$SET/icon_${s}x${s}.png" >/dev/null 2>&1
    sips -z $((s*2)) $((s*2)) "$APPDIR/icon.png" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null 2>&1
  done
  iconutil -c icns "$SET" -o "$DEST/Contents/Resources/ClipForge.icns" >/dev/null 2>&1
fi
touch "$DEST"
echo "$DEST"
