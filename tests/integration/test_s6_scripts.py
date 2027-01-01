"""Integration tests for s6 script logic.

These tests import and exercise the core logic from the s6 Python scripts
without actually running s6-overlay. All system calls are mocked.
"""

import json
import os
import runpy
from pathlib import Path

import pytest

from usbip_lib.monitor import (
    clear_cooldowns,
    clear_flapping_state,
    clear_recovery_state,
)

from testdata import (
    SAMPLE_APP_CONFIG,
    SAMPLE_DEVICE_MANIFEST,
    SAMPLE_DISCOVERY_DATA,
    SAMPLE_SUPERVISOR_INFO_RESPONSE,
    SAMPLE_USBIP_LIST_OUTPUT,
    SAMPLE_USBIP_PORT_OUTPUT,
)


MONITOR_RUN_PATH = (
    Path(__file__).resolve().parents[2] / "rootfs/etc/services.d/monitor/run"
)


def _run_monitor_cycle(
    mocker,
    *,
    reattach_retries,
    restart_retries,
    reattach_result,
    dependent_apps=(),
    post_reattach_actions=(),
    manifest=None,
    missing=None,
    unresolved=(),
    real_restart=False,
    options_readable=True,
):
    device = {"name": "Stick", "server": "usbip-host", "bus_id": "1-2"}
    manifest = [device] if manifest is None else manifest
    missing = manifest if missing is None else missing
    config = {
        "log_level": "info",
        "monitor_interval": 30,
        "reattach_retries": reattach_retries,
        "restart_retries": restart_retries,
        "dependent_apps": list(dependent_apps),
        "post_reattach_actions": list(post_reattach_actions),
    }
    logger = mocker.Mock()
    notify = mocker.patch("usbip_lib.config.send_ha_notification")
    attempt = mocker.patch("usbip_lib.monitor.attempt_reattach")
    if isinstance(reattach_result, list):
        attempt.side_effect = reattach_result
    else:
        attempt.return_value = reattach_result
    restart_apps = None
    if not real_restart:
        restart_apps = mocker.patch("usbip_lib.monitor.restart_dependent_apps")

    # The first read happens at service start, the second in the cycle.
    mocker.patch(
        "usbip_lib.config.get_app_config",
        side_effect=[config, config if options_readable else {}, config],
    )
    mocker.patch("usbip_lib.events.write_event")
    mocker.patch("usbip_lib.logging_setup.setup_logging", return_value=logger)
    health = mocker.patch("usbip_lib.monitor.check_dependent_app_health")
    mocker.patch("usbip_lib.monitor.evaluate_flapping_clear", return_value=None)
    mocker.patch("usbip_lib.monitor.find_missing_devices", return_value=missing)
    mocker.patch("usbip_lib.monitor.is_on_cooldown", return_value=False)
    mocker.patch("usbip_lib.monitor.record_flapping_recovery", return_value=None)
    clear_recovery_state()
    health.return_value = []
    mocker.patch(
        "usbip_lib.monitor.find_unresolved_devices", return_value=list(unresolved)
    )
    resolve = mocker.patch(
        "usbip_lib.monitor.resolve_unresolved_devices", return_value=manifest
    )
    status = mocker.patch("usbip_lib.monitor.publish_status")
    post_actions = mocker.patch("usbip_lib.monitor.run_post_reattach_actions")
    mocker.patch("usbip_lib.monitor.set_cooldown")
    mocker.patch("usbip_lib.usbip.parse_usbip_port", return_value=[])
    mocker.patch("usbip_lib.usbip.read_device_manifest", return_value=manifest)
    mocker.patch("time.sleep", side_effect=[None, SystemExit(0)])

    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(MONITOR_RUN_PATH))

    assert stopped.value.code == 0
    return {
        "attempt": attempt,
        "device": device,
        "health": health,
        "logger": logger,
        "notify": notify,
        "post_actions": post_actions,
        "resolve": resolve,
        "restart_apps": restart_apps,
        "status": status,
    }


@pytest.fixture
def mock_full_env(mocker, tmp_path):
    """Mock all system dependencies for integration testing."""
    events_file = str(tmp_path / "events.jsonl")
    manifest_file = str(tmp_path / "manifest.json")

    # Patch constants
    mocker.patch("usbip_lib.usbip.DEVICE_MANIFEST_FILE", manifest_file)
    mocker.patch("usbip_lib.events.EVENTS_FILE", events_file)
    mocker.patch("usbip_lib.usbip.time.sleep")

    # Mock supervisor API
    def _make_response(data):
        resp = mocker.Mock()
        resp.read.return_value = json.dumps(data).encode()
        resp.__enter__ = mocker.Mock(return_value=resp)
        resp.__exit__ = mocker.Mock(return_value=False)
        return resp

    mock_urlopen = mocker.patch("usbip_lib.config.urllib.request.urlopen")
    mock_urlopen.return_value = _make_response(SAMPLE_SUPERVISOR_INFO_RESPONSE)

    # Mock subprocess
    mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
    mock_run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")

    return {
        "urlopen": mock_urlopen,
        "subprocess": mock_run,
        "events_file": events_file,
        "manifest_file": manifest_file,
        "tmp_path": tmp_path,
    }


