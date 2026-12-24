"""The piece of a texture page that one drawable shows: cut it out, put a repainted one back."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .errors import ForgeError
from .rigkit import Rig


def _page(rig: Rig, did: str) -> Path:
    index = json.loads((rig.project / "puppet/textures/index.json").read_text(encoding="utf-8"))
    pages = (index.get("renderPages") or {}).get("pages", [])
    number = rig.drawables[did].get("texturePage")
    if number is None or number >= len(pages):
        raise ForgeError(f"{did} has no texture page: this puppet is built from its art layers", "no-texture-page", "change the layer and run: forge art import")
    return rig.project / "puppet" / pages[number]["path"]


def _triangles(rig: Rig, did: str, size: tuple[int, int]) -> np.ndarray:
    uv = rig.read(f"drawables/{did}/mesh/uvs") * size
    return uv[rig.read(f"drawables/{did}/mesh/indices").astype(int)].reshape(-1, 3, 2)


def _region(rig: Rig, did: str, size: tuple[int, int]) -> tuple[Image.Image, list[int]]:
    """The page area the triangles cover, grown by the one pixel that texture filtering reads, and its box."""
    mask = Image.new("L", size)
    draw = ImageDraw.Draw(mask)
    for triangle in _triangles(rig, did, size):
        draw.polygon([tuple(p) for p in triangle], fill=255, outline=255)
    box = mask.getbbox()
    if box is None:
        raise ForgeError(f"{did} shows nothing of its texture", "no-texture-page")
    box = [max(0, box[0] - 2), max(0, box[1] - 2), min(size[0], box[2] + 2), min(size[1], box[3] + 2)]
    return mask.crop(box).filter(ImageFilter.MaxFilter(3)), box


def shared(rig: Rig, did: str, size: tuple[int, int], mask: Image.Image, box: list[int]) -> list[str]:
    """Other drawables on the same page that show some of the same pixels."""
    page, out, own = rig.drawables[did].get("texturePage"), [], np.asarray(mask.filter(ImageFilter.MinFilter(3))) > 0
    for other, item in rig.drawables.items():
        if other == did or item.get("texturePage") != page:
            continue
        triangles = _triangles(rig, other, size)
        if len(triangles) == 0 or (triangles.max((0, 1)) < box[:2]).any() or (triangles.min((0, 1)) > box[2:]).any():
            continue
        theirs = Image.new("L", mask.size)
        draw = ImageDraw.Draw(theirs)
        for triangle in triangles:
            draw.polygon([tuple(p) for p in triangle - box[:2]], fill=255)
        if ((np.asarray(theirs) > 0) & own).sum() > 16:
            out.append(other)
    return out


def cut(rig: Rig, name: str, out: str) -> dict[str, Any]:
    did = rig.drawable_id(name)
    page = Image.open(_page(rig, did)).convert("RGBA")
    mask, box = _region(rig, did, page.size)
    piece = Image.composite(page.crop(box), Image.new("RGBA", mask.size), mask)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    piece.save(out)
    return {"file": str(Path(out).resolve()), "drawable": did, "size": list(piece.size), "page": rig.drawables[did]["texturePage"], "at": box[:2],
            "sharedWith": shared(rig, did, page.size, mask, box)}


def put(rig: Rig, name: str, png: str) -> dict[str, Any]:
    did = rig.drawable_id(name)
    path = _page(rig, did)
    page = Image.open(path).convert("RGBA")
    mask, box = _region(rig, did, page.size)
    piece = Image.open(png).convert("RGBA")
    if piece.size != mask.size:
        raise ForgeError(f"{png} is {piece.width}x{piece.height}, the piece is {mask.width}x{mask.height}", "wrong-size", "return the image that `forge texture` cut out, repainted, at the same size")
    page.paste(piece, box[:2], mask)
    page.save(path)
    return {"drawable": did, "sharedWith": shared(rig, did, page.size, mask, box)}
