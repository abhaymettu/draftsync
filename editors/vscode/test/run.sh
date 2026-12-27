#!/usr/bin/env bash
set -euo pipefail
extension=$(cd "$(dirname "$0")/.." && pwd -P)
: "${CODE:?Set CODE to the desktop VS Code executable}"
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
export DRAFTSYNC_TMP="$temp"
mkdir -p "$temp/user/User" "$temp/extensions"
cat > "$temp/user/User/settings.json" <<'JSON'
{"files.autoSave":"off","files.hotExit":"off","update.mode":"none",
 "telemetry.telemetryLevel":"off","workbench.startupEditor":"none","git.enabled":false,"chat.disableAIFeatures":true}
JSON
case $# in
  0)
    root="$temp/fixture"
    mkdir -p "$root/testdata" "$temp/bin"
    cp "$extension/test/host.js" "$temp/bin/draftsync"
    chmod +x "$temp/bin/draftsync"
    export PATH="$temp/bin:$PATH"
    unset DRAFTSYNC_CONTROL
    ;;
  4)
    root=$(realpath "$1")
    [[ -d "$root" && ! -e "$root/.vscode" && -d "$4" ]] || {
      echo "Use a disposable fixture without workspace settings and an existing control directory" >&2
      exit 2
    }
    export DRAFTSYNC_CONFIG="$2" DRAFTSYNC_INITIAL="$3" DRAFTSYNC_CONTROL="$4"
    ;;
  *) echo "Usage: $0 [ROOT CONFIG INITIAL.json CONTROL]" >&2; exit 2 ;;
esac
unset ELECTRON_RUN_AS_NODE VSCODE_IPC_HOOK_CLI WAYLAND_DISPLAY
# Run only with a disposable, trusted test fixture.
xvfb-run -a "$CODE" --no-sandbox --disable-gpu --disable-workspace-trust \
  --disable-extensions --skip-welcome --skip-release-notes --disable-updates \
  --user-data-dir="$temp/user" --extensions-dir="$temp/extensions" \
  --extensionDevelopmentPath="$extension" --extensionTestsPath="$extension/test/suite.js" \
  "$root"
test -f "$temp/passed"
echo "Draftsync VS Code integration passed"
