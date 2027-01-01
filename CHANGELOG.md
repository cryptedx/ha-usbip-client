# Changelog

## [Unreleased]

## [1.1.0] - 2027-01-01

This release also contains the changes listed under [1.0.11](https://github.com/cryptedx/ha-usbip-client/blob/v1.1.0/CHANGELOG.md#1011---2026-12-28), which was not published on its own: several fixes and a Flask security update.

### Added

- **Server port**: The USB/IP server may listen on another TCP port than `3240`. Set `usbipd_server_port` for all devices or `port` for a single one. The WebUI has a port field next to each server address and shows a server on another port as `host:port`. Without these options nothing changes. Thanks to Pavel Mixán (@paulismix) for this contribution (#24).

## [1.0.11] - 2026-12-28

### Fixed

- **Device attached by hand at another port**: A device configured by device ID that was attached from the WebUI while the monitor looked for it at its old port, or waited for the server to offer it, was reported as missing until the app was restarted. The monitor now recognizes it.
- Device IDs are matched regardless of upper and lower case.
- **Options lost after a short Supervisor outage**: If the Supervisor did not answer while the configuration was saved, the list of dependent apps was saved empty. The WebUI now reports the error and saves nothing. The same applies to a backup.
- **App did not start while the Supervisor was busy**: The app options are now read again up to 10 times. A server address per device is enough; the global address may be empty.
- **False "Dependent App Down" notifications**: An app that is starting or stopping, or whose state cannot be read, is reported as down only if that lasts 5 minutes. The problem sensor then names it as well.
- **Repeated restarts of slow apps**: The app now waits long enough for the Supervisor to confirm the restart of a dependent app that needs more than 60 seconds to start.
- The flapping warning on the dashboard disappears once the device has been stable for 15 minutes; it could stay forever.
- "Attach all" reports devices that are already attached as such instead of as failed.

### Security

- Flask updated from 3.1.0 to 3.1.3 (CVE-2025-47278, CVE-2026-27205). The WebUI uses neither of the affected features (sessions, fallback keys).

## [1.0.10] - 2026-12-26

### Fixed

- **Device moved to another port of the server**: A device configured by device ID that came back at another port of the server was looked for at its old port until the app was restarted. The monitor now asks the server where the device is and attaches it there. If another device sits at the old port, it is no longer attached in its place. If the server has several devices with the same device ID, configure them by bus ID.

## [1.0.9] - 2026-11-28

### Added

- Entity `binary_sensor.usbip_client_problem`: `on` while a configured device is not attached or the monitor stopped restarting a dependent app. The attributes name the devices and apps. Use it as a trigger for your own alerts.

### Fixed

- **Device the server does not offer at startup**: A device configured by device ID that the server did not list when the app started was dropped and never looked for again. The monitor now keeps asking the server and attaches the device once it is offered. Typical cause: the server still holds the device for a dead connection.
- **Ports left attached by a previous run**: If the app was stopped before it could detach its devices, the next start found them attached, the server listed none of them, and the app ran without monitoring any device. The app now detaches such ports before it looks for devices.
- **Endless app restarts**: A dependent app in `error` or `stopped` state was restarted every monitor cycle without limit. It is now restarted in at most 3 cycles; the count starts over once the app has run for 5 minutes or one of its devices was reattached.
- **Pointless app restarts**: A dependent app with a `devices` list is no longer restarted while one of those devices is not attached. It restarts when the device is back. The reattach of another device does not restart it either.

### Changed

- A device that stays lost is retried in 3 monitor cycles, then every 5 minutes. The `Device Lost` and `Reattach Failed` notifications are sent once per outage instead of every 5 minutes.

## [1.0.8] - 2026-11-04

### Changed

- **Restart only the affected app**: Entries in `dependent_apps` accept an optional `devices` list with the names of the devices an app uses. After a reattach, such an app restarts only if one of those devices came back. Apps without the list still restart after every reattach. So do apps whose list names an unknown device, and the log then shows a warning.
- The WebUI keeps the `devices` list when saving or changing the dependent app selection. It does not edit the list; set it in the app options.

## [1.0.7] - 2026-07-11

### Security

- Removed unauthenticated direct host-port access; the WebUI is now available
  only through Home Assistant Ingress.
- Hardened dynamic WebUI rendering against attribute and inline-handler XSS.

### Fixed

- WebUI processes now exit cleanly on SIGTERM and SIGINT.
- Health-check-driven Dependent-App restart results are emitted only when the restart outcome changes.
- Zero retry values, event-log bounds, shared logging, and API failure status
  now behave consistently.

### Changed

- Removed unused Socket.IO, compatibility exports, and write-only state file.

## [1.0.6] - 2026-07-07

### Fixed

- **Empty manifest recovery**: Rebuild the USB/IP device manifest from configured devices when the monitor finds it empty, so recovered USB/IP servers can reattach devices and restart dependent apps without requiring a manual app restart.

## [1.0.5] - 2026-07-07

### Added

- **Post-reattach HTTP actions**: Added optional `post_reattach_actions` so a successful USB/IP device recovery can trigger short `GET` or `POST` HTTP calls, such as a Bitfocus Companion surface rescan, without restarting the dependent app.
- **WebUI post-reattach actions**: Added a Configuration-tab editor for `post_reattach_actions`.

## [1.0.4] - 2026-07-06

### Fixed

- **Dependent app restart timeout**: Allow Supervisor restart requests more time to respond so slow but successful dependent app restarts are not reported as failed.

## [1.0.3] - 2026-07-02

### Fixed

- **Home Assistant 2026.7 install**: Added temporary Python build dependencies and updated `gevent` so the app installs on HAOS images using CPython 3.14.

## [1.0.2] - 2026-05-02

### Fixed

- **Dependent app restart loop**: Restart now also triggers when a dependent app is `stopped`, and retry behavior is evaluated per monitor cycle while notification/event emission remains transition-based.

## [1.0.1] - 2026-04-18

### Fixed

- **Docker base image**: Migrated base image declaration from deprecated `build.yaml` into `Dockerfile` directly. Fixes `base name (${BUILD_FROM}) should not be blank` build error when installing the app through Home Assistant Supervisor.

### Changed

- **WebUI direct host port**: Added a Configuration-tab control for the direct WebUI host port. It updates Home Assistant's host-port mapping for `8099/tcp`, while leaving Ingress on the internal app port. Leave the field blank or set it to `0` to disable direct host access.
- **WebUI host access**: Direct browser access is now opt-in through explicit Home Assistant port mapping. The default manifest no longer claims host port 8099, which avoids collisions with other apps.

## [1.0.1-beta.3] - 2026-04-14

### Fixed

- **Docker base image**: Migrated base image declaration from deprecated `build.yaml` into `Dockerfile` directly. Fixes `base name (${BUILD_FROM}) should not be blank` build error when installing the app through Home Assistant Supervisor.

### Changed

- **WebUI direct host port**: Added a Configuration-tab control for the direct WebUI host port. It updates Home Assistant's host-port mapping for `8099/tcp`, while leaving Ingress on the internal app port. Leave the field blank or set it to `0` to disable direct host access.

## [1.0.1-beta.2] - 2026-03-30

### Changed

- **WebUI host access**: Direct browser access is now opt-in through explicit Home Assistant port mapping. The default manifest no longer claims host port 8099, which avoids collisions with other apps.

## [1.0.1-beta.1] - 2026-03-29

### Changed

- **Dev branch refresh**: `dev` now tracks the stable 1.0.0 release and is prepared for the next prerelease cycle.

## [1.0.0] - 2026-03-29

### Changed

- **First stable release**: Version 1.0.0 is here, and the app is ready for its first stable main-branch publish.

## [0.5.2-beta.7] - 2026-03-15

### Fixed

- **vhci-hcd startup loading**: Restored the minimal runtime permissions needed for container-side `modprobe vhci-hcd` by granting `SYS_MODULE` and allowing read access to host module metadata paths in AppArmor.

### Changed

- **Release workflow**: Release-affecting changes now bump the app version and changelog in the same commit; `scripts/release.py` validates and tags the already versioned repository state instead of rewriting version files.

## [0.5.2-beta.6] - 2026-02-19

### Changed

- **Refactor: monitor retry logic**: Deduplicated identical restart-retry loops in `monitor.py` into a single `_retry_restart()` helper; added `clear_app_health_state()` export for test isolation.
- **Refactor: server collection**: Centralized USB/IP server discovery into `get_unique_servers()` in `config.py`; used in `init_devices.py` and WebUI health checker, replacing scattered manual loops.
- **Refactor: WebUI attach/detach**: Routed `api_attach()` and `api_detach()` through `usbip_lib` library functions (`attach_device`, `detach_device`, `is_device_id`, `resolve_device_id_to_bus_id`) instead of direct subprocess calls.
- **Refactor: constants**: Moved `HEALTH_INTERVAL_SECONDS` and all flapping thresholds (`COOLDOWN_SECONDS`, `FLAP_WINDOW_SECONDS`, `FLAP_WARNING_THRESHOLD`, `FLAP_CRITICAL_THRESHOLD`, `FLAP_CLEAR_STABLE_SECONDS`) to `constants.py`; removed local redefinitions in `monitor.py` and `app.py`.
- **Refactor: logging init**: Standardized `detach_devices.py` and `services.d/webui/run` to use `setup_logging()` from `usbip_lib.logging_setup`.
- **Refactor: normalization**: Removed redundant `normalize_notification_config()` and `normalize_dependent_apps_config()` calls from `send_ha_notification()`, `api_config_get()`, and `api_app_health()`; normalization already occurs at `get_app_config()` read time.
- **Refactor: relative imports**: Fixed `latency_history.py` to use package-relative imports (`from .constants`, `from .events`).

### Removed

- **Dead code**: Removed `write_device_details_file()` and its associated `DEVICE_DETAILS_FILE` constant from the public API; the legacy pipe-delimited details file is no longer written.

## [0.5.2-beta.5] - 2026-02-18

### Removed

- **32-Bit Architecture Support (BREAKING)**: Dropped `armhf`, `armv7`, and `i386` architectures following Home Assistant's official deprecation timeline (unsupported since 2025.12). Users on 32-bit systems must migrate to 64-bit-compatible hardware. Supported architectures are now `aarch64` and `amd64`.

## [0.5.2-beta.4] - 2026-02-17

### Changed

- **Publishing Clarity**: Documented that this project is distributed as a Home Assistant App repository.
- **Release Runbook**: Added a dedicated app publishing checklist with required local quality gates and Home Assistant runtime validation steps.

## [0.5.2-beta.3] - 2026-02-17

### Changed

- **Security Defaults**: Enabled AppArmor by default and aligned the profile with actual app runtime paths and Python services.
- **Privilege Hardening**: Removed `full_access` and switched to explicit USB/device mappings (`usb` plus `/dev/vhci`) with required capabilities only.
- **API Permissions**: Enabled `homeassistant_api` so notification calls to `/core/api` are authorized and Supervisor permission warnings are reduced.
- **Service Resilience**: Updated usbip finish handling to prefer automatic s6 restart behavior instead of halting the full container on transient usbip failures.
- **WebUI (Ingress compatibility)**: Themed custom scrollbar; added internal scroll container so Home Assistant Ingress shows the app scrollbar; added cache-busting for `style.css`; removed debug marker; updated related tests.
- **Config UX**: Added a two-step confirmation restart action in the Config tab (`↻ RESTART APP`) to apply saved settings.

### Fixed

- **Notification Settings Persistence**: Config save now verifies notification preferences (`notifications_enabled`, `notification_types`) were actually persisted and returns a clear API/UI error when Supervisor rejects schema fields.

### Added

- **Dashboard Diagnostics**: Added a compact first-run diagnostics panel in the WebUI Dashboard (module loaded, usbip availability, server reachability, discoverable devices).
- **Actionable API Errors**: Improved USB/IP attach/detach error messages with user-facing guidance for common causes (network, timeout, missing device, permissions).
- **Restart API Endpoint**: Added `POST /api/system/restart` to trigger app restart via Supervisor, including integration tests for success and failure paths.

## [0.5.2-beta.2] - 2026-02-14

### Changed

- **Terminology Migration**: Renamed remaining internal and user-facing legacy naming to "app/apps" across WebUI, docs, and service logs.
- **Config Key Rename**: Updated the legacy dependent service key to `dependent_apps` in schema, backend, frontend, and monitor service.
- **WebUI API Rename**: Renamed dependent app management endpoints to `/api/apps`, `/api/app-health`, `/api/app-restart`, and `/api/dependent-apps`.
- **Compatibility Note**: Kept required Home Assistant Supervisor API paths (`/addons/...`) and temporary legacy-key migration handling for existing configurations.

### Fixed

- **Consistency Alignment**: Updated tests and fixtures to match renamed app terminology and new API/config names.

## [0.5.1-beta.1] - 2026-02-14

### Added

- **Pre-commit Quality Gates**: Added repository-wide pre-commit hooks for linting, formatting, secret scanning, markdown checks, and full test execution.
- **Version Consistency Check**: Added `scripts/check_version_consistency.py` to ensure release version alignment across `config.yaml`, `repository.yaml`, and WebUI version metadata.
- **Developer Workflow Documentation**: Added explicit pre-commit setup and usage guidance in `DEVELOPER.md`.

### Changed

- **GitHub Release Notes Workflow**: Release notes are now extracted from the matching section in `CHANGELOG.md` and published directly in GitHub Releases.
- **Dev Tooling**: Updated `requirements-dev.txt` with current versions of `pytest`, `pytest-mock`, `pytest-cov`, `pre-commit`, `ruff`, and `yamllint`.
- **Lint/Format Baseline**: Applied Ruff-driven formatting and minor lint fixes in tests and Python modules to make full-repository checks pass.

### Fixed

- **Release Notes Quality**: Prevented empty auto-generated release descriptions by enforcing changelog-backed release bodies.

## [0.5.0-beta] - 2026-02-11

### Added

- **USB Device Monitoring**: Continuous monitoring of attached USB devices with automatic reattachment on failure.
  - Configurable `monitor_interval` (10-300s, default 30s) for health check frequency.
  - Configurable `reattach_retries` (0-10, default 3) for device reattachment attempts.
  - Cooldown period (5 minutes) between failure notifications to prevent spam.
  - Home Assistant notifications on device loss and recovery.
- **Dependent App Health Monitoring**: Monitors health of dependent apps and restarts them if they enter error state.
  - Configurable `dependent_apps` list with `name` and `slug` for each app.
  - Configurable `restart_retries` (0-10, default 3) for app restart attempts.
  - Automatic restart of failed apps (e.g., Zigbee2MQTT, Z-Wave JS) with notifications.
  - State change tracking to avoid repeated alerts for ongoing issues.
- **Enhanced Monitor Service**: New s6 service (`monitor/run`) for background device and app health monitoring.
  - Runs every `monitor_interval` seconds, checking device attachment and app states.
  - Integrates with existing event logging and notification systems.
- **Improved Error Handling**: Better handling of Supervisor API errors and device attachment failures.
- **Test Coverage**: Increased test coverage to 93% (from 88%) with additional unit tests for error paths.

### Changed

- **Version Bump**: Updated to 0.5.0-beta to reflect new monitoring capabilities.
- **README Updates**: Added documentation for new configuration options and features.
- **Monitor Integration**: WebUI now displays dependent app health status and allows selection from discovered apps.

### Fixed

- **Dependent App Restart**: Fixed issue where apps in error state were not automatically restarted. Now properly detects error states and attempts restart with retry logic.

**Summary of fixes**

| Severity | Count | Key points |
|---|---:|---|
| **Critical** | 2 | Duplicate test class (duplicate tests removed); SIGTERM was swallowed (services now correctly handle SIGTERM) |
| **High** | 4 | Missing API authentication; version inconsistency between components; monitor module not unit-testable; misconfigured CORS* |
| **Medium** | 10 | Fixed log de-duplication bug; various race conditions resolved; added missing tests; removed unnecessary Linux capabilities |
| **Low** | 8+ | Style fixes, updated outdated documentation, cleaned import patterns, removed extraneous emojis |

*Note: The CORS fix restricts the allowed origins for the WebUI to safe values (e.g., localhost/ingress) and prevents unintended cross-origin requests.

## [0.4.0-beta] - 2026-02-10

### Added

- **WebUI**: Terminal-style web dashboard accessible via Home Assistant ingress (sidebar panel).
  - **Dashboard**: Real-time server status with latency indicators, attached device count, quick-action buttons.
  - **Devices**: View attached devices, attach/detach individual or all devices, bulk operations with checkboxes.
  - **Discovery**: Discover remote USB devices from any server, network subnet scanner to find USB/IP servers.
  - **Live Logs**: WebSocket-powered real-time log viewer with level filtering, pause/resume, and copy-to-clipboard.
  - **Events Timeline**: Persistent event log tracking all attach/detach/discover/config operations.
  - **Config Editor**: Edit all configuration options (log level, server, delay, devices) directly from the UI.
  - **Backup & Restore**: Export/import configuration as JSON files.
- **Network Server Scanner**: Scan a subnet for USB/IP servers (port 3240 probe).
- **Connection Health Monitor**: Background health checks every 30s with latency display.
- **USB Device Database Lookup**: Resolve vendor:product IDs to human-readable names using installed `hwids-usb`.
- **HA Notifications**: Push persistent notifications to Home Assistant on device attach/detach events.
- **Terminal Themes**: 5 color schemes (Green, Amber, Blue, Dracula, Matrix) with CRT scanline effect.
- **Bulk Operations**: Attach-all / Detach-all buttons with selective multi-device operations.
- **Event Logging**: JSONL-based event log at `/tmp/usbip_events.jsonl` written by init, service, and cleanup scripts.
- **Python shared library** (`usbip_lib`): Reusable package for USB/IP operations, config, events, and logging.
- **Test suite**: 114 pytest tests (unit + integration) with 92% library coverage.

### Changed

- **All shell scripts replaced with Python**: `load_modules`, `init_devices`, `detach_devices`, and all s6 `run`/`finish` scripts.
  - Shared logic extracted to `rootfs/usr/local/lib/usbip_lib/` (constants, logging, events, config, usbip modules).
  - Generated bash `mount_devices` script replaced by JSON device manifest (`/tmp/device_manifest.json`).
  - WebUI (`app.py`) refactored to use the shared library, removing ~150 lines of duplicated helpers.
- Version bump to 0.4.0-beta.
- Dockerfile now installs Python 3, Flask, Flask-SocketIO, and gevent for the WebUI backend.
- Added s6 service `webui` for the Flask web server (runs alongside existing `usbip` service).
- Config schema now includes `ingress: true`, `ingress_port: 8099`, `panel_icon: mdi:console`.

## [0.3.0-beta] - 2026-02-10

### Fixed

- **Issue #11**: Multiple devices from the same server failing to attach due to race condition. Added configurable delay (`attach_delay`, default 2s) and retry logic (3 attempts per device) between consecutive attach operations.
- **Issue #10**: Restored per-device server address support. Each device can now specify an optional `server` field to override the global `usbipd_server_address`, enabling attachment from multiple USB/IP servers simultaneously.
- **Issue #9**: Unreliable device detachment on app stop. Rewrote detach logic to always query actual kernel state via `usbip port` instead of relying on fragile temp file / index-based port matching. Added blind detach fallback if port query fails.

### Added

- `attach_delay` configuration option (0-30 seconds, default: 2) to control delay between device attachment attempts.
- Optional `server` field per device entry to allow attaching devices from different USB/IP servers.
- Retry logic in mount script: each device attachment is attempted up to 3 times before giving up.
- Partial success handling: if some devices attach but others fail, the service starts with a warning instead of failing entirely.
- Delay between detach operations (0.5s) to avoid server-side race conditions.
- Blind detach fallback (ports 0-15) when `usbip port` command fails during cleanup.

### Changed

- Mount script is now generated with a proper `attach_device()` function including retry logic and per-device error handling.
- Device discovery now runs against all unique server addresses (global + per-device).
- Device details file format now includes server IP for accurate cross-server device lookup.
- Run script now checks actual attachment status via `usbip port` after mount, instead of parsing the mount script.

## [0.2.0-beta] - 2025-10-28

### Changed

- Configuration format: `bus_id` → `device_id` for improved user experience and more reliable device identification.
- Automatic bus ID resolution from device IDs via discovery for better portability across different USB port topologies.
- Enhanced device detachment logging to include device descriptions (Bus ID and Server IP) instead of just port numbers for better troubleshooting.
- Improved detach script error handling and made it executable.

### Added

- Support for both `device_id` (Vendor:Product ID format like `0658:0200`) and `bus_id` (Port format like `1-1.2`) in a single `device_or_bus_id` field. The script automatically detects the format and handles it appropriately.
- `name` field for each device to provide descriptive labels for better readability and management in logs and UI.

### Breaking Changes

- **UPGRADE NOTE**: When upgrading from v0.1.x or earlier, you must completely reinstall the app (uninstall, activate "Also permanently delete this app's data" → install) for the new configuration format to take effect. Turn off protection mode. [Read more here about it](#security-considerations)

## [0.1.3] - 2024-12-21

### Changed

- Added an automation example to the README.md.

## [0.1.2] - 2024-10-18

### Added

- `log_level` option to configure the verbosity of the app logs.
- Enhanced scripts to respect the `log_level` setting for better debugging.

## [0.1.1] - 2024-10-09

### Added

- `repository.yaml` file for Home Assistant app repository metadata, enabling app discovery and compatibility with Home Assistant.

## [0.1.0] - 2024-10-07

### Added

- Initial release.

---

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