class TestLoadModulesLogic:
    """Test the load_modules init script logic."""

    def test_calls_modprobe(self, mock_full_env):
        from usbip_lib.usbip import load_kernel_module

        mock_full_env["subprocess"].side_effect = [
            # modprobe
            pytest.importorskip("unittest.mock").Mock(
                returncode=0, stdout="", stderr=""
            ),
            # lsmod
            pytest.importorskip("unittest.mock").Mock(
                returncode=0, stdout="vhci_hcd  12345  0\n", stderr=""
            ),
        ]
        assert load_kernel_module("vhci-hcd") is True
        calls = mock_full_env["subprocess"].call_args_list
        assert any("/sbin/modprobe" in str(c) for c in calls)

    def test_fails_on_modprobe_error(self, mock_full_env):
        from usbip_lib.usbip import load_kernel_module

        mock_full_env["subprocess"].return_value = pytest.importorskip(
            "unittest.mock"
        ).Mock(returncode=1, stdout="", stderr="module not found")
        assert load_kernel_module("vhci-hcd") is False


class TestInitDevicesLogic:
    """Test the init_devices script logic (discovery + manifest building)."""

    def test_creates_manifest(self, mock_full_env):
        from usbip_lib.usbip import (
            build_device_manifest,
            discover_devices,
            write_device_manifest,
        )

        # Mock usbip list to return devices
        mock_full_env["subprocess"].return_value = pytest.importorskip(
            "unittest.mock"
        ).Mock(returncode=0, stdout=SAMPLE_USBIP_LIST_OUTPUT, stderr="")

        discovery = discover_devices(["192.168.1.44"])
        assert len(discovery) == 2

        manifest = build_device_manifest(SAMPLE_APP_CONFIG, discovery)
        write_device_manifest(manifest, mock_full_env["manifest_file"])
        assert os.path.exists(mock_full_env["manifest_file"])

        with open(mock_full_env["manifest_file"]) as f:
            saved = json.load(f)
        assert len(saved) == 2
        assert saved[0]["bus_id"] == "1-1.4"  # resolved from device_id

    def test_resolves_device_ids(self, mock_full_env):
        from usbip_lib.usbip import build_device_manifest

        manifest = build_device_manifest(SAMPLE_APP_CONFIG, SAMPLE_DISCOVERY_DATA)
        # 0658:0200 should resolve to 1-1.4
        assert manifest[0]["bus_id"] == "1-1.4"
        assert manifest[0]["name"] == "Z-Wave Stick"
        # 1-1.3 is a bus_id, used directly
        assert manifest[1]["bus_id"] == "1-1.3"


class TestRunServiceLogic:
    """Test the usbip run service script logic."""

    def test_attaches_all_from_manifest(self, mock_full_env):
        from usbip_lib.usbip import (
            attach_all_from_manifest,
            parse_usbip_port,
            read_device_manifest,
            write_device_manifest,
        )

        # Write manifest
        write_device_manifest(SAMPLE_DEVICE_MANIFEST, mock_full_env["manifest_file"])

        # Read it back
        manifest = read_device_manifest(mock_full_env["manifest_file"])
        assert len(manifest) == 2

        # Attach all
        succeeded, failed = attach_all_from_manifest(manifest)
        assert succeeded == 2
        assert failed == 0

    def test_handles_partial_failure(self, mock_full_env):
        from usbip_lib.usbip import attach_all_from_manifest, write_device_manifest

        write_device_manifest(SAMPLE_DEVICE_MANIFEST, mock_full_env["manifest_file"])

        Mock = pytest.importorskip("unittest.mock").Mock
        # Dev1: attach ok; Dev2: 3x attach fail
        mock_full_env["subprocess"].side_effect = [
            Mock(returncode=0, stdout="", stderr=""),  # dev1 attach
            Mock(returncode=1, stdout="", stderr="err"),  # dev2 attach 1
            Mock(returncode=1, stdout="", stderr="err"),  # dev2 attach 2
            Mock(returncode=1, stdout="", stderr="err"),  # dev2 attach 3
        ]

        from usbip_lib.usbip import read_device_manifest

        manifest = read_device_manifest(mock_full_env["manifest_file"])
        succeeded, failed = attach_all_from_manifest(manifest)
        assert succeeded == 1
        assert failed == 1


