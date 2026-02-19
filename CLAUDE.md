# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A macOS menu bar app (Python + PyObjC) that:
- Detects lid close/open and sends Slack notifications via Incoming Webhook
- Provides a menu bar toggle (laptop icon, with prohibition overlay when blocked) to enable/disable sleep via `pmset disablesleep`
- Captures security photos (60 shots via AVFoundation) on lid-open when sleep is blocked
- Exposes a local HTTP API (default port 8765) for remote control over Tailscale

## Running the App

```bash
# Run directly (requires PyObjC)
python3 sleep_notifier.py

# Install as a login-item LaunchAgent (first-time setup)
bash setup.sh

# View live logs
tail -f ~/Library/Logs/sleep-manager.log
```

## Service Management

```bash
PLIST=~/Library/LaunchAgents/net.sunho.sleep-manager.plist

launchctl list | grep sleep-manager          # check status
launchctl unload "$PLIST" && launchctl load "$PLIST"  # restart
launchctl unload "$PLIST"                    # stop
```

## HTTP API

Endpoints on `0.0.0.0:<api_port>` (Tailscale internal use):

| Endpoint | Description |
|---|---|
| `GET /status` | Returns `{"disablesleep": 0\|1}` |
| `GET /sleep?value=1` | `pmset disablesleep 1` |
| `GET /sleep?value=0` | `pmset disablesleep 0` |

If `api_token` is set in `config.json`, requests must include `X-Token: <token>`.

## Architecture

Everything lives in `sleep_notifier.py`. Key layers:

- **`SleepWakeObserver` (NSObject)** — handles `onSleep_` / `onWake_` events. Subscribed to four NSWorkspace notifications (`WillSleep`, `DidWake`, `ScreensDidSleep`, `ScreensDidWake`) via block-based API. A 5-second debounce (`_debounce`) prevents duplicate events when multiple notifications fire for the same physical event.
- **Clamshell monitor** (`start_clamshell_monitor`) — background thread polling `ioreg -r -k AppleClamshellState` every second. This is the only reliable lid-detection path when `disablesleep 1` is active, since NSWorkspace sleep/screen notifications are suppressed in that state.
- **`AppDelegate` (NSObject)** — owns the status bar item, observer, and clamshell monitor thread. Menu renders current `pmset` state and last 10 events on open.
- **`SleepAPIHandler` (BaseHTTPRequestHandler)** — daemon thread HTTP server; thin wrapper around `get_disablesleep_state()` / `set_disablesleep()`.
- **`pmset` helpers** — `get_disablesleep_state()` parses `pmset -g` stdout; `set_disablesleep()` calls `sudo pmset disablesleep <0|1>` (password-free via `/etc/sudoers.d/sleep-manager`).
- **Security capture** — `capture_security_photos()` uses AVFoundation in a daemon thread on wake; saves JPEGs to `~/Pictures/SunhoSleepManager/<timestamp>/`.
- **i18n** — locale strings loaded from `locales/<lang>.json` at startup. Language resolved: `config.json` → macOS preferred language → `en`.
- **Config** — `config.json` is re-read on every event (no caching).

## Key Config Fields (`config.json`)

| Key | Default | Notes |
|---|---|---|
| `slack_webhook_url` | `""` | Slack Incoming Webhook URL; empty = notifications disabled |
| `include_computer_name` | `true` | Include hostname in Slack messages |
| `computer_name` | `""` | Empty = auto-detect via `socket.gethostname()` |
| `language` | `""` | Empty = auto-detect. Values: `en`, `ko`, `ja`, `zh-Hans`, `zh-Hant`, `fr`, `de`, `es` |
| `messages.sleep` / `.wake` | `""` | Empty = locale default. Supports `{computer_name}` placeholder |
| `api_port` | `8765` | HTTP API listen port |
| `api_token` | `""` | Empty = no auth |

## Dependencies

- **`pyobjc-framework-Cocoa`** — AppKit, Foundation, NSObject, NSWorkspace, etc.
- **`pyobjc-framework-AVFoundation`** — security photo capture
- Both installed by `setup.sh` via `pip3 install --user`
- **Passwordless `sudo pmset`** — granted by `setup.sh` writing `/etc/sudoers.d/sleep-manager`
- The plist hard-codes the absolute path to `sleep_notifier.py`; update it if the repo moves.

## PyObjC Gotchas

- Pure-Python helper methods on `NSObject` subclasses **must** be decorated with `@objc.python_method`, otherwise PyObjC tries to register them as ObjC selectors and raises `BadPrototypeError` if the signature doesn't match.
- ObjC action methods use trailing underscore convention: `toggleSleep_`, `onSleep_`, `onWake_`.
- `setTemplate_(True)` on `NSImage` makes the menu bar icon adapt automatically to dark/light mode; always draw in black.
