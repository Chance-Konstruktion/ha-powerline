"""Nachprüfung durch DeepSeek: jeder Test war vor der Korrektur rot."""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
COMP = ROOT / "probe" / "esphome" / "components" / "powerline_probe"
PROBE_TESTS = ROOT / "probe" / "esphome" / "tests"
SCENARIOS = PROBE_TESTS / "scenarios"


def _compiler():
    return shutil.which("g++") or shutil.which("c++")


def _build_probe_binary(tmp_path_factory, source):
    gxx = _compiler()
    if gxx is None and not os.environ.get("CI"):
        pytest.skip("no C++ compiler installed")
    assert gxx, "no C++ compiler installed"
    exe = tmp_path_factory.mktemp("probe_build") / source.stem
    subprocess.run(
        [
            gxx, "-std=c++17", "-Wall", "-Wextra", "-O1", "-g",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-fno-omit-frame-pointer", f"-I{COMP}",
            str(PROBE_TESTS / source.name), str(COMP / "homeplug.cpp"),
            "-o", str(exe),
        ],
        check=True,
    )
    return exe


@pytest.fixture(scope="module")
def host_test(tmp_path_factory):
    return _build_probe_binary(tmp_path_factory, Path("host_test.cpp"))


@pytest.fixture(scope="module")
def engine_checks(tmp_path_factory):
    return _build_probe_binary(tmp_path_factory, Path("engine_checks.cpp"))


def _probe_scenario(host_test, name):
    scenario = SCENARIOS / f"{name}.txt"
    env = {**os.environ, "ASAN_OPTIONS": "detect_leaks=0"}
    cpp = subprocess.run(
        [str(host_test), str(scenario)],
        capture_output=True, text=True, timeout=60, env=env,
    )
    assert cpp.returncode == 0, cpp.stderr
    py = subprocess.run(
        [sys.executable, "-I", str(PROBE_TESTS / "ref_python.py"), str(scenario)],
        capture_output=True, text=True, timeout=60,
    )
    assert py.returncode == 0, py.stderr
    cpp_calls = [json.loads(line) for line in cpp.stdout.splitlines()]
    py_calls = [json.loads(line) for line in py.stdout.splitlines()]
    assert cpp_calls == py_calls


def test_probe_phy_rate_flag_matches_python(host_test):
    _probe_scenario(host_test, "phy_rate_flag")


def test_probe_bad_param_reply_matches_python(host_test):
    _probe_scenario(host_test, "bad_param_reply")


def test_probe_bad_sw_ver_matches_python(host_test):
    _probe_scenario(host_test, "bad_sw_ver")


def test_probe_sw_ver_ignores_wrong_source(host_test):
    _probe_scenario(host_test, "sw_ver_wrong_src")


def test_probe_sw_ver_retries_mmv0_after_silence(host_test):
    _probe_scenario(host_test, "sw_ver_mmv0")


def _engine_check(engine_checks, name):
    env = {**os.environ, "ASAN_OPTIONS": "detect_leaks=0"}
    result = subprocess.run(
        [str(engine_checks), name], capture_output=True, text=True,
        timeout=60, env=env,
    )
    assert result.returncode == 0, result.stderr


def test_probe_short_module_op_reply_is_rejected(engine_checks):
    _engine_check(engine_checks, "short-modop")


def test_probe_pib_size_is_probed_again_after_silence(engine_checks):
    _engine_check(engine_checks, "pib-size-retry")


def test_probe_discover_stays_within_client_timeout(engine_checks):
    _engine_check(engine_checks, "time-budget")


def test_probe_keeps_model_and_firmware_across_silent_polls(engine_checks):
    _engine_check(engine_checks, "device-info-cache")


def test_probe_caches_stay_bounded(engine_checks):
    _engine_check(engine_checks, "memory-bound")


def test_probe_fritz_pib_matches_python(host_test):
    _probe_scenario(host_test, "fritz_avm_state")


