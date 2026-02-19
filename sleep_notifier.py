#!/usr/bin/env python3
"""
Sunho Sleep Manager
- Toggle sleep blocking via menu bar icon (SL)
- Send Slack notifications when the lid closes / opens (optional)
- Capture security photos when lid opens (60 shots, 1/sec)
- Remote HTTP control over Tailscale (GET /sleep?value=0|1, GET /status)
"""

import json
import math
import socket
import subprocess
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import objc
from Foundation import NSLocale, NSMakeRect, NSObject
from AppKit import (
    NSApplication,
    NSWorkspace,
    NSApplicationActivationPolicyAccessory,
    NSBezierPath,
    NSColor,
    NSImage,
    NSMenu,
    NSMenuItem,
    NSStatusBar,
    NSVariableStatusItemLength,
)
from AVFoundation import (
    AVCaptureDevice,
    AVCaptureDeviceInput,
    AVCapturePhotoOutput,
    AVCapturePhotoSettings,
    AVCaptureSession,
    AVCaptureSessionPresetPhoto,
    AVMediaTypeVideo,
)

SCRIPT_DIR = Path(__file__).parent.resolve()
CONFIG_PATH = SCRIPT_DIR / "config.json"
LOCALES_DIR = SCRIPT_DIR / "locales"
LOG_PATH = Path.home() / "Library" / "Logs" / "sleep-manager.log"
HISTORY_PATH = Path.home() / "Library" / "Logs" / "sleep-manager-history.jsonl"
CAPTURE_DIR = Path.home() / "Pictures" / "SunhoSleepManager"


# ── Logging ──────────────────────────────────────────────────────────────────

def log(message):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}\n"
    with open(LOG_PATH, "a") as f:
        f.write(line)
    print(line, end="")


# ── Event History ─────────────────────────────────────────────────────────────

