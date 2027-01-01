"""Home Assistant Supervisor API client for reading/writing app config."""

import json
import re
import urllib.request

from .constants import (
    APP_RESTART_TIMEOUT_SECONDS,
    POST_REATTACH_ACTION_METHODS,
    POST_REATTACH_ACTION_TIMEOUT_SECONDS,
    SUPERVISOR_TOKEN,
    SUPERVISOR_URL,
    USBIP_PORT,
)


NOTIFICATION_TYPES = [
    "device_lost",
    "device_recovered",
    "reattach_failed",
    "flap_warning",
    "flap_critical",
    "app_down",
    "app_restarted",
    "app_restart_failed",
    "device_attached",
    "device_detached",
]

LEGACY_WEBUI_PORT_FIELD = "webui_port"
INVALID_PORT_ERROR = "port must be between 1 and 65535"


def _strip_virtual_config_fields(config: dict) -> tuple[dict, bool]:
    """Remove obsolete fields accepted only for backup compatibility."""
    if not isinstance(config, dict) or not config:
        return {}, False
    if LEGACY_WEBUI_PORT_FIELD not in config:
        return config, False
    del config[LEGACY_WEBUI_PORT_FIELD]
    return config, True


def _build_supervisor_config_payload(options: dict) -> tuple[dict, str | None]:
    """Normalize a WebUI config payload for Supervisor options."""
    if not isinstance(options, dict):
        return {}, "Configuration payload must be an object."

    if not options:
        # Unreadable options look empty; writing them back would reset the app.
        return {}, "Refusing to save an empty configuration."

    normalized_options = dict(options)
    normalized_options, _ = normalize_app_config(normalized_options)
    normalized_options, _ = _strip_virtual_config_fields(normalized_options)

    errors = get_port_errors(normalized_options)
    if errors:
        return {}, errors[0]

    return {"options": normalized_options}, None


def normalize_dependent_apps_config(config: dict) -> tuple[dict, bool]:
    """Normalize legacy dependent config key to dependent_apps."""
    if not isinstance(config, dict):
        return {}, False
    if not config:
        return {}, False

    changed = False
    apps = config.get("dependent_apps")
    legacy_apps = config.get("dependent_addons")

    if not isinstance(apps, list):
        apps = []
        config["dependent_apps"] = apps
        changed = True

    if not apps and isinstance(legacy_apps, list) and legacy_apps:
        config["dependent_apps"] = legacy_apps
        changed = True

    if "dependent_addons" in config:
        del config["dependent_addons"]
        changed = True

    return config, changed


def _normalize_post_reattach_timeout(value: object) -> int:
    if isinstance(value, bool):
        return POST_REATTACH_ACTION_TIMEOUT_SECONDS
    try:
        timeout = int(value)
    except (TypeError, ValueError):
        return POST_REATTACH_ACTION_TIMEOUT_SECONDS
    return max(1, min(timeout, POST_REATTACH_ACTION_TIMEOUT_SECONDS))