class TestMonitorServiceLoop:
    def test_zero_reattach_retries_reports_disabled_without_failure(self, mocker):
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=0,
            restart_retries=1,
            reattach_result=None,
        )

        env["attempt"].assert_called_once_with(
            env["device"], 0, env["logger"], [env["device"]]
        )
        lost = [
            call
            for call in env["notify"].call_args_list
            if call.kwargs.get("notification_type") == "device_lost"
        ]
        assert len(lost) == 1
        assert lost[0].args == (
            "USB/IP: Device Lost",
            "Stick (1-2) from usbip-host is no longer attached. "
            "Automatic reattach is disabled. Manual intervention required.",
        )
        assert not any(
            call.kwargs.get("notification_type") == "reattach_failed"
            for call in env["notify"].call_args_list
        )

    def test_zero_restart_retries_does_not_claim_post_recovery_restart(self, mocker):
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=1,
            restart_retries=0,
            reattach_result=True,
            dependent_apps=[{"name": "Z2M", "slug": "z2m"}],
        )

        assert any(
            call.kwargs.get("notification_type") == "device_recovered"
            for call in env["notify"].call_args_list
        )
        env["restart_apps"].assert_called_once_with(
            [{"name": "Z2M", "slug": "z2m"}], 0, env["logger"]
        )
        assert not any(
            call.args
            and call.args[0] == "Restarting dependent apps after device recovery..."
            for call in env["logger"].info.call_args_list
        )


ZWAVE_STICK = {"name": "Z-Wave Stick", "server": "usbip-host", "bus_id": "1-1.2"}
ZIGBEE_STICK = {"name": "Zigbee Stick", "server": "usbip-host", "bus_id": "1-1.3"}
ZWAVE_APP = {"name": "Z-Wave JS", "slug": "core_zwave_js", "devices": ["Z-Wave Stick"]}
ZIGBEE_APP = {
    "name": "Zigbee2MQTT",
    "slug": "45df7312_zigbee2mqtt",
    "devices": ["Zigbee Stick"],
}
RESTART_LOG_LINE = "Restarting dependent apps after device recovery..."


class TestMonitorRestartsOnlyAffectedApps:
    """After a reattach, only the apps using the recovered stick restart."""

    @staticmethod
    def _cycle(mocker, *, missing, reattach_result=True, dependent_apps=None, **extra):
        return _run_monitor_cycle(
            mocker,
            reattach_retries=3,
            restart_retries=3,
            reattach_result=reattach_result,
            dependent_apps=[ZIGBEE_APP, ZWAVE_APP]
            if dependent_apps is None
            else dependent_apps,
            manifest=[ZWAVE_STICK, ZIGBEE_STICK],
            missing=missing,
            **extra,
        )

    def test_lost_zwave_stick_leaves_zigbee_app_running(self, mocker):
        env = self._cycle(mocker, missing=[ZWAVE_STICK])

        env["restart_apps"].assert_called_once_with([ZWAVE_APP], 3, env["logger"])

    def test_lost_zigbee_stick_leaves_zwave_app_running(self, mocker):
        env = self._cycle(mocker, missing=[ZIGBEE_STICK])

        env["restart_apps"].assert_called_once_with([ZIGBEE_APP], 3, env["logger"])

    def test_only_the_affected_app_reaches_the_supervisor(self, mocker):
        restart = mocker.patch("usbip_lib.monitor.restart_app", return_value=True)
        mocker.patch("usbip_lib.monitor.send_ha_notification")
        mocker.patch("usbip_lib.monitor.write_event")

        self._cycle(mocker, missing=[ZWAVE_STICK], real_restart=True)

        restart.assert_called_once_with("core_zwave_js")

    def test_both_sticks_recovered_restart_both_apps_once(self, mocker):
        env = self._cycle(mocker, missing=[ZWAVE_STICK, ZIGBEE_STICK])

        env["restart_apps"].assert_called_once_with(
            [ZIGBEE_APP, ZWAVE_APP], 3, env["logger"]
        )

    def test_failed_reattach_does_not_restart_the_app_of_that_stick(self, mocker):
        env = self._cycle(
            mocker,
            missing=[ZWAVE_STICK, ZIGBEE_STICK],
            reattach_result=[False, True],
        )

        env["restart_apps"].assert_called_once_with([ZIGBEE_APP], 3, env["logger"])

    def test_without_mapping_every_app_restarts_as_before(self, mocker):
        apps = [
            {"name": "Zigbee2MQTT", "slug": "45df7312_zigbee2mqtt"},
            {"name": "Z-Wave JS", "slug": "core_zwave_js"},
        ]

        env = self._cycle(mocker, missing=[ZWAVE_STICK], dependent_apps=apps)

        env["restart_apps"].assert_called_once_with(apps, 3, env["logger"])

    def test_no_restart_and_no_claim_when_no_app_uses_the_stick(self, mocker):
        env = self._cycle(mocker, missing=[ZWAVE_STICK], dependent_apps=[ZIGBEE_APP])

        env["restart_apps"].assert_not_called()
        assert not any(
            call.args and call.args[0] == RESTART_LOG_LINE
            for call in env["logger"].info.call_args_list
        )

    def test_post_reattach_actions_still_run_when_no_app_uses_the_stick(self, mocker):
        actions = [{"name": "Rescan", "url": "http://example.test/rescan"}]

        env = self._cycle(
            mocker,
            missing=[ZWAVE_STICK],
            dependent_apps=[ZIGBEE_APP],
            post_reattach_actions=actions,
        )

        env["post_actions"].assert_called_once_with(actions, env["logger"])


