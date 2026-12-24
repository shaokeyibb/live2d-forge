"""Model inspection aid, measured on renders from the official Cubism runtime.

`forge qa` gives the reviewing model evidence and pointers, not a verdict: full-size views, close-ups
and measured suspicions of where to look.  Judging quality stays with the model following the
references/review.md of the Skill; an empty finding list does not mean the model is good.

* rest pose vs. the master illustration, pixel for pixel at master resolution: coverage, holes,
  mismatch, spill, and the significant defect regions (with close-ups and the drawables there);
* fragmentation: pieces that are connected in the master but separate in the render (a floating
  forearm, a gap at the knee);
* every bound parameter at its extremes: the silhouette breaking apart, mesh stretch, head turns without
  parallax, eyelid/mouth parameters that only switch opacity, (with a reference model) body bands
  moving far more than the reference, and newly see-through areas inside the body (normal when a part
  swings away from another, a defect when a joint opens).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from . import imaging
from .model import resolve_model3
from .render import figure_box

OPAQUE = 250
TRANSPARENT = 8
EIGHT = np.ones((3, 3), dtype=bool)

DEFAULT_THRESHOLDS = {
    "restCoverage": 0.999,  # master opaque pixels the render covers
    "restMismatch": 0.01,  # where both are opaque, fraction differing by more than `tolerance`
    "restSpill": 0.001,  # render content outside the master silhouette, relative to master opaque area
    "regionArea": 0.0002,  # a defect region at least this fraction of the master opaque area is reported as a finding
    "pieceArea": 0.002,  # pieces smaller than this fraction of the silhouette are ignored by the fragmentation check
    "seeThroughArea": 0.0004,  # newly see-through area inside the body at a pose, relative to the silhouette
    "stretchAnisotropy": 4.0,  # triangle singular-value ratio relative to rest
    "stretchScale": 3.0,  # largest per-axis scale (or 1/smallest) relative to rest
    "stretchFraction": 0.05,  # fraction of a drawable's rest area that may exceed the stretch limits
    "motionRatio": 2.0,  # a body band may move at most this many times as far as in the reference model ...
    "motionSlack": 5.0,  # ... plus this many per mille of the figure height
    "parallaxSpread": 0.2,  # head turns: (p90 - p10) / p90 of the moving head drawables' displacements
}

# What face tracking in VTube Studio drives; a commercial model binds every one of them.
REQUIRED = ("ParamAngleX", "ParamAngleY", "ParamAngleZ", "ParamBodyAngleX", "ParamBodyAngleY", "ParamBodyAngleZ",
            "ParamEyeLOpen", "ParamEyeROpen", "ParamEyeLSmile", "ParamEyeRSmile", "ParamEyeBallX", "ParamEyeBallY",
            "ParamBrowLY", "ParamBrowRY", "ParamMouthOpenY", "ParamMouthForm", "ParamBreath")

# Figure bands by the drawable's rest centre, as a fraction of the figure's height (top to bottom).
BANDS = (("head", 0.0, 0.22), ("torso", 0.22, 0.5), ("legs", 0.5, 0.85), ("feet", 0.85, 1.01))
TURNS = ("ParamAngleX", "ParamAngleY")
# Parameters whose motion must be a deformation, not only an opacity switch (eyelids close, the mouth opens).
DEFORMING = ("ParamEyeLOpen", "ParamEyeROpen", "ParamMouthOpenY")


def _figure(drawables: list[dict]) -> tuple[float, float]:
    """Vertical extent (top, bottom) of the visible drawables."""
    return figure_box(drawables)[1::2]


def _motion(rest: dict[str, dict], posed: list[dict], figure: tuple[float, float]) -> list[dict]:
    """Per visible drawable: median vertex displacement in per mille of the figure height, and its band."""
    top, bottom = figure
    height = max(1.0, bottom - top)
    rows = []
    for drawable in posed:
        before = rest.get(drawable["id"])
        if before is None or not drawable.get("vertices") or drawable["opacity"] <= 0.01 or not drawable["visible"]:
            continue
        a = np.asarray(before["vertices"], dtype=np.float64).reshape(-1, 2)
        b = np.asarray(drawable["vertices"], dtype=np.float64).reshape(-1, 2)
        if len(a) != len(b) or len(a) == 0:
            continue
        x0, y0, x1, y1 = before["bbox"]
        centre = ((y0 + y1) / 2 - top) / height
        band = next(name for name, lo, hi in BANDS if lo <= min(max(centre, 0.0), 1.0) < hi)
        rows.append({"id": drawable["id"], "band": band, "move": float(np.median(np.linalg.norm(b - a, axis=1))) / height * 1000,
                     "bbox": [min(x0, drawable["bbox"][0]), min(y0, drawable["bbox"][1]), max(x1, drawable["bbox"][2]), max(y1, drawable["bbox"][3])]})
    return rows


def _max_travel(rest: dict[str, dict], posed: list[dict], figure: tuple[float, float]) -> float:
    """Largest vertex displacement of any drawable visible in both poses, per mille of the figure height."""
    height = max(1.0, figure[1] - figure[0])
    best = 0.0
    for drawable in posed:
        before = rest.get(drawable["id"])
        if before is None or not drawable.get("vertices") or min(drawable["opacity"], before["opacity"]) <= 0.01:
            continue
        a = np.asarray(before["vertices"], dtype=np.float64).reshape(-1, 2)
        b = np.asarray(drawable["vertices"], dtype=np.float64).reshape(-1, 2)
        if len(a) == len(b) and len(a):
            best = max(best, float(np.abs(b - a).max()) / height * 1000)
    return best


def _band_amplitudes(rows: list[dict]) -> dict[str, float]:
    out = {}
    for name, _, _ in BANDS:
        moves = [r["move"] for r in rows if r["band"] == name]
        out[name] = round(float(np.percentile(moves, 90)), 2) if moves else 0.0
    return out


def _project_art(project: Path) -> tuple[Path | None, float]:
    for manifest in sorted((project / "art").glob("*/layers.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        source = Path(data.get("source", ""))
        if source.is_file():
            return source, float(data.get("canvasScale", 1.0))
    return None, 1.0


def _names(project: Path) -> dict[str, str]:
    path = project / "puppet" / "model" / "puppet.json"
    if not path.is_file():
        return {}
    puppet = json.loads(path.read_text(encoding="utf-8"))
    return {d["id"]: d.get("name", d["id"]) for d in puppet.get("drawables", [])}


def _bound(project: Path) -> list[str]:
    path = project / "puppet" / "model" / "puppet.json"
    if not path.is_file():
        return []
    puppet = json.loads(path.read_text(encoding="utf-8"))
    bound: set[str] = set()
    for entity in puppet.get("drawables", []) + puppet.get("deformers", []):
        for axis in (entity.get("geometry") or {}).get("axes", []):
            bound.add(axis["parameter"])
        for channel in (entity.get("channels") or {}).values():
            for axis in channel.get("axes", []):
                bound.add(axis["parameter"])
    return sorted(bound)


def _bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]


def _components(mask: np.ndarray, min_area: int) -> tuple[list[dict], np.ndarray]:
    """Connected components (8-neighbourhood) of at least `min_area` pixels, largest first, and the label image."""
    labels, count = ndimage.label(mask, structure=EIGHT)
    if count == 0:
        return [], labels
    areas = ndimage.sum_labels(mask, labels, index=np.arange(1, count + 1))
    slices = ndimage.find_objects(labels)
    out = []
    for index, (area, sl) in enumerate(zip(areas, slices), start=1):
        if area < min_area:
            continue
        ys, xs = sl
        out.append({"label": index, "area": int(area), "box": [xs.start, ys.start, xs.stop - xs.start, ys.stop - ys.start]})
    out.sort(key=lambda c: -c["area"])
    return out, labels


def _drawables_at(boxes: dict[str, list[float]], box_canvas: list[float], limit: int = 6) -> list[str]:
    x, y, w, h = box_canvas
    hits = []
    for name, (x0, y0, x1, y1) in boxes.items():
        ix = max(0.0, min(x + w, x1) - max(x, x0))
        iy = max(0.0, min(y + h, y1) - max(y, y0))
        if ix * iy > 0:
            hits.append((ix * iy / max(1.0, (x1 - x0) * (y1 - y0)), name))
    hits.sort(reverse=True)
    return [name for _, name in hits[:limit]]


def _stretch(rest: dict, posed: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    """Per triangle (rest area > 1 px²): anisotropy s1/s2, largest and smallest scale of the rest→pose map, rest area."""
    a = np.asarray(rest["vertices"], dtype=np.float64).reshape(-1, 2)
    b = np.asarray(posed["vertices"], dtype=np.float64).reshape(-1, 2)
    t = np.asarray(rest["indices"], dtype=np.int64).reshape(-1, 3)
    if len(t) == 0 or len(a) != len(b):
        return None
    e1, e2 = a[t[:, 1]] - a[t[:, 0]], a[t[:, 2]] - a[t[:, 0]]
    f1, f2 = b[t[:, 1]] - b[t[:, 0]], b[t[:, 2]] - b[t[:, 0]]
    rest_m = np.stack([e1, e2], axis=2)  # (n, 2, 2): columns are edges
    pose_m = np.stack([f1, f2], axis=2)
    det = np.linalg.det(rest_m)
    area = np.abs(det) / 2
    valid = area > 1.0  # ignore slivers under 1 px² at rest
    if not valid.any():
        return None
    jac = pose_m[valid] @ np.linalg.inv(rest_m[valid])
    s = np.linalg.svd(jac, compute_uv=False)
    s1, s2 = s[:, 0], np.maximum(s[:, 1], 1e-9)
    anisotropy = s1 / s2
    return anisotropy, s1, s2, area[valid]


async def _render(viewer, model: str, parameters: dict, size: tuple[int, int], canvas: tuple[float, float], simulate: float = 0.0) -> np.ndarray:
    png = await viewer.render(
        model, reset=True, parameters=parameters, simulate=simulate, expression=None, motion=None, motionTime=0,
        region={"x": 0, "y": 0, "width": canvas[0], "height": canvas[1]}, width=size[0], height=size[1], background=[0, 0, 0, 0],
    )
    return np.asarray(imaging.decode(png), dtype=np.uint8)


def _view(rgba: np.ndarray, background=(255, 255, 255)) -> Image.Image:
    image = Image.fromarray(rgba, "RGBA")
    base = Image.new("RGBA", image.size, (*background, 255))
    return Image.alpha_composite(base, image)


def _heatmap(master: np.ndarray, mismatch: np.ndarray, holes: np.ndarray, spill: np.ndarray) -> Image.Image:
    view = _view(master).convert("RGB")
    out = (np.asarray(view, dtype=np.float32) * 0.35 + 255 * 0.65 * 0.4).astype(np.uint8)
    out[mismatch] = [255, 40, 60]
    out[holes] = [255, 200, 0]
    out[spill] = [40, 140, 255]
    return Image.fromarray(out, "RGB")


async def run(viewer, project: str, model: str | None = None, master_path: str | None = None,
              parameters: list[str] | None = None, tolerance: int = 24, pose_scale: float = 0.5,
              out_dir: str | None = None, thresholds: dict | None = None, max_regions: int = 12,
              reference_model: str | None = None, required: list[str] | None = None) -> dict[str, Any]:
    project_path = Path(project).resolve()
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    model_ref = str(resolve_model3(model or project))
    info = await viewer.info(model_ref)
    canvas = (float(info["canvas"]["width"]), float(info["canvas"]["height"]))
    ranges = {p["id"]: p for p in info["parameters"]}
    names = _names(project_path) if project_path.is_dir() else {}
    out = Path(out_dir) if out_dir else (project_path / "qa" if project_path.is_dir() else Path(model_ref).parent / "qa")
    out.mkdir(parents=True, exist_ok=True)

    master_file, canvas_scale = (Path(master_path), None) if master_path else _project_art(project_path)
    findings: list[str] = []
    report: dict[str, Any] = {"model": model_ref, "outDir": str(out), "thresholds": limits}

    rest_drawables = await viewer.drawables(model_ref, {}, 0, True)
    rest_boxes = {names.get(d["id"], d["id"]): d["bbox"] for d in rest_drawables if d["bbox"] and d["opacity"] > 0.01 and d["visible"]}

    # ------------------------------------------------------------ rest vs master
    if master_file and master_file.is_file():
        master = np.asarray(Image.open(master_file).convert("RGBA"), dtype=np.uint8)
        mh, mw = master.shape[:2]
        scale = canvas[0] / mw  # canvas px per master px
        rest = await _render(viewer, model_ref, {}, (mw, mh), canvas)
        m_opaque = master[..., 3] >= OPAQUE
        r_alpha = rest[..., 3]
        both = m_opaque & (r_alpha >= OPAQUE)
        diff = np.abs(rest[..., :3].astype(np.int16) - master[..., :3].astype(np.int16)).max(axis=2)
        mismatch = both & (diff > tolerance)
        holes = m_opaque & (r_alpha <= TRANSPARENT)
        spill = (master[..., 3] <= TRANSPARENT) & (r_alpha > TRANSPARENT)
        m_count = max(1, int(m_opaque.sum()))
        coverage = float((m_opaque & (r_alpha > TRANSPARENT)).sum() / m_count)
        mismatch_fraction = float(mismatch.sum() / max(1, int(both.sum())))
        spill_fraction = float(spill.sum() / m_count)
        rest_report: dict[str, Any] = {
            "masterSize": [mw, mh], "coverage": round(coverage, 5), "mismatchFraction": round(mismatch_fraction, 5),
            "holePixels": int(holes.sum()), "spillPixels": int(spill.sum()), "spillFraction": round(spill_fraction, 5),
        }
        if coverage < limits["restCoverage"]:
            findings.append(f"rest: coverage {coverage:.4f} < {limits['restCoverage']} (holes where the master has content)")
        if mismatch_fraction > limits["restMismatch"]:
            findings.append(f"rest: mismatch {mismatch_fraction:.4f} > {limits['restMismatch']}")
        if spill_fraction > limits["restSpill"]:
            findings.append(f"rest: spill {spill_fraction:.4f} > {limits['restSpill']} (content outside the master silhouette)")

        # Defect regions: thin outline resampling lines (≤2 px) are opened away first.
        bad = ndimage.binary_opening(mismatch | holes | spill, structure=np.ones((3, 3), dtype=bool))
        min_region = max(16, int(limits["regionArea"] * m_count))
        components, labels = _components(bad, min_region)
        regions = []
        rest_view = _view(rest)
        master_view = _view(master)
        heat = _heatmap(master, mismatch, holes, spill)
        if components:
            for number, component in enumerate(components[:max_regions], start=1):
                mask = labels == component["label"]
                kinds = {"hole": int((mask & holes).sum()), "mismatch": int((mask & mismatch).sum()), "spill": int((mask & spill).sum())}
                kind = max(kinds, key=kinds.get)
                x, y, w, h = component["box"]
                canvas_box = [round(x * scale), round(y * scale), round(w * scale), round(h * scale)]
                near = _drawables_at(rest_boxes, canvas_box)
                pad = max(24, int(0.6 * max(w, h)))
                crop = (max(0, x - pad), max(0, y - pad), min(mw, x + w + pad), min(mh, y + h + pad))
                tiles = [master_view.crop(crop), rest_view.crop(crop), heat.convert("RGBA").crop(crop)]
                tw, th = tiles[0].size
                zoom = max(1.0, 260 / max(tw, th))
                tiles = [t.resize((round(tw * zoom), round(th * zoom)), Image.Resampling.NEAREST) for t in tiles]
                sheet = Image.new("RGBA", (tiles[0].width * 3 + 8, tiles[0].height + 18), (40, 42, 48, 255))
                draw = ImageDraw.Draw(sheet)
                for i, (tile, label) in enumerate(zip(tiles, ("master", "render", "heatmap"))):
                    sheet.alpha_composite(tile, (i * (tiles[0].width + 4), 18))
                    draw.text((i * (tiles[0].width + 4) + 4, 3), label, fill=(230, 230, 230, 255))
                close_up = out / f"region_{number:02d}.png"
                sheet.save(close_up)
                regions.append({"id": number, "kind": kind, "area": component["area"], "boxMaster": component["box"],
                                "boxCanvas": canvas_box, "drawablesNear": near, "closeUp": str(close_up)})
                findings.append(f"rest: {kind} region #{number} area {component['area']} px at master {component['box']} near {near[:3]}")
        rest_report["regions"] = regions
        rest_report["regionCount"] = len(components)

        # Fragmentation: pieces connected in the master but separate in the render.
        min_piece = max(64, int(limits["pieceArea"] * m_count))
        m_pieces, m_labels = _components(master[..., 3] > TRANSPARENT, min_piece)
        r_pieces, r_labels = _components(r_alpha > TRANSPARENT, min_piece)
        fragments = []
        if m_pieces and r_pieces:
            for piece in m_pieces:
                inside = [r for r in r_pieces if ((r_labels == r["label"]) & (m_labels == piece["label"])).any()]
                if len(inside) > 1:
                    for extra in sorted(inside, key=lambda r: -r["area"])[1:]:
                        x, y, w, h = extra["box"]
                        canvas_box = [round(x * scale), round(y * scale), round(w * scale), round(h * scale)]
                        fragments.append({"boxMaster": extra["box"], "area": extra["area"], "drawablesNear": _drawables_at(rest_boxes, canvas_box)})
            for r in r_pieces:
                if not ((r_labels == r["label"]) & (m_labels > 0)).any():
                    fragments.append({"boxMaster": r["box"], "area": r["area"], "floating": True})
        for fragment in fragments:
            findings.append(f"rest: detached piece at master {fragment['boxMaster']} ({fragment['area']} px) — connected in the master")
        rest_report["fragments"] = fragments

        rest_view.save(out / "rest.png")
        heat.save(out / "rest_heatmap.png")
        side = Image.new("RGB", (mw * 3, mh), (255, 255, 255))
        side.paste(master_view.convert("RGB"), (0, 0))
        side.paste(rest_view.convert("RGB"), (mw, 0))
        side.paste(heat, (mw * 2, 0))
        preview = side.resize((round(side.width * 900 / mh), 900), Image.Resampling.LANCZOS)
        draw = ImageDraw.Draw(preview)
        k = 900 / mh
        for region in regions:
            x, y, w, h = region["boxMaster"]
            for offset in (mw, 2 * mw):
                draw.rectangle([(x + offset) * k - 3, y * k - 3, (x + w + offset) * k + 3, (y + h) * k + 3], outline=(255, 0, 80), width=2)
                draw.text(((x + offset) * k, y * k - 14), str(region["id"]), fill=(255, 0, 80))
        preview.save(out / "rest_overview.png")
        rest_report["overview"] = str(out / "rest_overview.png")
        report["rest"] = rest_report
        pose_size = (max(64, round(mw * pose_scale)), max(64, round(mh * pose_scale)))
    else:
        report["rest"] = {"skipped": "no master illustration (pass master_path, or a project with art/<name>/layers.json)"}
        long_side = 1600
        k = long_side / max(canvas)
        pose_size = (round(canvas[0] * k), round(canvas[1] * k))

    # ------------------------------------------------------------ poses
    bound = _bound(project_path) if project_path.is_dir() else []
    if project_path.is_dir():
        missing = [p for p in (REQUIRED if required is None else required) if p not in bound]
        report["unboundRequired"] = missing
        report["unboundDeclared"] = [p for p in ranges if p not in bound and p not in missing]
        if missing:
            findings.append(f"parameters not bound to anything (dead in VTube Studio): {missing}")
    targets = parameters or bound
    base = await _render(viewer, model_ref, {}, pose_size, canvas)
    base_alpha = base[..., 3] > TRANSPARENT
    silhouette = max(1, int(base_alpha.sum()))
    min_piece = max(32, int(limits["pieceArea"] * silhouette))
    base_pieces = len(_components(base_alpha, min_piece)[0])
    solid = ndimage.binary_erosion(base[..., 3] >= OPAQUE, structure=EIGHT, iterations=2)
    rest_by_id = {d["id"]: d for d in rest_drawables if d.get("indices")}
    figure = _figure(rest_drawables)
    reference = None
    if reference_model:
        ref_path = str(resolve_model3(reference_model))
        ref_info = await viewer.info(ref_path)
        ref_rest = await viewer.drawables(ref_path, {}, 0, True)
        reference = {"path": ref_path, "ranges": {p["id"]: p for p in ref_info["parameters"]},
                     "rest": {d["id"]: d for d in ref_rest if d.get("vertices")}, "figure": _figure(ref_rest)}
        report["reference"] = ref_path
    pose_reports = []
    closeups: list[tuple[str, bytes, bytes]] = []
    cells: list[tuple[str, Image.Image, list[list[int]]]] = [("rest", _view(base), [])]
    k_pose = pose_size[0] / canvas[0]
    for parameter in targets:
        if parameter not in ranges:
            findings.append(f"pose: unknown parameter {parameter}")
            continue
        spec = ranges[parameter]
        for value in sorted({spec["min"], spec["max"]}):
            if value == spec["default"]:
                continue
            pose = {parameter: value}
            rgba = await _render(viewer, model_ref, pose, pose_size, canvas)
            alpha = rgba[..., 3] > TRANSPARENT
            filled = ndimage.binary_fill_holes(alpha)
            see_through = solid & ~alpha & filled
            see_through = ndimage.binary_opening(see_through, structure=np.ones((3, 3), dtype=bool))
            label = f"{parameter}={value:g}"
            entry: dict[str, Any] = {"parameter": parameter, "value": value}
            marks = []
            found, _ = _components(see_through, max(8, int(limits["seeThroughArea"] * silhouette)))
            if found:
                holes_list = []
                for component in found[:4]:
                    x, y, w, h = component["box"]
                    canvas_box = [round(x / k_pose), round(y / k_pose), round(w / k_pose), round(h / k_pose)]
                    holes_list.append({"boxCanvas": canvas_box, "area": component["area"], "drawablesNear": _drawables_at(rest_boxes, canvas_box)})
                    marks.append(component["box"])
                    findings.append(f"pose {label}: background shows through at canvas {canvas_box} near {holes_list[-1]['drawablesNear'][:3]} — "
                                    "fine if a part swings away from another (arm from skirt); a defect if a joint opens or a part leaves the body: check the close-up")
                entry["seeThrough"] = holes_list
            pieces = len(_components(alpha, min_piece)[0])
            if pieces > base_pieces:
                findings.append(f"pose {label}: silhouette breaks into {pieces} pieces (rest: {base_pieces})")
                entry["pieces"] = pieces
            posed = await viewer.drawables(model_ref, pose, 0, True)
            rows = _motion(rest_by_id, posed, figure)
            bands = _band_amplitudes(rows)
            entry["motion"] = bands
            if reference and parameter in reference["ranges"]:
                spec_ref = reference["ranges"][parameter]
                ref_value = min(max(value, spec_ref["min"]), spec_ref["max"])
                ref_rows = _motion(reference["rest"], await viewer.drawables(reference["path"], {parameter: ref_value}, 0, True), reference["figure"])
                ref_bands = _band_amplitudes(ref_rows)
                entry["referenceMotion"] = ref_bands
                for band, amount in bands.items():
                    allowed = max(limits["motionRatio"] * ref_bands[band], ref_bands[band] + limits["motionSlack"])
                    if amount > allowed:
                        findings.append(f"pose {label}: {band} moves {amount:.1f}‰ of the figure height, reference {ref_bands[band]:.1f}‰ (limit {allowed:.1f}‰)")
                        movers = [r for r in rows if r["band"] == band]
                        for r in sorted(movers, key=lambda r: -r["move"])[:1]:
                            x0, y0, x1, y1 = r["bbox"]
                            marks.append([round(x0 * k_pose), round(y0 * k_pose), round((x1 - x0) * k_pose), round((y1 - y0) * k_pose)])
            if parameter in DEFORMING:
                middle = (spec["default"] + value) / 2
                travel = 0.0
                for sample in (await viewer.drawables(model_ref, {parameter: middle}, 0, True), posed):
                    travel = max(travel, _max_travel(rest_by_id, sample, figure))
                entry["maxTravel"] = round(travel, 2)
                if travel < 0.5:
                    findings.append(f"pose {label}: nothing deforms between {spec['default']:g} and {value:g} (only opacity changes) — "
                                    "eyelids must close and the mouth must open by deformation before any switch to a closed shape")
            if parameter in TURNS:
                head = [r["move"] for r in rows if r["band"] == "head"]
                if head and max(head) > 1.0:
                    moving = np.asarray([m for m in head if m > 0.3 * max(head)])
                    spread = float((np.percentile(moving, 90) - np.percentile(moving, 10)) / max(1e-9, np.percentile(moving, 90)))
                    entry["parallaxSpread"] = round(spread, 3)
                    if spread < limits["parallaxSpread"]:
                        findings.append(f"pose {label}: head moves as one rigid block (parallax spread {spread:.2f} < {limits['parallaxSpread']}): "
                                        "a head turn needs features, face outline, hair front and back hair moving by different amounts")
            # Close-up of what moves most, rest vs pose, for a human-sized look.
            top_rows = sorted(rows, key=lambda r: -r["move"])
            if top_rows and top_rows[0]["move"] > 0.5:
                limit_move = 0.5 * top_rows[0]["move"]
                boxes = [r["bbox"] for r in top_rows if r["move"] >= limit_move]
                x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes); x1 = max(b[2] for b in boxes); y1 = max(b[3] for b in boxes)
                pad = 0.15 * max(x1 - x0, y1 - y0)
                region = {"x": x0 - pad, "y": y0 - pad, "width": x1 - x0 + 2 * pad, "height": y1 - y0 + 2 * pad}
                common = dict(simulate=0.0, expression=None, motion=None, motionTime=0, region=region, width=420, height=420, background=[1, 1, 1, 1])
                closeups.append((label, await viewer.render(model_ref, reset=True, parameters={}, **common),
                                 await viewer.render(model_ref, reset=True, parameters=pose, **common)))
            stretched = []
            for drawable in posed:
                rest_d = rest_by_id.get(drawable["id"])
                if rest_d is None or not drawable.get("vertices") or drawable["opacity"] <= 0.01 or not drawable["visible"]:
                    continue
                result = _stretch(rest_d, drawable)
                if result is None:
                    continue
                anisotropy, s1, s2, area = result
                over = (anisotropy > limits["stretchAnisotropy"]) | (s1 > limits["stretchScale"]) | (s2 < 1 / limits["stretchScale"])
                fraction = float(area[over].sum() / max(1e-9, area.sum()))
                if fraction > limits["stretchFraction"]:
                    name = names.get(drawable["id"], drawable["id"])
                    stretched.append({"drawable": name, "fraction": round(fraction, 3), "maxAnisotropy": round(float(anisotropy.max()), 2),
                                      "maxScale": round(float(s1.max()), 2), "minScale": round(float(s2.min()), 2)})
                    x0, y0, x1, y1 = drawable["bbox"]
                    marks.append([round(x0 * k_pose), round(y0 * k_pose), round((x1 - x0) * k_pose), round((y1 - y0) * k_pose)])
            if stretched:
                stretched.sort(key=lambda s: -s["fraction"])
                entry["stretched"] = stretched[:10]
                findings.append(f"pose {label}: mesh over-stretched in {len(stretched)} drawables: {[s['drawable'] for s in stretched[:5]]}")
            pose_reports.append(entry)
            cells.append((label, _view(rgba), marks))
    report["poses"] = pose_reports
    report["parametersChecked"] = targets

    if len(cells) > 1 or targets:
        cell_h = 520
        cell_w = round(cell_h * pose_size[0] / pose_size[1])
        columns = min(6, len(cells))
        rows = math.ceil(len(cells) / columns)
        sheet = Image.new("RGBA", (columns * cell_w, rows * (cell_h + 18)), (40, 42, 48, 255))
        draw = ImageDraw.Draw(sheet)
        k_cell = cell_h / pose_size[1]
        for index, (label, image, marks) in enumerate(cells):
            x = (index % columns) * cell_w
            y = (index // columns) * (cell_h + 18)
            sheet.alpha_composite(image.resize((cell_w, cell_h), Image.Resampling.LANCZOS), (x, y + 18))
            draw.text((x + 4, y + 3), label, fill=(255, 120, 120, 255) if marks else (230, 230, 230, 255))
            for mx, my, mw_, mh_ in marks:
                draw.rectangle([x + mx * k_cell - 2, y + 18 + my * k_cell - 2, x + (mx + mw_) * k_cell + 2, y + 18 + (my + mh_) * k_cell + 2], outline=(255, 0, 80), width=2)
        sheet.save(out / "poses.png")
        report["posesSheet"] = str(out / "poses.png")
    if closeups:
        cells_png = []
        for label, before, after in closeups:
            cells_png += [(f"rest (frame of {label})", before), (label, after)]
        Path(out / "pose_closeups.png").write_bytes(imaging.contact_sheet(cells_png, columns=6))
        report["poseCloseups"] = str(out / "pose_closeups.png")

    report["findings"] = findings
    report["findingCount"] = len(findings)
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return report
