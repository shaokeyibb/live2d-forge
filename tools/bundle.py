"""Puts the built package into skills/live2d-forge, so that installing the Skill installs the forge command.

    uv run python tools/bundle.py          run after changing src/ or viewer/
"""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from live2d_forge.viewer import ensure_page

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/live2d-forge"

ensure_page()
with tempfile.TemporaryDirectory() as folder:
    subprocess.run(["uv", "build", "--quiet", "--wheel", "--out-dir", folder], cwd=ROOT, check=True)
    [wheel] = Path(folder).glob("*.whl")
    for old in SKILL.glob("*.whl"):
        old.unlink()
    shutil.copy(wheel, SKILL / wheel.name)
text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
(SKILL / "SKILL.md").write_text(re.sub(r"live2d_forge-[\w.]+-py3-none-any\.whl", wheel.name, text), encoding="utf-8")
print(SKILL / wheel.name)
