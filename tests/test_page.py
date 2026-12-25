"""The page's own logic (static/js), run with Node where it is installed."""

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def node_version() -> tuple[int, ...]:
    if not shutil.which("node"):
        return (0,)
    out = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout
    return tuple(int(part) for part in out.strip().lstrip("v").split(".")[:2] if part.isdigit())


# 22.7 is the first that takes the page's .js files for the modules they are.
@pytest.mark.skipif(node_version() < (22, 7), reason="needs Node 22.7 or newer")
def test_page_logic():
    done = subprocess.run(["node", "--test", *map(str, sorted((HERE / "js").glob("*.test.mjs")))],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
