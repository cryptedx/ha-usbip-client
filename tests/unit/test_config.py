"""Unit tests for usbip_lib.config module."""

import json
from pathlib import Path

import pytest
import yaml

from usbip_lib.config import (
    format_server,
    get_app_config,
    get_app_state,
    get_default_server,
    get_device_server,
    get_port_errors,
    get_unique_servers,
    list_installed_apps,
    normalize_app_config,
    normalize_dependent_apps_config,
    normalize_notification_config,
    normalize_post_reattach_actions_config,
    parse_port,
    resolve_server,
    restart_app,
    send_ha_notification,
    set_app_config,
    split_server,
    supervisor_request,
)

from testdata import (
    SAMPLE_APP_CONFIG,
    SAMPLE_APP_INFO_RESPONSE_STARTED,
    SAMPLE_APP_INFO_RESPONSE_STOPPED,
    SAMPLE_APP_RESTART_RESPONSE,
    SAMPLE_APPS_LIST_RESPONSE,
    SAMPLE_SUPERVISOR_INFO_RESPONSE,
)

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml"


class TestSupervisorRequest:
    def test_get_success(self, mock_supervisor_api):
        result = supervisor_request("GET", "/addons/self/info", token="test-token")
        assert result["result"] == "ok"

    def test_post_with_data(self, mock_supervisor_api):
        result = supervisor_request(
            "POST",
            "/addons/self/options",
            {"options": {"log_level": "debug"}},
            token="test-token",
        )
        assert result["result"] == "ok"

    def test_connection_error(self, mocker):
        mocker.patch(
            "usbip_lib.config.urllib.request.urlopen",
            side_effect=Exception("connection refused"),
        )
        result = supervisor_request("GET", "/addons/self/info", token="test")
        assert result["result"] == "error"
        assert "connection refused" in result["message"]


class TestGetAppConfig:
    def test_success(self, mock_supervisor_api):
        config = get_app_config(token="test-token")
        assert config["log_level"] == "info"
        assert config["usbipd_server_address"] == "192.168.1.44"
        assert len(config["devices"]) == 2
        assert "webui_port" not in config

    def test_api_error(self, mocker):
        resp = mocker.Mock()
        resp.read.return_value = json.dumps({"result": "error"}).encode()
        resp.__enter__ = mocker.Mock(return_value=resp)
        resp.__exit__ = mocker.Mock(return_value=False)
        mocker.patch("usbip_lib.config.urllib.request.urlopen", return_value=resp)
        config = get_app_config(token="test")
        assert config == {}

    def test_migrates_legacy_dependent_key(self, mocker):
        legacy_options = {
            "log_level": "info",
            "dependent_addons": [{"name": "Z2M", "slug": "z2m"}],
        }
        response = {"result": "ok", "data": {"options": legacy_options}}
        resp = mocker.Mock()
        resp.read.return_value = json.dumps(response).encode()
        resp.__enter__ = mocker.Mock(return_value=resp)
        resp.__exit__ = mocker.Mock(return_value=False)
        mocker.patch("usbip_lib.config.urllib.request.urlopen", return_value=resp)

        config = get_app_config(token="test")
        assert config["dependent_apps"] == [{"name": "Z2M", "slug": "z2m"}]
        assert "dependent_addons" not in config


class TestSetAppConfig:
    def test_success(self, mock_supervisor_api):
        result = set_app_config({"log_level": "debug"}, token="test-token")
        assert result["result"] == "ok"

    def test_discards_imported_legacy_webui_port(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        resp = mocker.Mock()
        resp.read.return_value = json.dumps({"result": "ok"}).encode()
        resp.__enter__ = mocker.Mock(return_value=resp)
        resp.__exit__ = mocker.Mock(return_value=False)
        mock_urlopen.return_value = resp

        result = set_app_config(
            {"log_level": "debug", "webui_port": 18199},
            token="test-token",
        )

        assert result["result"] == "ok"

        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data.decode("utf-8"))
        assert payload["options"]["log_level"] == "debug"
        assert "webui_port" not in payload["options"]
        assert "network" not in payload

    def test_normalizes_legacy_dependent_key_before_post(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        resp = mocker.Mock()
        resp.read.return_value = json.dumps({"result": "ok"}).encode()
        resp.__enter__ = mocker.Mock(return_value=resp)
        resp.__exit__ = mocker.Mock(return_value=False)
        mock_urlopen.return_value = resp

        result = set_app_config(
            {"dependent_addons": [{"name": "Z2M", "slug": "z2m"}]},
            token="test-token",
        )
        assert result["result"] == "ok"

        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data.decode("utf-8"))
        options = payload["options"]
        assert options["dependent_apps"] == [{"name": "Z2M", "slug": "z2m"}]
        assert "dependent_addons" not in options


