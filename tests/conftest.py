import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SAMPLES = Path(__file__).parent.parent / "refs/cubism-web-samples/Samples/Resources"


@pytest.fixture
def samples() -> Path:
    if not (SAMPLES / "Haru").is_dir():
        pytest.skip("needs: git submodule update --init --checkout refs/cubism-web-samples")
    return SAMPLES


@pytest.fixture
def forge():
    """Runs the command as an agent does: (exit status, the JSON on stdout)."""
    def run(*arguments: object, env: dict | None = None) -> tuple[int, dict]:
        result = subprocess.run([sys.executable, "-m", "live2d_forge.cli", *map(str, arguments)], capture_output=True, text=True, env={**os.environ, **(env or {})})
        assert result.stdout or result.returncode == 2, result.stderr
        return result.returncode, json.loads(result.stdout) if result.stdout else {}

    return run
