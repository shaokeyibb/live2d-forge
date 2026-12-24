"""Packs forge-core for publishing: forge-core/dist/forge-core-<hash>.zip, named in src/live2d_forge/core.py.

    (cd forge-core && ./gradlew installDist)     needs JDK 21 and vendor/umamo
    uv run python tools/core.py                  then tools/bundle.py, and commit all three
"""
import hashlib
import io
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# CLIP STUDIO files need SQLite, half of the whole size; the rest is for Umamo's own window.
SKIP = re.compile(r"sqlite|jdbc|lwjgl|annotations-")

buffer = io.BytesIO()
with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
    for jar in sorted((ROOT / "forge-core/build/install/forge-core/lib").glob("*.jar")):
        if not SKIP.search(jar.name):
            archive.writestr(zipfile.ZipInfo(jar.name), jar.read_bytes(), zipfile.ZIP_DEFLATED, 9)
    for name in ("LICENSE", "vendor/umamo/CREDITS.md"):
        archive.writestr(zipfile.ZipInfo(Path(name).name), (ROOT / name).read_bytes(), zipfile.ZIP_DEFLATED, 9)
digest = hashlib.sha256(buffer.getvalue()).hexdigest()
out = ROOT / "forge-core/dist" / f"forge-core-{digest[:12]}.zip"
out.parent.mkdir(exist_ok=True)
out.write_bytes(buffer.getvalue())
source = ROOT / "src/live2d_forge/core.py"
source.write_text(re.sub(r'CORE_SHA256 = "\w*"', f'CORE_SHA256 = "{digest}"', source.read_text(encoding="utf-8")), encoding="utf-8")
print(out, len(buffer.getvalue()))
