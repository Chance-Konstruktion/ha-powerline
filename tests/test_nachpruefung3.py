"""Nachprüfung durch DeepSeek: jeder Test war vor der Korrektur rot."""

import json
import os
import shutil
import subprocess
import sys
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
