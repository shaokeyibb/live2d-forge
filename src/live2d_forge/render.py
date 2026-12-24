"""Pictures and measurements of a posed model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import imaging
from .errors import ForgeError
from .model import catalogue, resolve_model3, sidecar
from .viewer import Viewer

GREY = [0.85, 0.85, 0.85, 1]


def region_dict(region: list[float] | None) -> dict | None:
    if region is None:
        return None
    if len(region) != 4 or region[2] <= 0 or region[3] <= 0:
        raise ForgeError("a region is x, y, width, height in canvas pixels", "invalid-region")
    return dict(zip(("x", "y", "width", "height"), region))


def figure_box(drawables: list[dict]) -> tuple[float, float, float, float]:
    """(x0, y0, x1, y1) around the visible drawables, in canvas pixels."""
    boxes = [d["bbox"] for d in drawables if d["bbox"] and d["opacity"] > 0.01 and d["visible"]]
    if not boxes:
        raise ForgeError("nothing is visible at the default pose", "nothing-visible")
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


async def map_region(viewer: Viewer, region: list[float], model: str, other: str) -> list[float]:
    """The region of `other` that shows the same body area, matched by the two figures' bounding boxes."""
    ours, theirs = [figure_box(await viewer.drawables(m)) for m in (model, other)]
    k = (theirs[3] - theirs[1]) / max(1e-6, ours[3] - ours[1])
    return [theirs[0] + (region[0] - ours[0]) * k, theirs[1] + (region[1] - ours[1]) * k, region[2] * k, region[3] * k]


async def render(viewer: Viewer, model: str, parameters: dict[str, float] | None = None, *, expression: str | None = None, motion: str | None = None,
                 motion_time: float = 0, simulate: float = 0, region: list[float] | None = None, width: int = 768, height: int = 768,
                 background: list[float] | None = None) -> bytes:
    """One pose as PNG. Parameters not given stay at their defaults."""
    model3 = resolve_model3(model)
    return await viewer.render(
        model, reset=True, parameters=parameters or {}, simulate=simulate, region=region_dict(region), width=width, height=height,
        background=background or [0, 0, 0, 0], motionTime=motion_time,
        expression=str(sidecar(model3, expression, ".exp3.json")) if expression else None,
        motion=str(sidecar(model3, motion, ".motion3.json")) if motion else None,
    )


async def sweep(viewer: Viewer, model: str, parameter: str, values: list[float] | None = None, *, fixed: dict[str, float] | None = None,
                region: list[float] | None = None, cell: int = 320, columns: int = 5, simulate: float = 0, reference: str | None = None) -> bytes:
    """One parameter at several values (default: five across its range) as a contact sheet, with an optional row for a reference model."""
    if not values:
        spec = next((p for p in (await viewer.info(model))["parameters"] if p["id"] == parameter), None)
        if spec is None:
            raise ForgeError(f"unknown parameters: {parameter}", "unknown-parameter", "forge inspect MODEL lists the parameters")
        values = [spec["min"] + (spec["max"] - spec["min"]) * i / 4 for i in range(5)]
    look: dict[str, Any] = {"simulate": simulate, "width": cell, "height": cell}
    cells = [(f"{parameter}={v:g}", await render(viewer, model, {**(fixed or {}), parameter: v}, region=region, background=GREY, **look)) for v in values]
    if reference:
        columns = len(values)
        cells = [(f"this model {label}", png) for label, png in cells]
        has = parameter in {p["id"] for p in (await viewer.info(reference))["parameters"]}
        theirs = await map_region(viewer, region, model, reference) if region else None
        for v in values:
            pose = {**(fixed or {}), **({parameter: v} if has else {})}
            label = f"reference {parameter}={v:g}" if has else f"reference has no {parameter}"
            cells.append((label, await render(viewer, reference, pose, region=theirs, background=GREY if has else [0.6, 0.6, 0.6, 1], **look)))
    return imaging.contact_sheet(cells, columns=max(1, min(columns, len(cells))))


async def compare(viewer: Viewer, a: str, b: str, poses: list[dict[str, float]] | None = None, size: int = 768, threshold: int = 8,
                  region: list[float] | None = None, expression: str | None = None) -> list[tuple[dict, bytes]]:
    """Pixel differences of two models per pose, each with a heatmap."""
    known = [{e["name"] for e in catalogue(resolve_model3(m))["expressions"]} for m in (a, b)]
    if expression and not any(expression in names for names in known):
        sidecar(resolve_model3(a), expression, ".exp3.json")  # raises, naming the ones there are
    shown = [expression if expression in names else None for names in known]
    results = []
    for pose in poses or [{}]:
        first, second = [await render(viewer, m, pose, region=region, expression=e, width=size, height=size) for m, e in zip((a, b), shown)]
        results.append(({"pose": pose, **imaging.compare(first, second, threshold)}, imaging.difference_heatmap(first, second)))
    return results


def write(path: str | Path, data: bytes) -> str:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return str(target)