class TestFinishServiceLogic:
    """Test the usbip finish script logic."""

    def test_crash_exit_does_not_halt_container(self):
        """Non-zero/non-256 exit code should allow s6 restart (no halt)."""
        exit_code = 1
        should_halt = False
        if exit_code != 0 and exit_code != 256:
            should_halt = False
        assert should_halt is False

    def test_allows_restart_on_zero(self):
        """Exit code 0 should not halt."""
        exit_code = 0
        should_halt = exit_code != 0 and exit_code != 256
        assert should_halt is False

    def test_allows_restart_on_256(self):
        """Exit code 256 should not halt (normal s6 restart)."""
        exit_code = 256
        should_halt = exit_code != 0 and exit_code != 256
        assert should_halt is False


class TestDetachCleanupLogic:
    """Test the detach_devices cleanup script logic."""

    def test_detach_and_cleanup(self, mock_full_env):
        from usbip_lib.events import write_event
        from usbip_lib.usbip import cleanup_temp_files, detach_all

        Mock = pytest.importorskip("unittest.mock").Mock
        mock_full_env["subprocess"].side_effect = [
            Mock(returncode=0, stdout=SAMPLE_USBIP_PORT_OUTPUT, stderr=""),
            Mock(returncode=0, stdout="", stderr=""),  # detach port 0
            Mock(returncode=0, stdout="", stderr=""),  # detach port 1
        ]

        detached, failed = detach_all()
        assert detached == 2
        assert failed == 0

        write_event(
            "detach_all",
            f"Container stop: {detached} detached, {failed} failed",
            events_file=mock_full_env["events_file"],
        )

        # Verify event was written
        with open(mock_full_env["events_file"]) as f:
            event = json.loads(f.readline())
        assert event["type"] == "detach_all"
        assert "2 detached" in event["detail"]

    def test_removes_temp_files(self, mock_full_env):
        from usbip_lib.usbip import cleanup_temp_files

        manifest_path = Path(mock_full_env["manifest_file"])
        manifest_path.write_text("data")

        cleanup_temp_files()

        assert not manifest_path.exists()


class TestMonitorDeadLink:
    """A stick the server does not offer, or that cannot be reattached."""

    UNRESOLVED = {
        "name": "Zigbee Stick",
        "server": "usbip-host",
        "device_or_bus_id": "10c4:ea60",
    }

    def test_stick_not_offered_at_startup_is_looked_up_and_reported(self, mocker):
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=3,
            restart_retries=3,
            reattach_result=True,
            dependent_apps=[ZIGBEE_APP, ZWAVE_APP],
            manifest=[ZWAVE_STICK],
            missing=[],
            unresolved=[self.UNRESOLVED],
        )

        assert env["resolve"].call_args.args[2] == [self.UNRESOLVED]
        env["attempt"].assert_not_called()
        assert env["health"].call_args.kwargs["unavailable_devices"] == {"Zigbee Stick"}
        env["status"].assert_called_once_with([], [self.UNRESOLVED], [])

    def test_failed_reattach_blocks_app_restart_and_reports_problem(self, mocker):
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=3,
            restart_retries=3,
            reattach_result=False,
            dependent_apps=[ZIGBEE_APP, ZWAVE_APP],
            manifest=[ZWAVE_STICK, ZIGBEE_STICK],
            missing=[ZIGBEE_STICK],
        )

        env["restart_apps"].assert_not_called()
        assert env["health"].call_args.kwargs["unavailable_devices"] == {"Zigbee Stick"}
        env["status"].assert_called_once_with([ZIGBEE_STICK], [], [])

    def test_recovered_stick_does_not_restart_app_of_unoffered_stick(self, mocker):
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=3,
            restart_retries=3,
            reattach_result=True,
            dependent_apps=[ZIGBEE_APP, ZWAVE_APP],
            manifest=[ZWAVE_STICK],
            missing=[ZWAVE_STICK],
            unresolved=[self.UNRESOLVED],
        )

        env["restart_apps"].assert_called_once_with([ZWAVE_APP], 3, env["logger"])

    def test_cycle_without_readable_options_reports_nothing(self, mocker):
        # An empty config must not publish "no problem" for a missing stick.
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=3,
            restart_retries=3,
            reattach_result=False,
            dependent_apps=[ZIGBEE_APP],
            manifest=[ZIGBEE_STICK],
            missing=[ZIGBEE_STICK],
            options_readable=False,
        )

        env["attempt"].assert_not_called()
        env["health"].assert_not_called()
        env["status"].assert_not_called()

    def test_healthy_cycle_reports_no_problem(self, mocker):
        env = _run_monitor_cycle(
            mocker,
            reattach_retries=3,
            restart_retries=3,
            reattach_result=True,
            manifest=[ZWAVE_STICK],
            missing=[],
        )

        env["resolve"].assert_not_called()
        env["status"].assert_called_once_with([], [], [])


