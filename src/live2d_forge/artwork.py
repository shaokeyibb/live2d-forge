"""Measurements, assertions and the few allowed transforms for model art.

Every function returns numbers, writes a copy made with crop, uniform scale and translation, or writes a picture for
inspection or prompting (heatmap, guide).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from .errors import ForgeError

OPAQUE = 250
TRANSPARENT = 8

# Limits beyond which a measurement is reported as a finding (references/art.md explains each).
PART_LIMITS = {"aspectError": 0.01, "mismatch": 0.02, "spill": 0.002, "comparedShare": 0.25, "comparedMin": 400, "truncated": 12}
STACK_LIMITS = {"coverage": 0.999, "mismatch": 0.01, "spill": 0.001, "regionArea": 0.0002}


class ArtworkError(ForgeError):
    pass


def load_rgba(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGBA"), dtype=np.uint8)


def save_rgba(array: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(array, "RGBA").save(path, format="PNG", optimize=False)


def _bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]


def info(path: str) -> dict:
    """Size, alpha coverage and edge statistics of an image."""
    rgba = load_rgba(path)
    alpha = rgba[..., 3]
    height, width = alpha.shape
    opaque = alpha >= OPAQUE
    semi = (alpha > TRANSPARENT) & ~opaque
    result: dict[str, Any] = {
        "width": width,
        "height": height,
        "hasTransparency": bool((alpha < 255).any()),
        "opaquePixels": int(opaque.sum()),
        "semiTransparentPixels": int(semi.sum()),
        "transparentPixels": int((alpha <= TRANSPARENT).sum()),
        "contentBox": _bbox(alpha > TRANSPARENT),
    }
    # Edge fringe: a semi-transparent pixel whose color is far from EVERY opaque neighbour hints at a matte
    # or halo left from a background.  The nearest neighbour color is used, not the mean, so an edge next
    # to dark line art (line pixels nearby) does not count as a fringe.
    if semi.any() and opaque.any():
        rgb = rgba[..., :3].astype(np.int16)
        best = np.full(alpha.shape, 32767, dtype=np.int16)
        padded_rgb = np.pad(rgb, ((2, 2), (2, 2), (0, 0)))
        padded_opaque = np.pad(opaque, 2)
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                if dy == 0 and dx == 0:
                    continue
                window = padded_rgb[2 + dy : 2 + dy + height, 2 + dx : 2 + dx + width]
                valid = padded_opaque[2 + dy : 2 + dy + height, 2 + dx : 2 + dx + width]
                distance = np.abs(rgb - window).max(axis=2)
                best = np.where(valid, np.minimum(best, distance), best)
        checked = semi & (best < 32767)
        if checked.any():
            stray = best[checked]
            result["edgeFringe"] = {
                "edgePixelsChecked": int(checked.sum()),
                "meanColorStray": round(float(stray.mean()), 2),
                "fractionStrayOver64": round(float((stray > 64).mean()), 4),
            }
    return result


def transform(source: str, output: str, crop: list[int] | None = None, scale: float | None = None,
              canvas: list[int] | None = None, offset: list[int] | None = None, scale_to_width: int | None = None) -> dict:
    """Applies, in order: lossless crop [x, y, w, h], uniform scale (factor or target width, Lanczos),
    then placement at integer `offset` on a transparent `canvas` [w, h].  Nothing else is possible."""
    image = Image.open(source).convert("RGBA")
    if crop is not None:
        x, y, w, h = (int(v) for v in crop)
        image = image.crop((x, y, x + w, y + h))
    if scale_to_width is not None:
        scale = scale_to_width / image.width
    if scale is not None and abs(scale - 1.0) > 1e-9:
        if scale <= 0:
            raise ArtworkError("scale must be positive")
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.LANCZOS)
    if canvas is not None:
        placed = Image.new("RGBA", (int(canvas[0]), int(canvas[1])), (0, 0, 0, 0))
        ox, oy = (int(v) for v in (offset or [0, 0]))
        placed.paste(image, (ox, oy))
        image = placed
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out, format="PNG")
    return {"output": str(out), "width": image.width, "height": image.height}


def guide(source: str, output: str, shapes: list[dict], dim_outside: bool = False) -> dict:
    """Draws a guide image (prompt input only, never model art): rectangles or polygons with labels.
    shapes: [{"rect": [x, y, w, h]} | {"polygon": [[x, y], ...]}, "label": str, "color": "#ff0040"}]."""
    image = Image.open(source).convert("RGBA")
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    if dim_outside:
        dim = Image.new("L", image.size, 150)
        dim_draw = ImageDraw.Draw(dim)
        for shape in shapes:
            if "rect" in shape:
                x, y, w, h = shape["rect"]
                dim_draw.rectangle([x, y, x + w, y + h], fill=0)
            elif "polygon" in shape:
                dim_draw.polygon([tuple(p) for p in shape["polygon"]], fill=0)
        overlay.paste((0, 0, 0, 255), mask=dim)
    width = max(2, round(min(image.size) / 300))
    for shape in shapes:
        color = shape.get("color", "#ff0040")
        if "rect" in shape:
            x, y, w, h = shape["rect"]
            draw.rectangle([x, y, x + w, y + h], outline=color, width=width)
            anchor = (x + width, y + width)
        elif "polygon" in shape:
            points = [tuple(p) for p in shape["polygon"]]
            draw.line(points + [points[0]], fill=color, width=width)
            anchor = points[0]
        else:
            raise ArtworkError("each shape needs 'rect' or 'polygon'")
        if shape.get("label"):
            draw.text(anchor, shape["label"], fill=color)
    composed = Image.alpha_composite(image, overlay)
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    composed.save(out, format="PNG")
    return {"output": str(out)}


def _fit_to_box(part: np.ndarray, box: list[int]) -> tuple[np.ndarray, dict]:
    """Uniformly scales a part rendered for `box` back to the box's size (master pixels)."""
    _, _, w, h = box
    ph, pw = part.shape[:2]
    scale_x, scale_y = w / pw, h / ph
    notes = {"scale": round(scale_x, 6), "aspectError": round(abs(scale_x - scale_y) / scale_x, 5)}
    image = Image.fromarray(part, "RGBA").resize((w, h), Image.Resampling.LANCZOS)
    return np.asarray(image, dtype=np.uint8), notes


def _occlusion_mask(occluders: list[dict] | None, box: list[int], shape: tuple[int, int]) -> np.ndarray:
    """Pixels inside `box` covered by other parts drawn above (each {"path", "box"} in master pixels)."""
    covered = np.zeros(shape, dtype=bool)
    bx, by, _, _ = box
    for occluder in occluders or []:
        part, _ = _fit_to_box(load_rgba(occluder["path"]), occluder["box"])
        ox, oy, ow, oh = occluder["box"]
        x0, y0 = max(ox, bx), max(oy, by)
        x1, y1 = min(ox + ow, bx + shape[1]), min(oy + oh, by + shape[0])
        if x0 >= x1 or y0 >= y1:
            continue
        covered[y0 - by : y1 - by, x0 - bx : x1 - bx] |= part[y0 - oy : y1 - oy, x0 - ox : x1 - ox, 3] > TRANSPARENT
    return covered


EDGE_BAND = 2


