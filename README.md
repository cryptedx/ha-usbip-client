# USB/IP Client Home Assistant App

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]
![Project Maintenance][maintenance-shield]

This is a Home Assistant app that acts as a USB/IP client. It connects to an existing USB/IP server to access remote USB devices, making them available to Home Assistant.

## Background story

Huge thanks to [irakhlin's hassio-usbip-mounter](https://github.com/irakhlin/hassio-usbip-mounter) for the inspiration! While trying out his app, I encountered some strange behavior with my HA apps, so I had to remove it, leaving me with an unresolved challenge — how to achieve high availability on my Proxmox cluster. So, I decided to create my own USB/IP app, and here it is.

Special thanks to [rogerfar](https://github.com/rogerfar) and [Rene-Sackers](https://github.com/Rene-Sackers) for [their great ideas and discussions](https://github.com/cryptedx/ha-usbip-client/pull/8), which made it possible to mount devices via device ID in addition to bus ID.

## Contributing

For development, contribution, architecture details, and release automation see [DEVELOPER.md](DEVELOPER.md).
For the app publishing workflow see [docs/publishing.md](docs/publishing.md).

## Features

- Connects to a remote USB/IP server.
- Exposes remote USB devices for use in Home Assistant.
- Configurable log levels for easier debugging.
- **USB Device Monitoring**: Automatically detects lost USB devices and attempts reattachment with configurable retries and cooldowns.
- **Auto-Reattach**: Failed devices are reattached automatically after disconnection, with notifications sent to Home Assistant.
- **Dependent App Health Monitoring**: Monitors the health of dependent apps (e.g., Zigbee2MQTT, Z-Wave JS) and restarts them if they enter error state.
- **WebUI Dashboard**: Terminal-style web interface for device management, live logs, event timeline, and configuration editing.
- **Network Server Discovery**: Scan subnet for available USB/IP servers.
- **Bulk Operations**: Attach/detach all devices at once.
- **Real-time Notifications**: Push notifications to Home Assistant on device events.

## Installation

1. Add it to your Home Assistant app store as a custom repository.

    [![Open your Home Assistant instance and show the app repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https://github.com/cryptedx/ha-usbip-client)

2. Install the **USB/IP Client** app.
3. Configure the app options to specify the USB/IP server IP address, USB device bus IDs, and desired log level.
4. Start the app.

## Distribution and publishing

- This repository is published as a **Home Assistant App repository**.
- HACS is not used for publishing this app type.
- If a HACS package is needed in the future, it must be delivered as a separate HACS-compatible repository (for example, integration/card/theme), not as this app.

### Development branch install

⚠️ The development branch contains latest features and fixes, but may be unstable.

1. Add repository URL with dev branch: `https://github.com/cryptedx/ha-usbip-client.git#dev`
2. Follow the same installation steps.
3. Reinstall the app when switching between stable and development versions if needed.

## Configuration

- **log_level**: Optional log verbosity. Default `info`. Allowed: `trace`, `debug`, `info`, `notice`, `warning`, `error`, `fatal`.
- **usbipd_server_address**: IP address of the USB/IP server.
- **usbipd_server_port**: Optional TCP port of the USB/IP server. Default `3240`, range `1-65535`. It also applies to devices with their own `server`, unless they set `port`.
- **attach_delay**: Optional delay between attachment attempts. Default `2`, range `0-30`.
- **monitor_interval**: Optional health check interval. Default `30`, range `10-300`.
- **reattach_retries**: Optional reattach retries. Default `3`, range `0-10`; `0` disables automatic reattach attempts.
- **restart_retries**: Optional dependent app restart retries. Default `3`, range `0-10`; `0` disables automatic dependent app restart attempts.
- **dependent_apps**: Optional list with `name`, `slug` and optional `devices`.
  - **devices**: Names of the devices this app uses, spelled exactly like `name` in the `devices` option below. After a reattach, the app restarts only if one of these devices came back. Without this list, the app restarts after every reattach. If a listed name is not a configured device, the app also restarts after every reattach and the log shows a warning. Set this list in the app options; the WebUI keeps it but does not edit it.
- **post_reattach_actions**: Optional HTTP actions after a successful device reattach. Supports `GET` and `POST`; timeout is capped at `3` seconds. Configure these in the WebUI Configuration tab or Home Assistant app options.
- **Recovery limits**: A lost device is retried in 3 monitor cycles, then every 5 minutes. An unhealthy dependent app is restarted in at most 3 monitor cycles until it has run for 5 minutes again; an app with a `devices` list is not restarted while one of those devices is not attached.
- **Problem sensor**: The monitor publishes `binary_sensor.usbip_client_problem`. It is `on` while a configured device is not attached or a dependent app was given up on, or has been unreadable, starting or stopping for 5 minutes; the attributes `devices_not_attached`, `devices_not_offered_by_server` and `apps_not_restarted` name them. The entity is set through the Home Assistant API, so it has no settings page and reappears within one monitor cycle after a Home Assistant restart.
- **Recommended for dependent apps**: Let USB/IP Client manage dependent apps and disable **Start on boot** and **Watchdog** for each of them in Home Assistant.
- **devices**: Device list containing:
  - **name**: Display name.
  - **device_or_bus_id**: Bus ID (`1-1.1.3`) or USB device ID (`0658:0200`). A device ID is found again when the device moves to another port of the server. If the server has several devices with the same device ID, use the bus ID: by device ID the app may attach the other one.
  - **server**: Optional address of another USB/IP server for this device. Default `usbipd_server_address`.
  - **port**: Optional TCP port of the USB/IP server for this device. Default `usbipd_server_port`. Devices on the same host but different ports belong to different servers. The app shows a server on a port other than `3240` as `host:port`. A server address may also be written that way; `port` wins over a port in the address, which wins over `usbipd_server_port`.

Example:

```yaml
log_level: info
usbipd_server_address: "192.168.1.44"
attach_delay: 2
monitor_interval: 30
reattach_retries: 3
restart_retries: 3
dependent_apps:
  - name: "Zigbee2MQTT"
    slug: "45df7312_zigbee2mqtt"
    devices:
      - "Zigbee Stick"
  - name: "Z-Wave JS"
    slug: "core_zwave_js"
    devices:
      - "Z-Wave Stick"
post_reattach_actions:
  - name: "Companion surface rescan"
    url: "http://a0820fdc-bitfocus-companion:8000/api/surfaces/rescan"
    method: POST
    timeout: 3
devices:
  - name: "Zigbee Stick"
    device_or_bus_id: "1-1.1.3"
  - name: "Z-Wave Stick"
    device_or_bus_id: "1-1.2"
  - name: "Smart Meter Reader"
    device_or_bus_id: "1-1"
    server: "192.168.1.45"
    port: 3241
```

## Usage

- After startup, the app connects to the configured USB/IP server and attaches configured devices.
- Attached devices become available in Home Assistant integrations.
- Use the WebUI panel for discovery, attach/detach actions, logs, and event tracking.
- In the WebUI Configuration tab, you can add post-reattach HTTP actions without editing YAML.

## Screenshots

- **Dashboard**
  ![Dashboard][screenshot-dashboard]
- **Devices list**
  ![Devices][screenshot-devices]
- **Server discovery**
  ![Discovery][screenshot-discovery]
- **Live logs**
  ![Logs][screenshot-logs]
- **Event timeline**
  ![Events][screenshot-events]
- **Configuration editor**
  ![Config][screenshot-config]

## Security Considerations

The app performs kernel- and USB-level operations and therefore still requires elevated privileges on the host. Important changes and current facts:

- Protection Mode: **you do not need to disable Protection Mode** for the app to run — the app works with Protection Mode enabled.
- AppArmor: enabled by default with an addon-specific profile aligned to the actual runtime scripts and binaries.
- Required capabilities: the app requests only the kernel/network capabilities needed for USB/IP (`NET_ADMIN`, `SYS_ADMIN`, `SYS_MODULE`, `SYS_RAWIO`) and `vhci-hcd` kernel module access.
- Device access: raw USB and `/dev/vhci` are mapped explicitly instead of using Docker-style full privileged access.
- Network & host access: the app uses the container network for USB/IP communication. The WebUI listens on internal port 8099 and is available only through Home Assistant Ingress.
- Diagnostics: the Dashboard includes first-run checks (module loaded, usbip command available, server reachable) to speed up troubleshooting.

Recommendations

- Use the app in a trusted network environment and keep Home Assistant updated.
- Review the `privileged` settings in `config.yaml` before deploying to sensitive hosts.
- For development or advanced deployment details see `DEVELOPER.md`.

## License

This project is licensed under the MIT License.

[aarch64-shield]: https://img.shields.io/badge/aarch64-yes-green.svg
[amd64-shield]: https://img.shields.io/badge/amd64-yes-green.svg
[maintenance-shield]: https://img.shields.io/maintenance/yes/2026.svg

[screenshot-dashboard]: https://raw.githubusercontent.com/cryptedx/ha-usbip-client/dev/docs/images/10-dashboard.png
[screenshot-devices]: https://raw.githubusercontent.com/cryptedx/ha-usbip-client/dev/docs/images/20-devices.png
[screenshot-discovery]: https://raw.githubusercontent.com/cryptedx/ha-usbip-client/dev/docs/images/30-discovery.png
[screenshot-logs]: https://raw.githubusercontent.com/cryptedx/ha-usbip-client/dev/docs/images/40-logs.png
[screenshot-events]: https://raw.githubusercontent.com/cryptedx/ha-usbip-client/dev/docs/images/50-events.png
[screenshot-config]: https://raw.githubusercontent.com/cryptedx/ha-usbip-client/dev/docs/images/60-config.png