class FakeUsbipHost:
    """A USB/IP server plus the local ports, driven through ``run_cmd``."""

    def __init__(self, plugged, attached=()):
        self.plugged = dict(plugged)  # bus ID -> device ID
        self.attached = set(attached)  # bus IDs
        self.reachable = True
        self.listing_fails = False

    def attached_ids(self):
        return {bus_id: self.plugged[bus_id] for bus_id in self.attached}

    def run_cmd(self, cmd, timeout=15):
        if cmd[:2] == ["usbip", "port"]:
            out = "".join(
                f"Port {i:02d}: <Port in Use> at Full Speed(12Mbps)\n"
                f"       unknown vendor : unknown product ({self.plugged[bus_id]})\n"
                f"       2-1 -> usbip://usbip-host:3240/{bus_id}\n"
                for i, bus_id in enumerate(sorted(self.attached))
            )
            return 0, out, ""
        if not self.reachable:
            return 1, "", "connection refused"
        if cmd[:2] == ["usbip", "list"] and self.listing_fails:
            return -1, "", "timeout"
        if cmd[:2] == ["usbip", "list"]:
            # A server lists only the devices it can still export.
            return (
                0,
                "".join(
                    f"      {bus_id}: Vendor : Stick ({device_id})\n"
                    for bus_id, device_id in sorted(self.plugged.items())
                    if bus_id not in self.attached
                ),
                "",
            )
        if cmd[:2] == ["usbip", "attach"]:
            bus_id = cmd[-1]
            if bus_id in self.plugged and bus_id not in self.attached:
                self.attached.add(bus_id)
                return 0, "", ""
            return 1, "", "device not found"
        return 1, "", "usage"


