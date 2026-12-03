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


BROWSER_MODULES = sorted((ROOT / "web" / "js").glob("*.js"))


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
@pytest.mark.parametrize("module", BROWSER_MODULES, ids=[p.name for p in BROWSER_MODULES])
def test_every_page_script_parses_as_a_browser_module(module, tmp_path):
    # The browser loads these as ES modules: one syntax error (e.g. a name declared twice) and the whole app
    # stays on its loading screen. A .mjs copy makes Node parse it exactly the same way.
    copy = tmp_path / (module.stem + ".mjs")
    copy.write_text(module.read_text())
    result = subprocess.run(["node", "--check", str(copy)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
