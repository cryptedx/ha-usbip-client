"""Monitor helper functions for USB/IP device and app health monitoring.

These are extracted from the monitor service so they can be properly
unit-tested via normal imports.
"""

import logging
import time
import urllib.request

from .config import (
    get_app_state,
    get_device_server,
    restart_app,
    send_ha_notification,
    set_ha_state,
)
from .constants import (
    APP_INCONCLUSIVE_SECONDS,
    APP_STABLE_SECONDS,
    COOLDOWN_SECONDS,
    FLAP_CLEAR_STABLE_SECONDS,
    FLAP_CRITICAL_THRESHOLD,
    FLAP_WARNING_THRESHOLD,
    FLAP_WINDOW_SECONDS,
    POST_REATTACH_ACTION_METHODS,
    POST_REATTACH_ACTION_TIMEOUT_SECONDS,
    RECOVERY_FAST_CYCLES,
    RECOVERY_SLOW_INTERVAL_SECONDS,
    STATUS_ENTITY_ID,
)
from .events import write_event
from .usbip import (
    attach_device,
    build_device_manifest,
    discover_devices,
    is_device_id,
    parse_usbip_list,
    resolve_device_id_to_bus_id,
    same_device_id,
    write_device_manifest,
)


# Per-device cooldown tracking: bus_id -> last_notification_time
_notification_cooldowns: dict[str, float] = {}

# Per-device flapping state: device_key -> state data
_flapping_state: dict[str, dict] = {}

# Track previous app health to avoid repeated alerts
_app_health_prev: dict[str, str] = {}

# Track the last concrete automatic restart outcome per app so result changes
# are reported without repeating identical results on every monitor cycle.
_app_restart_outcome_prev: dict[str, bool] = {}

# Health-check restarts per app since it last ran stable, the time it was first
# seen started again, the apps the monitor stopped restarting, and the devices
# an app is waiting for.
_app_restart_counts: dict[str, int] = {}
_app_started_since: dict[str, float] = {}
_app_gave_up: set[str] = set()
_app_blocked_prev: dict[str, list[str]] = {}

# Per-device recovery pacing: device_key -> {"failures": int, "next_try": float}
_recovery_state: dict[str, dict] = {}

# Supervisor app states that should trigger an auto-restart attempt while the
# app is configured as a dependent app. ``unknown`` is intentionally excluded
# because it typically means the Supervisor API call failed and we cannot
# safely act on it.
RESTARTABLE_APP_STATES: frozenset[str] = frozenset({"error", "stopped"})

# States that say nothing about whether the app is down, unless they last: not
# readable, starting, or stopping.
INCONCLUSIVE_APP_STATES: frozenset[str] = frozenset({"unknown", "startup", "stopping"})
_app_inconclusive_since: dict[str, float] = {}
_app_unreadable: set[str] = set()

_FLAP_LEVELS = ("none", "warning", "critical")


def is_on_cooldown(device_key: str) -> bool:
    """Check if a device notification is within the cooldown window."""
    last = _notification_cooldowns.get(device_key, 0)
    return (time.monotonic() - last) < COOLDOWN_SECONDS


def set_cooldown(device_key: str) -> None:
    """Record that a notification was sent for a device."""
    _notification_cooldowns[device_key] = time.monotonic()


def clear_cooldowns() -> None:
    """Reset all notification cooldowns (useful for testing)."""
    _notification_cooldowns.clear()


def clear_flapping_state() -> None:
    """Reset all flapping tracking state (useful for testing)."""
    _flapping_state.clear()


def clear_app_health_state() -> None:
    """Reset dependent app health state cache (useful for testing)."""
    _app_health_prev.clear()
    _app_unreadable.clear()
    _app_inconclusive_since.clear()
    _app_restart_outcome_prev.clear()
    _app_restart_counts.clear()
    _app_started_since.clear()
    _app_gave_up.clear()
    _app_blocked_prev.clear()


def recovery_due(device_key: str, now: float | None = None) -> bool:
    """Whether a lost device may be tried again in this monitor cycle."""
    state = _recovery_state.get(device_key)
    if not state:
        return True
    now_ts = time.monotonic() if now is None else now
    return now_ts >= state["next_try"]