def normalize_post_reattach_actions_config(config: dict) -> tuple[dict, bool]:
    """Normalize optional HTTP actions run after successful device recovery."""
    if not isinstance(config, dict):
        return {}, False
    if not config:
        return {}, False

    changed = False
    actions = config.get("post_reattach_actions")
    if not isinstance(actions, list):
        config["post_reattach_actions"] = []
        return config, True

    normalized_actions: list[dict] = []
    for action in actions:
        if not isinstance(action, dict):
            changed = True
            continue

        url = str(action.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            changed = True
            continue

        method = str(action.get("method", "POST")).strip().upper()
        if method not in POST_REATTACH_ACTION_METHODS:
            changed = True
            continue

        name = str(action.get("name", "")).strip() or url
        normalized_action = {
            "name": name,
            "url": url,
            "method": method,
            "timeout": _normalize_post_reattach_timeout(action.get("timeout")),
        }
        if normalized_action != action:
            changed = True
        normalized_actions.append(normalized_action)

    if normalized_actions != actions:
        config["post_reattach_actions"] = normalized_actions
        changed = True

    return config, changed


def normalize_notification_config(config: dict) -> tuple[dict, bool]:
    """Normalize notification-related config keys and values."""
    if not isinstance(config, dict):
        return {}, False
    if not config:
        return {}, False

    changed = False

    if not isinstance(config.get("notifications_enabled"), bool):
        config["notifications_enabled"] = True
        changed = True

    notification_types = config.get("notification_types")
    if not isinstance(notification_types, list):
        config["notification_types"] = list(NOTIFICATION_TYPES)
        changed = True
    else:
        normalized_types: list[str] = []
        seen_types: set[str] = set()
        for notification_type in notification_types:
            if not isinstance(notification_type, str):
                changed = True
                continue
            if notification_type not in NOTIFICATION_TYPES:
                changed = True
                continue
            if notification_type in seen_types:
                changed = True
                continue
            seen_types.add(notification_type)
            normalized_types.append(notification_type)
        if normalized_types != notification_types:
            config["notification_types"] = normalized_types
            changed = True

    return config, changed


def normalize_app_config(config: dict) -> tuple[dict, bool]:
    """Run all app config normalizers."""
    normalized, dependent_changed = normalize_dependent_apps_config(config)
    normalized, notification_changed = normalize_notification_config(normalized)
    normalized, action_changed = normalize_post_reattach_actions_config(normalized)
    return normalized, (dependent_changed or notification_changed or action_changed)


def parse_port(value: object) -> int | None:
    """Return a TCP port given as number or digits, or None if it is invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    if not re.fullmatch(r"[0-9]{1,5}", str(value).strip()):
        return None
    port = int(value)
    return port if 1 <= port <= 65535 else None


def split_server(
    server: str, default_port: int | None = USBIP_PORT
) -> tuple[str, int | None]:
    """Split ``host`` or ``host:port`` into host and port.

    An IPv6 address needs brackets to carry a port: ``[fe80::1]:4000``.

    Raises:
        ValueError: The server names an invalid port.
    """
    m = re.fullmatch(r"(?:\[(.+)\]|([^:\[\]]+))(?::([^:]*))?", server)
    if not m:
        return server, default_port
    host = m.group(1) or m.group(2)
    if m.group(3) is None:
        return host, default_port
    port = parse_port(m.group(3))
    if port is None:
        raise ValueError(INVALID_PORT_ERROR)
    return host, port


def format_server(host: str, port: int) -> str:
    """Name a server the way the app refers to it everywhere.

    The port is part of the name unless it is the default one, so two servers
    on the same host are told apart wherever a server is compared or shown.
    """
    if not host or port == USBIP_PORT:
        return host
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def resolve_server(
    address: object, port: object = None, default_port: object = None
) -> str:
    """Name the server at an address, see :func:`format_server`.

    *port* wins over a port in the address, which wins over *default_port*.

    Raises:
        ValueError: One of the ports is invalid.
    """
    host, address_port = split_server(str(address or "").strip(), None)
    candidates = (port, address_port, default_port, USBIP_PORT)
    server_port = parse_port(next(p for p in candidates if p is not None))
    if server_port is None:
        raise ValueError(INVALID_PORT_ERROR)
    return format_server(host, server_port)


def get_port_errors(config: dict) -> list[str]:
    """Describe every invalid server port in the config."""
    checks = [
        ("usbipd_server_address", config.get("usbipd_server_address"), None),
        ("usbipd_server_port", "", config.get("usbipd_server_port")),
    ]
    devices = config.get("devices")
    for device in devices if isinstance(devices, list) else []:
        if isinstance(device, dict):
            name = device.get("name", "")
            checks.append((f"server of {name}", device.get("server"), None))
            checks.append((f"port of {name}", "", device.get("port")))

    errors = []
    for label, address, port in checks:
        try:
            resolve_server(address, port)
        except ValueError as e:
            errors.append(f"Invalid {label}: {e}")
    return errors


def get_device_server(config: dict, device: dict) -> str:
    """Return the USB/IP server of a configured device.

    The string is empty without a valid server; :func:`get_port_errors` tells
    what is wrong.
    """
    address = device.get("server") or config.get("usbipd_server_address")
    try:
        return resolve_server(
            address, device.get("port"), config.get("usbipd_server_port")
        )
    except ValueError:
        return ""


def get_default_server(config: dict) -> str:
    """Return the default USB/IP server, or an empty string."""
    return get_device_server(config, {})


def get_unique_servers(config: dict) -> set[str]:
    """Collect unique USB/IP servers from app config."""
    if not isinstance(config, dict):
        return set()

    servers: set[str] = set()
    default_server = get_default_server(config)
    if default_server:
        servers.add(default_server)

    devices = config.get("devices", [])
    if isinstance(devices, list):
        for device in devices:
            if not isinstance(device, dict):
                continue
            server = get_device_server(config, device)
            if server:
                servers.add(server)

    return servers


def supervisor_request(
    method: str,
    path: str,
    json_data: dict | None = None,
    token: str = SUPERVISOR_TOKEN,
    base_url: str = SUPERVISOR_URL,
    timeout: int = 10,
) -> dict:
    """Make a request to the HA Supervisor API.

    Args:
        method: HTTP method (GET, POST, etc.).
        path: API path (e.g., /addons/self/info).
        json_data: Optional JSON body.
        token: Supervisor auth token.
        base_url: Supervisor base URL.
        timeout: Seconds before aborting the request.

    Returns:
        Parsed JSON response dict.
    """
    url = f"{base_url}{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    data = json.dumps(json_data).encode() if json_data else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        return {"result": "error", "message": str(e)}


def get_app_config(
    token: str = SUPERVISOR_TOKEN, base_url: str = SUPERVISOR_URL
) -> dict:
    """Read current app options from Supervisor.

    Returns:
        Dict of app configuration options.
    """
    resp = supervisor_request(
        "GET", "/addons/self/info", token=token, base_url=base_url
    )
    if resp.get("result") == "ok":
        config_data = resp.get("data", {})
        options = config_data.get("options", {})
        if not isinstance(options, dict):
            options = {}
        else:
            options = dict(options)

        normalized, _ = normalize_app_config(options)
        normalized, _ = _strip_virtual_config_fields(normalized)
        return normalized
    return {}


def set_app_config(
    options: dict,
    token: str = SUPERVISOR_TOKEN,
    base_url: str = SUPERVISOR_URL,
) -> dict:
    """Write app options via Supervisor.

    Args:
        options: Dict of options to set.

    Returns:
        Supervisor response dict.
    """
    payload, error = _build_supervisor_config_payload(options)
    if error:
        return {"result": "error", "message": error}

    return supervisor_request(
        "POST",
        "/addons/self/options",
        payload,
        token=token,
        base_url=base_url,
    )


def send_ha_notification(
    title: str,
    message: str,
    notification_type: str | None = None,
    bypass_type_filter: bool = False,
    token: str = SUPERVISOR_TOKEN,
    base_url: str = SUPERVISOR_URL,
) -> None:
    """Send a persistent notification to Home Assistant.

    Args:
        title: Notification title.
        message: Notification body text.
    """
    config = get_app_config(token=token, base_url=base_url)

    if not config.get("notifications_enabled", True):
        return

    if notification_type and not bypass_type_filter:
        allowed_types = config.get("notification_types", NOTIFICATION_TYPES)
        if notification_type not in allowed_types:
            return

    supervisor_request(
        "POST",
        "/core/api/services/persistent_notification/create",
        {"title": title, "message": message},
        token=token,
        base_url=base_url,
    )


def set_ha_state(
    entity_id: str,
    state: str,
    attributes: dict,
    token: str = SUPERVISOR_TOKEN,
    base_url: str = SUPERVISOR_URL,
) -> bool:
    """Set the state of an entity in Home Assistant through the Core API.

    The entity has no registry entry and is gone after a Home Assistant
    restart, so callers publish it repeatedly.

    Returns:
        True if Home Assistant accepted the state.
    """
    resp = supervisor_request(
        "POST",
        f"/core/api/states/{entity_id}",
        {"state": state, "attributes": attributes},
        token=token,
        base_url=base_url,
    )
    return resp.get("entity_id") == entity_id


# ---------------------------------------------------------------------------
# App management (dependent containers)
# ---------------------------------------------------------------------------
def list_installed_apps(
    token: str = SUPERVISOR_TOKEN, base_url: str = SUPERVISOR_URL
) -> list[dict]:
    """List all installed Home Assistant apps.

    Returns:
        List of dicts with keys: slug, name, state.
    """
    resp = supervisor_request("GET", "/addons", token=token, base_url=base_url)
    if resp.get("result") != "ok":
        return []
    app_entries = resp.get("data", {}).get("addons", [])
    return [
        {
            "slug": a.get("slug", ""),
            "name": a.get("name", ""),
            "state": a.get("state", "unknown"),
        }
        for a in app_entries
    ]


def get_app_state(
    slug: str,
    token: str = SUPERVISOR_TOKEN,
    base_url: str = SUPERVISOR_URL,
) -> str:
    """Get the state of a specific app.

    Args:
        slug: App slug (e.g., ``45df7312_zigbee2mqtt``).

    Returns:
        State string (``started``, ``stopped``, ``unknown``).
    """
    resp = supervisor_request(
        "GET", f"/addons/{slug}/info", token=token, base_url=base_url
    )
    if resp.get("result") == "ok":
        return resp.get("data", {}).get("state", "unknown")
    return "unknown"


def restart_app(
    slug: str,
    token: str = SUPERVISOR_TOKEN,
    base_url: str = SUPERVISOR_URL,
) -> bool:
    """Restart a Home Assistant app.

    Args:
        slug: App slug.

    Returns:
        True if restart was successful.
    """
    resp = supervisor_request(
        "POST",
        f"/addons/{slug}/restart",
        token=token,
        base_url=base_url,
        timeout=APP_RESTART_TIMEOUT_SECONDS,
    )
    return resp.get("result") == "ok"
