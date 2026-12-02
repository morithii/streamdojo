"""Runs every browser-code unit test in tests/web/ with Node, so CI's `pytest -q` covers them."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB_TESTS = sorted((ROOT / "tests" / "web").glob("*.test.mjs"))


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
@pytest.mark.parametrize("test_file", WEB_TESTS, ids=[p.name for p in WEB_TESTS])
def test_web_unit_tests_pass(test_file):
    result = subprocess.run(["node", "--test", str(test_file)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
