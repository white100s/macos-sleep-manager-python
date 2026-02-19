#!/usr/bin/env python3
"""
macOS Sleep/Wake Slack Notifier + Sleep Toggle
- 메뉴바 아이콘으로 Sleep 차단/허용 토글
- 덮개 닫힘/열림 시 Slack 알림
"""

import json
import socket
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path

import objc
from Foundation import NSObject, NSWorkspace
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSMenu,
    NSMenuItem,
    NSStatusBar,
    NSVariableStatusItemLength,
)

SCRIPT_DIR = Path(__file__).parent.resolve()
CONFIG_PATH = SCRIPT_DIR / "config.json"
LOG_PATH = Path.home() / "Library" / "Logs" / "sleep-notifier.log"


# ── 로그 ────────────────────────────────────────────────────────────────────

def log(message):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}\n"
    with open(LOG_PATH, "a") as f:
        f.write(line)
    print(line, end="")


# ── 설정 ────────────────────────────────────────────────────────────────────

def load_config():
    with open(CONFIG_PATH, "r") as f:
        return json.load(f)


# ── Slack ────────────────────────────────────────────────────────────────────

def send_slack(webhook_url, text):
    payload = json.dumps({"text": text}).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            log(f"Slack response: {resp.status}")
    except Exception as e:
        log(f"Slack send error: {e}")


# ── pmset ────────────────────────────────────────────────────────────────────

def get_disablesleep_state() -> bool:
    """현재 disablesleep 값을 반환. True = 차단 중."""
    try:
        result = subprocess.run(
            ["pmset", "-g"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.splitlines():
            if "disablesleep" in line:
                value = line.strip().split()[-1]
                return value == "1"
    except Exception as e:
        log(f"pmset -g error: {e}")
    return False


def set_disablesleep(value: int):
    """sudo pmset disablesleep {0|1} 실행. setup.sh에서 sudoers 설정 필요."""
    try:
        result = subprocess.run(
            ["sudo", "pmset", "disablesleep", str(value)],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            log(f"pmset disablesleep {value} OK")
        else:
            log(f"pmset disablesleep {value} failed: {result.stderr.strip()}")
    except Exception as e:
        log(f"pmset set error: {e}")


# ── Sleep/Wake 감지 ──────────────────────────────────────────────────────────

class SleepWakeObserver(NSObject):
    def init(self):
        self = objc.super(SleepWakeObserver, self).init()
        return self

    def _format_message(self, event_key):
        config = load_config()
        template = config["messages"][event_key]
        if config.get("include_computer_name", True):
            name = config.get("computer_name") or socket.gethostname()
            template = template.replace("{computer_name}", name)
        else:
            template = (
                template
                .replace(" ({computer_name})", "")
                .replace("{computer_name}", "")
            )
        return template

    def onSleep_(self, notification):
        log("Sleep event detected")
        try:
            config = load_config()
            send_slack(config["slack_webhook_url"], self._format_message("sleep"))
        except Exception as e:
            log(f"Error handling sleep event: {e}")

    def onWake_(self, notification):
        log("Wake event detected")
        try:
            config = load_config()
            send_slack(config["slack_webhook_url"], self._format_message("wake"))
        except Exception as e:
            log(f"Error handling wake event: {e}")


# ── 메뉴바 AppDelegate ───────────────────────────────────────────────────────

class AppDelegate(NSObject):
    def applicationDidFinishLaunching_(self, notification):
        # Sleep/Wake 이벤트 리스너 등록
        self.observer = SleepWakeObserver.alloc().init()
        nc = NSWorkspace.sharedWorkspace().notificationCenter()
        nc.addObserver_selector_name_object_(
            self.observer,
            objc.selector(self.observer.onSleep_, signature=b"v@:@"),
            "NSWorkspaceWillSleepNotification",
            None,
        )
        nc.addObserver_selector_name_object_(
            self.observer,
            objc.selector(self.observer.onWake_, signature=b"v@:@"),
            "NSWorkspaceDidWakeNotification",
            None,
        )

        # 메뉴바 아이콘 설정
        self._setup_menu_bar()
        log("sleep-notifier running")

    def _setup_menu_bar(self):
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSVariableStatusItemLength
        )

        menu = NSMenu.alloc().init()

        # 현재 상태 표시 (클릭 불가)
        self.status_label = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "상태 확인 중...", None, ""
        )
        self.status_label.setEnabled_(False)
        menu.addItem_(self.status_label)

        menu.addItem_(NSMenuItem.separatorItem())

        # 토글 버튼
        self.toggle_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "toggleSleep:", ""
        )
        self.toggle_item.setTarget_(self)
        menu.addItem_(self.toggle_item)

        menu.addItem_(NSMenuItem.separatorItem())

        # 종료
        quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "종료", "terminate:", ""
        )
        quit_item.setTarget_(NSApplication.sharedApplication())
        menu.addItem_(quit_item)

        self.status_item.setMenu_(menu)
        self._update_ui()

    def _update_ui(self):
        disabled = get_disablesleep_state()
        if disabled:
            self.status_item.setTitle_("🔒")
            self.status_label.setTitle_("Sleep 차단 중")
            self.toggle_item.setTitle_("Sleep 허용하기")
        else:
            self.status_item.setTitle_("💤")
            self.status_label.setTitle_("Sleep 허용 중")
            self.toggle_item.setTitle_("Sleep 차단하기")

    def toggleSleep_(self, sender):
        disabled = get_disablesleep_state()
        set_disablesleep(0 if disabled else 1)
        self._update_ui()


# ── 진입점 ──────────────────────────────────────────────────────────────────

def main():
    log("sleep-notifier starting up")

    try:
        config = load_config()
        if not config.get("slack_webhook_url"):
            log("ERROR: slack_webhook_url is not set in config.json")
            return
    except Exception as e:
        log(f"ERROR: failed to load config.json: {e}")
        return

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # Dock 숨김

    delegate = AppDelegate.alloc().init()
    app.setDelegate_(delegate)

    app.run()


if __name__ == "__main__":
    main()
