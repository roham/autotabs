#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ITERM_SCRIPTS="$HOME/Library/Application Support/iTerm2/Scripts"
AUTOLAUNCH="$ITERM_SCRIPTS/AutoLaunch"

echo "autotabs — iTerm2 smart tab manager"
echo "====================================="
echo ""

# 1. Create AutoLaunch dir
mkdir -p "$AUTOLAUNCH"
echo "[ok] AutoLaunch directory: $AUTOLAUNCH"

# 2. Symlink the script
TARGET="$AUTOLAUNCH/autotabs.py"
if [ -L "$TARGET" ] || [ -f "$TARGET" ]; then
    rm "$TARGET"
    echo "[ok] Removed old install"
fi
ln -s "$SCRIPT_DIR/autotabs.py" "$TARGET"
echo "[ok] Symlinked → $TARGET"

# 3. Reminder
echo ""
echo "Next steps:"
echo "  1. iTerm2 > Settings > General > Magic > check 'Enable Python API'"
echo "  2. Restart iTerm2"
echo "  3. Tabs will show colored badges: ⚠ INPUT / ⚡ ACTIVE / ● READY / ○ IDLE"
echo ""
echo "Optional: bind a key to toggle auto-sort"
echo "  iTerm2 > Settings > Keys > add shortcut > Action: 'Invoke Script Function'"
echo "  Function: autotabs_toggle_reorder()"
echo ""
echo "Config: edit the top of autotabs.py to change behavior"
echo "  AUTO_REORDER = True   ← tabs auto-sort by priority"
echo "  POLL_INTERVAL = 1.5   ← scan frequency (seconds)"
echo ""
