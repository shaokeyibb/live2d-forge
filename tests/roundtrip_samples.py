"""Compiler regression check over the Cubism Web sample models.

For every sample: import -> build -> semantic diff, byte-identical textures, Core moc consistency,
and pixel parity in the official runtime at several poses (at most 0.5% of covered pixels
differing by more than 8/255 per pose: geometry is held to bounded float error, not bit identity).  Run after bumping vendor/umamo:

    uv run --all-extras python tests/roundtrip_samples.py [model3.json | directory ...]

Each argument is a model3.json or a directory searched for them (two levels deep).  With no
arguments, refs/cubism-web-samples/Samples/Resources (a sparse clone of
github.com/Live2D/CubismWebSamples) is used.  Work goes to workspace/roundtrip.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import sys
from pathlib import Path

from live2d_forge import imaging, repo_root
from live2d_forge import core
from live2d_forge.viewer import Viewer

# Cubism 5.3 part offscreens do not survive Umamo's moc3 v6 writer yet; Forge targets 5.0.
MAX_FRACTION_OVER = 5e-3

KNOWN_ISSUES = {
    "Ren": "Umamo moc3 v6 writer misassigns part offscreen opacities (Cubism 5.3 feature)",
}


def textures_identical(source_manifest: Path, built_manifest: Path) -> bool:
    first = json.loads(source_manifest.read_text(encoding="utf-8"))["FileReferences"]["Textures"]
    second = json.loads(built_manifest.read_text(encoding="utf-8"))["FileReferences"]["Textures"]
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()  # noqa: E731
    return len(first) == len(second) and all(
        digest(source_manifest.parent / a) == digest(built_manifest.parent / b) for a, b in zip(first, second)
    )


async def main() -> int:
    root = repo_root()
    sources = [Path(argument) for argument in sys.argv[1:]] or [root / "refs/cubism-web-samples/Samples/Resources"]
    manifests: list[Path] = []
    for source in sources:
        if source.is_file():
            manifests.append(source)
        else:
            manifests.extend(sorted(set(source.glob("*.model3.json")) | set(source.glob("*/*.model3.json"))))
    work = root / "workspace/roundtrip"
    viewer = Viewer()
    failures = 0
    try:
        for manifest in manifests:
            name = manifest.name[: -len(".model3.json")]
            project = work / name
            core.call("import", model=str(manifest.resolve()), project=str(project.resolve()))
            build = core.call("build", project=str(project.resolve()), target=None, cmo3=False)
            built = project / "build" / f"{build['basename']}.model3.json"
            diff = core.call("diff", a=str(manifest.resolve()), b=str(project.resolve()))
            info_a = await viewer.info(str(manifest))
            info_b = await viewer.info(str(project))
            parameters = {p["id"]: p for p in info_a["parameters"]}
            rng = random.Random(name)
            poses = [{}] + [{pid: value} for pid, value in [("ParamAngleX", 30), ("ParamAngleY", -30), ("ParamEyeLOpen", 0), ("ParamBodyAngleX", 10)] if pid in parameters]
            poses.append({pid: rng.uniform(p["min"], p["max"]) for pid, p in parameters.items()})
            worst = 0
            over = 0
            for pose in poses:
                options = dict(reset=True, parameters=pose, simulate=0, region=None, width=512, height=512, background=[0, 0, 0, 0])
                comparison = imaging.compare(await viewer.render(str(manifest), **options), await viewer.render(str(project), **options))
                worst = max(worst, comparison["maxChannelDifference"])
                over = max(over, comparison["fractionOverThreshold"])
            ok = diff["identical"] and textures_identical(manifest, built) and info_b["mocConsistent"] and over <= MAX_FRACTION_OVER
            status = "ok" if ok else ("KNOWN" if name in KNOWN_ISSUES else "FAIL")
            if status == "FAIL":
                failures += 1
            note = f"  ({KNOWN_ISSUES[name]})" if status == "KNOWN" else ""
            print(f"{status:5} {name:8} moc v{info_a['mocVersion']} diff={'identical' if diff['identical'] else 'DIFF'} "
                  f"consistent={info_b['mocConsistent']} poses={len(poses)} maxPixelDiff={worst} worstFractionOver8={over:.5f}{note}")
    finally:
        await viewer.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