def record_recovery_failure(device_key: str, now: float | None = None) -> bool:
    """Count a failed recovery cycle for a device.

    The first ``RECOVERY_FAST_CYCLES`` failures are retried on the next monitor
    cycle; after that the device is retried every
    ``RECOVERY_SLOW_INTERVAL_SECONDS``.

    Returns:
        True on the failure that switches the device to slow retries.
    """
    now_ts = time.monotonic() if now is None else now
    state = _recovery_state.setdefault(device_key, {"failures": 0, "next_try": 0.0})
    state["failures"] += 1
    if state["failures"] < RECOVERY_FAST_CYCLES:
        return False
    state["next_try"] = now_ts + RECOVERY_SLOW_INTERVAL_SECONDS
    return state["failures"] == RECOVERY_FAST_CYCLES


def recovery_failures(device_key: str) -> int:
    """Number of failed recovery cycles since the device was last attached."""
    return _recovery_state.get(device_key, {}).get("failures", 0)


def clear_recovery_state(device_key: str | None = None) -> None:
    """Forget the recovery pacing of one device, or of all devices."""
    if device_key is None:
        _recovery_state.clear()
    else:
        _recovery_state.pop(device_key, None)


def record_flapping_recovery(device_key: str, now: float | None = None) -> dict | None:
    """Record a successful recovery and evaluate flapping escalation.

    Args:
        device_key: Unique key for a device, see ``manifest_device_key``.
        now: Optional monotonic timestamp override for tests.

    Returns:
        A dict describing a level change when escalation occurred, else None.
    """
    now_ts = time.monotonic() if now is None else now
    state = _flapping_state.setdefault(
        device_key,
        {
            "recoveries": [],
            "level": "none",
            "last_recovery_ts": 0.0,
        },
    )

    window_start = now_ts - FLAP_WINDOW_SECONDS
    recoveries = [ts for ts in state["recoveries"] if ts >= window_start]
    recoveries.append(now_ts)

    previous_level = state["level"]
    recovery_count = len(recoveries)

    if recovery_count >= FLAP_CRITICAL_THRESHOLD:
        new_level = "critical"
    elif recovery_count >= FLAP_WARNING_THRESHOLD:
        new_level = "warning"
    else:
        new_level = "none"
    # Only evaluate_flapping_clear lowers the level, so that it is reported.
    new_level = max(previous_level, new_level, key=_FLAP_LEVELS.index)

    state["recoveries"] = recoveries
    state["last_recovery_ts"] = now_ts
    state["level"] = new_level

    if new_level == previous_level:
        return None

    return {
        "device_key": device_key,
        "level": new_level,
        "count": recovery_count,
        "window_seconds": FLAP_WINDOW_SECONDS,
    }


def evaluate_flapping_clear(device_key: str, now: float | None = None) -> dict | None:
    """Evaluate whether a flapping warning should be cleared due to stability.

    Args:
        device_key: Unique key for a device, see ``manifest_device_key``.
        now: Optional monotonic timestamp override for tests.

    Returns:
        A dict describing clear transition when cleared, else None.
    """
    state = _flapping_state.get(device_key)
    if not state:
        return None

    current_level = state.get("level", "none")
    if current_level == "none":
        return None

    now_ts = time.monotonic() if now is None else now
    last_recovery_ts = float(state.get("last_recovery_ts", 0.0))
    if (now_ts - last_recovery_ts) < FLAP_CLEAR_STABLE_SECONDS:
        return None

    previous_level = current_level
    state["recoveries"] = []
    state["level"] = "none"

    return {
        "device_key": device_key,
        "level": "none",
        "previous_level": previous_level,
        "stable_seconds": FLAP_CLEAR_STABLE_SECONDS,
    }


def manifest_device_key(device: dict) -> str:
    """Recovery and flapping key of a manifest entry.

    It uses the configured ID, not the bus ID: a device configured by device ID
    keeps its key when it moves to another port of the server.
    """
    return (
        f"{device.get('server', '')}:"
        f"{device.get('configured_as') or device.get('bus_id', '')}"
    )


