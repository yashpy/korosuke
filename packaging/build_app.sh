#!/bin/zsh
# Build Korosuke.app (and optionally install it to /Applications).
#   packaging/build_app.sh            -> dist/Korosuke.app
#   packaging/build_app.sh --install  -> also copies to /Applications
set -euo pipefail
PROJECT="${0:A:h:h}"
APP="$HOME/Library/Application Support/Korosuke/build/Korosuke.app"  # outside Desktop: iCloud/Finder metadata breaks codesign
PY="$PROJECT/.venv/bin/python"
[[ -x "$PY" ]] || { echo "No .venv found. Run: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }

RUNTIME="$HOME/Library/Application Support/Korosuke/runtime"

# --update: copy new code into the installed app's runtime and restart it, WITHOUT rebuilding/re-signing
# the app — so macOS keeps its permissions (Accessibility is tied to the exact signature).
if [[ "${1:-}" == "--update" ]]; then
  [[ -d /Applications/Korosuke.app ]] || { echo "Korosuke.app isn't installed yet: run with --install first."; exit 1; }
  echo "• updating code in $RUNTIME"
  rsync -a --delete --exclude dist --exclude .pytest_cache --exclude tests --exclude __pycache__ "$PROJECT/" "$RUNTIME/"
  pkill -f "Korosuke.app/Contents/MacOS/Korosuke" 2>/dev/null || true
  sleep 2
  if [[ "${__CFBundleIdentifier:-}" == *claude* ]]; then
    # Launched from inside another app, macOS would charge Korosuke's permissions to that app.
    echo "Updated. Now open Korosuke yourself from the Dock (so macOS applies Korosuke's own permissions)."
  else
    open -a Korosuke
    echo "Updated and restarted Korosuke (permissions kept)."
  fi
  exit 0
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

echo "• compiling launcher"
swiftc -O "$PROJECT/packaging/launcher.swift" -o "$APP/Contents/MacOS/Korosuke"

echo "• icon"
"$PY" "$PROJECT/packaging/make_icon.py" "$APP/Contents/Resources/Korosuke.icns"

echo "• Info.plist"
"$PY" - "$APP/Contents/Info.plist" <<'PYEOF'
import plistlib, sys
desc = "Korosuke needs this to {}."
plistlib.dump({
    "CFBundleName": "Korosuke", "CFBundleDisplayName": "Korosuke",
    "CFBundleIdentifier": "com.korosuke.agent", "CFBundleExecutable": "Korosuke",
    "CFBundleIconFile": "Korosuke", "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1",
    "LSMinimumSystemVersion": "13.0", "LSUIElement": False, "NSHighResolutionCapable": True,
    "NSMicrophoneUsageDescription": desc.format("hear your voice commands while you hold the talk key"),
    "NSAppleEventsUsageDescription": desc.format("open apps, draft emails, paste text and send messages you confirm"),
    "NSContactsUsageDescription": desc.format("find the phone numbers and emails of people you name"),
    "NSCalendarsUsageDescription": desc.format("tell you about your meetings"),
    "NSCalendarsFullAccessUsageDescription": desc.format("tell you about your meetings"),
}, open(sys.argv[1], "wb"))
PYEOF
# The app runs from a copy outside Desktop/Documents (macOS blocks apps from reading those without extra permission).
if [[ "${1:-}" == "--install" ]]; then
  echo "• copying code + environment to $RUNTIME"
  mkdir -p "$RUNTIME"
  rsync -a --delete --exclude dist --exclude .pytest_cache --exclude tests --exclude __pycache__ "$PROJECT/" "$RUNTIME/"
  echo "$RUNTIME" > "$APP/Contents/Resources/project_path.txt"
else
  echo "$PROJECT" > "$APP/Contents/Resources/project_path.txt"
fi

echo "• signing (ad-hoc)"
xattr -cr "$APP"  # Desktop/iCloud adds Finder metadata that codesign rejects
codesign --force --deep --sign - --identifier com.korosuke.agent "$APP"

if [[ "${1:-}" == "--install" ]]; then
  echo "• installing to /Applications"
  pkill -f "Korosuke.app/Contents/MacOS/Korosuke" 2>/dev/null || true
  rm -rf /Applications/Korosuke.app
  ditto --noextattr --norsrc "$APP" /Applications/Korosuke.app
  xattr -cr /Applications/Korosuke.app
  codesign --force --deep --sign - --identifier com.korosuke.agent /Applications/Korosuke.app
  echo "Installed: /Applications/Korosuke.app"
else
  echo "Built: $APP"
fi