class TestDeviceMappingOfDependentApps:
    def test_schema_keeps_mapping_optional(self):
        config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
        app_schema = config["schema"]["dependent_apps"][0]

        # Supervisor reads the optional marker from the list element. With a
        # plain "str" every existing config without a mapping would be rejected.
        assert app_schema["devices"] == ["str?"]

    def test_normalizing_keeps_mapping(self):
        apps = [{"name": "Z2M", "slug": "z2m", "devices": ["Zigbee Stick"]}]

        config, changed = normalize_app_config(
            {
                "dependent_apps": apps,
                "notifications_enabled": True,
                "notification_types": [],
                "post_reattach_actions": [],
            }
        )

        assert changed is False
        assert config["dependent_apps"] == apps


class TestNormalizeAppConfig:
    def test_normalize_app_config_runs_all_normalizers(self):
        config, changed = normalize_app_config(
            {
                "dependent_addons": [{"name": "Z2M", "slug": "z2m"}],
                "notifications_enabled": "yes",
                "post_reattach_actions": "invalid",
            }
        )

        assert changed is True
        assert config["dependent_apps"] == [{"name": "Z2M", "slug": "z2m"}]
        assert config["notifications_enabled"] is True
        assert config["post_reattach_actions"] == []


class TestNormalizeDependentAppsConfig:
    def test_returns_empty_for_non_dict(self):
        config, changed = normalize_dependent_apps_config([])
        assert config == {}
        assert changed is False

    def test_empty_dict_is_unchanged(self):
        config, changed = normalize_dependent_apps_config({})
        assert config == {}
        assert changed is False

    def test_adds_missing_dependent_apps_key(self):
        config, changed = normalize_dependent_apps_config({"log_level": "info"})
        assert changed is True
        assert config["dependent_apps"] == []


class TestNormalizePostReattachActionsConfig:
    def test_adds_missing_post_reattach_actions_key(self):
        config, changed = normalize_post_reattach_actions_config({"log_level": "info"})

        assert changed is True
        assert config["post_reattach_actions"] == []

    def test_keeps_valid_action_and_caps_timeout(self):
        config, changed = normalize_post_reattach_actions_config(
            {
                "post_reattach_actions": [
                    {
                        "name": "Companion surface rescan",
                        "url": "http://companion:8000/api/surfaces/rescan",
                        "method": "post",
                        "timeout": 30,
                    }
                ]
            }
        )

        assert changed is True
        assert config["post_reattach_actions"] == [
            {
                "name": "Companion surface rescan",
                "url": "http://companion:8000/api/surfaces/rescan",
                "method": "POST",
                "timeout": 3,
            }
        ]

    def test_drops_invalid_action_urls(self):
        config, changed = normalize_post_reattach_actions_config(
            {
                "post_reattach_actions": [
                    {"name": "Bad", "url": "file:///tmp/nope", "method": "POST"}
                ]
            }
        )

        assert changed is True
        assert config["post_reattach_actions"] == []


class TestGetUniqueServers:
    def test_collects_default_and_device_servers(self):
        servers = get_unique_servers(
            {
                "usbipd_server_address": "192.168.1.44",
                "devices": [
                    {"server": "192.168.1.45"},
                    {"server": "192.168.1.44"},
                    {},
                ],
            }
        )
        assert servers == {"192.168.1.44", "192.168.1.45"}

    def test_handles_invalid_inputs(self):
        assert get_unique_servers({}) == set()
        assert get_unique_servers({"devices": [None, "bad", {"server": ""}]}) == set()
        assert get_unique_servers([]) == set()

    def test_ports_on_one_host_are_separate_servers(self):
        servers = get_unique_servers(
            {
                "usbipd_server_address": "192.168.1.44",
                "devices": [{}, {"port": 4000}, {"server": "h2"}, {"port": 3240}],
            }
        )
        assert servers == {"192.168.1.44", "192.168.1.44:4000", "h2"}


