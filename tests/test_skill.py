"""The Skill carries the package it describes."""

import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_bundled_package_is_current():
    [wheel] = (ROOT / "skills/live2d-forge").glob("*.whl")
    source = ROOT / "src"
    with zipfile.ZipFile(wheel) as archive:
        bundled = {n: archive.read(n) for n in archive.namelist() if n.startswith("live2d_forge/") and not n.endswith("/")}
    current = {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    pages = "live2d_forge/_viewer/"
    if not any(n.startswith(pages) for n in current):  # a fresh checkout has not built the page yet
        bundled = {n: b for n, b in bundled.items() if not n.startswith(pages)}
    assert bundled == current, "run: uv run python tools/bundle.py"
    assert wheel.name in (ROOT / "skills/live2d-forge/SKILL.md").read_text(encoding="utf-8")


def test_only_the_working_skill_is_offered():
    for skill in ROOT.glob("skills/*/SKILL.md"):
        header = skill.read_text(encoding="utf-8").split("\n---", 1)[0]
        assert bool(re.search(r"internal: true", header)) == (skill.parent.name != "live2d-forge"), skill
