"""Plays parameter frames in the official runtime: one map of parameter values per frame in, rendered frames out."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from typing import Any, Callable

from .model import physics_outputs, resolve_model3
from .viewer import Viewer

Frames = list[dict[str, float]]
CHUNK = 12


async def simulate(viewer: Viewer, model: str | Path, frames: Frames, fps: float, warmup: float = 2.0) -> Frames:
    """What the physics makes of `frames`, from rest: for each frame, the values of the parameters it drives.
    `warmup` seconds of the first frame run first, so pendulums start settled."""
    ids = physics_outputs(resolve_model3(model))
    if not ids or not frames:
        return [{} for _ in frames]
    page = await viewer.open_page(model)  # its own page: physics keeps state between frames
    try:
        rows = await viewer.call(page, "simulateTrace", {"frames": frames, "fps": fps, "ids": ids, "warmup": warmup})
    finally:
        await page.close()
    return [{k: v for k, v in zip(ids, row) if v is not None} for row in rows]


async def draw(viewer: Viewer, model: str | Path, frames: Frames, on_frame: Callable[[int, bytes], None], *, width: int, height: int,
               region: dict | None = None, background: list[float] | None = None, workers: int = 4, progress: Callable[[int, int], None] | None = None) -> None:
    """Draws every frame as given (physics already in it) and hands over PNG bytes, in any order: frames do not
    depend on each other, so they are spread over `workers` pages."""
    chunks = [range(i, min(i + CHUNK, len(frames))) for i in range(0, len(frames), CHUNK)]
    done = 0

    async def work() -> None:
        nonlocal done
        page = await viewer.open_page(model)
        try:
            while chunks:
                chunk = chunks.pop(0)
                options: dict[str, Any] = {"frames": [frames[i] for i in chunk], "physics": False, "region": region, "width": width, "height": height,
                                           "background": background or [0, 0, 0, 0]}
                for index, url in zip(chunk, await viewer.call(page, "record", options)):
                    on_frame(index, base64.b64decode(url.split(",", 1)[1]))
                done += len(chunk)
                if progress:
                    progress(done, len(frames))
        finally:
            await page.close()

    async with asyncio.TaskGroup() as group:
        for _ in range(min(workers, len(chunks))):
            group.create_task(work())