def _erode(mask: np.ndarray, steps: int) -> np.ndarray:
    """Shrinks a mask by `steps` pixels (4-neighbourhood)."""
    out = mask.copy()
    for _ in range(steps):
        shrunk = out.copy()
        shrunk[1:, :] &= out[:-1, :]
        shrunk[:-1, :] &= out[1:, :]
        shrunk[:, 1:] &= out[:, :-1]
        shrunk[:, :-1] &= out[:, 1:]
        shrunk[0, :] = shrunk[-1, :] = False
        shrunk[:, 0] = shrunk[:, -1] = False
        out = shrunk
    return out


def _heatmap(base: np.ndarray, bad: np.ndarray, extra: np.ndarray | None = None) -> np.ndarray:
    view = (base[..., :3].astype(np.float32) * 0.35).astype(np.uint8)
    out = np.dstack([view, np.full(view.shape[:2], 255, np.uint8)])
    out[bad] = [255, 30, 60, 255]
    if extra is not None:
        out[extra] = [40, 160, 255, 255]
    return out


def compare_part(part_path: str, master_path: str, box: list[int], occluders: list[dict] | None = None,
                 tolerance: int = 24, heatmap_path: str | None = None) -> dict:
    """Checks a generated part against the master region it was cut from.

    The part (any resolution, generated from the master crop `box` = [x, y, w, h]) is scaled back to the
    box.  Where the part is opaque and no occluder above covers it, its pixels must match the master
    (visible identity).  Part pixels where the master is transparent are "spill" (invented content
    outside the silhouette).  Pixels under occluders are the part's hidden completion and are not
    compared.  Red in the heatmap = mismatch, blue = spill.
    """
    master = load_rgba(master_path)
    x, y, w, h = (int(v) for v in box)
    if x < 0 or y < 0 or x + w > master.shape[1] or y + h > master.shape[0]:
        raise ArtworkError(f"box {box} is outside the master ({master.shape[1]}x{master.shape[0]})")
    part, notes = _fit_to_box(load_rgba(part_path), [x, y, w, h])
    region = master[y : y + h, x : x + w]
    covered = _occlusion_mask(occluders, [x, y, w, h], (h, w))
    part_opaque = part[..., 3] >= OPAQUE
    master_opaque = region[..., 3] >= OPAQUE
    compared = part_opaque & master_opaque & ~covered
    difference = np.abs(part[..., :3].astype(np.int16) - region[..., :3].astype(np.int16)).max(axis=2)
    mismatch = compared & (difference > tolerance)
    spill = (part[..., 3] > TRANSPARENT) & (region[..., 3] <= TRANSPARENT)
    compared_count = int(compared.sum())
    # Interior: compared pixels at least EDGE_BAND px inside the part's own silhouette.  Mismatch confined
    # to the band is edge resampling; mismatch in the interior means redrawn or shifted content.
    interior = compared & _erode(part_opaque, EDGE_BAND)
    interior_count = int(interior.sum())
    result = {
        **notes,
        "comparedPixels": compared_count,
        "hiddenPartPixels": int((part_opaque & covered).sum()),
        "meanDifference": round(float(difference[compared].mean()), 2) if compared_count else None,
        "p95Difference": round(float(np.percentile(difference[compared], 95)), 2) if compared_count else None,
        "mismatchFraction": round(float(mismatch.sum() / compared_count), 5) if compared_count else None,
        "interiorMismatchFraction": round(float((mismatch & interior).sum() / interior_count), 5) if interior_count else None,
        "mismatchBox": [b + o for b, o in zip(_bbox(mismatch) or [0, 0, 0, 0], [x, y, 0, 0])] if mismatch.any() else None,
        "spillPixels": int(spill.sum()),
        "spillBox": [b + o for b, o in zip(_bbox(spill) or [0, 0, 0, 0], [x, y, 0, 0])] if spill.any() else None,
        "tolerance": tolerance,
    }
    # Truncation: the part reaches the crop frame where the master continues outside the box — the box did
    # not contain the part's full extent (e.g. an upper arm cut off above the elbow).
    part_alpha = part[..., 3] > TRANSPARENT
    master_alpha = master[..., 3] >= OPAQUE
    truncated = {}
    if x > 0:
        truncated["left"] = int((part_alpha[:, 0] & master_alpha[y : y + h, x - 1]).sum())
    if x + w < master.shape[1]:
        truncated["right"] = int((part_alpha[:, -1] & master_alpha[y : y + h, x + w]).sum())
    if y > 0:
        truncated["top"] = int((part_alpha[0, :] & master_alpha[y - 1, x : x + w]).sum())
    if y + h < master.shape[0]:
        truncated["bottom"] = int((part_alpha[-1, :] & master_alpha[y + h, x : x + w]).sum())
    result["truncatedEdgePixels"] = {k: v for k, v in truncated.items() if v}
    findings = []
    limits = PART_LIMITS
    visible_share = compared_count / max(1, int(part_opaque.sum()) - result["hiddenPartPixels"])
    if notes["aspectError"] >= limits["aspectError"]:
        findings.append(f"aspectError {notes['aspectError']} ≥ {limits['aspectError']}: the output frame does not match the crop")
    if compared_count < limits["comparedMin"] or visible_share < limits["comparedShare"]:
        findings.append(f"only {compared_count} pixels compared ({visible_share:.0%} of the part's unoccluded pixels): the part does not sit on "
                        "its master content (shifted, wrong place, or a wrong crop) and the check means nothing")
    if result["mismatchFraction"] is not None and result["mismatchFraction"] > limits["mismatch"]:
        findings.append(f"mismatch {result['mismatchFraction']} > {limits['mismatch']}")
    if result["spillPixels"] > limits["spill"] * max(1, int(part_opaque.sum())):
        findings.append(f"spill {result['spillPixels']} px outside the master silhouette")
    for edge, count in result["truncatedEdgePixels"].items():
        if count >= limits["truncated"]:
            findings.append(f"cut off at the {edge} edge of the box ({count} px where the master continues): enlarge the box to the part's full extent (if what continues is a neighbouring part, include the joint overlap into it)")
    result["findings"] = findings
    if heatmap_path:
        save_rgba(_heatmap(region, mismatch, spill), Path(heatmap_path))
        result["heatmap"] = heatmap_path
    return result