def find_missing_devices(manifest: list[dict], attached: list[dict]) -> list[dict]:
    """Compare manifest against currently attached devices.

    Returns list of manifest entries that are NOT found in attached devices.
    Matching is done by server + bus_id. A device configured by device ID is
    also missing while a device with another ID is attached from its port.

    Args:
        manifest: List of device dicts from the device manifest.
        attached: List of device dicts from ``parse_usbip_port()``.

    Returns:
        List of manifest entries not found in attached devices.
    """
    attached_ids = {}
    for d in attached:
        server = d.get("server", "")
        remote_busid = d.get("remote_busid", "")
        if server and remote_busid:
            attached_ids[(server, remote_busid)] = d.get("device_id", "")

    missing = []
    for dev in manifest:
        key = (dev.get("server", ""), dev.get("bus_id", ""))
        wanted_id = dev.get("configured_as", "")
        attached_id = attached_ids.get(key)
        if attached_id is None or (
            attached_id
            and is_device_id(wanted_id)
            and not same_device_id(attached_id, wanted_id)
        ):
            missing.append(dev)
    return missing


def _locate_device(device: dict, manifest: list[dict], logger: logging.Logger) -> bool:
    """Look up at which port the server offers a device configured by device ID.

    If the device moved, its bus ID is updated in *device* and in the manifest
    file.

    Returns:
        True if the device can be attached at its bus ID. False if the server
        does not offer it: whatever sits at the known port may be another device.
    """
    device_id = device.get("configured_as", "")
    if not is_device_id(device_id):
        return True

    server = device["server"]
    old_bus_id = device["bus_id"]
    offered = parse_usbip_list(server)
    if any(
        d["busid"] == old_bus_id and same_device_id(d["device_id"], device_id)
        for d in offered
    ):
        return True

    # A port configured by bus ID belongs to that entry, whatever is in it.
    reserved = {
        d.get("bus_id")
        for d in manifest
        if d.get("server") == server and not is_device_id(d.get("configured_as", ""))
    }
    new_bus_id = resolve_device_id_to_bus_id(
        server, device_id, [d for d in offered if d["busid"] not in reserved]
    )
    if not new_bus_id:
        logger.warning(
            "Server %s does not offer %s (%s).",
            server,
            device.get("name", device_id),
            device_id,
        )
        return False

    logger.info(
        "%s (%s) moved from %s to %s on %s",
        device.get("name", device_id),
        device_id,
        old_bus_id,
        new_bus_id,
        server,
    )
    device["bus_id"] = new_bus_id
    write_device_manifest(manifest)
    return True


def attempt_reattach(
    device: dict, retries: int, logger: logging.Logger, manifest: list[dict]
) -> bool | None:
    """Try to reattach a lost device, also at another port of the server.

    Args:
        device: Entry of *manifest* with server, bus_id, name, delay. Its bus_id
            is updated if the device moved.
        retries: Max number of attach retries.
        logger: Logger instance.
        manifest: All expected devices.

    Returns:
        True if reattach succeeded, False if it failed, or None if disabled.
    """
    if retries < 1:
        return None

    server = device["server"]
    name = device.get("name", device["bus_id"])
    delay = device.get("delay", 2)
    offered = _locate_device(device, manifest, logger)
    bus_id = device["bus_id"]

    logger.info("Attempting reattach of %s (%s) from %s", name, bus_id, server)
    write_event("reattach_attempt", f"Reattaching {name}", device=name, server=server)

    ok = offered and attach_device(
        server=server,
        bus_id=bus_id,
        device_name=name,
        retries=retries,
        delay=delay,
    )

    if ok:
        logger.info("Successfully reattached %s (%s)", name, bus_id)
        write_event("reattach_ok", f"Reattached {name}", device=name, server=server)
    else:
        logger.error("Failed to reattach %s (%s)", name, bus_id)
        write_event(
            "reattach_fail", f"Reattach failed for {name}", device=name, server=server
        )

    return ok


def unresolved_device_key(device: dict) -> str:
    """Recovery key of a configured device that has no bus ID yet."""
    return f"{device['server']}:{device['device_or_bus_id']}"


def find_unresolved_devices(config: dict, manifest: list[dict]) -> list[dict]:
    """Find configured devices that are missing from the manifest.

    A device configured by device ID gets a manifest entry only while the server
    offers it. A server that still holds the device for a dead connection does
    not offer it, so the device never reaches the manifest and
    ``find_missing_devices`` cannot see it.

    Returns:
        List of dicts with keys: name, server, device_or_bus_id.
    """
    resolved = {
        (dev.get("server", ""), dev.get("configured_as", "")) for dev in manifest
    }

    unresolved = []
    for i, dev in enumerate(config.get("devices", [])):
        if not isinstance(dev, dict):
            continue
        dev_or_bus = dev.get("device_or_bus_id", "")
        server = get_device_server(config, dev)
        if not dev_or_bus or not server or (server, dev_or_bus) in resolved:
            continue
        unresolved.append(
            {
                "name": dev.get("name", f"Device {i}"),
                "server": server,
                "device_or_bus_id": dev_or_bus,
            }
        )
    return unresolved