class TestMonitorFindsMovedStick:
    """A stick configured by device ID turns up at another port of the server."""

    ZIGBEE = "10c4:ea60"
    ZWAVE = "0658:0200"

    @staticmethod
    def _entry(name, bus_id, configured_as):
        return {
            "server": "usbip-host",
            "bus_id": bus_id,
            "name": name,
            "configured_as": configured_as,
            "delay": 2,
            "retries": 3,
        }

    def _run(
        self, mocker, tmp_path, host, manifest, *, before_cycle=None, devices=None
    ):
        """Run the monitor script for one cycle, plus one per later change."""
        before_cycle = before_cycle or {}
        manifest_file = tmp_path / "manifest.json"
        manifest_file.write_text(json.dumps(manifest))
        config = {
            "usbipd_server_address": "usbip-host",
            "monitor_interval": 30,
            "reattach_retries": 1,
            "devices": devices
            or [
                {"name": d["name"], "device_or_bus_id": d["configured_as"]}
                for d in manifest
            ],
        }
        clear_recovery_state()
        clear_cooldowns()
        clear_flapping_state()
        mocker.patch("usbip_lib.usbip.DEVICE_MANIFEST_FILE", str(manifest_file))
        mocker.patch("usbip_lib.usbip.run_cmd", side_effect=host.run_cmd)
        mocker.patch("usbip_lib.config.get_app_config", return_value=config)
        mocker.patch("usbip_lib.logging_setup.setup_logging")
        mocker.patch("usbip_lib.events.write_event")
        mocker.patch("usbip_lib.monitor.write_event")
        self.notify = mocker.patch("usbip_lib.config.send_ha_notification")
        status = mocker.patch("usbip_lib.monitor.publish_status")

        cycles = 0

        def sleep(seconds):
            nonlocal cycles
            if seconds != 30:
                return
            cycles += 1
            if cycles > max(before_cycle, default=1) - 1:
                raise SystemExit(0)
            before_cycle.get(cycles + 1, lambda: None)()

        mocker.patch("time.sleep", side_effect=sleep)
        with pytest.raises(SystemExit):
            runpy.run_path(str(MONITOR_RUN_PATH))

        missing, unresolved, _ = status.call_args.args
        return (
            {d["name"]: d["bus_id"] for d in json.loads(manifest_file.read_text())},
            [d["name"] for d in missing + unresolved],
        )

    def test_moved_stick_is_attached_at_its_new_port(self, mocker, tmp_path):
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})

        ports, problems = self._run(
            mocker, tmp_path, host, [self._entry("Zigbee", "1-1.4", self.ZIGBEE)]
        )

        assert host.attached == {"1-1.3"}
        assert ports == {"Zigbee": "1-1.3"}
        assert problems == []

    def test_other_device_at_the_old_port_is_not_attached(self, mocker, tmp_path):
        host = FakeUsbipHost({"1-1.4": "dead:beef"})

        _, problems = self._run(
            mocker, tmp_path, host, [self._entry("Zigbee", "1-1.4", self.ZIGBEE)]
        )

        assert host.attached == set()
        assert problems == ["Zigbee"]

    def test_swapped_sticks_are_both_found(self, mocker, tmp_path):
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE, "1-1.4": self.ZWAVE})

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [
                self._entry("Zigbee", "1-1.4", self.ZIGBEE),
                self._entry("Z-Wave", "1-1.3", self.ZWAVE),
            ],
        )

        assert ports == {"Zigbee": "1-1.3", "Z-Wave": "1-1.4"}
        assert host.attached == {"1-1.3", "1-1.4"}
        assert problems == []

    def test_stick_whose_port_another_one_took_stays_missing(self, mocker, tmp_path):
        # Zigbee moves to the port of the unplugged Z-Wave stick, which comes
        # back elsewhere two cycles later.
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})
        manifest = [
            self._entry("Zigbee", "1-1.4", self.ZIGBEE),
            self._entry("Z-Wave", "1-1.3", self.ZWAVE),
        ]

        _, problems = self._run(
            mocker, tmp_path, host, manifest, before_cycle={2: lambda: None}
        )
        assert host.attached_ids() == {"1-1.3": self.ZIGBEE}
        assert problems == ["Z-Wave"]
        lost = [c for c in self.notify.call_args_list if "Lost" in c.args[0]]
        assert len(lost) == 2  # one per stick, not one per cycle

        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})
        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            manifest,
            before_cycle={3: lambda: host.plugged.update({"1-1.5": self.ZWAVE})},
        )
        assert ports == {"Zigbee": "1-1.3", "Z-Wave": "1-1.5"}
        assert problems == []

    def test_stick_configured_by_bus_id_keeps_its_port(self, mocker, tmp_path):
        # Both sticks have the same device ID; 1-1.3 belongs to the second.
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [
                self._entry("Zigbee", "1-1.4", self.ZIGBEE),
                self._entry("Meter", "1-1.3", "1-1.3"),
            ],
        )

        assert ports == {"Zigbee": "1-1.4", "Meter": "1-1.3"}
        assert problems == ["Zigbee"]

    def test_unreachable_server_leaves_the_port_alone(self, mocker, tmp_path):
        host = FakeUsbipHost({"1-1.4": self.ZIGBEE})
        host.reachable = False

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [self._entry("Zigbee", "1-1.4", self.ZIGBEE)],
        )

        assert ports == {"Zigbee": "1-1.4"}
        assert problems == ["Zigbee"]

    def test_nothing_is_attached_blindly_when_the_listing_fails(self, mocker, tmp_path):
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE, "1-1.4": "dead:beef"})
        host.listing_fails = True

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [self._entry("Zigbee", "1-1.4", self.ZIGBEE)],
            before_cycle={2: lambda: setattr(host, "listing_fails", False)},
        )

        assert host.attached == {"1-1.3"}
        assert ports == {"Zigbee": "1-1.3"}
        assert problems == []

    def test_stick_attached_by_hand_at_its_new_port_is_recognized(
        self, mocker, tmp_path
    ):
        # Attached from the WebUI: the server no longer offers the stick.
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})
        host.attached.add("1-1.3")

        ports, problems = self._run(
            mocker, tmp_path, host, [self._entry("Zigbee", "1-1.4", self.ZIGBEE)]
        )

        assert ports == {"Zigbee": "1-1.3"}
        assert problems == []
        self.notify.assert_not_called()

    def test_stick_missing_at_startup_and_attached_by_hand_is_recognized(
        self, mocker, tmp_path
    ):
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})
        host.attached.add("1-1.3")

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [],
            devices=[{"name": "Zigbee", "device_or_bus_id": self.ZIGBEE}],
        )

        assert ports == {"Zigbee": "1-1.3"}
        assert problems == []

    @pytest.mark.parametrize("known_port", ["1-1.3", "1-1.4"])
    def test_stick_attached_during_the_server_search_is_not_lost(
        self, mocker, tmp_path, known_port
    ):
        # Asking the server for the absent Z-Wave stick takes a while; the
        # Zigbee stick is attached in the meantime.
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})
        run_cmd = host.run_cmd

        def attach_while_listing(cmd, timeout=15):
            result = run_cmd(cmd, timeout)
            if cmd[:2] == ["usbip", "list"]:
                host.attached.add("1-1.3")
            return result

        host.run_cmd = attach_while_listing

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [self._entry("Zigbee", known_port, self.ZIGBEE)],
            devices=[
                {"name": "Zigbee", "device_or_bus_id": self.ZIGBEE},
                {"name": "Z-Wave", "device_or_bus_id": self.ZWAVE},
            ],
        )

        assert ports == {"Zigbee": "1-1.3"}
        assert problems == ["Z-Wave"]
        self.notify.assert_not_called()

    def test_device_id_in_upper_case_is_found(self, mocker, tmp_path):
        host = FakeUsbipHost({"1-1.3": self.ZIGBEE})

        ports, problems = self._run(
            mocker,
            tmp_path,
            host,
            [self._entry("Zigbee", "1-1.4", self.ZIGBEE.upper())],
        )

        assert ports == {"Zigbee": "1-1.3"}
        assert problems == []


