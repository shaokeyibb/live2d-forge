"""`forge art`: making a model from drawings. Each operation takes one JSON object of arguments."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

from . import artwork, core, gemini, rigkit
from .errors import ForgeError


def new_project(project: str, character: str, master_path: str, canvas_scale: float = 1.0) -> dict:
    """Start a character: art/<character>/layers.json with the canvas = master size x canvas_scale (1.0 keeps lines sharp)."""
    return artwork.canvas_init(project, character, master_path, canvas_scale)


def place_part(project: str, character: str, part_path: str, box: list[int], name: str, group: str = "", order: int | None = None,
               clipped: bool = False, visible: bool = True, blend: str = "Normal") -> dict:
    """Add or replace one finished part in layers.json; `box` is its place [x, y, w, h] in master pixels."""
    manifest = Path(project) / "art" / character / "layers.json"
    scale = json.loads(manifest.read_text(encoding="utf-8"))["canvasScale"] if manifest.is_file() else 1.0
    return artwork.place_part(project, character, part_path, box, scale, name, group, order, clipped, visible, blend)


def to_puppet(project: str, character: str, mesh: str = "standard") -> dict:
    """Make the puppet from art/<character>/layers.json: parts, a mesh per layer (standard | fine | coarse), the standard
    parameters, an atlas. Replaces puppet/, so rig afterwards."""
    root = Path(project).resolve()
    if not (root / "art" / character / "layers.json").is_file():
        raise ForgeError(f"no {root}/art/{character}/layers.json", "file-not-found", "make it with new_project and place_part, or forge unpack a PSD")
    return core.call("art-import", project=str(root), character=character, mesh=mesh)


def generate(project: str, prompt: str, inputs: list[dict] | None = None, label: str = "image", background: str | None = None,
             aspect_ratio: str | None = None, image_size: str | None = None, thinking_level: str | None = None) -> dict:
    """Generate or edit an image with Google's gemini-nano-banana-3 (needs GEMINI_API_KEY; costs money). inputs: [{"path", "role":
    "reference" | "base" | "mask"}]; base + mask (white = may change) redoes one area. background: "transparent" | "opaque".
    image_size: "1K" | "2K" | "4K" | "8K". Saved with its prompt under art/gen/."""
    return gemini.generate(Path(project), prompt, inputs, label, background, aspect_ratio, image_size, thinking_level, None)


def upscale(project: str, image_path: str, image_size: str = "4K", label: str = "upscale") -> dict:
    """Enlarge an image with the same model."""
    return gemini.generate(Path(project), None, [{"path": image_path, "role": "reference"}], label, None, None, image_size, None, "upscale")


def edge(project: str, character: str, layer: str, side: str = "bottom", fit: int = 0, x_range: list[float] | None = None) -> list:
    """The top or bottom edge of a layer as canvas points; `fit` smooths it with a polynomial of that degree."""
    points = rigkit.art_edge(Path(project), character, layer, side, x_range=x_range)
    return rigkit.fit_curve(points, fit, x_range) if fit else points


OPERATIONS = {
    "new_project": new_project, "generate": generate, "upscale": upscale, "info": artwork.info, "transform": artwork.transform, "guide": artwork.guide,
    "compare_part": artwork.compare_part, "compose_stack": artwork.compose_stack, "recomposite": artwork.recomposite,
    "place_part": place_part, "to_puppet": to_puppet, "edge": edge,
}


def _signature(function: Any) -> str:
    return str(inspect.signature(function).replace(return_annotation=inspect.Signature.empty)).replace("'", "")


def describe() -> str:
    return "\n\n".join(f"{name} {_signature(f)}\n    {inspect.cleandoc(f.__doc__ or '').replace(chr(10), chr(10) + '    ')}"
                       for name, f in OPERATIONS.items())


def run(name: str, arguments: Any) -> Any:
    function = OPERATIONS[name]
    if not isinstance(arguments, dict):
        raise ForgeError("the arguments are not a JSON object", "bad-operation")
    try:
        inspect.signature(function).bind(**arguments)
    except TypeError as error:
        raise ForgeError(f"{name}: {error}", "bad-operation", f"arguments: {_signature(function)}") from None
    try:
        return function(**arguments)
    except (OSError, ValueError, KeyError, StopIteration) as error:
        raise ForgeError(f"{name}: {type(error).__name__} {error}", "bad-operation") from error