def _config_for_devices(config: dict, devices: list[dict]) -> dict:
    """Reduce the config to the given entries of ``find_unresolved_devices``."""
    wanted = {(dev["server"], dev["device_or_bus_id"]) for dev in devices}
    return {
        **config,
        "devices": [
            dev
            for dev in config.get("devices", [])
            if isinstance(dev, dict)
            and (get_device_server(config, dev), dev.get("device_or_bus_id", ""))
            in wanted
        ],
    }


def adopt_attached_devices(
    config: dict, manifest: list[dict], attached: list[dict], logger: logging.Logger
) -> list[dict]:
    """Recognize devices that are attached, but not from the expected port.

    A device configured by device ID can be attached by hand while the monitor
    still looks for it at its old port, or waits for the server to offer it. The
    server does not offer an attached device, so only the local ports show it.

    Returns:
        The manifest with the ports the devices are attached from.
    """
    missing = find_missing_devices(manifest, attached)
    missing_entries = {id(dev) for dev in missing}
    # Ports in use by another entry, and ports configured by bus ID.
    taken = {
        (dev.get("server", ""), dev.get("bus_id", ""))
        for dev in manifest
        if id(dev) not in missing_entries
        or not is_device_id(dev.get("configured_as", ""))
    }
    free = [
        {
            "server": dev["server"],
            "busid": dev["remote_busid"],
            "device_id": dev["device_id"],
        }
        for dev in attached
        if dev.get("device_id")
        and (dev.get("server", ""), dev.get("remote_busid", "")) not in taken
    ]

    adopted = []
    for dev in missing:
        device_id = dev.get("configured_as", "")
        if not is_device_id(device_id):
            continue
        bus_id = resolve_device_id_to_bus_id(dev["server"], device_id, free)
        if bus_id:
            dev["bus_id"] = bus_id
            free = [
                d for d in free if (d["server"], d["busid"]) != (dev["server"], bus_id)
            ]
            adopted.append(dev)

    found = [
        dev
        for dev in find_unresolved_devices(config, manifest)
        if is_device_id(dev["device_or_bus_id"])
        and resolve_device_id_to_bus_id(dev["server"], dev["device_or_bus_id"], free)
    ]
    if found:
        added = build_device_manifest(_config_for_devices(config, found), free)
        manifest = manifest + added
        adopted += added

    if adopted:
        write_device_manifest(manifest)
        for dev in adopted:
            logger.info(
                "%s (%s) is attached from %s on %s.",
                dev.get("name", dev["bus_id"]),
                dev["configured_as"],
                dev["bus_id"],
                dev["server"],
            )
    return manifest


def resolve_unresolved_devices(
    config: dict, manifest: list[dict], unresolved: list[dict], logger: logging.Logger
) -> list[dict]:
    """Ask the servers again for devices that are missing from the manifest.

    Entries already in the manifest stay: a server lists only the devices it
    can still export, so attached devices are absent from a fresh discovery.

    Returns:
        The manifest, extended by the devices the servers offer again.
    """
    servers = sorted({dev["server"] for dev in unresolved})
    discovery_data = discover_devices(servers)

    # Resolve only the unresolved devices, so the log does not report the
    # attached ones as "not found on server".
    wanted_config = _config_for_devices(config, unresolved)
    # The bus ID of an entry configured by device ID may be out of date, so it
    # does not keep another device from that port.
    known = {
        (dev.get("server", ""), dev.get("bus_id", ""))
        for dev in manifest
        if not is_device_id(dev.get("configured_as", ""))
    }
    added = [
        entry
        for entry in build_device_manifest(wanted_config, discovery_data)
        if (entry["server"], entry["bus_id"]) not in known
    ]

    if not added:
        return manifest

    manifest = manifest + added
    write_device_manifest(manifest)
    logger.info(
        "Server offers %s again; added to the device manifest.",
        ", ".join(entry["name"] for entry in added),
    )
    return manifest