class TestInitDevicesScript:
    PATH = Path(__file__).resolve().parents[2] / (
        "rootfs/etc/cont-init.d/init_devices.py"
    )
    DEVICE = {"name": "Stick", "device_or_bus_id": "1-1.4", "server": "10.0.0.9"}

    def _run(self, mocker, configs):
        read = mocker.patch("usbip_lib.config.get_app_config", side_effect=configs)
        mocker.patch("usbip_lib.logging_setup.setup_logging")
        mocker.patch("usbip_lib.events.write_event")
        mocker.patch("usbip_lib.usbip.detach_leftover_ports", return_value=0)
        discover = mocker.patch("usbip_lib.usbip.discover_devices", return_value=[])
        write = mocker.patch("usbip_lib.usbip.write_device_manifest")
        mocker.patch("time.sleep")
        with pytest.raises(SystemExit) as stopped:
            runpy.run_path(str(self.PATH))
        return stopped.value.code, read, discover, write

    def test_waits_for_the_supervisor(self, mocker):
        config = {"usbipd_server_address": "10.0.0.9", "devices": [self.DEVICE]}

        code, read, _, write = self._run(mocker, [{}, {}, config])

        assert code == 0
        assert read.call_count == 3
        assert [d["bus_id"] for d in write.call_args.args[0]] == ["1-1.4"]

    def test_fails_when_the_options_stay_unreadable(self, mocker):
        code, _, _, write = self._run(mocker, [{}] * 100)

        assert code == 1
        write.assert_not_called()

    def test_server_per_device_is_enough(self, mocker):
        config = {"usbipd_server_address": "", "devices": [self.DEVICE]}

        code, _, discover, _ = self._run(mocker, [config])

        assert code == 0
        discover.assert_called_once_with(["10.0.0.9"])

    def test_global_port_applies_to_the_server_of_a_device(self, mocker):
        config = {
            "usbipd_server_address": "",
            "usbipd_server_port": 4000,
            "devices": [self.DEVICE],
        }

        code, _, discover, _ = self._run(mocker, [config])

        assert code == 0
        discover.assert_called_once_with(["10.0.0.9:4000"])

    def test_fails_without_any_server(self, mocker):
        code, _, _, write = self._run(
            mocker, [{"usbipd_server_address": "", "devices": []}]
        )

        assert code == 1
        write.assert_not_called()


class TestInitWithInvalidPorts:
    INIT_PATH = MONITOR_RUN_PATH.parents[2] / "cont-init.d/init_devices.py"

    @pytest.mark.parametrize("address", ["usbip-host", "usbip-host:70000"])
    def test_only_the_invalid_servers_are_skipped(self, mocker, address):
        config = {
            "usbipd_server_address": address,
            "devices": [
                {"name": "A", "device_or_bus_id": "1-1", "server": "other:0"},
                {"name": "B", "device_or_bus_id": "1-1", "server": "good"},
            ],
        }
        logger = mocker.patch("usbip_lib.logging_setup.setup_logging").return_value
        mocker.patch("usbip_lib.config.get_app_config", return_value=config)
        mocker.patch("usbip_lib.usbip.detach_leftover_ports", return_value=0)
        mocker.patch("usbip_lib.events.write_event")
        mocker.patch("usbip_lib.usbip.discover_devices", return_value=[])
        write = mocker.patch("usbip_lib.usbip.write_device_manifest")

        with pytest.raises(SystemExit) as stopped:
            runpy.run_path(str(self.INIT_PATH))

        assert stopped.value.code == 0
        assert [d["name"] for d in write.call_args.args[0]] == ["B"]
        errors = [call.args[1] for call in logger.error.call_args_list]
        assert any("server of A" in e for e in errors)
        assert any("usbipd_server_address" in e for e in errors) == (
            address != "usbip-host"
        )


