"""Run the topology card's JavaScript against a small DOM stand-in (node)."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

import custom_components.powerline as integration

CARD = Path(integration.__file__).parent / "frontend" / "powerline-topology-card.js"
CASES = Path(__file__).parent / "frontend" / "topology_card_cases.js"
NAMES = re.findall(r"^  async (\w+)\(env\)", CASES.read_text(encoding="utf-8"), re.M)

NODE = shutil.which("node")


@pytest.mark.skipif(
    NODE is None and not os.environ.get("CI"), reason="node is not installed"
)
@pytest.mark.parametrize("name", NAMES)
def test_topology_card(name):
    # In CI a missing node must fail, not skip.
    assert NODE, "node is not installed"
    result = subprocess.run(
        [NODE, str(CASES), str(CARD), name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_all_cases_are_collected():
    assert len(NAMES) == 16