class TestServerPort:
    def test_schema_keeps_ports_optional(self):
        schema = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))["schema"]
        assert schema["usbipd_server_port"] == "port?"
        assert schema["devices"][0]["port"] == "port?"

    @pytest.mark.parametrize("value", [1, 3240, 65535, "4000"])
    def test_parse_port_accepts(self, value):
        assert parse_port(value) == int(value)

    @pytest.mark.parametrize(
        "value", [0, 65536, -1, True, 1.5, None, "", "abc", "4000 -d", [4000]]
    )
    def test_parse_port_rejects(self, value):
        assert parse_port(value) is None

    @pytest.mark.parametrize(
        ("global_port", "device", "expected"),
        [
            (None, {}, "host"),
            (3240, {}, "host"),
            (4000, {}, "host:4000"),
            (4000, {"port": 5000}, "host:5000"),
            (4000, {"port": 3240}, "host"),
            (None, {"port": 5000}, "host:5000"),
            (4000, {"server": "other"}, "other:4000"),
            (None, {"server": "other", "port": 5000}, "other:5000"),
            (None, {"server": None, "port": None}, "host"),
            (4000, {"server": "h:5000", "port": 6000}, "h:6000"),
            (4000, {"server": "h:5000"}, "h:5000"),
            (None, {"server": "[fe80::1]"}, "fe80::1"),
            (None, {"server": "h:0"}, ""),
            (None, {"port": 0}, ""),
            (0, {}, ""),
            (0, {"port": 5000}, "host:5000"),
        ],
    )
    def test_effective_port(self, global_port, device, expected):
        config = {"usbipd_server_address": "host", "usbipd_server_port": global_port}
        assert get_device_server(config, device) == expected

    def test_port_without_address_is_no_server(self):
        assert get_device_server({"usbipd_server_port": 4000}, {"port": 5000}) == ""

    @pytest.mark.parametrize(
        ("server", "expected"),
        [
            ("host", ("host", 3240)),
            ("host:4000", ("host", 4000)),
            ("[fe80::1]:4000", ("fe80::1", 4000)),
            ("fe80::1", ("fe80::1", 3240)),
            ("[fe80::1]", ("fe80::1", 3240)),
            ("::1", ("::1", 3240)),
            ("1::", ("1::", 3240)),
        ],
    )
    def test_split_server(self, server, expected):
        assert split_server(server) == expected

    @pytest.mark.parametrize("host", ["host", "fe80::1"])
    @pytest.mark.parametrize("port", [3240, 4000])
    def test_format_and_split_round_trip(self, host, port):
        assert split_server(format_server(host, port)) == (host, port)

    @pytest.mark.parametrize(
        "options",
        [
            {"usbipd_server_port": 0},
            {"usbipd_server_address": "h:70000"},
            {"devices": [{"name": "Stick", "port": 65536}]},
            {"devices": [{"name": "Stick", "server": "h:0"}]},
        ],
    )
    def test_invalid_port_is_not_sent_to_supervisor(self, mocker, options):
        request = mocker.patch("usbip_lib.config.supervisor_request")

        result = set_app_config(options)

        assert result["result"] == "error"
        assert "between 1 and 65535" in result["message"]
        request.assert_not_called()

    @pytest.mark.parametrize("address", ["h:", "h:0", "h:99999", "h:x", "[fe80::1]:0"])
    def test_invalid_port_in_address_is_rejected(self, address):
        with pytest.raises(ValueError, match="between 1 and 65535"):
            resolve_server(address)

    def test_all_invalid_ports_are_named(self):
        config = {
            "usbipd_server_address": "h:70000",
            "devices": [
                {"name": "A", "server": "h:0"},
                {"name": "B", "port": 0},
                {"name": "C", "server": "fe80::1", "port": 4000},
            ],
        }
        assert get_port_errors(config) == [
            "Invalid usbipd_server_address: port must be between 1 and 65535",
            "Invalid server of A: port must be between 1 and 65535",
            "Invalid port of B: port must be between 1 and 65535",
        ]
        assert get_default_server(config) == ""
        assert get_unique_servers(config) == {"[fe80::1]:4000"}

    def test_valid_ports_are_sent_to_supervisor(self, mocker):
        request = mocker.patch(
            "usbip_lib.config.supervisor_request", return_value={"result": "ok"}
        )
        options = {"usbipd_server_port": 4000, "devices": [{"port": 5000}]}

        assert set_app_config(options)["result"] == "ok"
        sent = request.call_args.args[2]["options"]
        assert sent["usbipd_server_port"] == 4000
        assert sent["devices"] == [{"port": 5000}]


class TestSendHaNotification:
    def test_calls_api(self, mock_supervisor_api):
        # Should not raise
        send_ha_notification("Title", "Message", token="test-token")
        assert mock_supervisor_api.called

    def test_skips_when_notifications_disabled(self, mocker):
        mocker.patch(
            "usbip_lib.config.get_app_config",
            return_value={
                "notifications_enabled": False,
                "notification_types": ["device_lost"],
            },
        )
        mock_supervisor_request = mocker.patch("usbip_lib.config.supervisor_request")

        send_ha_notification(
            "Title",
            "Message",
            notification_type="device_lost",
            token="test-token",
        )

        mock_supervisor_request.assert_not_called()

    def test_filters_by_notification_type(self, mocker):
        mocker.patch(
            "usbip_lib.config.get_app_config",
            return_value={
                "notifications_enabled": True,
                "notification_types": ["app_down"],
            },
        )
        mock_supervisor_request = mocker.patch("usbip_lib.config.supervisor_request")

        send_ha_notification(
            "Title",
            "Message",
            notification_type="device_lost",
            token="test-token",
        )

        mock_supervisor_request.assert_not_called()

    def test_bypass_type_filter_still_sends(self, mocker):
        mocker.patch(
            "usbip_lib.config.get_app_config",
            return_value={
                "notifications_enabled": True,
                "notification_types": ["device_lost"],
            },
        )
        mock_supervisor_request = mocker.patch("usbip_lib.config.supervisor_request")

        send_ha_notification(
            "Title",
            "Message",
            notification_type="flap_critical",
            bypass_type_filter=True,
            token="test-token",
        )

        mock_supervisor_request.assert_called_once()