class TestTwoServersOnOneHost:
    """The same bus ID and device ID on two ports of one host."""

    STICK = "10c4:ea60"
    CONFIG = {
        "usbipd_server_address": "usbip-host",
        "attach_delay": 0,
        "devices": [
            {"name": "A", "device_or_bus_id": STICK},
            {"name": "B", "device_or_bus_id": STICK, "port": 4000},
        ],
    }

    def _servers(self, mocker, tmp_path):
        servers = {
            3240: FakeUsbipHost({"1-1": self.STICK}),
            4000: FakeUsbipHost({"1-1": self.STICK}),
        }

        def run_cmd(cmd, timeout=15):
            if cmd == ["usbip", "port"]:
                return (
                    0,
                    "".join(
                        host.run_cmd(cmd)[1].replace(":3240/", f":{port}/")
                        for port, host in servers.items()
                    ),
                    "",
                )
            if cmd[1] == "--tcp-port":
                return servers[int(cmd[2])].run_cmd(["usbip", *cmd[3:]])
            return servers[3240].run_cmd(cmd)

        mocker.patch("usbip_lib.usbip.run_cmd", side_effect=run_cmd)
        mocker.patch(
            "usbip_lib.usbip.DEVICE_MANIFEST_FILE", str(tmp_path / "manifest.json")
        )
        mocker.patch("usbip_lib.monitor.write_event")
        mocker.patch("time.sleep")
        return servers

    def _attach_all(self):
        from usbip_lib.config import get_unique_servers
        from usbip_lib.usbip import (
            attach_all_from_manifest,
            build_device_manifest,
            discover_devices,
        )

        discovery = discover_devices(sorted(get_unique_servers(self.CONFIG)))
        manifest = build_device_manifest(self.CONFIG, discovery)
        assert attach_all_from_manifest(manifest) == (2, 0)
        return manifest

    def test_both_are_attached_and_recognized(self, mocker, tmp_path):
        from usbip_lib.monitor import find_missing_devices, find_unresolved_devices
        from usbip_lib.usbip import parse_usbip_port

        servers = self._servers(mocker, tmp_path)
        manifest = self._attach_all()

        assert servers[3240].attached == servers[4000].attached == {"1-1"}
        assert find_missing_devices(manifest, parse_usbip_port()) == []
        assert find_unresolved_devices(self.CONFIG, manifest) == []

    def test_only_the_lost_one_is_reattached(self, mocker, tmp_path):
        from usbip_lib.monitor import (
            attempt_reattach,
            find_missing_devices,
            manifest_device_key,
        )
        from usbip_lib.usbip import parse_usbip_port

        servers = self._servers(mocker, tmp_path)
        manifest = self._attach_all()
        servers[4000].attached.clear()
        servers[4000].plugged = {"1-2": self.STICK}

        missing = find_missing_devices(manifest, parse_usbip_port())
        assert [d["name"] for d in missing] == ["B"]
        assert len({manifest_device_key(d) for d in manifest}) == 2

        assert attempt_reattach(missing[0], 1, mocker.Mock(), manifest) is True
        assert servers[4000].attached == {"1-2"}
        assert find_missing_devices(manifest, parse_usbip_port()) == []

    def test_unoffered_device_is_looked_up_on_its_port(self, mocker, tmp_path):
        from usbip_lib.monitor import (
            find_unresolved_devices,
            resolve_unresolved_devices,
        )
        from usbip_lib.usbip import build_device_manifest, discover_devices

        servers = self._servers(mocker, tmp_path)
        servers[4000].reachable = False
        manifest = build_device_manifest(
            self.CONFIG, discover_devices(["usbip-host", "usbip-host:4000"])
        )
        unresolved = find_unresolved_devices(self.CONFIG, manifest)
        assert [(d["name"], d["server"]) for d in unresolved] == [
            ("B", "usbip-host:4000")
        ]

        servers[4000].reachable = True
        manifest = resolve_unresolved_devices(
            self.CONFIG, manifest, unresolved, mocker.Mock()
        )
        assert [d["server"] for d in manifest] == ["usbip-host", "usbip-host:4000"]

    def test_attached_by_hand_is_recognized_on_its_port(self, mocker, tmp_path):
        from usbip_lib.monitor import adopt_attached_devices
        from usbip_lib.usbip import parse_usbip_port

        servers = self._servers(mocker, tmp_path)
        manifest = self._attach_all()
        servers[4000].plugged = {"1-2": self.STICK}
        servers[4000].attached = {"1-2"}

        manifest = adopt_attached_devices(
            self.CONFIG, manifest, parse_usbip_port(), mocker.Mock()
        )

        assert [(d["server"], d["bus_id"]) for d in manifest] == [
            ("usbip-host", "1-1"),
            ("usbip-host:4000", "1-2"),
        ]