def publish_status(
    missing: list[dict], unresolved: list[dict], apps_given_up: list[str]
) -> bool:
    """Publish the monitor result as a problem sensor in Home Assistant.

    The sensor is ``on`` while a configured device is not attached or the
    monitor stopped restarting a dependent app.
    """
    missing_names = [dev.get("name", dev.get("bus_id", "")) for dev in missing]
    unresolved_names = [dev["name"] for dev in unresolved]
    problem = bool(missing_names or unresolved_names or apps_given_up)
    return set_ha_state(
        STATUS_ENTITY_ID,
        "on" if problem else "off",
        {
            "friendly_name": "USB/IP Client problem",
            "device_class": "problem",
            "devices_not_attached": missing_names,
            "devices_not_offered_by_server": unresolved_names,
            "apps_not_restarted": apps_given_up,
        },
    )


def select_apps_to_restart(
    dependent_apps: list[dict],
    reattached: list[dict],
    manifest: list[dict],
    logger: logging.Logger,
) -> list[dict]:
    """Choose the dependent apps to restart after devices were reattached.

    An app with a ``devices`` list restarts only when one of those devices came
    back. An app without that list restarts after every recovery. So does an app
    whose list names a device missing from the manifest, because a typo or a
    renamed device must not leave the app on a stale connection.

    Args:
        dependent_apps: List of dicts with 'name', 'slug' and optional 'devices'
            (device names from the ``devices`` option).
        reattached: Manifest entries reattached in this monitor cycle.
        manifest: All expected devices.
        logger: Logger instance.

    Returns:
        The apps to restart, in their configured order.
    """
    if not reattached:
        return []

    known = {dev.get("name") for dev in manifest}
    recovered = {dev.get("name") for dev in reattached}

    selected = []
    for app in dependent_apps:
        wanted = app.get("devices")
        if not wanted or not isinstance(wanted, list):
            selected.append(app)
            continue

        slug = app.get("slug", "")
        name = app.get("name", slug)
        unknown = [device for device in wanted if device not in known]
        if unknown:
            logger.warning(
                "Dependent app %s (%s) lists unknown device(s) %s; "
                "restarting it after any recovery.",
                name,
                slug,
                unknown,
            )
            selected.append(app)
        elif recovered.intersection(wanted):
            selected.append(app)
        else:
            logger.info(
                "Not restarting %s (%s): none of its devices was reattached.",
                name,
                slug,
            )
    return selected


def restart_dependent_apps(
    dependent_apps: list[dict], restart_retries: int, logger: logging.Logger
) -> None:
    """Restart the given dependent apps.

    Args:
        dependent_apps: List of dicts with 'name' and 'slug' keys.
        restart_retries: Max restart attempts per app.
        logger: Logger instance.
    """
    for app in dependent_apps:
        slug = app.get("slug", "")
        name = app.get("name", slug)
        if not slug:
            continue
        # The device is back, so the app gets a fresh restart budget.
        _app_restart_counts.pop(slug, None)
        _app_gave_up.discard(slug)
        _retry_restart(
            slug=slug,
            name=name,
            restart_retries=restart_retries,
            logger=logger,
            success_reason="after USB device recovery.",
        )


def _post_reattach_timeout(value: object) -> int:
    if isinstance(value, bool):
        return POST_REATTACH_ACTION_TIMEOUT_SECONDS
    try:
        timeout = int(value)
    except (TypeError, ValueError):
        return POST_REATTACH_ACTION_TIMEOUT_SECONDS
    return max(1, min(timeout, POST_REATTACH_ACTION_TIMEOUT_SECONDS))


def run_post_reattach_actions(actions: list[dict], logger: logging.Logger) -> None:
    """Run configured HTTP actions after at least one device was recovered."""
    for action in actions:
        if not isinstance(action, dict):
            continue

        url = str(action.get("url", "")).strip()
        name = str(action.get("name", "")).strip() or url or "Post-reattach action"
        method = str(action.get("method", "POST")).strip().upper()
        timeout = _post_reattach_timeout(action.get("timeout"))

        if not url.startswith(("http://", "https://")):
            logger.warning("Skipping post-reattach action %s: invalid URL", name)
            write_event(
                "post_reattach_fail",
                f"{name} has an invalid URL",
                device=name,
            )
            continue
        if method not in POST_REATTACH_ACTION_METHODS:
            logger.warning("Skipping post-reattach action %s: invalid method", name)
            write_event(
                "post_reattach_fail",
                f"{name} has an invalid method",
                device=name,
            )
            continue

        try:
            request = urllib.request.Request(url, method=method)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = int(getattr(response, "status", 0) or 0)
        except Exception as exc:
            logger.warning("Post-reattach action %s failed: %s", name, exc)
            write_event(
                "post_reattach_fail",
                f"{name} failed: {exc}",
                device=name,
            )
            continue

        if 200 <= status < 300:
            logger.info("Post-reattach action %s returned HTTP %d", name, status)
            write_event(
                "post_reattach_ok",
                f"{name} returned HTTP {status}",
                device=name,
            )
        else:
            logger.warning("Post-reattach action %s returned HTTP %d", name, status)
            write_event(
                "post_reattach_fail",
                f"{name} returned HTTP {status}",
                device=name,
            )


