#!/bin/bash
# ── Uninstall Aedelgard Body (macOS) ─────────────────────────────────────────
# Double-click this in the mounted Aedelgard Body disk image.
#
# It does exactly four honest things, and nothing else:
#   1. stops the body if it is running   (a running app cannot be replaced)
#   2. disarms the login auto-start      (the LaunchAgent we armed at first run)
#   3. removes /Applications/Aedelgard Body.app
#   4. LEAVES YOUR MIND ALONE — and tells you where it is, in case you want it
#
# Your mind (memories, palace, config) lives at
#     ~/Library/Application Support/Aedelgard
# and is NEVER touched by this script. Delete it by hand if you truly mean to.

set -u

LABEL="com.millenion.aedelgard.body"
APP="/Applications/Aedelgard Body.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
MIND="$HOME/Library/Application Support/Aedelgard"

echo "Aedelgard Body — uninstall"
echo "──────────────────────────────────────────────"

# 1. stop the body (both the launchd job and any stray process)
echo "• stopping any running body…"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
launchctl unload -w "$PLIST" 2>/dev/null
pkill -f "Aedelgard Body.app/Contents/MacOS/aedelgard-body" 2>/dev/null
sleep 1

# 2. disarm login auto-start
echo "• disarming login auto-start…"
rm -f "$PLIST"

# 3. remove the app
if [ -d "$APP" ]; then
  echo "• removing $APP …"
  if rm -rf "$APP" 2>/dev/null; then
    echo "  removed."
  else
    echo "  ✗ could not remove it. Something is still holding it open."
    echo "    Quit Aedelgard Body from its menu-bar icon, then run this again."
  fi
else
  echo "• $APP was not present — nothing to remove."
fi

# 4. the mind is untouched, and named
echo "──────────────────────────────────────────────"
echo "Done. Your mind was NOT touched — it lives at:"
echo "    $MIND"
echo "Delete that folder by hand only if you truly mean to erase it."
echo
echo "You can close this window."
