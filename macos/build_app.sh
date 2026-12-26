#!/bin/bash
# Build only a local source-based bundle; no installs, network or credentials.
set -euo pipefail
umask 077
ROOT="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
[[ "$(uname -s)" == Darwin ]] || { echo "macOS required" >&2; exit 2; }
[[ -f "$ROOT/.nova-rc-marker" && -f "$ROOT/nova_studio.py" && -f "$ROOT/nova_studio.html" ]] || { echo "NOVA source checkout required" >&2; exit 2; }
APP="$ROOT/NOVA AI RC3.app"
[[ ! -e "$APP" && ! -L "$APP" ]] || { echo "Existing app preserved: $APP" >&2; exit 2; }
[[ ! -L "$ROOT/macos/Info.plist" && ! -L "$ROOT/macos/launcher.sh" ]] || exit 2
/bin/mkdir -p "$APP/Contents/MacOS"
/bin/cp "$ROOT/macos/Info.plist" "$APP/Contents/Info.plist"
/bin/cp "$ROOT/macos/launcher.sh" "$APP/Contents/MacOS/nova"
/bin/chmod 700 "$APP/Contents/MacOS/nova"
/usr/bin/plutil -lint "$APP/Contents/Info.plist"
printf 'Built local unsigned bundle: %s\n' "$APP"
printf '%s\n' 'Next: run the bundle launcher with --check. No data copied.'
