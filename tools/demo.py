"""Renders the README's picture, docs/images/perform.webp: a take before and after its edit.

    uv run python tools/demo.py

The take is synthetic: head motion, plus the small, late mouth that camera tracking gives. The right side is what
`forge perform` makes of it with the edit below. Uses Live2D's sample model Hiyori, whose terms require the notice
under the picture in the README and forbid changing the design.
"""
import asyncio
import json
import math
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from live2d_forge.perform.compose import compose
from live2d_forge.viewer import Viewer

ROOT = Path(__file__).resolve().parent.parent
MODEL = ROOT / "refs/cubism-web-samples/Samples/Resources/Hiyori"
SECONDS, FPS, SIZE = 5, 20, 400
REGION = [1010, 180, 960, 960]
SPEECH = [[0.7, 0.9, "O", 0.9], [0.9, 1.02, "N", 0], [1.02, 1.2, "I", 0.8], [1.2, 1.4, "I", 0.7], [1.4, 1.75, "A", 1],
          [2.7, 2.95, "A", 0.9], [2.95, 3.08, "N", 0], [3.08, 3.5, "A", 1]]
EDIT = {"speech": SPEECH, "events": [{"start": 2.5, "end": 4.6, "expression": "happy"}]}
WORDS = [(0.7, "ko"), (0.9, "n"), (1.02, "ni"), (1.2, "chi"), (1.4, "wa!"), (2.7, "ya"), (2.95, "t"), (3.08, "ta!")]
HAPPY = {"Type": "Live2D Expression", "FadeInTime": 0.3, "FadeOutTime": 0.4, "Parameters": [
    {"Id": "ParamEyeLSmile", "Value": 1, "Blend": "Overwrite"}, {"Id": "ParamEyeRSmile", "Value": 1, "Blend": "Overwrite"},
    {"Id": "ParamEyeLOpen", "Value": 0, "Blend": "Overwrite"}, {"Id": "ParamEyeROpen", "Value": 0, "Blend": "Overwrite"},
    {"Id": "ParamMouthForm", "Value": 1, "Blend": "Overwrite"}, {"Id": "ParamCheek", "Value": 1, "Blend": "Add"}, {"Id": "ParamBrowLY", "Value": 0.5, "Blend": "Add"}, {"Id": "ParamBrowRY", "Value": 0.5, "Blend": "Add"}]}


def tracked(t: float) -> dict[str, float]:
    heard = next((level for a, b, _, level in SPEECH if a + 0.18 <= t < b + 0.18), 0)
    blink = min((abs(t - at) for at in (0.4, 2.1, 4.7)), default=1)
    lid = min(1, blink / 0.09)
    turn = math.sin(2 * math.pi * t / SECONDS)  # loops
    return {"ParamAngleX": 14 * turn, "ParamAngleY": 5 * math.sin(4 * math.pi * t / SECONDS), "ParamAngleZ": 7 * math.sin(2 * math.pi * t / SECONDS + 0.8),
            "ParamBodyAngleX": 4 * turn, "ParamEyeLOpen": lid, "ParamEyeROpen": lid, "ParamMouthOpenY": 0.25 * heard, "ParamMouthForm": 0.0,
            "ParamBreath": 0.5 + 0.5 * turn}


def panel(frame: Path, title: str, line: str) -> Image.Image:
    picture = Image.open(frame).convert("RGBA")
    out = Image.new("RGBA", (SIZE, SIZE + 64), "#f4f1ea")
    out.alpha_composite(picture)
    draw = ImageDraw.Draw(out)
    draw.rectangle([0, SIZE, SIZE, SIZE + 64], fill="#26282d")
    draw.text((14, SIZE + 8), title, fill="#ffffff", font=ImageFont.load_default(19))
    draw.text((14, SIZE + 36), line, fill="#ffcf6b", font=ImageFont.load_default(16))
    return out.convert("RGB")


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        model = shutil.copytree(MODEL, work / "model")
        (model / "happy.exp3.json").write_text(json.dumps(HAPPY))
        rows = [{"t": i / 60, "out": tracked(i / 60)} for i in range(SECONDS * 60 + 2)]
        (work / "frames.jsonl").write_text("\n".join(map(json.dumps, rows)))
        (work / "edit.json").write_text(json.dumps(EDIT))
        async with Viewer() as viewer:
            for name, raw in (("before", True), ("after", False)):
                await compose(viewer, work, str(model), work / name, raw=raw, fps=FPS, size=(SIZE, SIZE), region=REGION)
        frames = []
        for i in range(SECONDS * FPS):
            t = i / FPS
            word = next((w for at, w in reversed(WORDS) if at <= t), "") if any(a <= t < b for a, b, *_ in SPEECH) else ""
            mood = "expression: happy" if 2.5 <= t < 4.6 else ""
            pair = Image.new("RGB", (SIZE * 2 + 6, SIZE + 64), "#ffffff")
            pair.paste(panel(work / "before" / f"{i:05d}.png", "As recorded", "mouth late, face still"), (0, 0))
            pair.paste(panel(work / "after" / f"{i:05d}.png", "Edited by the agent", "   ".join(filter(None, [f'"{word}"' if word else "", mood]))), (SIZE + 6, 0))
            frames.append(pair)
        target = ROOT / "docs/images/perform.webp"
        frames[0].save(target, save_all=True, append_images=frames[1:], duration=1000 // FPS, loop=0, quality=60, method=4)
        print(target, target.stat().st_size // 1024, "KB")


asyncio.run(main())
