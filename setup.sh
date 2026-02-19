#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLIST_NAME="com.user.sleep-notifier.plist"
PLIST_SRC="$SCRIPT_DIR/$PLIST_NAME"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
PLIST_DEST="$LAUNCH_AGENTS_DIR/$PLIST_NAME"
CONFIG="$SCRIPT_DIR/config.json"

echo "=== sleep-notifier 설치 ==="
echo ""

# config.json에 실제 Webhook URL이 설정됐는지 확인
if grep -q "YOUR/WEBHOOK/URL" "$CONFIG"; then
  echo "⚠️  config.json에 Slack Webhook URL을 먼저 설정해 주세요."
  echo ""
  echo "  1. https://api.slack.com/apps 에서 앱을 만들고"
  echo "     'Incoming Webhooks'를 활성화한 뒤 URL을 복사합니다."
  echo "  2. $CONFIG 파일을 열어"
  echo "     \"slack_webhook_url\" 값을 실제 URL로 바꿔 주세요."
  echo ""
  read -rp "지금 바로 URL을 입력하시겠습니까? (y/N) " yn
  if [[ "${yn,,}" == "y" ]]; then
    read -rp "Slack Webhook URL: " webhook_url
    # macOS sed는 -i '' 필요
    sed -i '' "s|https://hooks.slack.com/services/YOUR/WEBHOOK/URL|$webhook_url|" "$CONFIG"
    echo "URL이 저장됐습니다."
  else
    echo "설치를 중단합니다. URL 설정 후 다시 실행해 주세요."
    exit 1
  fi
fi

echo ""
echo "1) PyObjC 설치 확인..."
if ! python3 -c "import objc" 2>/dev/null; then
  echo "   PyObjC가 없습니다. 설치 중..."
  pip3 install --user pyobjc-framework-Cocoa
else
  echo "   PyObjC OK"
fi

echo ""
echo "2) LaunchAgents 디렉터리 확인..."
mkdir -p "$LAUNCH_AGENTS_DIR"

echo ""
echo "3) plist 복사..."
# 기존에 로드된 경우 언로드 후 교체
if launchctl list | grep -q "com.user.sleep-notifier" 2>/dev/null; then
  echo "   기존 서비스 언로드 중..."
  launchctl unload "$PLIST_DEST" 2>/dev/null || true
fi
cp "$PLIST_SRC" "$PLIST_DEST"
echo "   복사 완료: $PLIST_DEST"

echo ""
echo "4) sudo 권한 설정 (pmset disablesleep)..."
SUDOERS_FILE="/etc/sudoers.d/sleep-notifier"
SUDOERS_RULE="$(whoami) ALL=(ALL) NOPASSWD: /usr/bin/pmset disablesleep *"
if sudo test -f "$SUDOERS_FILE" 2>/dev/null && sudo grep -q "sleep-notifier" "$SUDOERS_FILE" 2>/dev/null; then
  echo "   이미 설정됨"
else
  echo "   관리자 암호를 입력해 주세요 (최초 1회만)."
  echo "$SUDOERS_RULE" | sudo tee "$SUDOERS_FILE" > /dev/null
  sudo chmod 440 "$SUDOERS_FILE"
  echo "   완료: $SUDOERS_FILE"
fi

echo ""
echo "5) LaunchAgent 로드..."
launchctl load "$PLIST_DEST"
echo "   로드 완료"

echo ""
echo "=== 설치 완료 ==="
echo ""
echo "실행 확인:"
echo "  launchctl list | grep sleep-notifier"
echo ""
echo "로그 확인:"
echo "  tail -f ~/Library/Logs/sleep-notifier.log"
echo ""
echo "서비스 중지:"
echo "  launchctl unload ~/Library/LaunchAgents/$PLIST_NAME"
echo ""
echo "서비스 재시작:"
echo "  launchctl unload ~/Library/LaunchAgents/$PLIST_NAME"
echo "  launchctl load   ~/Library/LaunchAgents/$PLIST_NAME"
