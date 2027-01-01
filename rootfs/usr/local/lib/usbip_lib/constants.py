"""Shared constants for the USB/IP client app."""

import os

# Temp / state files
EVENTS_FILE = "/tmp/usbip_events.jsonl"
EVENTS_MAX_BYTES = 1048576
EVENTS_RETAINED_LINES = 2000
EVENTS_API_MAX_LIMIT = 1000
DEVICE_DETAILS_FILE = "/tmp/device_details.txt"
DEVICE_MANIFEST_FILE = "/tmp/device_manifest.json"

# Persistent files (/data survives addon restarts)
LATENCY_HISTORY_FILE = "/data/usbip_latency_history.jsonl"

# Latency history tuning
LATENCY_HISTORY_WINDOW_SECONDS = 3600
LATENCY_FLUSH_INTERVAL_SECONDS = 300
LATENCY_HEARTBEAT_SECONDS = 900
LATENCY_CHANGE_ABS_THRESHOLD_MS = 10.0
LATENCY_CHANGE_REL_THRESHOLD = 0.2
HEALTH_INTERVAL_SECONDS = 30

# Notification and flapping behavior
COOLDOWN_SECONDS = 300
FLAP_WINDOW_SECONDS = 600
FLAP_WARNING_THRESHOLD = 3
FLAP_CRITICAL_THRESHOLD = 5
FLAP_CLEAR_STABLE_SECONDS = 900
# Recovery pacing: a device that stays lost, or an app that keeps crashing, is
# retried every monitor cycle only this often, then slowly (device) or not at
# all until it has run stable again (app).
RECOVERY_FAST_CYCLES = 3
RECOVERY_SLOW_INTERVAL_SECONDS = 300
APP_STABLE_SECONDS = 300
# An app that is not readable, starting or stopping for this long counts as down.
APP_INCONCLUSIVE_SECONDS = 300
# The Supervisor answers a restart only once the app has started, which it waits
# up to 120 seconds for.
APP_RESTART_TIMEOUT_SECONDS = 150
# Time the server gets to offer a device again after its port was detached.
LEFTOVER_RELEASE_SECONDS = 3
STATUS_ENTITY_ID = "binary_sensor.usbip_client_problem"
POST_REATTACH_ACTION_METHODS = frozenset({"GET", "POST"})
POST_REATTACH_ACTION_TIMEOUT_SECONDS = 3

# System paths
USB_IDS_FILE = "/usr/share/hwdata/usb.ids"

# Home Assistant Supervisor
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")
SUPERVISOR_URL = os.environ.get("SUPERVISOR_URL", "http://supervisor")
OPTIONS_READ_ATTEMPTS = 10
OPTIONS_READ_DELAY_SECONDS = 3

# USB/IP defaults
DEFAULT_ATTACH_DELAY = 2
DEFAULT_ATTACH_RETRIES = 3
USBIP_PORT = 3240
WEBUI_INTERNAL_PORT = 8099
BLIND_DETACH_MAX_PORT = 15
