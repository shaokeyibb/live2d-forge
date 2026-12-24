"""Motion recording: drive a model with a tracking-like parameter trace in the official runtime, frame by
frame with physics, and write the frames, an animated WebP and contact strips — side by side with a
reference model driven by the same trace. This is how a rig is judged in motion (timing, easing, physics
follow-through, how the parts hold together), which single-pose renders cannot show."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from . import player
from .errors import ForgeError
from .model import read_json, resolve_model3, sidecar
from .cubismjson import sample_motion
from .render import GREY, map_region, region_dict

# ---------------------------------------------------------------- traces


def _ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def _keys(t: float, keys: list[tuple[float, float]]) -> float:
    """Eased interpolation through (time, value) keys; holds the ends."""
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t <= t1:
            return v0 + (v1 - v0) * _ease((t - t0) / max(1e-9, t1 - t0))
    return keys[-1][1]


def _blink(t: float, starts: list[float]) -> float:
    """Eye openness 1 → 0 → 1: 0.08 s close, 0.05 s held, 0.15 s open (a natural blink)."""
    for s in starts:
        d = t - s
        if 0 <= d < 0.08:
            return 1 - _ease(d / 0.08)
        if 0.08 <= d < 0.13:
            return 0.0
        if 0.13 <= d < 0.28:
            return _ease((d - 0.13) / 0.15)
    return 1.0


def _talk(t: float, start: float, end: float) -> float:
    """Speech-like mouth opening: syllables of 0.12–0.22 s with varying peaks, short pauses."""
    if not start <= t < end:
        return 0.0
    u = t - start
    phrase = u % 2.2
    if phrase > 1.8:
        return 0.0
    syllable = abs(math.sin(u * math.pi / 0.17 + 0.6 * math.sin(u * 2.3)))
    peak = 0.45 + 0.4 * (0.5 + 0.5 * math.sin(u * 3.1 + 1.0)) + 0.15 * math.sin(u * 7.7)
    return max(0.0, min(1.0, syllable * peak))


def standard_trace(fps: int = 30) -> list[dict[str, float]]:
    """A 14 s tracking-like performance on the standard Cubism parameters: neutral breathing, look right and
    left, nod, tilt, blinks, talking, talking while turning and tilting. The body follows the head at a
    third (as VTube Studio's default mappings do), the eyes lead the head, the brows lift on the nod."""
    ax = [(0, 0), (1.0, 0), (1.6, 26), (2.6, 26), (3.4, -26), (4.4, -26), (5.0, 0), (9.6, 0), (10.4, 18), (11.6, -14), (12.6, 8), (13.4, 0)]
    ay = [(0, 0), (5.2, 0), (5.7, 18), (6.3, -14), (6.9, 0), (10.4, 0), (11.0, 10), (12.0, -6), (13.4, 0)]
    az = [(0, 0), (7.0, 0), (7.6, 16), (8.3, 16), (8.9, -14), (9.4, 0), (11.6, 0), (12.2, 12), (13.0, 0)]
    eye_x = [(0, 0), (0.9, 0), (1.2, 0.8), (2.5, 0.8), (3.0, -0.8), (4.3, -0.8), (4.8, 0), (14, 0)]
    blinks = [0.6, 3.05, 6.6, 9.2, 12.3]
    frames = []
    for i in range(round(14 * fps)):
        t = i / fps
        x, y, z = _keys(t, ax), _keys(t, ay), _keys(t, az)
        eye = _blink(t, blinks)
        frames.append({
            "ParamAngleX": x, "ParamAngleY": y, "ParamAngleZ": z,
            "ParamBodyAngleX": x / 3, "ParamBodyAngleY": y / 3, "ParamBodyAngleZ": z / 3,
            "ParamEyeLOpen": eye, "ParamEyeROpen": eye,
            "ParamEyeBallX": _keys(t, eye_x), "ParamEyeBallY": max(-1.0, min(1.0, y / 30)),
            "ParamBrowLY": max(0.0, y / 30), "ParamBrowRY": max(0.0, y / 30),
            "ParamMouthOpenY": _talk(t, 9.4, 14.0),
            "ParamBreath": 0.5 + 0.5 * math.sin(2 * math.pi * t / 3.2),
        })
    return frames


TRACES = {"standard": standard_trace}


def load_trace(model: str, trace: str, fps: int) -> list[dict[str, float]]:
    """"standard", a motion of the model (name or motion3.json path), or a JSON file holding a list of {parameter: value}, one per frame."""
    if trace in TRACES:
        return TRACES[trace](fps)
    if trace.endswith(".json") and not trace.endswith(".motion3.json"):
        frames = read_json(Path(trace).expanduser())
        if not isinstance(frames, list) or not all(isinstance(f, dict) for f in frames):
            raise ForgeError(f"{trace} must hold a list of {{parameter: value}} maps, one per frame", "invalid-trace")
        return frames
    data = read_json(sidecar(resolve_model3(model), trace, ".motion3.json"))
    return sample_motion(data, fps, max(1, int(data["Meta"]["Duration"] * fps + 1e-6)))


# ---------------------------------------------------------------- recording


async def _record(viewer, model: str, frames: list[dict], fps: int, region: dict | None, size: tuple[int, int], physics: bool) -> list[Image.Image]:
    known = {p["id"] for p in (await viewer.info(model))["parameters"]}
    frames = [{k: v for k, v in f.items() if k in known} for f in frames]
    if physics:
        frames = [{**f, **driven} for f, driven in zip(frames, await player.simulate(viewer, model, frames, fps))]
    images: dict[int, Image.Image] = {}

    def keep(index: int, png: bytes) -> None:
        images[index] = Image.open(io.BytesIO(png)).convert("RGB")

    await player.draw(viewer, model, frames, keep, width=size[0], height=size[1], region=region, background=GREY)
    return [images[i] for i in range(len(frames))]


def _label(image: Image.Image, text: str) -> Image.Image:
    out = image.copy()
    draw = ImageDraw.Draw(out)
    draw.rectangle([0, 0, out.width, 16], fill=(30, 32, 36))
    draw.text((4, 2), text, fill=(230, 230, 230))
    return out


async def record(viewer, model: str, out_dir: str, trace: str | list[dict] = "standard", fps: int = 30, region: list[float] | None = None,
                 size: int = 480, physics: bool = True, reference_model: str | None = None, reference_region: list[float] | None = None,
                 strip_every: float = 0.5) -> dict[str, Any]:
    frames = load_trace(model, trace, fps) if isinstance(trace, str) else trace
    if not frames:
        raise ForgeError("the trace has no frames", "invalid-trace")
    out = Path(out_dir)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    ours = await _record(viewer, model, frames, fps, region_dict(region), (size, size), physics)
    theirs = None
    if reference_model:
        if reference_region is None and region is not None:
            reference_region = await map_region(viewer, region, model, reference_model)
        theirs = await _record(viewer, reference_model, frames, fps, region_dict(reference_region), (size, size), physics)
    name = resolve_model3(model).stem.split(".")[0]
    combined = []
    for i, frame in enumerate(ours):
        t = i / fps
        cell = _label(frame, f"{name}  t={t:5.2f}s")
        if theirs is not None:
            ref = _label(theirs[i], f"{resolve_model3(reference_model).stem.split('.')[0]} (reference)")
            pair = Image.new("RGB", (cell.width * 2 + 4, cell.height), (60, 60, 60))
            pair.paste(cell, (0, 0))
            pair.paste(ref, (cell.width + 4, 0))
            cell = pair
        combined.append(cell)
        cell.save(out / "frames" / f"{i:04d}.png")
    animation = out / "motion.webp"
    combined[0].save(animation, save_all=True, append_images=combined[1:], duration=round(1000 / fps), loop=0, quality=80, method=4)
    # Contact strips: one row per strip_every seconds, so motion can be read without playing the video.
    step = max(1, round(strip_every * fps))
    picks = combined[::step]
    columns = 4
    w, h = picks[0].size
    scale = 0.5
    cw, ch = round(w * scale), round(h * scale)
    strips = []
    per_sheet = columns * 4
    for s in range(0, len(picks), per_sheet):
        chunk = picks[s:s + per_sheet]
        sheet = Image.new("RGB", (columns * cw, math.ceil(len(chunk) / columns) * ch), (40, 40, 40))
        for j, im in enumerate(chunk):
            sheet.paste(im.resize((cw, ch), Image.Resampling.LANCZOS), ((j % columns) * cw, (j // columns) * ch))
        path = out / f"strip_{s // per_sheet:02d}.png"
        sheet.save(path)
        strips.append(str(path))
    meta = {"frames": len(combined), "fps": fps, "seconds": len(combined) / fps, "animation": str(animation), "strips": strips,
            "frameDir": str(out / "frames"), "region": region, "referenceRegion": reference_region}
    (out / "motion.json").write_text(json.dumps(meta, indent=1))
    return meta