def _report_restart_result(
    *,
    ok: bool,
    slug: str,
    name: str,
    restart_retries: int,
    success_reason: str,
) -> None:
    """Write the event and notification for a concrete restart result."""
    if ok:
        write_event("app_restart_ok", f"Restarted {name}", device=name)
        send_ha_notification(
            "USB/IP: App Restarted",
            f"{name} was restarted {success_reason}",
            notification_type="app_restarted",
        )
        return

    write_event("app_restart_fail", f"Failed to restart {name}", device=name)
    send_ha_notification(
        "USB/IP: App Restart Failed",
        f"Could not restart {name} ({slug}) after {restart_retries} attempts.",
        notification_type="app_restart_failed",
    )


def _retry_restart(
    *,
    slug: str,
    name: str,
    restart_retries: int,
    logger: logging.Logger,
    success_reason: str,
    report_result: bool = True,
) -> bool | None:
    """Try restarting an app with retries and consistent event/notification writes."""
    if restart_retries < 1:
        return None

    for attempt in range(1, restart_retries + 1):
        logger.info(
            "Restarting %s (%s) — attempt %d/%d",
            name,
            slug,
            attempt,
            restart_retries,
        )
        ok = restart_app(slug)
        if ok:
            logger.info("Successfully restarted %s", name)
            if report_result:
                _report_restart_result(
                    ok=True,
                    slug=slug,
                    name=name,
                    restart_retries=restart_retries,
                    success_reason=success_reason,
                )
            return True
        logger.warning(
            "Restart attempt %d/%d failed for %s", attempt, restart_retries, name
        )
        if attempt < restart_retries:
            time.sleep(5)

    logger.error("Failed to restart %s after %d attempts", name, restart_retries)
    if report_result:
        _report_restart_result(
            ok=False,
            slug=slug,
            name=name,
            restart_retries=restart_retries,
            success_reason=success_reason,
        )
    return False


def _blocked_by_devices(app: dict, unavailable_devices: set[str]) -> list[str]:
    """Names of the app's own devices that are not attached right now."""
    wanted = app.get("devices")
    if not wanted or not isinstance(wanted, list):
        return []
    return sorted(unavailable_devices.intersection(wanted))


