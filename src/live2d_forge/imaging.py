"""Image helpers for inspection only: contact sheets and render comparisons.

Nothing here produces model art.  Outputs are views and numbers for the host model.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw


def decode(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("RGBA")


def encode(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def contact_sheet(cells: list[tuple[str, bytes]], columns: int, background=(40, 42, 48, 255)) -> bytes:
    """Lays labelled renders out on a grid."""
    images = [(label, decode(png)) for label, png in cells]
    width, height = images[0][1].size
    label_height = 18
    rows = (len(images) + columns - 1) // columns
    sheet = Image.new("RGBA", (columns * width, rows * (height + label_height)), background)
    draw = ImageDraw.Draw(sheet)
    for index, (label, image) in enumerate(images):
        x = (index % columns) * width
        y = (index // columns) * (height + label_height)
        sheet.alpha_composite(image, (x, y + label_height))
        draw.text((x + 4, y + 3), label, fill=(230, 230, 230, 255))
    return encode(sheet)


def compare(first: bytes, second: bytes, threshold: int = 8) -> dict:
    """Pixel statistics between two same-sized RGBA renders (premultiplied by the renderer)."""
    a = np.asarray(decode(first), dtype=np.int16)
    b = np.asarray(decode(second), dtype=np.int16)
    if a.shape != b.shape:
        return {"sameSize": False, "sizes": [list(a.shape[:2]), list(b.shape[:2])]}
    difference = np.abs(a - b).max(axis=2)
    covered = (a[..., 3] > 0) | (b[..., 3] > 0)
    covered_count = int(covered.sum())
    differing = difference > threshold
    return {
        "sameSize": True,
        "coveredPixels": covered_count,
        "maxChannelDifference": int(difference.max()),
        "meanChannelDifference": float(difference[covered].mean()) if covered_count else 0.0,
        "pixelsOverThreshold": int(differing.sum()),
        "fractionOverThreshold": float(differing.sum() / covered_count) if covered_count else 0.0,
        "threshold": threshold,
    }


def difference_heatmap(first: bytes, second: bytes) -> bytes:
    a = np.asarray(decode(first), dtype=np.int16)
    b = np.asarray(decode(second), dtype=np.int16)
    difference = np.clip(np.abs(a - b).max(axis=2) * 4, 0, 255).astype(np.uint8)
    heat = np.zeros((*difference.shape, 4), dtype=np.uint8)
    heat[..., 0] = difference
    heat[..., 3] = 255
    base = (np.asarray(decode(first))[..., :3] // 4).astype(np.uint8)
    heat[..., 1] = base[..., 1]
    heat[..., 2] = base[..., 2]
    return encode(Image.fromarray(heat, "RGBA"))
