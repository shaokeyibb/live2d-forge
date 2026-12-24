"""Renders a take, edited or not, to PNG frames with alpha and optionally a video."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

from .. import player
from ..cubismjson import sample_motion
from ..errors import ForgeError
from ..model import read_json, resolve_model3
from ..render import region_dict
from ..viewer import Viewer
from . import edit
from .take import convert


async def frames(viewer: Viewer, session: Path, model: str, raw: bool = False, until: float | None = None) -> list[dict[str, float]]:
    """The take's parameters at 60 per second with edit.json applied. The recorded physics is kept, plus the difference
    the edit makes to a simulation of it: a simulation alone would drift from what was performed.
    `until` stops after that many seconds."""
    if not (session / "take.motion3.json").is_file():
        await asyncio.to_thread(convert, session)
    data = read_json(session / "take.motion3.json")
    info = await viewer.info(model)
    known = {p["id"]: p["default"] for p in info["parameters"]}
    count = int(data["Meta"]["Duration"] * edit.FPS + 1e-6)
    recorded = sample_motion(data, edit.FPS, count if until is None else min(count, int(until * edit.FPS) + 60))  # 1 s more: edits look ahead
    # Expressions may touch parameters the take lacks; those start at the model's default.
    recorded = [{**known, **{k: v for k, v in f.items() if k in known}} for f in recorded]
    if raw:
        return recorded
    if not (session / "edit.json").is_file():
        raise ForgeError(f"no edit.json in {session}", "no-edit", "write one (references/perform.md of the live2d-forge Skill), or pass --raw for the unedited take")
    edited = edit.apply(recorded, read_json(session / "edit.json"), resolve_model3(model), set(known))
    before, after = await asyncio.gather(player.simulate(viewer, model, recorded, edit.FPS), player.simulate(viewer, model, edited, edit.FPS))
    for new, old, a, b in zip(edited, recorded, before, after):
        for name in b:
            new[name] = old[name] + b[name] - a[name]
    return edited


def frame_size(region: list[float] | None, canvas: dict, long_side: int = 1080) -> tuple[int, int]:
    """Even width and height (encoders need them) with the shape of what is framed."""
    w, h = region[2:] if region else (canvas["width"], canvas["height"])
    k = long_side / max(w, h)
    return max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)


async def compose(viewer: Viewer, session: str | Path, model: str, out: str | Path, *, raw: bool = False, at: list[float] | None = None, fps: float = 30,
                  size: tuple[int, int] | None = None, region: list[float] | None = None, workers: int = 6, video: str | Path | None = None,
                  progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """`at` renders only those seconds: look at key frames before rendering everything."""
    session, out = Path(session).expanduser().resolve(), Path(out).expanduser().resolve()
    if video and at:
        raise ForgeError("a video needs every frame", "usage", "drop --at or --video")
    if video and not shutil.which("ffmpeg"):
        raise ForgeError("encoding needs ffmpeg", "ffmpeg-missing", "install ffmpeg, or render the frames only")
    values = await frames(viewer, session, model, raw, max(at) if at else None)
    if not values:
        raise ForgeError("the take is shorter than one frame", "empty-session")
    times = at or [i / fps for i in range(int(len(values) / edit.FPS * fps))]
    picked = [values[min(len(values) - 1, max(0, round(t * edit.FPS)))] for t in times]
    width, height = size or frame_size(region, (await viewer.info(model))["canvas"])
    out.mkdir(parents=True, exist_ok=True)
    name = (lambda i: f"at_{times[i]:07.3f}.png") if at else (lambda i: f"{i:05d}.png")
    await player.draw(viewer, model, picked, lambda i, png: (out / name(i)).write_bytes(png), width=width, height=height,
                      region=region_dict(region), workers=workers, progress=progress)
    result: dict[str, Any] = {"frames": len(picked), "frameDir": str(out), "fps": fps, "size": [width, height]}
    if at:
        del result["fps"]
        result["files"] = [str(out / name(i)) for i in range(len(picked))]
    if video:
        result["video"] = await asyncio.to_thread(encode, out, len(picked), fps, session / "audio.wav", Path(video).expanduser().resolve())
    return result


def encode(frame_dir: Path, count: int, fps: float, audio: Path, target: Path) -> str:
    """ProRes 4444 with alpha. The audio is padded to the frames' length: with -shortest, ffmpeg cut the end."""
    seconds = f"{count / fps:.6f}"
    sound = ["-i", str(audio), "-af", "apad", "-t", seconds, "-c:a", "pcm_s16le"] if audio.is_file() else []
    target.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-y", "-v", "error", "-framerate", f"{fps:g}", "-i", str(frame_dir / "%05d.png"), *sound, "-frames:v", str(count),
               "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", str(target)]
    result = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise ForgeError(f"ffmpeg failed: {result.stderr[-1500:]}", "encode-failed")
    return str(target)
