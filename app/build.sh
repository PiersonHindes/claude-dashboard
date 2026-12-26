#!/bin/sh
# Builds the "Claude Dashboard" app so Spotlight can find it.
# Run it again if you move this folder:  sh ~/code/claude-dashboard/app/build.sh
set -e
here=$(cd "$(dirname "$0")" && pwd)
folder=$(dirname "$here")
app=${1:-"$HOME/Applications/Claude Dashboard.app"}
port=${2:-4777}
id=com.local.claude-dashboard

# Only ever replace an app that this script made.
if [ -e "$app" ] && [ "$(defaults read "$app/Contents/Info" CFBundleIdentifier 2>/dev/null)" != "$id" ]; then
  echo "Something else is already at $app, so nothing was changed." >&2
  exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/icon.iconset" "$(dirname "$app")"
sed -e "s|@FOLDER@|$folder|" -e "s|@PORT@|$port|" "$here/launcher.applescript" > "$work/launcher.applescript"
osacompile -s -o "$work/new.app" "$work/launcher.applescript"
osascript -l JavaScript "$here/icon.js" "$work/icon.iconset" > /dev/null
iconutil -c icns "$work/icon.iconset" -o "$work/new.app/Contents/Resources/applet.icns"
rm -f "$work/new.app/Contents/Resources/Assets.car"
plutil -remove CFBundleIconName "$work/new.app/Contents/Info.plist" 2>/dev/null || true
plutil -replace CFBundleIdentifier -string "$id" "$work/new.app/Contents/Info.plist"

# The small helper inside it that shows notifications. It has no Dock icon.
helper="$work/new.app/Contents/Resources/Notifier.app"
sed -e "s|@PORT@|$port|" "$here/notifier.applescript" > "$work/notifier.applescript"
osacompile -o "$helper" "$work/notifier.applescript"
cp "$work/new.app/Contents/Resources/applet.icns" "$helper/Contents/Resources/applet.icns"
rm -f "$helper/Contents/Resources/Assets.car"
plutil -remove CFBundleIconName "$helper/Contents/Info.plist" 2>/dev/null || true
plutil -replace CFBundleIdentifier -string "$id.notifier" "$helper/Contents/Info.plist"
plutil -replace CFBundleName -string "Claude Dashboard" "$helper/Contents/Info.plist"
plutil -replace LSUIElement -bool true "$helper/Contents/Info.plist"
codesign --force --sign - "$helper" 2>/dev/null

codesign --force --sign - "$work/new.app" 2>/dev/null
rm -rf "$app"
mv "$work/new.app" "$app"
mdimport "$app" 2>/dev/null || true
echo "Ready: $app"
