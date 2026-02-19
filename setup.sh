#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLIST_NAME="net.sunho.sleep-manager.plist"
PLIST_SRC="$SCRIPT_DIR/$PLIST_NAME"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
PLIST_DEST="$LAUNCH_AGENTS_DIR/$PLIST_NAME"
CONFIG="$SCRIPT_DIR/config.json"

echo "=== Sunho Sleep Manager Setup ==="
echo ""

# Check that a real Slack Webhook URL has been set (optional — app works without it)
if grep -q "YOUR/WEBHOOK/URL" "$CONFIG"; then
  echo "ℹ️  Slack Webhook URL is not set. Slack notifications will be disabled."
  echo "   To enable: edit $CONFIG and set \"slack_webhook_url\"."
  echo ""
  read -rp "Enter the URL now? (leave blank to skip) " webhook_url
  if [[ -n "$webhook_url" ]]; then
    sed -i '' "s|https://hooks.slack.com/services/YOUR/WEBHOOK/URL|$webhook_url|" "$CONFIG"
    echo "URL saved."
  else
    # Clear the placeholder so the app doesn't treat it as a real URL
    sed -i '' "s|https://hooks.slack.com/services/YOUR/WEBHOOK/URL||" "$CONFIG"
    echo "Skipped. Continuing without Slack notifications."
  fi
  echo ""
fi

echo ""
echo "1) Checking PyObjC..."
if ! python3 -c "import objc" 2>/dev/null; then
  echo "   PyObjC not found. Installing..."
  pip3 install --user pyobjc-framework-Cocoa
else
  echo "   PyObjC OK"
fi
if ! python3 -c "import AVFoundation" 2>/dev/null; then
  echo "   AVFoundation not found. Installing..."
  pip3 install --user pyobjc-framework-AVFoundation
else
  echo "   AVFoundation OK"
fi

echo ""
echo "2) Checking LaunchAgents directory..."
mkdir -p "$LAUNCH_AGENTS_DIR"

echo ""
echo "3) Installing plist..."
# Unload existing service before replacing
if launchctl list | grep -q "net.sunho.sleep-manager" 2>/dev/null; then
  echo "   Unloading existing service..."
  launchctl unload "$PLIST_DEST" 2>/dev/null || true
fi
cp "$PLIST_SRC" "$PLIST_DEST"
echo "   Installed: $PLIST_DEST"

echo ""
echo "4) Configuring passwordless sudo for pmset disablesleep..."
SUDOERS_FILE="/etc/sudoers.d/sleep-manager"
SUDOERS_RULE="$(whoami) ALL=(ALL) NOPASSWD: /usr/bin/pmset disablesleep *"
if sudo test -f "$SUDOERS_FILE" 2>/dev/null && sudo grep -qF "pmset disablesleep" "$SUDOERS_FILE" 2>/dev/null; then
  echo "   Already configured."
else
  echo "   Enter your admin password (one time only)."
  echo "$SUDOERS_RULE" | sudo tee "$SUDOERS_FILE" > /dev/null
  sudo chmod 440 "$SUDOERS_FILE"
  echo "   Done: $SUDOERS_FILE"
fi

echo ""
echo "5) Loading LaunchAgent..."
launchctl load "$PLIST_DEST"
echo "   Loaded."

echo ""
echo "=== Sunho Sleep Manager setup complete ==="
echo ""
echo "Check status:  launchctl list | grep sleep-manager"
echo "Live logs:     tail -f ~/Library/Logs/sleep-manager.log"
echo "Stop:          launchctl unload ~/Library/LaunchAgents/$PLIST_NAME"
echo "Restart:       launchctl unload ~/Library/LaunchAgents/$PLIST_NAME && launchctl load ~/Library/LaunchAgents/$PLIST_NAME"
