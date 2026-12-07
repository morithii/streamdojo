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


def test_no_browser_popups_only_streamdojo_dialogs():
    # window.confirm/prompt/alert look out of place and can't be styled: use confirmDialog/promptDialog (dom.js)
    import re
    offenders = [f"{p.name}: {line.strip()}" for p in BROWSER_MODULES for line in p.read_text().splitlines()
                 if re.search(r"(?<![\w.])(window\.)?(confirm|prompt|alert)\(", line) and not line.strip().startswith("//")]
    assert offenders == []


def test_following_the_video_never_scrolls_the_page():
    # While a lesson plays, the subtitle list follows the spoken line - by scrolling the LIST only.
    # scrollIntoView there made the page jump back to the subtitles whenever the instructor scrolled up.
    teach = (Path(__file__).resolve().parent.parent / "web/js/teach.js").read_text()
    handler = teach[teach.index('addEventListener("timeupdate"'):]
    handler = handler[:handler.index("});")]
    assert "scrollIntoView" not in handler and "scrollWithin(list" in handler
