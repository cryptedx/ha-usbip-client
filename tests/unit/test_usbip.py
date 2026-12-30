"""Unit tests for usbip_lib.usbip module."""

import subprocess

import pytest

from usbip_lib.usbip import (
    _parse_usbip_list_output,
    _parse_usbip_port_output,
    attach_all_from_manifest,
    attach_device,
    build_device_manifest,
    cleanup_temp_files,
    detach_all,
    detach_device,
    is_device_id,
    load_kernel_module,
    lookup_usb_name,
    parse_usbip_list,
    ping_server,
    read_device_manifest,
    resolve_device_id_to_bus_id,
    run_cmd,
    write_device_manifest,
)

from testdata import (
    SAMPLE_APP_CONFIG,
    SAMPLE_DEVICE_MANIFEST,
    SAMPLE_DISCOVERY_DATA,
    SAMPLE_USBIP_LIST_EMPTY,
    SAMPLE_USBIP_LIST_OUTPUT,
    SAMPLE_USBIP_PORT_EMPTY,
    SAMPLE_USBIP_PORT_OUTPUT,
    SAMPLE_USBIP_PORT_SINGLE,
)


# ---------------------------------------------------------------------------
# run_cmd
# ---------------------------------------------------------------------------
class TestRunCmd:
    def test_success(self, mocker):
        mocker.patch(
            "usbip_lib.usbip.subprocess.run",
            return_value=mocker.Mock(returncode=0, stdout="ok", stderr=""),
        )
        rc, out, err = run_cmd(["echo", "hello"])
        assert rc == 0
        assert out == "ok"

    def test_timeout(self, mocker):
        mocker.patch(
            "usbip_lib.usbip.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="test", timeout=5),
        )
        rc, out, err = run_cmd(["sleep", "999"], timeout=1)
        assert rc == -1
        assert err == "timeout"

    def test_exception(self, mocker):
        mocker.patch(
            "usbip_lib.usbip.subprocess.run",
            side_effect=FileNotFoundError("not found"),
        )
        rc, out, err = run_cmd(["nonexistent"])
        assert rc == -1
        assert "not found" in err


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
class TestParseUsbipPort:
    def test_empty(self):
        result = _parse_usbip_port_output(SAMPLE_USBIP_PORT_EMPTY)
        assert result == []

    def test_single_device(self):
        result = _parse_usbip_port_output(SAMPLE_USBIP_PORT_SINGLE)
        assert len(result) == 1
        d = result[0]
        assert d["port"] == 0
        assert d["status"] == "Port in Use"
        assert d["device_id"] == "0658:0200"
        assert d["server"] == "192.168.1.44"
        assert d["remote_busid"] == "1-1.4"

    def test_multiple_devices(self):
        result = _parse_usbip_port_output(SAMPLE_USBIP_PORT_OUTPUT)
        assert len(result) == 2
        assert result[0]["port"] == 0
        assert result[0]["device_id"] == "0658:0200"
        assert result[1]["port"] == 1
        assert result[1]["device_id"] == "10c4:ea60"

    def test_blank_input(self):
        result = _parse_usbip_port_output("")
        assert result == []

    def test_host_and_port_are_not_taken_for_a_device_id(self):
        out = (
            "Port 00: <Port in Use> at Full Speed(12Mbps)\n"
            "       unknown vendor : unknown product (10c4:ea60)\n"
            "       2-1 -> usbip://cafe:3240/1-1.3\n"
        )
        assert _parse_usbip_port_output(out)[0]["device_id"] == "10c4:ea60"

    @pytest.mark.parametrize(
        ("location", "server"),
        [
            ("cafe:3240", "cafe"),
            ("cafe:4000", "cafe:4000"),
            ("fe80::1:3240", "fe80::1"),
            ("fe80::1:4000", "[fe80::1]:4000"),
        ],
    )
    def test_server_keeps_a_port_other_than_the_default(self, location, server):
        out = SAMPLE_USBIP_PORT_SINGLE.replace("192.168.1.44:3240", location)
        device = _parse_usbip_port_output(out)[0]
        assert (device["server"], device["remote_busid"]) == (server, "1-1.4")


