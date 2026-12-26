#!/bin/bash
# Source-based RC launcher. No auto-installs; no credential inheritance.
set -euo pipefail
umask 077
unset CDPATH PYTHONPATH PYTHONHOME VIRTUAL_ENV
ROOT="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd "$ROOT"
[[ -f "$ROOT/.nova-rc-marker" && ! -L "$ROOT/.nova-rc-marker" ]] || { echo "Invalid RC root" >&2; exit 2; }
# Candidate root and critical sources must be owned by this user, not group/world writable.
for target in "$ROOT" "$ROOT/.nova-rc-marker" "$ROOT/nova_studio.py" "$ROOT/nova_studio.html" "$ROOT/nova_studio_runtime.py"; do
 [[ -e "$target" && ! -L "$target" ]] || { echo "Invalid RC source" >&2; exit 2; }
 [[ "$(/usr/bin/stat -f '%u' "$target")" == "$(/usr/bin/id -u)" ]] || { echo "Unexpected RC owner" >&2; exit 2; }
 mode="$(/usr/bin/stat -f '%Lp' "$target")"
 (( (8#$mode & 0022) == 0 )) || { echo "RC source is group/world writable" >&2; exit 2; }
done
# Refuse candidate state symlinks, never traverse them into the old project.
for entry in .rc-venv .env data logs private-rc .rc-qa semantic_memory.index semantic_memory.json; do
 [[ ! -L "$ROOT/$entry" ]] || { echo "RC refuses a symbolic link: $entry" >&2; exit 2; }
done
for directory in "$ROOT/data" "$ROOT/logs" "$ROOT/private-rc"; do
 if [[ -d "$directory" ]] && [[ -n "$(find "$directory" -type l -print -quit)" ]]; then
  echo "RC state contains a symbolic link; refusing startup." >&2; exit 2
 fi
done
export PATH="/Library/Frameworks/Python.framework/Versions/Current/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
python=""
for candidate in "$ROOT/.rc-venv/bin/python" /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 python3.13 python3.12 python3.11 python3; do
 if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -I -B -c 'import sys; import objc,AppKit,Foundation,WebKit,Speech,AVFoundation,Quartz,requests,tenacity,pydantic,dotenv; sys.exit(not ((3,11)<=sys.version_info<(3,15)))' >/dev/null 2>&1; then
  python="$(command -v "$candidate")"; break
 fi
done
if [[ -z "$python" ]]; then
 echo "NOVA RC: Python 3.11–3.14 и Studio dependencies не найдены. См. README-RC.md; автоматической установки нет." >&2
 if [[ "${1:-}" != "--check" ]]; then /usr/bin/osascript -e 'display alert "NOVA AI RC" message "Нужны Python и Studio-зависимости. См. README-RC.md; ничего автоматически не устанавливается."' >/dev/null 2>&1 || true; fi
 exit 2
fi
if [[ "${1:-}" == "--check" ]]; then
 "$python" -I -B -c 'import sys,platform;print("NOVA RC: dependencies verified",sys.version.split()[0],platform.machine(),sys.executable)'
 [[ -f nova_studio.py && -f nova_studio_runtime.py && -f nova_studio.html ]]
 exit 0
fi
storage="$ROOT/private-rc"
[[ ! -L "$storage" ]] || { echo "RC storage is a symlink" >&2; exit 2; }
mkdir -m 700 -p "$storage" "$storage/cache" "$storage/tmp"
chmod 700 "$storage" "$storage/cache" "$storage/tmp"
if [[ "${1:-}" == "--smoke" || "${1:-}" == "--smoke-watchdog" ]]; then
 watchdog=0; [[ "${1:-}" == "--smoke-watchdog" ]] && watchdog=1
 [[ ! -L "$ROOT/.rc-qa" ]] || exit 2
 mkdir -m 700 -p "$ROOT/.rc-qa"
 qa="$(mktemp -d "$ROOT/.rc-qa/smoke.XXXXXX")"
 mkdir -m 700 "$qa/store" "$qa/tmp"
 echo "NOVA RC synthetic smoke output: $qa"
 exec env -i HOME="$HOME" PATH="$PATH" LANG="en_US.UTF-8" NOVA_RC_MODE=1 NOVA_RC_SMOKE=1 NOVA_RC_SMOKE_WATCHDOG="$watchdog" NOVA_RC_SMOKE_OUTPUT="$qa" NOVA_RC_STORAGE="$qa/store" TMPDIR="$qa/tmp" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 "$python" -E -s -B nova_studio.py
fi
# HOME remains the normal OS account; app-specific private paths are explicit.
exec env -i HOME="$HOME" PATH="$PATH" LANG="en_US.UTF-8" NOVA_RC_MODE=1 NOVA_RC_STORAGE="$storage" XDG_CACHE_HOME="$storage/cache" HF_HOME="$storage/cache/huggingface" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TMPDIR="$storage/tmp" "$python" -E -s -B nova_studio.py
