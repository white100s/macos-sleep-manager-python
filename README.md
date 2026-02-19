# sleep-notifier

macOS 노트북 덮개 열기/닫기를 감지해 Slack으로 알림을 보내는 메뉴바 앱.

## 기능

- **덮개 닫힘 / 열림 → Slack 알림** (Incoming Webhook)
- **메뉴바 아이콘**으로 Sleep 차단/허용 토글
  - 💤 Sleep 허용 중
  - 🔒 Sleep 차단 중 (`pmset disablesleep 1`)
- 로그인 시 자동 실행 (LaunchAgent)

## 요구사항

- macOS 12 Monterey 이상
- Python 3 (macOS 기본 내장)
- PyObjC (`setup.sh`가 자동 설치)

## 설치

### 1. 저장소 클론

```bash
git clone https://github.com/<your-username>/sleep-notifier.git
cd sleep-notifier
```

### 2. Slack Webhook URL 설정

`config.json`을 열어 `slack_webhook_url` 값을 실제 URL로 교체합니다.

> Webhook URL 발급: <https://api.slack.com/apps> → 앱 생성 → Incoming Webhooks 활성화

```json
{
  "slack_webhook_url": "https://hooks.slack.com/services/XXX/YYY/ZZZ",
  "include_computer_name": true,
  "computer_name": "",
  "messages": {
    "sleep": ":zzz: *{computer_name}* 덮개가 닫혔습니다.",
    "wake": ":sunny: *{computer_name}* 덮개가 열렸습니다."
  }
}
```

`computer_name`을 비워 두면 `hostname`을 자동으로 사용합니다.

### 3. 설치 스크립트 실행

```bash
bash setup.sh
```

스크립트가 자동으로 처리하는 항목:
- PyObjC 설치 확인
- `~/Library/LaunchAgents/`에 plist 등록
- `sudo pmset` 권한을 `/etc/sudoers.d/sleep-notifier`에 추가 (최초 1회 관리자 암호 입력)

## 동작 확인

```bash
# 서비스 실행 확인
launchctl list | grep sleep-notifier

# 실시간 로그
tail -f ~/Library/Logs/sleep-notifier.log
```

## 서비스 관리

```bash
PLIST=~/Library/LaunchAgents/com.user.sleep-notifier.plist

# 중지
launchctl unload "$PLIST"

# 재시작
launchctl unload "$PLIST" && launchctl load "$PLIST"
```

## 제거

```bash
launchctl unload ~/Library/LaunchAgents/com.user.sleep-notifier.plist
rm ~/Library/LaunchAgents/com.user.sleep-notifier.plist
sudo rm /etc/sudoers.d/sleep-notifier
```

## 파일 구조

```
sleep-notifier/
├── sleep_notifier.py              # 메인 스크립트
├── config.json                    # 설정 파일
├── com.user.sleep-notifier.plist  # LaunchAgent 설정
└── setup.sh                       # 설치 스크립트
```

## 주의사항

- `pmset disablesleep 1` 상태에서는 덮개를 닫아도 CPU가 동작합니다. 배터리 소모에 주의하세요.
- 앱 종료 전 메뉴바에서 **Sleep 허용하기**로 되돌려 주세요.

## 라이선스

MIT