def record_event(event_type: str):
    """Append a sleep/wake event to the JSONL history file."""
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {"event": event_type, "time": datetime.now().isoformat(timespec="seconds")}
    with open(HISTORY_PATH, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_history(n: int = 10) -> list:
    """Return the most recent n events in reverse-chronological order."""
    if not HISTORY_PATH.exists():
        return []
    try:
        lines = HISTORY_PATH.read_text().strip().splitlines()
        entries = [json.loads(line) for line in lines if line.strip()]
        return list(reversed(entries[-n:]))
    except Exception:
        return []


# ── Config ────────────────────────────────────────────────────────────────────

def load_config():
    with open(CONFIG_PATH, "r") as f:
        return json.load(f)


# ── i18n ────────────────────────────────────────────────────────────────────

_SUPPORTED_LANGS = {"en", "ko", "ja", "zh-Hans", "zh-Hant", "fr", "de", "es"}
_locale_strings: dict = {}


def detect_language() -> str:
    """Detect the macOS system language and return a supported language code. Defaults to 'en'."""
    try:
        preferred = NSLocale.preferredLanguages()
        if preferred:
            tag = str(preferred[0])
            if tag.startswith("zh-Hans"):
                return "zh-Hans"
            if tag.startswith("zh-Hant"):
                return "zh-Hant"
            lang = tag.split("-")[0]
            if lang in _SUPPORTED_LANGS:
                return lang
    except Exception as e:
        log(f"detect_language error: {e}")
    return "en"


def load_locale(lang: str = "") -> dict:
    """Load locales/{lang}.json, falling back to en.json if not found."""
    for candidate in (lang, "en"):
        path = LOCALES_DIR / f"{candidate}.json"
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception as e:
                log(f"load_locale({candidate}) error: {e}")
    return {}


def t(key: str) -> str:
    """Look up a locale string by key; returns the key itself if not found."""
    return _locale_strings.get(key, key)


def init_locale():
    """Determine language from config → auto-detect → 'en', then load strings."""
    global _locale_strings
    try:
        config = load_config()
        lang = config.get("language", "").strip()
    except Exception:
        lang = ""
    if not lang:
        lang = detect_language()
    _locale_strings = load_locale(lang)
    log(f"Locale: {lang} ({_locale_strings.get('language_name', lang)})")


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
    """Return the current disablesleep value. True = sleep is blocked."""
    try:
        result = subprocess.run(
            ["pmset", "-g"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.splitlines():
            lower = line.lower()
            if "disablesleep" in lower or "sleepdisabled" in lower:
                value = line.strip().split()[-1]
                return value == "1"
    except Exception as e:
        log(f"pmset -g error: {e}")
    return False


def set_disablesleep(value: int):
    """Run sudo pmset disablesleep {0|1}. Requires passwordless sudoers entry from setup.sh."""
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


# ── Clamshell Monitor ─────────────────────────────────────────────────────────

def get_clamshell_closed():
    """Return True if lid is closed, False if open, None if result is unavailable."""
    try:
        out = subprocess.check_output(
            ["ioreg", "-r", "-k", "AppleClamshellState", "-d", "3"],
            text=True, stderr=subprocess.DEVNULL, timeout=3,
        )
        for line in out.splitlines():
            if "AppleClamshellState" in line:
                return "Yes" in line
    except Exception:
        pass
    return None


def start_clamshell_monitor(observer):
    """Poll ioreg every second for lid state changes and fire sleep/wake events.

    NSWorkspace sleep/screen notifications are suppressed when disablesleep=1,
    so this is the only reliable way to detect lid close in that state.
    The observer's debounce prevents duplicate events when Workspace notifications
    also fire (i.e. when sleep is allowed).
    """
    prev_state = get_clamshell_closed()

    def _loop():
        nonlocal prev_state
        while True:
            time.sleep(1.0)
            curr = get_clamshell_closed()
            if curr is None or curr == prev_state:
                continue
            if curr:
                log("[clamshell] Lid closed")
                observer.onSleep_(None)
            else:
                log("[clamshell] Lid opened")
                observer.onWake_(None)
            prev_state = curr

    threading.Thread(target=_loop, daemon=True).start()


# ── Security Camera Capture ───────────────────────────────────────────────────

class _PhotoDelegate(NSObject):
    """AVCapturePhotoCaptureDelegate — collects JPEG data from one capture."""

    def init(self):
        self = objc.super(_PhotoDelegate, self).init()
        self._done = threading.Event()
        self._data = None
        return self

    def captureOutput_didFinishProcessingPhoto_error_(self, output, photo, error):
        if not error:
            self._data = photo.fileDataRepresentation()
        self._done.set()

    def wait(self, timeout=5.0):
        self._done.wait(timeout)
        return self._data


def capture_security_photos(count=60, interval=1.0):
    """Capture `count` photos from the built-in camera, one every `interval` seconds."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    save_dir = CAPTURE_DIR / ts
    save_dir.mkdir(parents=True, exist_ok=True)

    session = AVCaptureSession.alloc().init()
    session.setSessionPreset_(AVCaptureSessionPresetPhoto)

    device = AVCaptureDevice.defaultDeviceWithMediaType_(AVMediaTypeVideo)
    if not device:
        log("Security capture: no camera device found")
        return

    dev_input, err = AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
    if not dev_input:
        log(f"Security capture: camera input error: {err}")
        return

    if not session.canAddInput_(dev_input):
        log("Security capture: cannot add camera input (permission denied?)")
        return
    session.addInput_(dev_input)

    photo_out = AVCapturePhotoOutput.alloc().init()
    if not session.canAddOutput_(photo_out):
        log("Security capture: cannot add photo output")
        return
    session.addOutput_(photo_out)

    session.startRunning()
    time.sleep(1.5)  # Camera warm-up

    log(f"Security capture: start — {count} photos → {save_dir}")
    saved = 0
    for i in range(count):
        delegate = _PhotoDelegate.alloc().init()
        settings = AVCapturePhotoSettings.photoSettings()
        photo_out.capturePhotoWithSettings_delegate_(settings, delegate)

        data = delegate.wait(timeout=5.0)
        if data:
            path = save_dir / f"{i+1:03d}.jpg"
            path.write_bytes(bytes(data))
            saved += 1
        else:
            log(f"Security capture: frame {i+1} timed out")

        if i < count - 1:
            time.sleep(interval)

    session.stopRunning()
    log(f"Security capture: done — {saved}/{count} saved → {save_dir}")


# ── HTTP API Server ───────────────────────────────────────────────────────────

class SleepAPIHandler(BaseHTTPRequestHandler):
    """
    GET /status          → {"disablesleep": 0|1}
    GET /sleep?value=1   → pmset disablesleep 1
    GET /sleep?value=0   → pmset disablesleep 0
    """

    def _json(self, code: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    def _check_token(self) -> bool:
        config = load_config()
        token = config.get("api_token", "")
        if not token:
            return True
        return self.headers.get("X-Token") == token

    def do_GET(self):
        if not self._check_token():
            self._json(401, {"error": "unauthorized"})
            return

        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if parsed.path == "/status":
            state = get_disablesleep_state()
            self._json(200, {"disablesleep": 1 if state else 0})

        elif parsed.path == "/sleep":
            if "value" not in params:
                self._json(400, {"error": "missing ?value=0|1"})
                return
            raw = params["value"][0]
            if raw not in ("0", "1"):
                self._json(400, {"error": "value must be 0 or 1"})
                return
            value = int(raw)
            set_disablesleep(value)
            log(f"[API] disablesleep → {value} (from {self.client_address[0]})")
            self._json(200, {"disablesleep": value})

        else:
            self._json(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        log(f"[API] {self.client_address[0]} {fmt % args}")


def start_api_server(port: int):
    """Start the HTTP API server in the current thread."""
    server = HTTPServer(("", port), SleepAPIHandler)
    log(f"[API] Listening on port {port}")
    server.serve_forever()


# ── Menu Bar Icon ─────────────────────────────────────────────────────────────

def _make_laptop_image(locked: bool):
    """Create a laptop silhouette menu bar image (template image, adapts to dark/light mode).

    locked=False: laptop outline only
    locked=True : laptop outline + prohibition circle/slash overlay
    """
    width, height = 22.0, 18.0
    image = NSImage.alloc().initWithSize_((width, height))
    image.lockFocus()

    NSColor.blackColor().set()

    # Screen (lid) — thin stroked outline; hollow so bolt inside is prominent
    screen = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        NSMakeRect(3.5, 6, 15, 10), 1.0, 1.0
    )
    screen.setLineWidth_(0.8)
    screen.stroke()

    # Keyboard base — thin stroked rect (wireframe, keeps visual weight light)
    base = NSBezierPath.bezierPathWithRect_(NSMakeRect(2.5, 3.5, 17, 2.5))
    base.setLineWidth_(0.8)
    base.stroke()

    # Bottom foot — single horizontal line
    foot = NSBezierPath.bezierPath()
    foot.moveToPoint_((1.5, 3.0))
    foot.lineToPoint_((20.5, 3.0))
    foot.setLineWidth_(1.2)
    foot.stroke()

    if locked:
        # Lightning bolt (⚡) — filled polygon, centered on icon
        # 7-point path derived from standard bolt outline:
        #   top-left → mid-left → step-right → bottom-tip
        #   → right-up → step-left → top-right
        # x: 7..15  y: 3..16  (≈8 px wide, 13 px tall, centred at x=11)
        bolt = NSBezierPath.bezierPath()
        for i, pt in enumerate([
            (12.0, 16.0),   # top-left
            ( 8.0,  9.5),   # mid-left
            (11.5,  9.5),   # step right
            ( 7.0,  3.0),   # bottom tip
            (14.0, 11.0),   # right side, going back up
            (10.5, 11.0),   # step left
            (15.0, 16.0),   # top-right
        ]):
            bolt.moveToPoint_(pt) if i == 0 else bolt.lineToPoint_(pt)
        bolt.closePath()
        bolt.fill()

    image.unlockFocus()
    image.setTemplate_(True)
    return image


# ── Sleep/Wake Observer ───────────────────────────────────────────────────────

class SleepWakeObserver(NSObject):
    def init(self):
        self = objc.super(SleepWakeObserver, self).init()
        self._last_sleep = 0.0
        self._last_wake = 0.0
        return self

    @objc.python_method
    def _debounce(self, attr: str, window: float = 5.0) -> bool:
        """Return True if this event should be processed (debounce duplicates)."""
        now = time.monotonic()
        if now - getattr(self, attr) < window:
            return False
        setattr(self, attr, now)
        return True

    def _format_message(self, event_key):
        config = load_config()
        template = config.get("messages", {}).get(event_key, "") or t(f"slack_{event_key}")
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

    def _notify_slack(self, event_key):
        config = load_config()
        webhook_url = config.get("slack_webhook_url", "").strip()
        if not webhook_url:
            log("Slack skipped (no webhook URL configured)")
            return
        send_slack(webhook_url, self._format_message(event_key))

    def onSleep_(self, notification):
        if not self._debounce("_last_sleep"):
            return
        log("Sleep event detected")
        record_event("sleep")
        try:
            self._notify_slack("sleep")
        except Exception as e:
            log(f"Error handling sleep event: {e}")

    def onWake_(self, notification):
        if not self._debounce("_last_wake"):
            return
        log("Wake event detected")
        record_event("wake")
        try:
            self._notify_slack("wake")
        except Exception as e:
            log(f"Error handling wake event: {e}")
        # Security camera capture in background
        threading.Thread(
            target=capture_security_photos, args=(60, 1.0), daemon=True
        ).start()


# ── Menu Bar AppDelegate ──────────────────────────────────────────────────────

class AppDelegate(NSObject):
    def setup(self):
        # Register Sleep/Wake event listeners via block-based API (reliable in PyObjC 12)
        self.observer = SleepWakeObserver.alloc().init()
        start_clamshell_monitor(self.observer)
        nc = NSWorkspace.sharedWorkspace().notificationCenter()

        # NSWorkspaceWillSleepNotification  — system sleep (lid close when sleep allowed)
        # NSWorkspaceScreensDidSleepNotification — screen off (lid close when sleep blocked)
        # Both go through debounce so no duplicate events are fired.
        self._nc_tokens = [
            nc.addObserverForName_object_queue_usingBlock_(
                "NSWorkspaceWillSleepNotification", None, None,
                lambda n: self.observer.onSleep_(n),
            ),
            nc.addObserverForName_object_queue_usingBlock_(
                "NSWorkspaceDidWakeNotification", None, None,
                lambda n: self.observer.onWake_(n),
            ),
            nc.addObserverForName_object_queue_usingBlock_(
                "NSWorkspaceScreensDidSleepNotification", None, None,
                lambda n: self.observer.onSleep_(n),
            ),
            nc.addObserverForName_object_queue_usingBlock_(
                "NSWorkspaceScreensDidWakeNotification", None, None,
                lambda n: self.observer.onWake_(n),
            ),
        ]

        # Set up menu bar icon
        self._setup_menu_bar()
        log("Sunho Sleep Manager running")

    def _setup_menu_bar(self):
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSVariableStatusItemLength
        )
        self._sl_image_normal = _make_laptop_image(locked=False)
        self._sl_image_locked = _make_laptop_image(locked=True)
        self.status_item.button().setImagePosition_(2)  # NSImageOnly

        menu = NSMenu.alloc().init()

        # Status label (non-clickable)
        self.status_label = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            t("status_checking"), None, ""
        )
        self.status_label.setEnabled_(False)
        menu.addItem_(self.status_label)

        # pmset disablesleep raw value (non-clickable)
        self.pmset_label = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "  pmset disablesleep: …", None, ""
        )
        self.pmset_label.setEnabled_(False)
        menu.addItem_(self.pmset_label)

        menu.addItem_(NSMenuItem.separatorItem())

        # Toggle button
        self.toggle_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "toggleSleep:", ""
        )
        self.toggle_item.setTarget_(self)
        menu.addItem_(self.toggle_item)

        menu.addItem_(NSMenuItem.separatorItem())

        # History header
        history_header = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            t("recent_history"), None, ""
        )
        history_header.setEnabled_(False)
        menu.addItem_(history_header)

        self.history_items = []
        for _ in range(10):
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("", None, "")
            item.setEnabled_(False)
            item.setHidden_(True)
            menu.addItem_(item)
            self.history_items.append(item)

        menu.addItem_(NSMenuItem.separatorItem())

        # Open Logs
        open_logs_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "Open Logs", "openLogs:", ""
        )
        open_logs_item.setTarget_(self)
        menu.addItem_(open_logs_item)

        # Open Config
        open_config_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "Open Config", "openConfig:", ""
        )
        open_config_item.setTarget_(self)
        menu.addItem_(open_config_item)

        # Open Captures
        open_captures_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "Open Captures", "openCaptures:", ""
        )
        open_captures_item.setTarget_(self)
        menu.addItem_(open_captures_item)

        menu.addItem_(NSMenuItem.separatorItem())

        # Quit
        quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            t("quit"), "terminate:", ""
        )
        quit_item.setTarget_(NSApplication.sharedApplication())
        menu.addItem_(quit_item)

        menu.setDelegate_(self)
        self.status_item.setMenu_(menu)
        self._update_ui()

    def _update_ui(self):
        disabled = get_disablesleep_state()
        value = 1 if disabled else 0
        if disabled:
            self.status_item.button().setImage_(self._sl_image_locked)
            self.status_label.setTitle_(t("sleep_blocked"))
            self.toggle_item.setTitle_(t("allow_sleep"))
        else:
            self.status_item.button().setImage_(self._sl_image_normal)
            self.status_label.setTitle_(t("sleep_allowed"))
            self.toggle_item.setTitle_(t("block_sleep"))
        self.pmset_label.setTitle_(f"  pmset disablesleep: {value}")

    def menuWillOpen_(self, menu):
        self._update_ui()
        self._refresh_history()

    def _refresh_history(self):
        icons = {"sleep": "💤", "wake": "☀️"}
        entries = load_history(len(self.history_items))
        for i, item in enumerate(self.history_items):
            if i < len(entries):
                e = entries[i]
                label = f"  {icons.get(e['event'], '?')} {e['time']}"
                item.setTitle_(label)
                item.setHidden_(False)
            else:
                item.setHidden_(True)

    def toggleSleep_(self, sender):
        disabled = get_disablesleep_state()
        set_disablesleep(0 if disabled else 1)
        self._update_ui()

    def openLogs_(self, sender):
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        LOG_PATH.touch(exist_ok=True)
        subprocess.run(["open", str(LOG_PATH)])

    def openConfig_(self, sender):
        subprocess.run(["open", str(CONFIG_PATH)])

    def openCaptures_(self, sender):
        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(CAPTURE_DIR)])


# ── Entry Point ───────────────────────────────────────────────────────────────

def main():
    log("Sunho Sleep Manager starting up")

    try:
        config = load_config()
    except Exception as e:
        log(f"ERROR: failed to load config.json: {e}")
        return

    webhook_url = config.get("slack_webhook_url", "").strip()
    if not webhook_url:
        log("Slack webhook not configured — notifications disabled")

    init_locale()

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # Hide from Dock

    # Start HTTP API server in a background thread
    api_port = config.get("api_port", 8765)
    api_thread = threading.Thread(target=start_api_server, args=(api_port,), daemon=True)
    api_thread.start()

    delegate = AppDelegate.alloc().init()
    app.setDelegate_(delegate)
    delegate.setup()

    app.run()


if __name__ == "__main__":
    main()