def _front_composite(occluders: list[dict] | None, box: list[int], shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Premultiplied colour and alpha (0..1) of the parts in front, composited inside `box`.
    `occluders` are listed front first (the order compose_part is run in)."""
    colour = np.zeros((*shape, 3), dtype=np.float32)
    alpha = np.zeros(shape, dtype=np.float32)
    bx, by, _, _ = box
    for occluder in reversed(occluders or []):  # back to front
        part, _ = _fit_to_box(load_rgba(occluder["path"]), occluder["box"])
        ox, oy, ow, oh = occluder["box"]
        x0, y0 = max(ox, bx), max(oy, by)
        x1, y1 = min(ox + ow, bx + shape[1]), min(oy + oh, by + shape[0])
        if x0 >= x1 or y0 >= y1:
            continue
        piece = part[y0 - oy : y1 - oy, x0 - ox : x1 - ox].astype(np.float32)
        a = piece[..., 3:4] / 255
        sl = (slice(y0 - by, y1 - by), slice(x0 - bx, x1 - bx))
        colour[sl] = piece[..., :3] * a + colour[sl] * (1 - a)
        alpha[sl] = a[..., 0] + alpha[sl] * (1 - a[..., 0])
    return colour, alpha


UNBLEND_LIMIT = 0.6


def compose_part(part_path: str, master_path: str, box: list[int], output: str, occluders: list[dict] | None = None) -> dict:
    """Builds the final part from two Nano Banana images: the master and the generated part.

    The generated part decides the *shape* (its alpha) and supplies what the master cannot show: the
    hidden completion under parts drawn in front.  Everything the master shows comes from the master:
    * where nothing is in front, the master colour (also on the part's own anti-aliased edge, so no
      matte/halo from the generator survives); the alpha is capped by the master's silhouette;
    * under semi-transparent parts in front (blush, cast shadows, highlights, the soft edge of a front
      part, combined alpha ≤ 0.6), the master with those parts *unblended* out:
      base = (master − front·α) / (1 − α), so base + front reproduces the master exactly at rest;
    * under (nearly) opaque parts in front, the generated pixels (the hidden completion).
    Overlay parts (mostly semi-transparent: blush, shadows, highlights) keep their generated colour.
    `occluders` = the already-composed parts in front, front first.  Writes at the box's master size.
    """
    master = load_rgba(master_path)
    x, y, w, h = (int(v) for v in box)
    if x < 0 or y < 0 or x + w > master.shape[1] or y + h > master.shape[0]:
        raise ArtworkError(f"box {box} is outside the master ({master.shape[1]}x{master.shape[0]})")
    part, notes = _fit_to_box(load_rgba(part_path), [x, y, w, h])
    region = master[y : y + h, x : x + w].astype(np.float32)
    generated = part.astype(np.float32)
    front_colour, front_alpha = _front_composite(occluders, [x, y, w, h], (h, w))
    part_alpha = generated[..., 3] / 255
    master_alpha = region[..., 3] / 255
    master_solid = master_alpha >= OPAQUE / 255
    # A solid part (most of it opaque) takes the master colour on every pixel it has, edge included; an
    # overlay (blush, shadow, highlight: mostly semi-transparent) keeps its generated colour.
    present = part_alpha > 0.02
    solid_part = (part_alpha >= 0.98).sum() >= 0.3 * max(1, int(present.sum()))
    own = present if solid_part else np.zeros_like(present)
    clear = front_alpha <= 0.02
    thin = (front_alpha > 0.02) & (front_alpha <= UNBLEND_LIMIT)
    unblended = (region[..., :3] - front_colour) / np.maximum(1e-3, 1 - front_alpha)[..., None]
    unblended = np.clip(unblended, 0, 255)
    rgb = generated[..., :3].copy()
    take_master = own & clear & master_solid
    take_unblend = own & thin & master_solid
    rgb[take_master] = region[..., :3][take_master]
    rgb[take_unblend] = unblended[take_unblend]
    # Alpha: the generated shape, capped by the master's silhouette wherever the master is what we see.
    visible = 1 - front_alpha
    alpha = np.where(front_alpha > UNBLEND_LIMIT, part_alpha, np.minimum(part_alpha, np.where(master_solid, 1.0, master_alpha / np.maximum(1e-3, visible))))
    alpha = np.clip(alpha, 0, 1)
    out = np.dstack([np.clip(rgb, 0, 255), alpha * 255]).round().astype(np.uint8)
    save_rgba(out, Path(output))
    # Shape quality: where the generated colour disagrees with the master in the clearly visible solid
    # area, the generated shape (or content) is off — neighbour pixels would be copied into this part.
    solid = take_master & (part_alpha >= 0.98)
    difference = np.abs(generated[..., :3] - region[..., :3]).max(axis=2)
    disagree = solid & (difference > 48)
    band = solid & ~_erode(solid, 3)
    return {
        **notes,
        "output": str(Path(output)),
        "size": [w, h],
        "overlay": not bool(solid_part),
        "fromMasterPixels": int(take_master.sum()),
        "unblendedPixels": int(take_unblend.sum()),
        "generatedPixels": int(((alpha > TRANSPARENT / 255) & ~take_master & ~take_unblend).sum()),
        "hiddenPixels": int(((front_alpha > UNBLEND_LIMIT) & (part_alpha > 0.03)).sum()),
        "removedSpillPixels": int(((front_alpha <= 0.02) & (part_alpha > 0.03) & (master_alpha <= TRANSPARENT / 255)).sum()),
        "disagreeFraction": round(float(disagree.sum() / max(1, int(solid.sum()))), 5),
        "edgeDisagreeFraction": round(float((disagree & band).sum() / max(1, int(band.sum()))), 5),
    }


def _window(box: list[int], pad: int, width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = (int(v) for v in box)
    return max(0, x - pad), max(0, y - pad), min(width, x + w + pad), min(height, y + h + pad)


def compose_stack(layers: list[dict], master_path: str, out_dir: str, ring: int = 4, margin: float = 24.0,
                  contour: float = 3.0, darker: float = 5.0, feather: int = 0, shadow: int = 8, shadow_layer_min: int = 60,
                  owner_map: str | None = None) -> dict:
    """Builds every final part of a decomposition at once, deciding for each pixel the master shows which
    single part owns it (the stack-wide form of compose_part's approach: the generated parts give shapes
    and hidden completion, the master gives every visible pixel).

    `layers`: draw order, back first; each {"name", "part" (generated image), "box" (its master box),
    "clipTo" (name of the clipping parent, optional), "shadow" (px its cast shadow may reach, optional,
    default `shadow`), "receive_shadow" (false: takes no cast shadow, optional)}.  Variants that are not visible at rest (closed eyes,
    mouth interior, toggles) do not belong here: they keep their generated pixels.

    Ownership: a pixel belongs to the front-most solid part whose generated alpha is ≥ 0.5 there.  Near
    part edges (within `ring` px) the generated shapes are only a few pixels off the master's, so there
    a pixel goes to whichever nearby part's own drawing matches the master's colour better by `margin`
    (mean abs RGB): a front part's outline that its generated shape misses by a pixel or two goes to the
    front part instead of being copied into the part behind, and a front part that is a little too big
    gives the back part's pixels back.  Within `contour` px outside a part, master pixels darker (by
    `darker` luminance) than both that part and the part behind are that part's contour line.  A clipped
    part can only own pixels inside its parent.
    Each solid part then gets: the master colour on the pixels it owns (with overlays in front unblended
    out); its generated pixels where a part in front owns the pixel or its clipping parent hides it (the
    hidden completion, blended over `feather` px from the shown colour at the seam); nothing elsewhere —
    so no part carries a copy of a neighbour's pixels.
    Overlays (mostly semi-transparent: blush, cast shadows) keep their generated pixels.
    Outputs <out_dir>/<name>.png covering the returned "box" (the master box grown by `ring` where the
    part claimed pixels outside it)."""
    master = load_rgba(master_path)
    height, width = master.shape[:2]
    m_rgb = master[..., :3].astype(np.float32)
    m_alpha = master[..., 3].astype(np.float32) / 255
    content = master[..., 3] > TRANSPARENT
    items: list[dict] = []
    for index, layer in enumerate(layers):
        box = [int(v) for v in layer["box"]]
        x, y, w, h = box
        if x < 0 or y < 0 or x + w > width or y + h > height:
            raise ArtworkError(f"{layer['name']}: box {box} is outside the master ({width}x{height})")
        part, _ = _fit_to_box(load_rgba(layer["part"]), box)
        reach = int(layer.get("shadow", shadow))  # how far this part's cast shadow may reach
        x0, y0, x1, y1 = _window(box, max(ring, reach), width, height)
        rgb = np.zeros((y1 - y0, x1 - x0, 3), np.float32)
        alpha = np.zeros((y1 - y0, x1 - x0), np.float32)
        rgb[y - y0 : y - y0 + h, x - x0 : x - x0 + w] = part[..., :3]
        alpha[y - y0 : y - y0 + h, x - x0 : x - x0 + w] = part[..., 3] / 255
        present = alpha > 0.02
        solid = bool((alpha >= 0.98).sum() >= 0.3 * max(1, int(present.sum())))
        items.append({"index": index, "name": layer["name"], "receive_shadow": bool(layer.get("receive_shadow", True)),
                      "win": (x0, y0, x1, y1), "rgb": rgb, "alpha": alpha,
                      "solid": solid, "clip": layer.get("clipTo"), "box": box, "shadow": reach})
    by_name = {item["name"]: item for item in items}
    for item in items:
        if item["clip"] and item["clip"] not in by_name:
            raise ArtworkError(f"{item['name']}: clipping parent {item['clip']} is not in the stack")

    def sl(item):
        x0, y0, x1, y1 = item["win"]
        return slice(y0, y1), slice(x0, x1)

    def parent_core(item):
        """The clipping parent's core inside this item's window (all True when not clipped)."""
        if not item["clip"]:
            return np.ones(item["alpha"].shape, bool)
        parent = by_name[item["clip"]]
        canvas = np.zeros((height, width), bool)
        canvas[sl(parent)] = parent["alpha"] >= 0.5
        return canvas[sl(item)]

    solids = [item for item in items if item["solid"]]
    for item in solids:
        inside = parent_core(item)
        item["inside"] = inside
        item["core"] = (item["alpha"] >= 0.5) & inside
    # 1. Default owner: front-most core.
    owner = np.full((height, width), -1, np.int32)
    for item in solids:
        owner[sl(item)][item["core"]] = item["index"]
    owner[~content] = -1
    # 2. Boundary zone: every solid part's edge band, inside and out.
    zone = np.zeros((height, width), bool)
    structure = np.ones((3, 3), bool)
    for item in solids:
        core = item["core"]
        if not core.any():
            continue
        grown = ndimage.binary_dilation(core, structure, iterations=ring)
        item["ring"] = grown & ~core & item["inside"]
        zone[sl(item)] |= item["ring"] | (core & ~ndimage.binary_erosion(core, structure, iterations=ring))
        distance, (iy, ix) = ndimage.distance_transform_edt(~core, return_indices=True)
        item["distance"] = distance
        item["ref"] = item["rgb"][iy, ix]  # own colour on the core, nearest core colour on the ring
        # The part's fill colour away from its own drawn outline (the image model often outlines a part
        # in near-black): what a contour must be darker than.
        inner = ndimage.binary_erosion(core, structure, iterations=3)
        if not inner.any():
            inner = core
        _, (jy, jx) = ndimage.distance_transform_edt(~inner, return_indices=True)
        item["fill"] = item["rgb"][jy, jx]
    zone &= content
    # Where an overlay (highlight, blush, line art kept as generated) shows, the master colour is the
    # overlay's, not a solid part's: colour matching there would hand the pixel to the wrong part.
    # So compare against the master with every overlay unblended out (overlays sit in front of the solid
    # parts they touch), and leave out only what an overlay all but covers.
    overlay_cover = np.zeros((height, width), np.float32)
    all_colour = np.zeros((height, width, 3), np.float32)
    all_alpha = np.zeros((height, width), np.float32)
    for item in items:
        if not item["solid"]:
            overlay_cover[sl(item)] = np.maximum(overlay_cover[sl(item)], item["alpha"])
            a = (item["alpha"] * parent_core(item))[..., None]
            oc, oa = all_colour[sl(item)], all_alpha[sl(item)]
            oc[:] = item["rgb"] * a + oc * (1 - a)
            oa[:] = a[..., 0] + oa * (1 - a[..., 0])
    m_plain = np.clip((m_rgb - all_colour) / np.maximum(1e-3, 1 - all_alpha)[..., None], 0, 255)
    zone &= all_alpha <= UNBLEND_LIMIT

    def score(item, mask):
        win_rgb = m_plain[sl(item)]
        return np.abs(win_rgb - item["ref"]).mean(axis=2)

    default_score = np.full((height, width), np.inf, np.float32)
    best_score = np.full((height, width), np.inf, np.float32)
    best_index = np.full((height, width), -1, np.int32)
    opaque_top = np.full((height, width), -1, np.int32)  # front-most part fully opaque here (not a soft edge)
    for item in solids:
        solid = item["core"] & (item["alpha"] >= 0.98)
        view = opaque_top[sl(item)]
        view[solid] = np.maximum(view[solid], item["index"])
    # The front-most opaque part behind the default owner: a part between the two may take a broad patch the
    # opaque owner was generated over (skin between a lock's strand tips), never a thin line (see below).
    opaque_below = np.full((height, width), -1, np.int32)
    for item in solids:
        solid = item["core"] & (item["alpha"] >= 0.98) & (owner[sl(item)] > item["index"])
        view = opaque_below[sl(item)]
        view[solid] = np.maximum(view[solid], item["index"])
    through_score = np.full((height, width), np.inf, np.float32)
    through_index = np.full((height, width), -1, np.int32)
    for item in solids:
        if "ref" not in item:
            continue
        s = score(item, None)
        here = owner[sl(item)]
        mine = here == item["index"]
        default_score[sl(item)][mine] = s[mine]
        # (not limited to the boundary zone: the opaque owner may have been generated well past its outline,
        # over an ear behind it; but only inside the part behind's own generated shape)
        past_owner = (item["core"] & ~mine & (here == opaque_top[sl(item)])
                      & (item["index"] < here) & (item["index"] >= opaque_below[sl(item)]))
        view_t = through_score[sl(item)]
        better_t = past_owner & (s <= view_t)
        view_t[better_t] = s[better_t]
        through_index[sl(item)][better_t] = item["index"]
        # A part may only take a pixel no opaque part in front of it covers: it may take a soft edge, never
        # punch through an opaque body (a dark hair line on the face matching the back hair would leave a
        # hole in the face; the face must not take the eye white's corner from under a soft lash).
        candidate = (item["core"] | item["ring"]) & zone[sl(item)] & ~mine & (item["index"] >= opaque_top[sl(item)])
        view_best = best_score[sl(item)]
        better = candidate & (s <= view_best)  # ties go to the part in front (iterating back to front)
        view_best[better] = s[better]
        best_index[sl(item)][better] = item["index"]
    switch = zone & (best_index >= 0) & (best_score + margin < default_score)
    # Through the opaque default owner only where a patch at least 2 px wide matches the part behind far
    # better: one-pixel lines (a hair strand drawn over the face) stay with the owner.
    through = ~switch & (through_index >= 0) & (through_score + 2 * margin < default_score)
    through = ndimage.binary_opening(through, np.ones((2, 2), bool))
    default_owner = owner.copy()
    owner[switch] = best_index[switch]
    owner[through] = through_index[through]
    # Contour lines: the image model often draws a part without the outline the master has around it, so
    # the master's dark contour lies just outside the generated shape, where colour matching would hand
    # it to the part behind (the line can be closer in colour to a dark part behind than to the part's
    # fill).  A pixel within `contour` px outside a part, clearly darker than both that part and what
    # owns it now (a part behind), is that part's outline.
    lum_weights = np.array([0.299, 0.587, 0.114], np.float32)
    m_lum = m_rgb @ lum_weights
    owner_lum = np.full((height, width), np.inf, np.float32)
    for item in solids:
        if "ref" in item:
            mine = owner[sl(item)] == item["index"]
            owner_lum[sl(item)][mine] = (item["ref"] @ lum_weights)[mine]
    for item in solids:  # back to front: the front-most part takes a shared line
        if "ref" not in item:
            continue
        here = owner[sl(item)]
        lum = m_lum[sl(item)]
        ref_lum = item["fill"] @ lum_weights
        # "Clearly darker" scales with brightness: 5 levels on a black shirt, ~25 on skin.
        need = np.maximum(darker, 0.12 * np.minimum(owner_lum[sl(item)], ref_lum))
        candidate = (item["ring"] & content[sl(item)] & (here >= 0) & (here < item["index"])
                     & (lum + need < owner_lum[sl(item)]) & (lum + need < ref_lum))
        # Grow the line outward one pixel shell at a time, connected to the part: isolated dark specks in
        # the shading of the part behind are not a contour.
        line = np.zeros_like(candidate)
        grown = item["core"]
        for shell in range(1, int(np.ceil(contour)) + 1):
            step = candidate & (item["distance"] > shell - 1) & (item["distance"] <= min(shell, contour))
            step &= ndimage.binary_dilation(grown, structure)
            if not step.any():
                break
            line |= step
            grown = grown | step
        # Close one-pixel gaps in the band, so the part behind does not keep a dotted copy of the line.
        closed = ndimage.binary_closing(item["core"] | line, structure) & ~item["core"]
        line |= closed & item["ring"] & content[sl(item)] & (here >= 0) & (here < item["index"]) & (item["distance"] <= contour)
        here[line] = item["index"]
        owner_lum[sl(item)][line] = (item["fill"] @ lum_weights)[line]
    # Specks: a few switched pixels cut off from the rest of their new owner are colour coincidences
    # (a light iris pixel that matches skin); they go back to the default owner.
    changed = owner != default_owner
    for item in solids:
        mine = (owner[sl(item)] == item["index"])
        if not (mine & changed[sl(item)]).any():
            continue
        labels, count = ndimage.label(mine, structure)
        sizes = ndimage.sum_labels(mine, labels, index=np.arange(1, count + 1))
        small = np.isin(labels, np.flatnonzero(sizes < 8) + 1) & changed[sl(item)]
        owner[sl(item)][small] = default_owner[sl(item)][small]
    # Soft edges: where a part's edge meets the part behind, the master's anti-aliased pixel is a blend of
    # the two.  Split it (t = how much of the front part the pixel holds, along the line from the back
    # part's generated colour to the front part's): the front part gets alpha t with the unmixed colour,
    # the part behind its own opaque colour, so at rest the pair adds up to the master and in motion each
    # part carries its own soft edge instead of leaving a blended line on the other.
    below = np.full((height, width), -1, np.int32)  # front-most core under the owner
    for item in solids:
        view = below[sl(item)]
        view[item["core"] & (owner[sl(item)] > item["index"])] = item["index"]
    aa_front = np.full((height, width), -1, np.int32)
    aa_back = np.full((height, width), -1, np.int32)
    aa_alpha = np.zeros((height, width), np.float32)
    aa_rgb = np.zeros((height, width, 3), np.float32)
    back_rgb = np.zeros((height, width, 3), np.float32)
    plain = content & (m_alpha >= OPAQUE / 255) & (overlay_cover <= 0.02)
    plain_any = content & (m_alpha >= OPAQUE / 255)
    by_index = {item["index"]: item for item in solids}
    # Cast shadows: next to a part, the master often darkens the part behind (hair on the forehead, a
    # scarf on the shirt). The part behind was generated without that shadow, so a master pixel darker
    # than the owner's own generated colour, connected to a part in front within `shadow` px, is that
    # front part's shadow: it gets it as a soft overlay (alpha t, unblended colour) and the part behind
    # shows its own colour — the shadow then follows its caster instead of staying as a ghost.
    owner_rgb = np.zeros((height, width, 3), np.float32)
    owner_present = np.zeros((height, width), bool)
    for item in solids:
        mine = owner[sl(item)] == item["index"]
        owner_rgb[sl(item)][mine] = item["rgb"][mine]
        owner_present[sl(item)][mine] = item["alpha"][mine] >= 0.5
    shadow_distance = np.full((height, width), np.inf, np.float32)
    # Parts that take no cast shadow (a small accessory: the shadow would slide over its details).
    receives = np.array([item.get("receive_shadow", True) for item in items], bool)
    if True:
        for item in solids:
            if "ref" not in item or item["shadow"] <= 0:
                continue
            reach = item["shadow"]
            x0, y0, _, _ = item["win"]
            here = owner[sl(item)]
            gb = owner_rgb[sl(item)]
            m = m_rgb[sl(item)]
            # The least front alpha that reproduces the master over the back part's own colour.
            t_need = np.max(np.where(m < gb, 1 - m / np.maximum(gb, 1), (m - gb) / np.maximum(255 - gb, 1)), axis=2)
            lum_gap = (gb - m) @ lum_weights
            need = np.maximum(darker, 0.06 * (gb @ lum_weights))
            shade = (lum_gap > need) & (t_need >= 0.08)
            # Fringe: the master pixel lies between the back part's colour and the front part's (its edge
            # colour or its fill): the front part's anti-aliased edge, glow or outline on the part behind.
            fringe = np.zeros(here.shape, bool)
            t_fringe = np.zeros(here.shape, np.float32)
            for cf in (item["ref"], item["fill"]):
                span = cf - gb
                length2 = (span ** 2).sum(axis=2)
                tp = np.clip(((m - gb) * span).sum(axis=2) / np.maximum(length2, 1e-3), 0, 1)
                residual = np.sqrt(((m - (gb + tp[..., None] * span)) ** 2).sum(axis=2))
                ok = (length2 >= 30 ** 2) & (residual <= 25) & (tp >= 0.08) & ~fringe
                t_fringe[ok] = tp[ok]
                fringe |= ok
            t = np.maximum(t_need, np.where(fringe, t_fringe, 0))
            fringe &= np.abs(m - gb).max(axis=2) > 8
            # Cast shadow: darker than the part behind, down to faint (a soft edge, not a thresholded cut), and
            # darker in every channel (a pixel lighter in one channel unblends to a white speck).
            shade = (lum_gap > 2) & (t_need >= 0.02) & ~fringe & ((m - gb).max(axis=2) <= 4)
            distance = item["distance"]
            fringe &= distance <= 3  # an edge, outline or glow hugs the part; farther lines are the part behind's
            cand = ((distance > 0) & (distance <= reach) & (here >= 0) & (here < item["index"]) & plain[sl(item)]
                    & owner_present[sl(item)] & receives[np.maximum(here, 0)]
                    & (shade | (fringe & (distance < shadow_distance[sl(item)]))))
            # Keep the candidate regions that touch the part (isolated dark specks of the part behind are
            # its own shading, not this part's shadow).
            labels, count = ndimage.label(cand, structure)
            touching = np.unique(labels[ndimage.binary_dilation(item["core"], structure) & cand])
            band = np.isin(labels, touching[touching > 0])
            ys, xs = np.nonzero(band)
            if not len(ys):
                continue
            tt = np.clip(t[ys, xs], 0.02, 1.0)
            mm, gg = m[ys, xs], gb[ys, xs]
            gy, gx = ys + y0, xs + x0
            fr = fringe[ys, xs]
            shadow_distance[gy[fr], gx[fr]] = distance[ys, xs][fr]
            item.setdefault("_shadow", []).append((gy, gx, tt, np.clip((mm - (1 - tt[:, None]) * gg) / tt[:, None], 0, 255), gg,
                                                  here[ys, xs], fr, distance[ys, xs]))
    # Fringes (edge, outline, glow) belong to the front part.  Cast shadows go to a shadow layer of their own
    # per (caster, receiver): clipped to the receiver so it never leaves its outline, moved by the rig with
    # the caster.  A pair with only a few shadow pixels keeps them on the caster.
    # A pixel several casters shade (shirt hem and belt on the midriff) is split between their shadow layers
    # by distance: alphas a_i = 1 - (1 - t)^w_i with the same colour, so together they still give the master
    # and each shadow fades out instead of ending in a cut where the other begins.
    fringe_front = np.full((height, width), -1, np.int32)
    weight_sum = np.zeros((height, width), np.float32)
    for item in solids:
        for gy, gx, tt, colour, gg, back, f, dist in item["_shadow"] if "_shadow" in item else []:
            fringe_front[gy[f], gx[f]] = item["index"]
    for item in solids:
        for gy, gx, tt, colour, gg, back, f, dist in item.get("_shadow", []):
            n = ~f
            np.add.at(weight_sum, (gy[n], gx[n]), 1.0 / np.maximum(dist[n], 0.5))
    shadow_claims: dict[tuple[int, int], list] = {}
    for item in solids:
        for gy, gx, tt, colour, gg, back, f, dist in item.pop("_shadow", []):
            aa_back[gy, gx] = back
            back_rgb[gy, gx] = gg
            mine = f & (fringe_front[gy, gx] == item["index"])
            aa_front[gy[mine], gx[mine]] = item["index"]
            aa_alpha[gy[mine], gx[mine]] = tt[mine]
            aa_rgb[gy[mine], gx[mine]] = colour[mine]
            n = ~f & (fringe_front[gy, gx] < 0)
            if not n.any():
                continue
            w = (1.0 / np.maximum(dist[n], 0.5)) / np.maximum(weight_sum[gy[n], gx[n]], 1e-6)
            alpha_i = 1 - (1 - tt[n]) ** w
            for b in np.unique(back[n]):
                k = back[n] == b
                shadow_claims.setdefault((item["index"], int(b)), []).append((gy[n][k], gx[n][k], alpha_i[k], colour[n][k]))
    sh_front = np.full((height, width), -1, np.int32)  # any shadow-layer pixel (kept out of the AA split)
    shadow_pairs = {}
    for (f, b), parts in shadow_claims.items():
        gy = np.concatenate([p[0] for p in parts]); gx = np.concatenate([p[1] for p in parts])
        if len(gy) < shadow_layer_min:  # a sliver: the receiver keeps the master there
            aa_back[gy, gx] = -1
            continue
        shadow_pairs[(f, b)] = parts
        sh_front[gy, gx] = f
    for item in solids:  # back to front: the front-most part keeps a contested pixel
        if "ref" not in item:
            continue
        x0, y0, _, _ = item["win"]
        here = owner[sl(item)]
        outer = item["ring"] & (item["distance"] <= 2.5) & (here >= 0) & (here < item["index"])
        inner = (item["core"] & ~ndimage.binary_erosion(item["core"], structure) & (here == item["index"])
                 & (below[sl(item)] >= 0))
        band = (outer | inner) & plain[sl(item)] & (sh_front[sl(item)] < 0)
        if not band.any():
            continue
        ys, xs = np.nonzero(band)
        back = np.where(outer[ys, xs], here[ys, xs], below[sl(item)][ys, xs])
        cb = np.zeros((len(ys), 3), np.float32)
        ok = np.zeros(len(ys), bool)
        for b in np.unique(back):
            other = by_index[int(b)]
            ox0, oy0, ox1, oy1 = other["win"]
            sel = np.flatnonzero(back == b)
            gy, gx = ys[sel] + y0, xs[sel] + x0
            inside = (gx >= ox0) & (gx < ox1) & (gy >= oy0) & (gy < oy1)
            sel, gy, gx = sel[inside], gy[inside], gx[inside]
            present = other["alpha"][gy - oy0, gx - ox0] >= 0.5
            sel, gy, gx = sel[present], gy[present], gx[present]
            cb[sel] = other["rgb"][gy - oy0, gx - ox0]  # the back part's own (generated) colour
            ok[sel] = True
        cf = item["ref"][ys, xs]
        m = m_rgb[ys + y0, xs + x0]
        span = cf - cb
        length2 = (span ** 2).sum(axis=1)
        t = np.clip(((m - cb) * span).sum(axis=1) / np.maximum(length2, 1e-3), 0, 1)
        residual = np.sqrt(((m - (cb + t[:, None] * span)) ** 2).sum(axis=1))
        use = ok & (length2 >= 40 ** 2) & (residual <= 25) & (t >= 0.1) & ((t <= 0.9) | outer[ys, xs])
        # Just outside the part, a pixel that is no two-colour blend (a dark outline anti-aliased against
        # light skin over a shaded neck) is still the part's edge: the part takes the least alpha that
        # reproduces the master over the back part's colour, so the part behind keeps no dotted line.
        rest = ok & ~use & outer[ys, xs] & (np.abs(m - cb).max(axis=1) > 2)
        t_rest = np.max(np.where(m < cb, 1 - m / np.maximum(cb, 1), (m - cb) / np.maximum(255 - cb, 1)), axis=1)
        t = np.where(rest, np.clip(t_rest, 0.02, 1.0), t)
        use |= rest
        ys, xs, t, m, cb, back = ys[use], xs[use], t[use], m[use], cb[use], back[use]
        gy, gx = ys + y0, xs + x0
        aa_front[gy, gx] = item["index"]
        aa_back[gy, gx] = back
        aa_alpha[gy, gx] = t
        aa_rgb[gy, gx] = np.clip((m - (1 - t[:, None]) * cb) / t[:, None], 0, 255)
        back_rgb[gy, gx] = cb
    if owner_map:  # debugging aid: owner index per pixel (-1 = none) as .npy, names in order
        Path(owner_map).parent.mkdir(parents=True, exist_ok=True)
        np.save(owner_map, owner)
        Path(owner_map).with_suffix(".json").write_text(json.dumps([item["name"] for item in items]), encoding="utf-8")
    # 2b. Overlays drawn over a solid part's own pixels (lid crease, blush, mouth line, highlights): the
    # generated overlay rarely sits exactly on the master's, so unblending it leaves the master's line in
    # the part below as a ghost.  Instead the overlay is re-derived from the master over the part's own
    # generated colour: the least alpha that reproduces the master pixel, with the unblended colour.  The
    # part below shows its generated colour there; the overlay carries exactly the master's detail.
    taken = np.zeros((height, width), bool)
    # Beside a solid part's edge the master holds that part's anti-aliasing and outline, not the overlay's
    # detail: an overlay derived there would carry fragments of the part's outline (hair lines on a blush).
    edge_of = np.full((height, width), -1, np.int32)  # front-most solid part with its edge within 2 px
    for item in solids:
        if "ring" not in item:
            continue
        near_edge = item["ring"] & (item["distance"] <= 2)
        view = edge_of[sl(item)]
        view[near_edge] = np.maximum(view[near_edge], item["index"])
    for item in reversed(items):  # front to back: the front-most overlay takes a shared pixel
        if item["solid"]:
            continue
        x0, y0, _, _ = item["win"]
        near = ndimage.binary_dilation(item["alpha"] > 0.05, structure, iterations=3) & parent_core(item)
        here = owner[sl(item)]
        region = (near & (here >= 0) & (here < item["index"]) & owner_present[sl(item)] & plain_any[sl(item)]
                  & (aa_front[sl(item)] < 0) & (aa_back[sl(item)] < 0) & ~taken[sl(item)]
                  & (edge_of[sl(item)] <= here))
        if not region.any():
            continue
        m = m_rgb[sl(item)]
        gb = owner_rgb[sl(item)]
        t_need = np.max(np.where(m < gb, 1 - m / np.maximum(gb, 1), (m - gb) / np.maximum(255 - gb, 1)), axis=2)
        t_need = np.where(np.abs(m - gb).max(axis=2) > 8, np.clip(t_need, 0, 1), 0)
        colour = np.clip((m - (1 - t_need[..., None]) * gb) / np.maximum(t_need, 1e-3)[..., None], 0, 255)
        item["_derived"] = (region, colour, t_need)
        ys, xs = np.nonzero(region)
        gy, gx = ys + y0, xs + x0
        aa_back[gy, gx] = here[ys, xs]
        back_rgb[gy, gx] = gb[ys, xs]
        taken[gy, gx] = True
    # 3. Overlays in front of each owner, to unblend from the master.
    over_colour = np.zeros((height, width, 3), np.float32)
    over_alpha = np.zeros((height, width), np.float32)
    for item in items:
        if item["solid"]:
            continue
        a = item["alpha"] * parent_core(item)
        behind = owner[sl(item)] < item["index"]
        a = np.where(behind, a, 0)[..., None]
        oc, oa = over_colour[sl(item)], over_alpha[sl(item)]
        oc[:] = item["rgb"] * a + oc * (1 - a)
        oa[:] = a[..., 0] + oa * (1 - a[..., 0])
    base = np.clip((m_rgb - over_colour) / np.maximum(1e-3, 1 - over_alpha)[..., None], 0, 255)
    # 4. Write the parts.
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    results = {}
    for item in items:
        x0, y0, x1, y1 = item["win"]
        rgb, alpha = item["rgb"].copy(), item["alpha"].copy()
        stats: dict[str, Any] = {"solid": item["solid"]}
        if not item["solid"]:
            region = None
            if "_derived" in item:
                region, colour, t_need = item.pop("_derived")
            alpha[taken[sl(item)]] = 0  # a pixel re-derived by an overlay is only that overlay's
            if region is not None:
                rgb[region], alpha[region] = colour[region], t_need[region]
                stats["derivedPixels"] = int((region & (t_need > 0)).sum())
        if item["solid"]:
            own_owner = owner[sl(item)]
            own = own_owner == item["index"]
            present = item["alpha"] > 0.02
            hidden = present & ~own & ((own_owner > item["index"]) | ~item["inside"])
            through_overlay = own & (over_alpha[sl(item)] > UNBLEND_LIMIT)
            take = own & ~through_overlay
            rgb[take] = base[sl(item)][take]
            # Seam: where the hidden completion meets what the part shows, blend from the shown colour into
            # the generated one over `feather` px, so a revealed edge has no step.  Hidden = covered at rest.
            if feather > 0 and own.any() and hidden.any():
                d = ndimage.distance_transform_edt(~own)
                near = hidden & (d <= feather)
                # The shown colour around each seam pixel: a weighted mean of the part's shown pixels nearby
                # (a nearest-pixel copy would smear single lines across the revealed area).
                solid_shown = own & (aa_back[sl(item)] != item["index"]) & (aa_front[sl(item)] != item["index"])
                near &= aa_back[sl(item)] != item["index"]
                weight = ndimage.gaussian_filter(solid_shown.astype(np.float32), sigma=feather / 2)
                shown = ndimage.gaussian_filter(rgb * solid_shown[..., None], sigma=(feather / 2, feather / 2, 0))
                shown = shown / np.maximum(weight, 1e-4)[..., None]
                w = np.clip(1 - d / (feather + 1), 0, 1)[..., None]
                rgb[near] = (w * shown + (1 - w) * item["rgb"])[near]
            alpha = np.zeros_like(alpha)
            alpha[own] = m_alpha[sl(item)][own]
            alpha[hidden] = item["alpha"][hidden]
            as_back = aa_back[sl(item)] == item["index"]
            rgb[as_back], alpha[as_back] = back_rgb[sl(item)][as_back], 1.0
            as_front = aa_front[sl(item)] == item["index"]
            rgb[as_front], alpha[as_front] = aa_rgb[sl(item)][as_front], aa_alpha[sl(item)][as_front]
            stats.update({
                "ownedPixels": int(own.sum()),
                "claimedOutsideShapePixels": int((own & (item["alpha"] < 0.5)).sum()),
                "hiddenPixels": int(hidden.sum()),
                "droppedPixels": int((present & ~own & ~hidden).sum()),
            })
        out = np.dstack([np.clip(rgb, 0, 255), np.clip(alpha, 0, 1) * 255]).round().astype(np.uint8)
        visible = out[..., 3] > TRANSPARENT
        box = _bbox(visible)
        if box is None:
            raise ArtworkError(f"{item['name']}: nothing left after composing (check its shape and draw order)")
        bx, by, bw, bh = box
        file = out_path / f"{item['name']}.png"
        save_rgba(out[by : by + bh, bx : bx + bw], file)
        stats.update({"output": str(file), "box": [x0 + bx, y0 + by, bw, bh]})
        results[item["name"]] = stats
    shadows = []
    for (f, b), parts in shadow_pairs.items():
        front, back = by_index[f], by_index[b]
        name = f"shadow_{front['name']}_on_{back['name']}"
        gy = np.concatenate([p[0] for p in parts]); gx = np.concatenate([p[1] for p in parts])
        a = np.concatenate([p[2] for p in parts]); c = np.concatenate([p[3] for p in parts])
        bx, by = int(gx.min()), int(gy.min())
        bw, bh = int(gx.max()) - bx + 1, int(gy.max()) - by + 1
        out = np.zeros((bh, bw, 4), np.float32)
        out[gy - by, gx - bx, :3] = c
        out[gy - by, gx - bx, 3] = a * 255
        file = out_path / f"{name}.png"
        save_rgba(np.clip(out, 0, 255).round().astype(np.uint8), file)
        results[name] = {"solid": False, "shadowOf": front["name"], "clipTo": back["name"], "output": str(file),
                         "box": [bx, by, bw, bh], "pixels": int(len(gy))}
        shadows.append(name)
    return {"layers": results, "shadows": shadows, "ring": ring, "margin": margin}


def recomposite(layers: list[dict], master_path: str, tolerance: int = 24, heatmap_path: str | None = None) -> dict:
    """Composites parts bottom to top (each {"path", "box"} in master pixels, listed in draw order; an
    optional "clipTo" names an earlier layer whose alpha clips it) and
    compares the result with the master: mismatch where both are opaque, holes where the master is
    opaque but the parts leave it uncovered, spill where the parts cover master background."""
    master = load_rgba(master_path)
    height, width = master.shape[:2]
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sheets: dict[str, np.ndarray] = {}
    clip_parents = {layer.get("clipTo") for layer in layers if layer.get("clipTo")}
    for layer in layers:
        part, _ = _fit_to_box(load_rgba(layer["path"]), layer["box"])
        x, y = int(layer["box"][0]), int(layer["box"][1])
        sheet = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        sheet.paste(Image.fromarray(part, "RGBA"), (x, y))
        if layer.get("name") in clip_parents:
            sheets[layer["name"]] = np.asarray(sheet)[..., 3].copy()
        if layer.get("clipTo"):  # clipped: shown only inside the parent's alpha
            array = np.asarray(sheet).copy()
            array[..., 3] = (array[..., 3].astype(np.uint16) * sheets[layer["clipTo"]] // 255).astype(np.uint8)
            sheet = Image.fromarray(array, "RGBA")
        canvas = Image.alpha_composite(canvas, sheet)
    composite = np.asarray(canvas, dtype=np.uint8)
    master_opaque = master[..., 3] >= OPAQUE
    composite_alpha = composite[..., 3]
    both = master_opaque & (composite_alpha >= OPAQUE)
    difference = np.abs(composite[..., :3].astype(np.int16) - master[..., :3].astype(np.int16)).max(axis=2)
    mismatch = both & (difference > tolerance)
    holes = master_opaque & (composite_alpha <= TRANSPARENT)
    spill = (master[..., 3] <= TRANSPARENT) & (composite_alpha > TRANSPARENT)
    master_count = int(master_opaque.sum())
    result = {
        "masterOpaquePixels": master_count,
        "coveredFraction": round(float((master_opaque & (composite_alpha > TRANSPARENT)).sum() / master_count), 5) if master_count else None,
        "mismatchFraction": round(float(mismatch.sum() / max(1, int(both.sum()))), 5),
        "meanDifference": round(float(difference[both].mean()), 2) if both.any() else None,
        "holePixels": int(holes.sum()),
        "holeBox": _bbox(holes),
        "spillPixels": int(spill.sum()),
        "spillBox": _bbox(spill),
        "tolerance": tolerance,
    }
    # Defect regions (outline resampling lines opened away) and the layers that can be blamed for each.
    limits = STACK_LIMITS
    bad = ndimage.binary_opening(mismatch | holes | spill, structure=np.ones((3, 3), dtype=bool))
    labels, count = ndimage.label(bad, structure=np.ones((3, 3), dtype=bool))
    regions = []
    if count:
        areas = ndimage.sum_labels(bad, labels, index=np.arange(1, count + 1))
        for index in np.argsort(-areas)[:20]:
            if areas[index] < max(16, limits["regionArea"] * master_count):
                break
            ys, xs = ndimage.find_objects(labels)[index]
            mask = labels == index + 1
            kinds = {"hole": int((mask & holes).sum()), "mismatch": int((mask & mismatch).sum()), "spill": int((mask & spill).sum())}
            box = [xs.start, ys.start, xs.stop - xs.start, ys.stop - ys.start]
            blame = []
            for layer in layers:
                lx, ly, lw, lh = layer["box"]
                if lx < box[0] + box[2] and box[0] < lx + lw and ly < box[1] + box[3] and box[1] < ly + lh:
                    blame.append(layer.get("name") or Path(layer["path"]).stem)
            regions.append({"kind": max(kinds, key=kinds.get), "area": int(areas[index]), "box": box, "layersHere": blame[-6:][::-1]})
    result["regions"] = regions
    findings = []
    if result["coveredFraction"] is not None and result["coveredFraction"] < limits["coverage"]:
        findings.append(f"coverage {result['coveredFraction']} < {limits['coverage']}: master content no part covers (missing or cut-off parts)")
    if result["mismatchFraction"] > limits["mismatch"]:
        findings.append(f"mismatch {result['mismatchFraction']} > {limits['mismatch']}")
    if result["spillPixels"] > limits["spill"] * master_count:
        findings.append(f"spill {result['spillPixels']} px outside the master silhouette")
    for region in regions:
        findings.append(f"{region['kind']} region {region['area']} px at {region['box']} (layers there, front first: {region['layersHere']})")
    result["findings"] = findings
    if heatmap_path:
        view = _heatmap(master, mismatch | holes, spill)
        save_rgba(view, Path(heatmap_path))
        result["heatmap"] = heatmap_path
    return result


def place_part(project: str, character: str, part_path: str, box: list[int], canvas_scale: float, name: str,
               group: str = "", order: int | None = None, clipped: bool = False, visible: bool = True,
               blend: str = "Normal") -> dict:
    """Puts a finished part into art/<character>/: scaled uniformly to the final canvas (master × canvas_scale),
    cropped losslessly to its content, saved as parts/<name>.png and recorded in layers.json (the same
    schema model_import writes for PSDs).  `order` is the draw order (higher = in front)."""
    root = Path(project) / "art" / character
    manifest_path = root / "layers.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        raise ArtworkError(f"{manifest_path} does not exist; create it with new_project first")
    image = Image.open(part_path).convert("RGBA")
    x, y, w, h = box
    target_width = max(1, round(w * canvas_scale))
    target_height = max(1, round(h * canvas_scale))
    if (target_width, target_height) != image.size:
        image = image.resize((target_width, target_height), Image.Resampling.LANCZOS)
    content = _bbox(np.asarray(image)[..., 3] > TRANSPARENT)  # near-zero alpha noise from the image model is not content
    if content is None:
        raise ArtworkError("the part is fully transparent")
    cx, cy, cw, ch = content
    image = image.crop((cx, cy, cx + cw, cy + ch))
    left, top = round(x * canvas_scale) + cx, round(y * canvas_scale) + cy
    file_name = f"parts/{name}.png"
    out = root / file_name
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out, format="PNG")
    layers = [layer for layer in manifest["layers"] if layer["name"] != name]
    if order is None:
        order = max([layer["order"] for layer in layers], default=-1) + 1
    layers.append({
        "order": order, "name": name, "groupPath": group, "kind": "Raster", "visible": visible, "opacity": 1.0,
        "blend": blend, "clipped": clipped, "bounds": [left, top, cw, ch], "png": file_name,
        "source": {"part": str(Path(part_path).resolve()), "masterBox": box},
    })
    layers.sort(key=lambda layer: layer["order"])
    manifest["layers"] = layers
    groups = {g["path"] for g in manifest.get("groups", [])}
    if group:
        segments = group.split("/")
        for index in range(1, len(segments) + 1):
            path = "/".join(segments[:index])
            if path not in groups:
                manifest.setdefault("groups", []).append({"path": path, "name": segments[index - 1], "visible": True, "opacity": 1.0, "blend": "Normal", "clipped": False, "passThrough": True})
                groups.add(path)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"png": str(out), "bounds": [left, top, cw, ch], "order": order}


def canvas_init(project: str, character: str, master_path: str, canvas_scale: float) -> dict:
    """Starts art/<character>/layers.json for a final canvas of master size × canvas_scale."""
    master = Image.open(master_path)
    root = Path(project) / "art" / character
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "source": str(Path(master_path).resolve()),
        "width": round(master.width * canvas_scale),
        "height": round(master.height * canvas_scale),
        "canvasScale": canvas_scale,
        "groups": [],
        "layers": [],
    }
    path = root / "layers.json"
    if path.exists():
        raise ArtworkError(f"{path} already exists")
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"layers": str(path), "width": manifest["width"], "height": manifest["height"]}