def _load_probe_module():
    spec = importlib.util.spec_from_file_location(
        "powerline_probe_under_test", ROOT / "probe" / "powerline_probe.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


powerline_probe = _load_probe_module()


class FakeProbeHomeplug:
    interface = "eth0"

    def __init__(self):
        self.plc_links = {}
        self.timeouts = []
        self.state_calls = []

    def discover(self, timeout):
        self.timeouts.append(timeout)
        return [{"mac": "AA:BB:CC:DD:EE:01"}]

    def query_device_states(self, macs):
        self.state_calls.append(list(macs))
        return {mac: {"led": None, "qos": None, "power_saving": None} for mac in macs}


@pytest.fixture
def probe_server():
    fake = FakeProbeHomeplug()
    probe = powerline_probe.Probe(fake, token=None)
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), powerline_probe.make_handler(probe)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", fake, server.server_address[1]
    server.shutdown()
    server.server_close()


def _http_get(url, path):
    try:
        with urllib.request.urlopen(url + path, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_probe_rejects_nan_timeout(probe_server):
    url, fake, _ = probe_server
    status, body = _http_get(url, "/v1/discover?timeout=nan")
    assert status == 400, body
    assert fake.timeouts == []



def test_probe_answers_bad_request_target_with_400(probe_server):
    _, _, port = probe_server
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(
            b"GET http://[::1 HTTP/1.0\r\nHost: probe\r\n\r\n"
        )
        sock.settimeout(5)
        data = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    assert data.startswith(b"HTTP/1.0 400"), data
    assert b'"bad request"' in data


def test_probe_rejects_malformed_mac_list(probe_server):
    url, fake, _ = probe_server
    for query in ("ZZ", "AA:BB", "AA:BB:CC:DD:EE:FF:00"):
        status, body = _http_get(url, f"/v1/states?macs={query}")
        assert status == 400, (query, body)
    assert fake.state_calls == []


def test_probe_rejects_too_many_macs(probe_server):
    url, fake, _ = probe_server
    small = ",".join(f"AA:BB:CC:00:00:{i:02X}" for i in range(16))
    status, body = _http_get(url, f"/v1/states?macs={small}")
    assert status == 200, body
    many = ",".join(f"AA:BB:CC:00:{i >> 8:02X}:{i & 255:02X}" for i in range(300))
    status, body = _http_get(url, f"/v1/states?macs={many}")
    assert status == 400, body
    assert len(fake.state_calls) == 1


def test_remote_probe_truncated_http_response_is_probe_error():
    from custom_components.powerline.remote import ProbeError, RemoteHomeplug

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def serve_one():
        conn, _ = server.accept()
        try:
            conn.recv(4096)
            conn.sendall(
                b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
                b"Content-Length: 100\r\n\r\n{\"probe\": \"pow"
            )
        finally:
            conn.close()

    thread = threading.Thread(target=serve_one, daemon=True)
    thread.start()
    try:
        with pytest.raises(ProbeError):
            RemoteHomeplug(f"127.0.0.1:{port}").ping()
    finally:
        server.close()
        thread.join(timeout=5)


def test_topology_zero_measured_rate_is_unknown_not_poor():
    from datetime import datetime, timezone

    from custom_components.powerline.topology import TopologyManager

    assert TopologyManager._link_quality(0) == "unknown"
    dev = lambda mac: {
        "mac": mac, "same_network": True, "tx_rate": 0, "rx_rate": 0, "_online": True,
    }
    topology = TopologyManager().update(
        {"AA:BB:CC:DD:EE:01": dev("AA:BB:CC:DD:EE:01"),
         "AA:BB:CC:DD:EE:02": dev("AA:BB:CC:DD:EE:02")},
        links={("AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"): {"tx_rate": 0, "rx_rate": 0}},
        now=datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc),
    )
    assert topology["edges"][0]["average_rate"] == 0
    assert topology["edges"][0]["link_quality"] == "unknown"


def test_probe_malformed_frames_match_python(host_test):
    _probe_scenario(host_test, "fuzz_frames")
