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


@pytest.fixture(scope="module")
def host_test(tmp_path_factory):
    gxx = _compiler()
    if gxx is None and not os.environ.get("CI"):
        pytest.skip("no C++ compiler installed")
    assert gxx, "no C++ compiler installed"
    exe = tmp_path_factory.mktemp("probe_build") / "host_test"
    subprocess.run(
        [
            gxx, "-std=c++17", "-Wall", "-Wextra", "-O1", "-g",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-fno-omit-frame-pointer", f"-I{COMP}",
            str(PROBE_TESTS / "host_test.cpp"), str(COMP / "homeplug.cpp"),
            "-o", str(exe),
        ],
        check=True,
    )
    return exe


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