def check_dependent_app_health(
    dependent_apps: list[dict],
    restart_retries: int,
    logger: logging.Logger,
    unavailable_devices: set[str] | None = None,
    now: float | None = None,
) -> list[str]:
    """Check health of dependent apps and notify on state changes.

    An unhealthy app is restarted in at most ``RECOVERY_FAST_CYCLES`` monitor
    cycles; the count starts over once the app has run for ``APP_STABLE_SECONDS`` or one of its
    devices was reattached. An app whose ``devices`` list names a device that is
    not attached is left alone: restarting it cannot bring the device back.

    Args:
        dependent_apps: List of dicts with 'name', 'slug' and optional 'devices'.
        restart_retries: Max restart attempts per app.
        logger: Logger instance.
        unavailable_devices: Names of configured devices that are not attached.
        now: Optional monotonic timestamp override for tests.

    Returns:
        Names of the apps the monitor stopped restarting, or whose state has been
        unreadable, starting or stopping for ``APP_INCONCLUSIVE_SECONDS``.
    """
    unavailable = unavailable_devices or set()
    now_ts = time.monotonic() if now is None else now
    given_up = []

    for app in dependent_apps:
        slug = app.get("slug", "")
        name = app.get("name", slug)
        if not slug:
            continue

        state = get_app_state(slug)
        prev = _app_health_prev.get(slug, "started")

        if state == "started":
            _app_restart_outcome_prev.pop(slug, None)
            _app_blocked_prev.pop(slug, None)
            since = _app_started_since.setdefault(slug, now_ts)
            if now_ts - since >= APP_STABLE_SECONDS:
                _app_restart_counts.pop(slug, None)
                _app_gave_up.discard(slug)
        elif state != "unknown":
            # ``unknown`` means the state could not be read; it does not end a
            # stable run.
            _app_started_since.pop(slug, None)

        if state == "unknown":
            if slug not in _app_unreadable:
                _app_unreadable.add(slug)
                logger.warning("Could not read the state of %s (%s).", name, slug)
        else:
            _app_unreadable.discard(slug)

        overdue = False
        if state in INCONCLUSIVE_APP_STATES:
            since = _app_inconclusive_since.setdefault(slug, now_ts)
            overdue = now_ts - since >= APP_INCONCLUSIVE_SECONDS
            if not overdue:
                if slug in _app_gave_up:
                    given_up.append(name)
                continue
        else:
            _app_inconclusive_since.pop(slug, None)

        if state != "started" and prev == "started":
            logger.warning("Dependent app %s (%s) is %s", name, slug, state)
            write_event("app_health_fail", f"{name} is {state}", device=name)
            send_ha_notification(
                "USB/IP: Dependent App Down",
                f"{name} ({slug}) state: {state}. USB device may have failed.",
                notification_type="app_down",
            )
        elif state == "started" and prev != "started":
            logger.info("Dependent app %s (%s) recovered — now %s", name, slug, state)
            write_event("app_health_ok", f"{name} recovered", device=name)

        # Drive restart eligibility from the current state on every cycle so
        # that an app which stays unhealthy after a failed/no-op restart will
        # be retried on the next monitor pass. Notification/event emission
        # above stays transition-based to avoid log/notification spam.
        if state in RESTARTABLE_APP_STATES and restart_retries > 0:
            blocked = _blocked_by_devices(app, unavailable)
            attempts = _app_restart_counts.get(slug, 0)
            if blocked:
                if _app_blocked_prev.get(slug) != blocked:
                    logger.warning(
                        "Not restarting %s (%s): %s not attached.",
                        name,
                        slug,
                        ", ".join(blocked),
                    )
                    write_event(
                        "app_restart_skipped",
                        f"{name} waits for {', '.join(blocked)}",
                        device=name,
                    )
                _app_blocked_prev[slug] = blocked
            elif attempts >= RECOVERY_FAST_CYCLES:
                if slug not in _app_gave_up:
                    _app_gave_up.add(slug)
                    logger.error(
                        "%s (%s) is still %s after %d automatic restarts; "
                        "not restarting it again until it has run for %ds.",
                        name,
                        slug,
                        state,
                        attempts,
                        APP_STABLE_SECONDS,
                    )
                    write_event(
                        "app_restart_giveup",
                        f"{name} still {state} after {attempts} restarts",
                        device=name,
                    )
                    send_ha_notification(
                        "USB/IP: App Restart Given Up",
                        f"{name} ({slug}) is still {state} after {attempts} "
                        "automatic restarts. Manual intervention required.",
                        notification_type="app_restart_failed",
                    )
            else:
                _app_blocked_prev.pop(slug, None)
                logger.info(
                    "Attempting to restart unhealthy app %s (%s) — current state: "
                    "%s, automatic restart %d/%d",
                    name,
                    slug,
                    state,
                    attempts + 1,
                    RECOVERY_FAST_CYCLES,
                )
                restart_result = _retry_restart(
                    slug=slug,
                    name=name,
                    restart_retries=restart_retries,
                    logger=logger,
                    success_reason=f"due to {state} state.",
                    report_result=False,
                )
                # A restart the Supervisor refused did not happen and does
                # not use up the budget.
                if restart_result:
                    _app_restart_counts[slug] = attempts + 1
                if _app_restart_outcome_prev.get(slug) != restart_result:
                    _report_restart_result(
                        ok=bool(restart_result),
                        slug=slug,
                        name=name,
                        restart_retries=restart_retries,
                        success_reason=f"due to {state} state.",
                    )
                _app_restart_outcome_prev[slug] = bool(restart_result)

        if overdue or slug in _app_gave_up:
            given_up.append(name)
        _app_health_prev[slug] = state

    return given_up