class TestParseUsbipList:
    def test_multiple_devices(self):
        result = _parse_usbip_list_output(SAMPLE_USBIP_LIST_OUTPUT, "192.168.1.44")
        assert len(result) == 2
        assert result[0]["busid"] == "1-1.3"
        assert result[0]["device_id"] == "10c4:ea60"
        assert result[0]["server"] == "192.168.1.44"
        assert "CP210x" in result[0]["name"]
        assert result[1]["busid"] == "1-1.4"
        assert result[1]["device_id"] == "0658:0200"

    def test_empty(self):
        result = _parse_usbip_list_output(SAMPLE_USBIP_LIST_EMPTY, "192.168.1.44")
        assert result == []

    def test_blank_input(self):
        result = _parse_usbip_list_output("", "192.168.1.44")
        assert result == []


class TestParseUsbipListCmd:
    def test_success(self, mocker):
        mocker.patch(
            "usbip_lib.usbip.run_cmd",
            return_value=(0, SAMPLE_USBIP_LIST_OUTPUT, ""),
        )
        from usbip_lib.usbip import parse_usbip_list

        result = parse_usbip_list("192.168.1.44")
        assert len(result) == 2

    def test_command_fails(self, mocker):
        mocker.patch(
            "usbip_lib.usbip.run_cmd",
            return_value=(1, "", "error"),
        )
        from usbip_lib.usbip import parse_usbip_list

        result = parse_usbip_list("192.168.1.44")
        assert result == []


# ---------------------------------------------------------------------------
# Device ID helpers
# ---------------------------------------------------------------------------
class TestIsDeviceId:
    @pytest.mark.parametrize(
        "value,expected",
        [
            ("0658:0200", True),
            ("10c4:ea60", True),
            ("ABCD:1234", True),
            ("abcd:ef01", True),
            ("1-1.4", False),
            ("1-1.3.2", False),
            ("0658:020", False),  # too short
            ("0658:02000", False),  # too long
            ("", False),
            ("0658-0200", False),
            ("xxxx:yyyy", False),
        ],
    )
    def test_is_device_id(self, value, expected):
        assert is_device_id(value) == expected


class TestResolveDeviceId:
    def test_found(self):
        result = resolve_device_id_to_bus_id(
            "192.168.1.44", "0658:0200", SAMPLE_DISCOVERY_DATA
        )
        assert result == "1-1.4"

    def test_not_found(self):
        result = resolve_device_id_to_bus_id(
            "192.168.1.44", "ffff:ffff", SAMPLE_DISCOVERY_DATA
        )
        assert result is None

    def test_wrong_server(self):
        result = resolve_device_id_to_bus_id(
            "10.0.0.1", "0658:0200", SAMPLE_DISCOVERY_DATA
        )
        assert result is None

    def test_empty_discovery(self):
        result = resolve_device_id_to_bus_id("192.168.1.44", "0658:0200", [])
        assert result is None


# ---------------------------------------------------------------------------
# USB name lookup
# ---------------------------------------------------------------------------
class TestLookupUsbName:
    def test_missing_file(self, tmp_path):
        result = lookup_usb_name("0658:0200", str(tmp_path / "nonexistent"))
        assert result == "0658:0200"

    def test_invalid_format(self, tmp_path):
        f = tmp_path / "usb.ids"
        f.write_text("")
        assert lookup_usb_name("invalid", str(f)) == "invalid"

    def test_vendor_found(self, tmp_path):
        f = tmp_path / "usb.ids"
        f.write_text("0658  Sigma Designs, Inc.\n\t0200  Z-Wave Stick\n")
        result = lookup_usb_name("0658:0200", str(f))
        assert "Sigma Designs" in result
        assert "Z-Wave Stick" in result

    def test_vendor_only(self, tmp_path):
        f = tmp_path / "usb.ids"
        f.write_text("0658  Sigma Designs, Inc.\n0659  Other\n")
        result = lookup_usb_name("0658:ffff", str(f))
        assert result == "Sigma Designs, Inc."