class TestNormalizeNotificationConfig:
    def test_returns_empty_for_non_dict(self):
        config, changed = normalize_notification_config([])
        assert config == {}
        assert changed is False

    def test_empty_dict_is_unchanged(self):
        config, changed = normalize_notification_config({})
        assert config == {}
        assert changed is False

    def test_adds_missing_notification_defaults(self):
        config, changed = normalize_notification_config({"log_level": "info"})
        assert changed is True
        assert config["notifications_enabled"] is True
        assert config["notification_types"] == [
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

    def test_deduplicates_and_filters_invalid_types(self):
        config, changed = normalize_notification_config(
            {
                "notifications_enabled": True,
                "notification_types": [
                    "device_lost",
                    "device_lost",
                    "invalid_type",
                    "app_down",
                    123,
                ],
            }
        )
        assert changed is True
        assert config["notification_types"] == ["device_lost", "app_down"]

    def test_replaces_invalid_enabled_value(self):
        config, changed = normalize_notification_config(
            {
                "notifications_enabled": "yes",
                "notification_types": ["device_lost"],
            }
        )
        assert changed is True
        assert config["notifications_enabled"] is True


# ---------------------------------------------------------------------------
# App management tests
# ---------------------------------------------------------------------------


def _make_mock_response(mocker, data):
    """Create a mock HTTP response returning the given data dict."""
    resp = mocker.Mock()
    resp.read.return_value = json.dumps(data).encode()
    resp.__enter__ = mocker.Mock(return_value=resp)
    resp.__exit__ = mocker.Mock(return_value=False)
    return resp


class TestListInstalledApps:
    def test_success(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(
            mocker, SAMPLE_APPS_LIST_RESPONSE
        )

        apps = list_installed_apps(token="test-token")
        assert len(apps) == 4
        slugs = [a["slug"] for a in apps]
        assert "45df7312_zigbee2mqtt" in slugs
        assert "core_zwave_js" in slugs
        # Check structure
        z2m = next(a for a in apps if a["slug"] == "45df7312_zigbee2mqtt")
        assert z2m["name"] == "Zigbee2MQTT"
        assert z2m["state"] == "started"

    def test_api_error(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(mocker, {"result": "error"})
        apps = list_installed_apps(token="test")
        assert apps == []

    def test_connection_error(self, mocker):
        mocker.patch(
            "usbip_lib.config.urllib.request.urlopen",
            side_effect=Exception("connection refused"),
        )
        apps = list_installed_apps(token="test")
        assert apps == []


class TestGetAppState:
    def test_started(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(
            mocker, SAMPLE_APP_INFO_RESPONSE_STARTED
        )
        state = get_app_state("45df7312_zigbee2mqtt", token="test")
        assert state == "started"

    def test_stopped(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(
            mocker, SAMPLE_APP_INFO_RESPONSE_STOPPED
        )
        state = get_app_state("core_zwave_js", token="test")
        assert state == "stopped"

    def test_api_error_returns_unknown(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(mocker, {"result": "error"})
        state = get_app_state("nonexistent", token="test")
        assert state == "unknown"

    def test_connection_error_returns_unknown(self, mocker):
        mocker.patch(
            "usbip_lib.config.urllib.request.urlopen",
            side_effect=Exception("timeout"),
        )
        state = get_app_state("something", token="test")
        assert state == "unknown"


class TestRestartApp:
    def test_success(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(
            mocker, SAMPLE_APP_RESTART_RESPONSE
        )
        result = restart_app("45df7312_zigbee2mqtt", token="test")
        assert result is True

        # Verify correct endpoint was called
        call_args = mock_urlopen.call_args
        req = call_args[0][0]
        assert "/addons/45df7312_zigbee2mqtt/restart" in req.full_url
        assert req.method == "POST"
        assert call_args.kwargs["timeout"] == 150

    def test_failure(self, mocker):
        mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
        mock_urlopen.return_value = _make_mock_response(
            mocker, {"result": "error", "message": "app not found"}
        )
        result = restart_app("nonexistent", token="test")
        assert result is False

    def test_connection_error(self, mocker):
        mocker.patch(
            "usbip_lib.config.urllib.request.urlopen",
            side_effect=Exception("connection refused"),
        )
        result = restart_app("something", token="test")
        assert result is False