# ---------------------------------------------------------------------------
# Kernel module
# ---------------------------------------------------------------------------
class TestLoadKernelModule:
    def test_success(self, mocker):
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        # modprobe succeeds
        mock_run.side_effect = [
            mocker.Mock(returncode=0, stdout="", stderr=""),
            mocker.Mock(returncode=0, stdout="vhci_hcd  12345  0\n", stderr=""),
        ]
        assert load_kernel_module("vhci-hcd") is True

    def test_failure(self, mocker):
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(
            returncode=1, stdout="", stderr="module not found"
        )
        assert load_kernel_module("vhci-hcd") is False

    def test_lsmod_fails_but_modprobe_ok(self, mocker):
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        # modprobe succeeds, lsmod fails
        mock_run.side_effect = [
            mocker.Mock(returncode=0, stdout="", stderr=""),
            mocker.Mock(returncode=1, stdout="", stderr="lsmod error"),
        ]
        # Should still return True since modprobe succeeded
        assert load_kernel_module("vhci-hcd") is True


# ---------------------------------------------------------------------------
# Attach / Detach
# ---------------------------------------------------------------------------
class TestAttachDevice:
    def test_success_first_try(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")
        assert attach_device("192.168.1.44", "1-1.4", "Test Device") is True

    def test_retry_then_success(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        # Pre-detach succeeds, first attach fails, second succeeds
        mock_run.side_effect = [
            mocker.Mock(returncode=0, stdout="", stderr=""),  # pre-detach
            mocker.Mock(returncode=1, stdout="", stderr="busy"),  # attach fail
            mocker.Mock(returncode=0, stdout="", stderr=""),  # attach success
        ]
        assert attach_device("192.168.1.44", "1-1.4", retries=2, delay=0) is True

    def test_all_retries_fail(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(returncode=1, stdout="", stderr="error")
        assert attach_device("192.168.1.44", "1-1.4", retries=2, delay=0) is False


class TestServerPort:
    """The usbip commands and the probe use the port of the server."""

    def test_port_info_is_not_part_of_the_error(self, mocker):
        mocker.patch(
            "usbip_lib.usbip.subprocess.run",
            return_value=mocker.Mock(
                returncode=1,
                stdout="",
                stderr='usbip: info: using port 4000 ("4000")\nusbip: error: tcp connect\n',
            ),
        )
        assert run_cmd(["usbip"]) == (1, "", "usbip: error: tcp connect\n")

    @pytest.mark.parametrize(
        ("server", "option"),
        [("host", []), ("host:4000", ["--tcp-port", "4000"])],
    )
    def test_commands(self, mocker, server, option):
        run = mocker.patch(
            "usbip_lib.usbip.run_cmd", return_value=(0, SAMPLE_USBIP_LIST_OUTPUT, "")
        )

        assert {d["server"] for d in parse_usbip_list(server)} == {server}
        assert attach_device(server, "1-1.4") is True

        assert [call.args[0] for call in run.call_args_list] == [
            ["usbip", *option, "list", "-r", "host"],
            ["usbip", "detach", "-r", "host", "-b", "1-1.4"],
            ["usbip", *option, "attach", "--remote", "host", "--busid", "1-1.4"],
        ]

    @pytest.mark.parametrize(("server", "port"), [("host", 3240), ("host:4000", 4000)])
    def test_ping(self, mocker, server, port):
        connect = mocker.patch("usbip_lib.usbip.socket.socket").return_value.connect

        assert ping_server(server) is not None
        connect.assert_called_once_with(("host", port))


class TestDetachDevice:
    def test_success(self, mocker):
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")
        assert detach_device(0) is True

    def test_failure(self, mocker):
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(returncode=1, stdout="", stderr="err")
        assert detach_device(0) is False


class TestDetachAll:
    def test_with_ports(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        # usbip port returns data, then two successful detaches
        mock_run.side_effect = [
            mocker.Mock(returncode=0, stdout=SAMPLE_USBIP_PORT_OUTPUT, stderr=""),
            mocker.Mock(returncode=0, stdout="", stderr=""),  # detach port 0
            mocker.Mock(returncode=0, stdout="", stderr=""),  # detach port 1
        ]
        detached, failed = detach_all()
        assert detached == 2
        assert failed == 0

    def test_blind_fallback(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        # usbip port fails, then blind detach — some succeed
        returns = [mocker.Mock(returncode=1, stdout="", stderr="fail")]
        # ports 0-15: let 0 and 1 succeed
        for i in range(16):
            rc = 0 if i < 2 else 1
            returns.append(mocker.Mock(returncode=rc, stdout="", stderr=""))
        mock_run.side_effect = returns
        detached, failed = detach_all()
        assert detached == 2
        assert failed == 0

    def test_no_devices(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(
            returncode=0, stdout=SAMPLE_USBIP_PORT_EMPTY, stderr=""
        )
        detached, failed = detach_all()
        assert detached == 0
        assert failed == 0


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------
class TestBuildDeviceManifest:
    def test_with_device_ids(self):
        manifest = build_device_manifest(SAMPLE_APP_CONFIG, SAMPLE_DISCOVERY_DATA)
        assert len(manifest) == 2
        # First device uses device_id, should resolve to bus_id
        assert manifest[0]["bus_id"] == "1-1.4"
        assert manifest[0]["name"] == "Z-Wave Stick"
        # Second device uses bus_id directly
        assert manifest[1]["bus_id"] == "1-1.3"
        assert manifest[1]["name"] == "Zigbee Stick"

    def test_device_id_not_found(self):
        config = {
            "usbipd_server_address": "192.168.1.44",
            "attach_delay": 2,
            "devices": [{"name": "Missing", "device_or_bus_id": "ffff:ffff"}],
        }
        manifest = build_device_manifest(config, SAMPLE_DISCOVERY_DATA)
        assert len(manifest) == 0

    def test_empty_devices(self):
        config = {
            "usbipd_server_address": "192.168.1.44",
            "devices": [],
        }
        manifest = build_device_manifest(config, SAMPLE_DISCOVERY_DATA)
        assert manifest == []

    def test_skip_empty_bus_id(self):
        config = {
            "usbipd_server_address": "192.168.1.44",
            "devices": [{"name": "Empty", "device_or_bus_id": ""}],
        }
        manifest = build_device_manifest(config, [])
        assert manifest == []

    def test_same_device_id_on_two_ports_of_one_host(self):
        config = {
            "usbipd_server_address": "host",
            "devices": [
                {"name": "A", "device_or_bus_id": "10c4:ea60"},
                {"name": "B", "device_or_bus_id": "10c4:ea60", "port": 4000},
            ],
        }
        discovery = [
            {"server": "host:4000", "busid": "1-2", "device_id": "10c4:ea60"},
            {"server": "host", "busid": "1-1", "device_id": "10c4:ea60"},
        ]
        manifest = build_device_manifest(config, discovery)
        assert [(d["server"], d["bus_id"]) for d in manifest] == [
            ("host", "1-1"),
            ("host:4000", "1-2"),
        ]


class TestManifestIO:
    def test_write_and_read(self, tmp_manifest_file):
        write_device_manifest(SAMPLE_DEVICE_MANIFEST, tmp_manifest_file)
        result = read_device_manifest(tmp_manifest_file)
        assert result == SAMPLE_DEVICE_MANIFEST

    def test_read_missing_file(self, tmp_path):
        result = read_device_manifest(str(tmp_path / "nonexistent.json"))
        assert result == []

    def test_read_invalid_json(self, tmp_path):
        f = tmp_path / "bad.json"
        f.write_text("not json")
        result = read_device_manifest(str(f))
        assert result == []


class TestAttachAllFromManifest:
    def test_all_succeed(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        mock_run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")
        succeeded, failed = attach_all_from_manifest(SAMPLE_DEVICE_MANIFEST)
        assert succeeded == 2
        assert failed == 0

    def test_partial_failure(self, mocker):
        mocker.patch("usbip_lib.usbip.time.sleep")
        mock_run = mocker.patch("usbip_lib.usbip.subprocess.run")
        # Dev 1: pre-detach ok, attach ok; Dev 2: pre-detach ok, 3 attach fails
        mock_run.side_effect = [
            mocker.Mock(returncode=0, stdout="", stderr=""),  # dev1 pre-detach
            mocker.Mock(returncode=0, stdout="", stderr=""),  # dev1 attach
            mocker.Mock(returncode=0, stdout="", stderr=""),  # dev2 pre-detach
            mocker.Mock(returncode=1, stdout="", stderr="err"),  # dev2 attach 1
            mocker.Mock(returncode=1, stdout="", stderr="err"),  # dev2 attach 2
            mocker.Mock(returncode=1, stdout="", stderr="err"),  # dev2 attach 3
        ]
        succeeded, failed = attach_all_from_manifest(SAMPLE_DEVICE_MANIFEST)
        assert succeeded == 1
        assert failed == 1

    def test_empty_manifest(self, mocker):
        succeeded, failed = attach_all_from_manifest([])
        assert succeeded == 0
        assert failed == 0


class TestCleanupTempFiles:
    def test_removes_files(self, tmp_path, mocker):
        manifest_path = tmp_path / "device_manifest.json"
        manifest_path.write_text("data")

        mocker.patch(
            "usbip_lib.usbip.DEVICE_MANIFEST_FILE",
            str(manifest_path),
        )
        cleanup_temp_files()
        assert not manifest_path.exists()

    def test_missing_files_no_error(self, mocker):
        mocker.patch("usbip_lib.usbip.DEVICE_MANIFEST_FILE", "/nonexistent/c")
        cleanup_temp_files()  # Should not raise


class TestDetachLeftoverPorts:
    """Ports left attached by a container that was stopped without cleanup."""

    def test_detaches_when_ports_are_in_use(self, mocker):
        from usbip_lib.usbip import detach_leftover_ports

        mocker.patch(
            "usbip_lib.usbip.parse_usbip_port",
            return_value=[{"port": 0}, {"port": 1}],
        )
        remount = mocker.patch("usbip_lib.usbip.remount_sysfs")
        detach = mocker.patch("usbip_lib.usbip.detach_all", return_value=(2, 0))

        assert detach_leftover_ports() == 2
        remount.assert_called_once_with()
        detach.assert_called_once_with()

    def test_does_nothing_on_a_clean_start(self, mocker):
        from usbip_lib.usbip import detach_leftover_ports

        mocker.patch("usbip_lib.usbip.parse_usbip_port", return_value=[])
        remount = mocker.patch("usbip_lib.usbip.remount_sysfs")
        detach = mocker.patch("usbip_lib.usbip.detach_all")

        assert detach_leftover_ports() == 0
        remount.assert_not_called()
        detach.assert_not_called()

    def test_port_without_record_counts_as_leftover(self):
        # A new container has no /var/run/vhci_hcd record for old ports.
        from usbip_lib.usbip import _parse_usbip_port_output

        out = (
            "Imported USB devices\n====================\n"
            "Port 01: <Port in Use> at Full Speed(12Mbps)\n"
            "       Silicon Labs : CP210x UART Bridge (10c4:ea60)\n"
            "       2-2 -> unknown host, remote port and remote busid\n"
            "           -> remote bus/dev 001/009\n"
        )
        ports = _parse_usbip_port_output(out)
        assert [(p["port"], p["server"], p["device_id"]) for p in ports] == [
            (1, "", "10c4:ea60")
        ]
